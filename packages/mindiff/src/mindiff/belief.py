"""把一句说错的话还原成代码：照这个人的说法改一处，放回真实情形里跑。

改出来的版本在推翻原话的情形里变得和原话一致，别处又没有冒出新的异常，才算还原了这个人脑子里的那份代码。
谁来改都行，人写的、模型写的一视同仁，是不是这么回事看执行结果。
"""

import ast
import difflib
import json
import textwrap
from dataclasses import replace

from mindiff.analysis import target_node
from mindiff.claims import Bench
from mindiff.deck import expect_ok, run_isolated
from mindiff.messages import Explained

LINES = 10  # 一处理解最多动几行
BAD = {"raise", "loop", "hang"}


class BadEdit(Explained):
    """这处改法用不上。信息可以直接反馈给提出者。"""


def _lead(row: str) -> int:
    return len(row) - len(row.lstrip())


def _moved(row: str, by: int) -> str:
    return "" if not row.strip() else " " * by + row if by >= 0 else row[min(-by, _lead(row)):]


def _seats(place: list[str], old: str, new: str):
    """新写法怎么排缩进。old照抄时丢了多少缩进，new多半也丢了多少，照着补回去；补不对就整段对齐到原处。"""
    given, rows = old.strip("\n").split("\n"), new.strip("\n").split("\n")
    first = _lead(place[0]) - _lead(given[0])
    for rest in [_lead(a) - _lead(b) for a, b in zip(place[1:], given[1:], strict=False) if a.strip()][:1] or (first, 0):
        yield [_moved(r, rest if n else first) for n, r in enumerate(rows)]
    yield [_moved(r, _lead(place[0])) for r in textwrap.dedent("\n".join(rows)).split("\n")]


def _options(text: str, old: str, new: str):
    """把old换成new的几种排法。整行对得上就按行换，否则当作一行里的一小段。"""
    rows, want = text.split("\n"), [r.strip() for r in old.strip("\n").rstrip().split("\n")]
    if max(len(want), len(new.strip().split("\n"))) > LINES:
        raise BadEdit("edit_long", most=LINES)
    at = [i for i in range(len(rows) - len(want) + 1) if any(want) and [r.strip() for r in rows[i:i + len(want)]] == want]
    if len(at) > 1 or not at and any(want) and text.count(old.strip()) > 1:
        raise BadEdit("edit_twice")
    if at:
        head, place, tail = rows[:at[0]], rows[at[0]:at[0] + len(want)], rows[at[0] + len(want):]
        for seat in _seats(place, old, new) if new.strip() else ([], [" " * _lead(place[0]) + "pass"]):
            yield "\n".join([*head, *seat, *tail])
    elif any(want) and old.strip() in text:
        yield text.replace(old.strip(), new.strip())
    else:
        raise BadEdit("edit_missing")


def edited(bench: Bench, old: str, new: str) -> tuple[str, int]:
    """把代码里的old换成new。返回改好的全文，和改动处的行号（目标函数的def算第1行）。"""
    before, why = ast.parse(bench.text), ""
    for text in _options(bench.text, old, new):
        try:
            after = ast.parse(text)
        except (SyntaxError, ValueError) as error:
            why = why or str(error)
            continue
        if ast.dump(after) == ast.dump(before):
            raise BadEdit("edit_same")
        try:
            kept = ast.dump(target_node(after, bench.entry).args) == ast.dump(target_node(before, bench.entry).args)
        except Explained:
            kept = False
        if not kept:
            raise BadEdit("edit_signature")
        rows = bench.text.split("\n")
        kind, start, *_ = next(op for op in difflib.SequenceMatcher(None, rows, text.split("\n"), autojunk=False).get_opcodes() if op[0] != "equal")
        return text, start + (kind != "insert") - bench.first_line + 1
    raise BadEdit("edit_syntax", detail=why[:160])


def _key(knobs: dict) -> str:
    return json.dumps(knobs, sort_keys=True, ensure_ascii=False)


async def imagine(bench: Bench, old: str, new: str) -> dict:
    """照某种理解改一处，放到已有的全部情形里真的跑一遍。cells只记和原代码表现不同的情形。"""
    text, line = edited(bench, old, new)
    result = await run_isolated({
        "source": bench.text, "entry": bench.entry, "hints": bench.hints, "handled": bench.handled, "lang": bench.lang, "values": True,
        "scenarios": [s["knobs"] for s in bench.scenarios], "variants": [{"id": "mine", "source": text}]})
    expect_ok(result)
    if "mine" not in result["variants"]:
        raise BadEdit("edit_unsafe")
    rows = {_key(r["knobs"]): r for r in result["scenarios"]}
    cells, outcomes, ran = [], [], []
    for i, s in enumerate(bench.scenarios):
        if (row := rows.get(_key(s["knobs"]))) is None:
            continue
        ran.append(i)
        if (cell := row["cells"].get("mine", row["base"])) != row["base"]:
            outcome = result["outcomes"][cell]
            if outcome not in outcomes:
                outcomes.append(outcome)
            cells.append([i, outcomes.index(outcome)])
    if not cells:
        raise BadEdit("edit_idle")
    return {"text": text, "line": line, "ran": ran, "cells": cells, "outcomes": outcomes}


def adopt(bench: Bench, found: dict, vid: str, belief: str = "", fact: str = "", family: str = "") -> Bench:
    """把还原出来的那一版并进来，和目录里的改动版一样可以摆出来对照。"""
    base, cells = len(bench.outcomes), dict(found["cells"])
    rows = [{**s, "cells": {**s["cells"], vid: cells[i] + base}} if i in cells else s for i, s in enumerate(bench.scenarios)]
    mine = {"id": vid, "family": family, "line": found["line"], "belief": belief, "fact": fact, "text": found["text"]}
    return replace(bench, scenarios=rows, outcomes=[*bench.outcomes, *found["outcomes"]], variants=[*bench.variants, mine])


def acts(bench: Bench, vid: str, at: int) -> dict:
    """某个版本在一个情形里的表现。"""
    row = bench.scenarios[at]
    return bench.outcomes[row["cells"].get(vid, row["base"])]


def spoils(bench: Bench, vid: str) -> list[int]:
    """原代码好好的，改完却停不下来或者抛异常的情形。"""
    return [i for i, s in enumerate(bench.scenarios) if vid in s["cells"] and acts(bench, vid, i)["o"] in BAD and bench.outcomes[s["base"]]["o"] not in BAD]


def shifts(bench: Bench, vid: str, skip=(), limit: int = 4) -> list[int]:
    """除了skip，还有哪些情形的表现也跟着变了。每种变法只留最简单的一个，看它顺带改动了什么。"""
    seen: dict[tuple, int] = {}
    size = {i: len(json.dumps(s["knobs"])) for i, s in enumerate(bench.scenarios) if vid in s["cells"] and i not in skip}
    for i in sorted(size, key=size.get):
        real, mine = bench.outcomes[bench.scenarios[i]["base"]], acts(bench, vid, i)
        seen.setdefault((real["o"], mine["o"], real["v"] == mine["v"], len(real["e"]) - len(mine["e"]), "@before" in bench.scenarios[i]["knobs"]), i)
    return [*seen.values()][:limit]


def weigh(proof: list[int], moved, votes: list[dict]) -> dict:
    """这处改法算不算原话的意思，由没看过代码的几位说了算。votes每项是{scenario, label, real}：label说改完以后的表现，real说原来的。

    like：有一种情形原来和原话对不上，照这种写法就对上了，at是哪一种。
    spoilt：把本来对得上的弄坏了。against：改完以后仍然对不上，而且不比对上的少。same：推翻原话的情形还是老样子。silent：看不出原话说的事。
    """
    turned = [v["scenario"] for v in votes if v["label"] == "fits" and v["real"] == "breaks" and v["scenario"] in moved]
    against = [v["scenario"] for v in votes if v["label"] == "breaks"]
    spoilt = [v["scenario"] for v in votes if v["label"] == "breaks" and v["real"] == "fits"]
    if spoilt:
        return {"kind": "spoilt", "at": spoilt[0]}
    if against and len(against) >= len(turned):
        return {"kind": "against" if against[0] in moved else "same", "at": against[0]}
    if turned:
        return {"kind": "like", "at": turned[0]}
    seen = [i for i in proof if i in moved]
    return {"kind": "silent" if seen else "same", "at": (seen or proof)[0]}


def alike(bench: Bench, vid: str, places: list[int] | None = None) -> list[str]:
    """目录里表现和它一模一样的改动版。不指定情形时要求处处一样。"""
    where = range(len(bench.scenarios)) if places is None else places
    return [v["id"] for v in bench.variants if v["id"] != vid and all(acts(bench, v["id"], i) == acts(bench, vid, i) for i in where)]
