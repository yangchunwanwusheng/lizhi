"""把一个函数变成一副可以发问的牌：真实行为、各种误解版的行为，以及能区分它们的场景。"""

import asyncio
import copy
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from mindiff.analysis import NotAskable, Slice, cut, failures_for, hints_for
from mindiff.render import arrange, outcome_view, signature, tell_apart
from mindiff.rules import apply_rules
from mindiff.variants import Variant, build_variants

RUNNER = Path(__file__).with_name("runner.py")
TIMEOUT = 24.0  # 探查器自己按处理器时间算，用满7秒就停。这里是按钟表最多等多久，机器忙的时候才会等到
OUTPUT_LIMIT = 4_000_000
VERSION = "mindiff-8"  # 存下来的执行记录换了格式就升一版，旧记录由使用方重新执行
UNTIMED = re.compile(r"(?:, )?\btimeout=[^,)]+")
_EXECUTOR = None


def use_executor(executor) -> None:
    """替换执行方式。executor(源码, 任务, 超时秒数) 返回探查结果，常用于接入容器沙箱。"""
    global _EXECUTOR
    _EXECUTOR = executor


@dataclass
class Deck:
    """可序列化。保存后不依赖原始运行环境也能继续发问。"""

    source_hash: str
    entry: str
    origin_line: int
    function_text: str
    text: str
    first_line: int
    last_line: int
    variants: list[dict]
    scenarios: list[dict]
    outcomes: list[dict]
    hints: dict = field(default_factory=dict)
    handled: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    equivalent: int = 0
    explored: int = 0
    ms: int = 0
    lang: str = "zh"
    version: str = VERSION
    inner: str = ""

    def dump(self) -> dict:
        return asdict(self)

    @classmethod
    def load(cls, data: dict) -> "Deck":
        return cls(**data)

    def variant(self, vid: str) -> dict:
        return next(v for v in self.variants if v["id"] == vid)

    def body(self, vid: str | None = None) -> str:
        """目标函数在某一版里的全文。"""
        if vid is None:
            return self.function_text
        rows = self.variant(vid)["text"].split("\n")
        grown = len(rows) - len(self.text.split("\n"))
        return "\n".join(rows[self.first_line - 1 : self.last_line + grown])

    def outcome(self, scenario: int, vid: str | None = None) -> dict:
        row = self.scenarios[scenario]
        return self.outcomes[row["cells"].get(vid, row["base"])]


async def run_isolated(task: dict) -> dict:
    """在独立进程中执行探查器。需要更强隔离时，用 use_executor 换成容器执行。"""
    task = {"by": time.time() + TIMEOUT - 3, **task}  # 机器忙、启动就慢的时候，到点先把跑完的交回来，不要整个作废
    if _EXECUTOR is not None:
        return await _EXECUTOR(RUNNER.read_text(encoding="utf-8"), task, TIMEOUT)
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-s", "-P", "-X", "utf8", str(RUNNER),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={"PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},  # 集合的先后次序固定，同一份代码每次得到同样的题
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(json.dumps(task, ensure_ascii=False).encode("utf-8")), TIMEOUT)
    except (TimeoutError, asyncio.CancelledError) as error:
        if process.returncode is None:
            process.kill()
        await process.wait()
        if isinstance(error, asyncio.CancelledError):
            raise
        raise NotAskable("too_slow") from error
    if process.returncode != 0 or not stdout or len(stdout) > OUTPUT_LIMIT:
        raise NotAskable("crashed")
    return json.loads(stdout)


def expect_ok(result: dict) -> None:
    """探查器拒绝执行时，把原因转成给人看的说明。"""
    if not result.get("ok"):
        why = result.get("why") or ["no_scenario"]
        raise NotAskable(why[0], **dict(zip(("line", "name"), why[1:], strict=False)))
    if result.get("opaque") and not result.get("scenarios"):
        raise NotAskable("opaque")


def _merge(variants: list[Variant], scenarios: list[dict]) -> tuple[list[dict], int]:
    """去掉行为完全一样的改动，行为彼此相同的合并为一种理解。"""
    groups: dict[str, list[Variant]] = {}
    silent = 0
    for item in variants:
        vector = [row["cells"].get(item.id) for row in scenarios]
        if not any(v is not None for v in vector):
            silent += 1
            continue
        groups.setdefault(json.dumps(vector), []).append(item)
    rows = []
    for members in groups.values():
        members.sort(key=lambda v: -v.weight)
        leader = members[0]
        rows.append({
            "id": leader.id, "family": leader.family, "line": leader.line, "text": leader.text, "belief": leader.belief, "fact": leader.fact,
            "weight": leader.weight, "memo": leader.memo,
            "same": [{"id": m.id, "line": m.line, "belief": m.belief, "family": m.family} for m in members[1:4]],
        })
    return rows, silent


def _blend(row: dict, outcomes: list[dict], lang: str) -> dict[str, int]:
    """写出来一模一样的结果当成同一种，不拿看不出差别的选项考人。传没传超时，只在真的没有响应时才算差别。"""
    names = arrange(copy.deepcopy(row), outcomes)["names"]
    first: dict[str, int] = {}
    same = {o: first.setdefault(UNTIMED.sub("", signature(outcome_view(outcomes[o], lang, verbose=True, names=names))), o)
            for o in dict.fromkeys([row["base"], *row["cells"].values()])}
    return {k: same[o] for k, o in row["cells"].items() if same[o] != row["base"]}


def compact(scenarios: list[dict], outcomes: list[dict]) -> list[dict]:
    """只留下用得到的结果，并重新编号。"""
    used = sorted({c for s in scenarios for c in [s["base"], *s["cells"].values()]})
    order = {old: new for new, old in enumerate(used)}
    for row in scenarios:
        row["base"] = order[row["base"]]
        row["cells"] = {k: order[v] for k, v in row["cells"].items()}
    return [outcomes[i] for i in used]


async def build_deck(source: str, entry: str, lang: str = "zh", rules=()) -> Deck:
    """rules是目录之外收录的误解，例如由智能体提出并通过检验的那些。前后的整理要算上百毫秒，放到线程里，不耽误别的请求。"""
    piece, variants, task = await asyncio.to_thread(_ready, source, entry, lang, tuple(rules))
    result = await run_isolated(task)
    expect_ok(result)
    return await asyncio.to_thread(_deal, source, piece, variants, task, result)


def _ready(source: str, entry: str, lang: str, rules) -> tuple[Slice, list[Variant], dict]:
    piece = cut(source, entry)
    variants = [*build_variants(piece, lang), *apply_rules(rules, piece, lang)]
    if not variants:
        raise NotAskable("flat")
    variants.sort(key=lambda v: -v.weight)
    return piece, variants, {
        "source": piece.text, "entry": entry, "hints": hints_for(piece), "handled": failures_for(piece), "lang": lang,
        "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in variants],
    }


def _deal(source: str, piece: Slice, variants: list[Variant], task: dict, result: dict) -> Deck:
    lang, scenarios = task["lang"], result["scenarios"]
    for row in scenarios:
        row["cells"] = _blend(row, result["outcomes"], lang)
    rows, silent = _merge(variants, scenarios)
    if not rows:
        raise NotAskable("too_slow" if result.get("truncated") else "no_split")  # 没跑完就没找到，不能说找不到
    keep = {r["id"] for r in rows}
    for row in scenarios:
        row["cells"] = {k: v for k, v in row["cells"].items() if k in keep}
    scenarios = [s for s in scenarios if s["cells"]]
    outcomes = compact(scenarios, result["outcomes"])
    scenarios = tell_apart([arrange(row, outcomes) for row in scenarios], lang)
    return Deck(
        source_hash=hashlib.sha256(source.encode()).hexdigest(), entry=task["entry"], origin_line=piece.origin_line, function_text=piece.function_text,
        text=piece.text, first_line=piece.first_line, last_line=piece.last_line, variants=rows, scenarios=scenarios,
        outcomes=outcomes, hints=task["hints"], handled=task["handled"], skipped=result["skipped"], equivalent=silent,
        explored=result["explored"], ms=result["ms"], lang=lang, inner=piece.inner,
    )


async def outcomes_at(source: str, entry: str, knobs: dict, rules, lang: str = "zh", values: bool = False) -> dict:
    """只在一个指定场景里，比较原代码和各条规则改出来的版本。values连每一步之后的状态也记下来，有的差别只在中间露面。"""
    piece = cut(source, entry)
    versions = apply_rules(rules, piece, lang, wide=True)
    task = {
        "source": piece.text, "entry": entry, "hints": hints_for(piece), "handled": failures_for(piece), "lang": lang, "scenarios": [knobs], "values": values,
        "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in versions],
    }
    result = await run_isolated(task)
    expect_ok(result)
    row = arrange(result["scenarios"][0], result["outcomes"])
    base = result["outcomes"][row["base"]]
    return {"row": row, "real": base, "versions": [{"variant": v, "outcome": result["outcomes"][row["cells"].get(v.id, row["base"])]} for v in versions]}


async def replay(deck: Deck, knobs: dict) -> dict:
    """在原代码上重新真实执行一个场景，返回走过的行与结果。每次揭晓都现场执行，不读缓存。"""
    task = {"source": deck.text, "entry": deck.entry, "hints": deck.hints, "handled": deck.handled, "lang": deck.lang, "trace": knobs}
    result = await run_isolated(task)
    expect_ok(result)
    trace = result["trace"]
    first, last = deck.first_line, deck.last_line
    lines = [n - first + 1 for n in trace["lines"] if first <= n <= last]
    return {"lines": lines, "result": trace["result"]}
