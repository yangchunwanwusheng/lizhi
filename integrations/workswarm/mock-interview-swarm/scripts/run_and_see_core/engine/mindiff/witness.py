"""对质怎么记账：一句话站不站得住，只看摆出来的运行记录，以及看过记录的人怎么说。

一条记录指向一个情形。variant为空是原代码的表现，否则是某个改动过的版本在同一情形里的表现。
记录的文字一律由执行结果现算，不收别人写好的文字。看得见代码的检查员给出看法并指出凭哪几条，
看不见代码的几位只对着记录表态。两边都认为某条真实记录违反了原话，才能说这句话错了。
"""

from __future__ import annotations

from .claims import Bench, example, story

BAD = {"wrong", "half"}


def _shape(row: dict, outcome: dict) -> tuple:
    """走法一样的算一种：依次调用了什么、怎么收尾、是不是连着调用好几次。"""
    many = "@before" in row["knobs"], str(row["knobs"].get("@repeat", "")), "@together" in row["knobs"]
    return (*many, outcome["o"], outcome["v"] if outcome["o"] == "raise" else "", tuple(p for k, p, *_ in outcome["e"] if k == "call"), bool(outcome.get("changed")))


def landscape(bench: Bench, limit: int = 10) -> list[int]:
    """已经跑过的情形里挑有代表性的。先让每一种走法各出一个，再补取值不同的。"""
    first, rest, shapes, seen = [], [], set(), set()
    for i, row in enumerate(bench.scenarios):
        if row["base"] in seen:
            continue
        seen.add(row["base"])
        shape = _shape(row, bench.outcomes[row["base"]])
        (rest if shape in shapes else first).append(i)
        shapes.add(shape)
    return sorted([*first, *rest][:limit])


def lineup(bench: Bench, index: int, limit: int = 5) -> list[str]:
    """同一个情形里，和原代码表现不一样的改动版。每种表现留一个，胡乱崩掉的排在后面。"""
    row = bench.scenarios[index]
    known = {o["v"] for o in (bench.outcomes[r["base"]] for r in bench.scenarios) if o["o"] == "raise"}
    seen, found = {example(bench, index)["told"]}, []
    for v in bench.variants:
        cell = row["cells"].get(v["id"])
        if cell is None or cell == row["base"]:
            continue
        outcome, told = bench.outcomes[cell], example(bench, index, cell)["told"]
        if told not in seen:
            seen.add(told)
            found.append((outcome["o"] != "return" and outcome["v"] not in known, len(found), v["id"]))
    return [vid for *_, vid in sorted(found)[:limit]]


def record(bench: Bench, scenario: int, variant: str = "") -> dict:
    """一条记录的全部内容。编号对不上时抛KeyError或IndexError，由调用方当作无效记录。"""
    row = bench.scenarios[scenario]
    return example(bench, scenario, row["cells"][variant] if variant else None)


def told(bench: Bench, scenario: int, variant: str = "") -> str:
    return story(record(bench, scenario, variant))


def versus(bench: Bench, scenario: int, variant: str) -> list[dict]:
    """同一种情形下原代码和改动版的两份记录。一份里变了、另一份里没动的状态，没动的那份也写明，不然看不出差在哪。"""
    row = bench.scenarios[scenario]
    cells = row["base"], row["cells"].get(variant, row["base"])
    real, mine = ([*(bench.outcomes[c].get("changed") or {})] for c in cells)
    return [example(bench, scenario, cells[0], kept=[k for k in mine if k not in real]), example(bench, scenario, cells[1], kept=[k for k in real if k not in mine])]


_WEIGHT = {"careful": 2, "me": 9}  # 想清楚再看的那一遍抵两票，这样不会打平。原话是什么意思，本人说了算


def _weight(votes: list[dict], *labels) -> int:
    return sum(_WEIGHT.get(v.get("by"), 1) for v in votes if not labels or v["label"] in labels)


def cast(votes: list[dict], vote: dict) -> list[dict]:
    """记一票。复核员仔细重看之后，以后一遍为准。"""
    again = {"reviewer", "careful"} if vote["by"] in {"reviewer", "careful"} else {vote["by"]}
    return [*(v for v in votes if v["by"] not in again), vote]


def breaks(votes: list[dict]) -> bool:
    """多数人认为和原话对不上。一票对一票不算，要再看一遍。"""
    return _weight(votes, "breaks") * 2 > _weight(votes)


def fits(votes: list[dict]) -> bool:
    """说到了而且对得上。有人说没说到、有人说对得上时，也算说到了。"""
    good = _weight(votes, "fits")
    return good > _weight(votes, "breaks") and good * 2 >= _weight(votes)


def decide(records: list[dict], votes: dict[str, list[dict]], view: dict) -> dict:
    """由记录、表态和看过代码的人的看法得出结论。

    fails、partial：看过代码的人指出一条真实记录说它不对，没看代码的人里也多数认为这条违反了原话。
    ask：有一条真实记录看着和原话对不上，几个人却说法不一：要么没看代码的人觉得原话没说到这种情形，要么读代码的人本来认为站得住（doubt）。
         争的是话的意思，由本人定。
    holds：看过代码的人认为站得住，而且有对得上的记录。firm表示同一情形里换成改坏的版本，会被人看出对不上。
    unclear：起了疑，却没有一条记录能作证；或者摆出来的记录都没说到点子上。
    """
    real = [r for r in records if not r["variant"]]
    said = {r["id"]: votes.get(r["id"], []) for r in records}
    cited = [r["id"] for r in real if r["id"] in view.get("cases", ())] if view.get("verdict") in BAD else []
    proof = [i for i in cited if breaks(said[i])]
    fine = [r["id"] for r in real if r["id"] not in proof and said[r["id"]] and fits(said[r["id"]])]
    places = {r["scenario"] for r in real if r["id"] in fine}
    caught = [r["id"] for r in records if r["variant"] and r["scenario"] in places and breaks(said[r["id"]])]
    out = {"proof": proof, "fine": fine, "caught": caught, "about": []}
    if proof:
        return {**out, "kind": "partial" if view["verdict"] == "half" and fine else "fails"}
    if view.get("verdict") == "doubt":
        return {**out, "kind": "ask", "about": [r["id"] for r in real if r["id"] in view["cases"]]}
    if view.get("verdict") in BAD:
        beside = [i for i in reversed(cited) if said[i] and not fits(said[i])]  # 越往后安排的情形越直白，先拿最直白的去问
        beside.sort(key=lambda i: _weight(said[i], "breaks") == 0)  # 有人觉得对不上的排在前面，都说原话没讲到的往后放
        return {**out, "kind": "ask" if beside else "unclear", "about": beside or cited}
    if view.get("verdict") == "right" and fine:
        return {**out, "kind": "holds", "firm": bool(caught)}
    return {**out, "kind": "unclear", "about": [r["id"] for r in real][:1]}


def mends(bench: Bench, records: list[dict], votes: dict[str, list[dict]], proof: list[str], fine: list[str]) -> list[dict]:
    """改成哪一版这句话就对了：推翻它的情形个个都变了样，看过的那几份对得上，本来就对得上的情形没有变样。clean表示别处也不会新冒出异常。

    只在其中一种情形里凑巧对上的不算。照那样写，别的反例还在，这句话照样不成立，就不会是人心里的写法。
    """
    byid, bad, out = {r["id"]: r for r in records}, {"raise", "loop", "hang"}, []
    wrong, right = {byid[i]["scenario"] for i in proof}, [bench.scenarios[byid[i]["scenario"]] for i in fine]
    for r in records:
        v = next((v for v in bench.variants if v["id"] == r["variant"]), None) if r["variant"] and r["scenario"] in wrong else None
        if v is None or not votes.get(r["id"]) or not fits(votes[r["id"]]) or any(v["id"] not in bench.scenarios[n]["cells"] for n in wrong) or any(v["id"] in s["cells"] for s in right):
            continue
        spoils = any(bench.outcomes[s["cells"][v["id"]]]["o"] in bad and bench.outcomes[s["base"]]["o"] not in bad for s in bench.scenarios if v["id"] in s["cells"])
        out.append({**{k: v[k] for k in ("id", "family", "line", "belief", "fact")}, "at": r["scenario"], "clean": not spoils})
    return sorted(out, key=lambda m: not m["clean"])
