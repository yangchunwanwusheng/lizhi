"""逐句回放题库和演示项目，核对面试官引用的那一行。"""

import ast
import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from mindiff import build_bench, check, list_functions, propose, runner
from mindiff.claims import _quiet, compile_rule
from mindiff.render import pretty
from mindiff.variants import WRITES

from proofpilot.api.routers.studio import BUILTIN_DEMO_REPOS
from proofpilot.domain.mind_sources import samples


def examples():
    for sample in samples().values():
        yield pytest.param(sample["source"], sample["entry"], id=sample["name"])
    demo = Path(__file__).resolve().parents[3] / "integrations/guess-before-merge/references/example.py"
    sources = [source for repo in BUILTIN_DEMO_REPOS.values() for source in repo["files"].values()]
    for source in [*sources, demo.read_text("utf-8")]:
        for fn in list_functions(source):
            yield pytest.param(source, fn["name"], id=fn["name"])


@pytest.mark.parametrize(("source", "entry"), list(examples()))
def test_each_sample_claim_matches_its_run(source, entry, monkeypatch):
    bench = asyncio.run(build_bench(source, entry))
    statements = propose(bench)
    print(entry, len(statements))
    if entry in {"create_order", "handle_webhook"}:
        assert {r["truth"] for r in statements} == {True, False}
    # 只重放仓库自带的代码。提问用的执行记录和这里重新跑出的结果分开核对。
    program = runner.Program(bench.text, entry)
    typed = {k for k, v in bench.hints.items() if v not in ("service", "optional")}
    monkeypatch.setattr(runner, "MODE", dict(runner.MODE, foreign=program.foreign, values=True, typed=typed))
    single = replace(bench, scenarios=[s for s in bench.scenarios if "@before" not in s["knobs"]])
    calls = {pretty(p) for s in single.scenarios for kind, p, _ in bench.outcomes[s["base"]]["e"] if kind == "call"}
    runs = {}
    for claim in statements:
        when, expect, truth = claim["when"], claim["expect"], claim["truth"]
        result = check(bench, when, expect)
        assert result["status"] == ("supported" if truth else "refuted"), claim
        assert result["matched"] and result["broken"] == (0 if truth else result["matched"]), claim
        # 题面只说单次调用。连续调用还可能区分出别的改动，不能拿它的行号替换题面选中的行。
        if truth:
            change = check(single, when, expect)["killed"][0]
            assert any(v["id"] == change["id"] for v in result["killed"])
            index = change["example"]["scenario"]
        else:
            change = next(v for v in bench.variants if v["id"] == claim["variant"])
            index = claim["example"]["scenario"]
        assert (change["line"], change["family"]) == (claim["line"], claim["family"])
        scene = single.scenarios[index]
        other = bench.outcomes[scene["cells"][change["id"]]]
        assert bool(_quiet(compile_rule(expect, "expect"), other, scene)) != truth, claim
        if index not in runs:
            setting, _ = runner.script(program, scene["knobs"], bench.hints, bench.handled)
            actual, stage = runner.play(program, **setting)
            runs[index] = json.loads(json.dumps(actual)), stage.lines
        outcome, lines = runs[index]
        assert _quiet(compile_rule(when, "when"), outcome, scene), claim
        assert bool(_quiet(compile_rule(expect, "expect"), outcome, scene)) == truth, claim
        assert bench.first_line + claim["line"] - 1 in lines, claim
        line = source.splitlines()[bench.origin_line + claim["line"] - 2]
        assert line.strip() == bench.function_text.splitlines()[claim["line"] - 1].strip()
        for node in ast.walk(ast.parse(expect)):
            if isinstance(node, ast.Call) and node.func.id == "count":
                assert node.args[0].value in calls, claim
        if claim["family"] == "repeat":
            # 再查一次不等于再写一次。
            assert any(k == "call" and p.rpartition(".")[2] in WRITES for k, p, _ in outcome["again"]["e"]), claim
