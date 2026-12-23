"""检验一条新误解值不值得收录。

提出误解的可以是人，也可以是模型。收不收录只看真实执行和模拟作答，不看提出者的自我评价：
1. 复现：在发现它的那段代码上，按这种理解真的会得到当时的回答。
2. 不重复：目录里还没有行为相同的误解。发现它的那个情形也要算进去比，有的误解只在那里才露得出来。
3. 能迁移：换到没见过的代码里仍然成立，并且真的会改变行为。
4. 有用：持这种误解的人能被认出来。
5. 不误伤：理解正确的人不会因此更常被冤枉，原有误解的识别率不下降。
这五项由程序算出来。任何一处胡乱改动都会改变行为，所以通用的那一档还要多过一关，由settle记账：
6. 说得通：换到没见过的代码里，仍然像一个人会有的误解。每个例子由没参与提出它的人各看一次。
"""

import asyncio
from collections import deque
from dataclasses import replace

from mindiff.analysis import NotAskable, cut
from mindiff.belief import alike
from mindiff.claims import build_bench, example, extend, perform
from mindiff.deck import Deck, build_deck, outcomes_at
from mindiff.infer import SELF
from mindiff.rules import BadRule, Rule, apply_rule, apply_rules
from mindiff.simulate import rate

MIN_SPREAD = 2
MIN_IDENTIFIED = 0.6
MAX_HARM = 0.05


def _row(name: str, passed: bool, **facts) -> dict:
    return {"name": name, "passed": bool(passed), **facts}


async def examine(rule: Rule | dict, corpus: list[dict], *, witness: dict | None = None, known=(), users: int = 48, slip: float = 0.1, limit: int = 8, width: int = 4) -> dict:
    """corpus是[{name, source, entry}]，不能包含witness那段代码。返回逐项检验结果和结论。width是同时试几段代码。"""
    try:
        rule = rule if isinstance(rule, Rule) else Rule.load(rule)
    except BadRule as error:
        return {"status": "rejected", "checks": [_row("valid", False, reason=error.text())], "spread": []}
    checks = [_row("valid", True)]
    if witness is not None:
        seen = await _reproduce(rule, witness)
        checks.append(seen)
        if not seen["passed"]:
            return {"status": "rejected", "checks": checks, "spread": []}
        twins = await _twins(rule, witness, known, seen["variant"])
        checks.append(_row("new", not twins, **({"same": twins[0]} if twins else {})))
        if twins:
            return {"status": "rejected", "checks": checks, "spread": []}
    spread = await _travel(rule, corpus, known, users, slip, limit, width)
    checks.append(_row("travels", len(spread) >= MIN_SPREAD, count=len(spread), needed=MIN_SPREAD))
    if not spread:
        return {"status": "personal" if witness is not None else "rejected", "checks": checks, "spread": []}
    mean = {k: sum(s[k] for s in spread) / len(spread) for k in ("identified", "alarm_before", "alarm_after", "others_before", "others_after")}
    checks.append(_row("useful", mean["identified"] >= MIN_IDENTIFIED, before=0.0, after=round(mean["identified"], 3), needed=MIN_IDENTIFIED))
    harmless = mean["alarm_after"] <= mean["alarm_before"] + MAX_HARM and mean["others_after"] >= mean["others_before"] - MAX_HARM
    checks.append(_row("harmless", harmless, **{k: round(mean[k], 3) for k in ("alarm_before", "alarm_after", "others_before", "others_after")}))
    if all(c["passed"] for c in checks):
        status = "admitted"
    elif witness is not None and all(c["passed"] for c in checks if c["name"] in {"valid", "reproduces", "new", "harmless"}):
        status = "personal"
    else:
        status = "rejected"
    return {"status": status, "checks": checks, "spread": spread}


def settle(report: dict, votes: list[bool | None]) -> dict:
    """把“说得通”这一项记进报告。votes依次对应report["spread"]里各个例子，没人看过的写None。多数例子说得通、而且够得上能迁移的个数，才算通用。"""
    cast = [v for v in votes if v is not None]
    passed = sum(cast) >= MIN_SPREAD and sum(cast) * 2 > len(cast)
    checks = [*(c for c in report["checks"] if c["name"] != "sensible"), _row("sensible", passed, count=sum(cast), of=len(cast))]
    seen = {c["name"] for c in checks if c["passed"]}
    fallback = "personal" if {"reproduces", "new"} <= seen else "rejected"  # 自己身上复现过的，至少对本人有用
    return {**report, "checks": checks, "status": report["status"] if passed or report["status"] != "admitted" else fallback}


def _sample(deck, vid: str) -> dict:
    """换到这段代码以后是什么样：改了哪里、原来以为什么、挑最简单的一种情形看看两边各是什么表现。"""
    mine, rows = deck.variant(vid), []
    for i, row in enumerate(deck.scenarios):
        if vid in row["cells"]:
            real, other = example(deck, i), example(deck, i, row["cells"][vid])
            rows.append({"when": "；".join(real["conditions"]), "real": real["told"], "mine": other["told"]})
    return {"code": deck.function_text, "body": deck.body(vid), **{k: mine[k] for k in ("line", "belief", "fact")}, **min(rows, key=lambda r: len(r["when"]) + len(r["real"]) + len(r["mine"]))}


async def _reproduce(rule: Rule, witness: dict) -> dict:
    """在当时那道题的情形下，按这种理解得到的结果必须与原代码不同；给了当时的回答时还要一致。

    当时的回答来自选项，选项里只有最后的结果。没有给回答时，中间每一步的状态不同也算不同。
    """
    try:
        seen = await outcomes_at(witness["source"], witness["entry"], witness.get("knobs", {}), [rule], values=witness.get("said") is None)
    except NotAskable as error:
        return _row("reproduces", False, reason=error.text())
    for version in seen["versions"]:
        if version["outcome"] == seen["real"]:
            continue
        if witness.get("said") is None or version["outcome"] == witness["said"]:
            return _row("reproduces", True, variant=version["variant"].id)
    return _row("reproduces", False)


async def _twins(rule: Rule, witness: dict, known, vid: str) -> list[str]:
    """目录里哪些误解和它处处一样。比的是自己探查到的全部情形，加上发现它的那一个。"""
    piece = cut(witness["source"], witness["entry"])
    try:
        bench = await build_bench(witness["source"], witness["entry"], rules=[*known, rule])
    except NotAskable:
        return []
    held = {v["id"] for v in bench.variants}
    quiet = [v for v in apply_rules([*known, rule], piece, wide=True) if v.id not in held]  # 自己探查时没露面的，到了那个情形里可能就露面了
    bench = replace(bench, variants=[*bench.variants, *({k: getattr(v, k) for k in ("id", "family", "line", "belief", "fact", "text")} for v in quiet)])
    bench = extend(bench, await perform(bench, [witness.get("knobs", {})]))
    same = set(alike(bench, vid))
    return [v["family"] for v in bench.variants if v["id"] in same and v["family"] != f"rule:{rule.id}"]


async def _travel(rule: Rule, corpus: list[dict], known, users: int, slip: float, limit: int, width: int) -> list[dict]:
    """换到没见过的代码里，取前limit段真的会改变行为的。几段一起跑，但取哪几段只看corpus的次序，不看谁先跑完，同样的输入总是同样的结论。"""
    turn = asyncio.Semaphore(width)

    def fits(item) -> bool:
        try:
            return bool(apply_rule(rule, cut(item["source"], item["entry"])))
        except NotAskable:
            return False

    async def one(item) -> dict | None:
        async with turn:
            try:
                deck = await build_deck(item["source"], item["entry"], rules=[*known, rule])
            except NotAskable:
                return None
            return await asyncio.to_thread(_measure, item, deck, f"rule:{rule.id}", users, slip)

    waiting, running, rows = iter(await asyncio.to_thread(lambda: [i for i in corpus if fits(i)])), deque(), []
    try:
        while len(rows) < limit:
            while len(rows) + len(running) < limit and (item := next(waiting, None)) is not None:
                running.append(asyncio.create_task(one(item)))
            if not running:
                break
            if (row := await running.popleft()) is not None:
                rows.append(row)
    finally:
        for job in running:
            job.cancel()
        await asyncio.gather(*running, return_exceptions=True)
    return rows


def _without(deck: Deck, family: str) -> Deck:
    """拿掉这条规则改出来的版本，别的都不动。这样前后比的只是加不加它。"""
    renamed, variants = {}, []
    for v in deck.variants:
        others = [m for m in v["same"] if m["family"] != family]
        if v["family"] == family:
            if not others:
                renamed[v["id"]] = None
                continue
            renamed[v["id"]] = others[0]["id"]  # 表现一样的几种里它排在最前，换下一个顶上
            v, others = {**v, **others[0]}, others[1:]
        variants.append({**v, "same": others})
    scenarios = [{**s, "cells": {kept: o for k, o in s["cells"].items() if (kept := renamed.get(k, k))}} for s in deck.scenarios]
    return replace(deck, variants=variants, scenarios=[s for s in scenarios if s["cells"]])


def _measure(item: dict, deck: Deck, family: str, users: int, slip: float) -> dict | None:
    """找人来答，看抱着这种误解的认不认得出来，加上它以后别人会不会更常被认错。没有改变行为就返回空。"""
    mine = [v["id"] for v in deck.variants if v["family"] == family]
    if not mine:
        return None
    before = _without(deck, family)
    old = {v["id"] for v in before.variants}
    others = [v["id"] for v in deck.variants if v["id"] in old][:4]
    seen = {id(deck): {}, id(before): {}}

    def share(where: Deck, minds: list[str], key: str, count: int) -> float:
        return sum(rate(where, m, users=count, slip=slip, seen=seen[id(where)])[key] for m in minds) / len(minds) if minds else 1.0

    return {
        "name": item["name"], "sample": _sample(deck, mine[0]), "identified": share(deck, mine, "identified", users),
        "alarm_before": share(before, [SELF], "flagged", users * 2) if before.variants else 0.0, "alarm_after": share(deck, [SELF], "flagged", users * 2),
        "others_before": share(before, others, "identified", max(4, users // 2)), "others_after": share(deck, others, "identified", max(4, users // 2)),
    }
