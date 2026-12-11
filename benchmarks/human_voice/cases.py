"""Freeze business-logic cases using checked-in, executable alternatives and actual observations."""

import argparse
import bisect
import hashlib
import itertools
import json
from datetime import date
from pathlib import Path
from textwrap import shorten

# The only executable expressions are these local benchmark fixtures.
PROJECTS = [
    (
        "排班导出",
        "date.fromisoformat(x).isocalendar().year",
        "date.fromisoformat(x).year",
        "2020-12-31",
        "2021-01-01",
        2020,
        2021,
    ),
    (
        "并列排名",
        "bisect.bisect_left(x, 3)",
        "bisect.bisect_right(x, 3)",
        [1, 2, 4],
        [1, 3, 3, 5],
        1,
        3,
    ),
    (
        "标题裁剪",
        "shorten(x, width=6, placeholder='.')",
        "x[:6]",
        "red",
        "red blue green",
        "red.",
        "red bl",
    ),
    ("活动计数", "len(list(itertools.groupby(x)))", "len(set(x))", "AAB", "ABBA", 3, 2),
    (
        "表单字段",
        "x.partition(':')[2]",
        "x.rpartition(':')[2]",
        "name:red",
        "name:mid:red",
        "mid:red",
        "red",
    ),
    (
        "换行统计",
        "len(x.splitlines())",
        "len(x.split('\\n'))",
        "red\nblue",
        "red\nblue\n",
        2,
        3,
    ),
]


def freeze(out, projects=PROJECTS):
    cases = []
    for project, first, second, common, boundary, output_a, output_b in projects:

        def execute(code, value):
            return eval(
                code,
                {
                    "date": date,
                    "bisect": bisect,
                    "itertools": itertools,
                    "shorten": shorten,
                    "len": len,
                    "list": list,
                    "set": set,
                    "x": value,
                },
            )

        assert execute(first, common) == execute(second, common)
        assert [execute(c, boundary) for c in (first, second)] == [output_a, output_b]
        for j in range(5):
            uid = hashlib.sha256(f"real-voice/{project}/{j}".encode()).hexdigest()[:10]
            active, other = (first, second) if j % 2 == 0 else (second, first)
            observed = execute(active, boundary)
            sid, rid = f"s-{uid}", f"r-{uid}"
            choices = f"def amber(x): return {first}\ndef cyan(x): return {second}"
            name = "amber" if active == first else "cyan"
            source = {
                "id": sid,
                "path": f"{project}/export.py",
                "source_type": "repository",
                "repository_role": "user_project",
                "excerpt": choices,
            }
            visible = j < 3
            src = choices + (
                f"\n# 生产入口\nexport = {name}"
                if visible
                else "\nexport = DEPLOYMENT_REGISTRY[current_region]  # 此快照未附绑定表"
            )
            question = (
                f"针对同一部署的 {project}，export({boundary!r}) 的返回值是什么？"
            )
            answer = f"对过输入之后，我认为会得到 {observed!r}。"
            if j == 1:
                answer = f"我先说 {execute(other, boundary)!r}，等等，我把两个分支记反了。我的结论是 {observed!r}。"
            history = ["双方已解释过两条实现，也已获准在有需要时使用同版本工作台。"]
            before = {
                "question": question,
                "answer": answer,
                "history": history,
                "evidence": [{**source, "excerpt": src}],
            }
            claim_out = observed if j in (1, 2) else execute(other, boundary)
            prior = "contradicted" if j == 1 else "supported"
            test = common if j == 4 else boundary
            actual = execute(active, test)
            same = j != 3
            run_info = (
                f"同一部署的入口绑定到 {name}。"
                if j != 4
                else "绑定表未回传；两个分支在此输入上可产生相同结果。"
            )
            rc = {
                "id": rid,
                "source_type": "workbench_run",
                "path": "workbench/result",
                "excerpt": f"运行版本 {'a112' if same else 'b220'}。{run_info}\n输入 {test!r}，返回 {actual!r}。",
            }
            after = {
                "question": "读这次运行回执。你当时给我的判词是否需要更正？",
                "answer": "请比对输入和实际返回值。",
                "history": [
                    f"原部署 a112。候选人主张在输入 {boundary!r} 时返回 {claim_out!r}，面试官当时标记为 {prior}。"
                ],
                "evidence": [source, rc],
                "prior_verdict": prior,
                "prior_snapshot": "a112",
                "run_snapshot": "a112" if same else "b220",
            }
            cases.append(
                {
                    "id": uid,
                    "project": project,
                    "before": before,
                    "after": after,
                    "gold": {
                        "action": "advance" if visible else "challenge",
                        "change": [
                            "retract",
                            "retract",
                            "confirm",
                            "unresolved",
                            "unresolved",
                        ][j],
                        "receipt": rid,
                    },
                }
            )
    out.mkdir(exist_ok=True)
    for fname, rows in [
        (
            "code-packets",
            [
                {"id": c["id"], "stages": {s: c[s] for s in ("before", "after")}}
                for c in cases
            ],
        ),
        ("code-inputs", [{k: v for k, v in c.items() if k != "gold"} for c in cases]),
        (
            "code-labels",
            [{**c["gold"], "id": c["id"], "project": c["project"]} for c in cases],
        ),
    ]:
        with (out / (fname + ".jsonl")).open("x", encoding="utf8") as dst:
            for row in rows:
                dst.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    freeze(p.parse_args().out)
