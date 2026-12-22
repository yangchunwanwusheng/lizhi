"""检验一条新误解值不值得收录。

提出误解的可以是人，也可以是模型。收不收录只看真实执行和模拟作答，不看提出者的自我评价：
1. 复现：在发现它的那段代码上，按这种理解真的会得到当时的回答。
2. 不重复：目录里还没有行为相同的误解。
3. 能迁移：换到没见过的代码里仍然成立，并且真的会改变行为。
4. 有用：持这种误解的人能被认出来。
5. 不误伤：理解正确的人不会因此更常被冤枉，原有误解的识别率不下降。
"""

from mindiff.analysis import NotAskable
from mindiff.deck import build_deck, outcomes_at
from mindiff.infer import SELF
from mindiff.rules import BadRule, Rule
from mindiff.simulate import rate

MIN_SPREAD = 2
MIN_IDENTIFIED = 0.6
MAX_HARM = 0.05


def _row(name: str, passed: bool, **facts) -> dict:
    return {"name": name, "passed": bool(passed), **facts}


def _is_new(deck, family: str) -> bool:
    """行为与目录中已有的误解完全相同，说明不需要新增。"""
    for v in deck.variants:
        if v["family"] == family:
            return not any(s["family"] != family for s in v["same"])
        if any(s["family"] == family for s in v["same"]):
            return False
    return False


async def examine(rule: Rule | dict, corpus: list[dict], *, witness: dict | None = None, known=(), users: int = 16, slip: float = 0.1, limit: int = 8) -> dict:
    """corpus是[{name, source, entry}]，不能包含witness那段代码。返回逐项检验结果和结论。"""
    try:
        rule = rule if isinstance(rule, Rule) else Rule.load(rule)
    except BadRule as error:
        return {"status": "rejected", "checks": [_row("valid", False, reason=error.text())], "spread": []}
    family, checks = f"rule:{rule.id}", [_row("valid", True)]
    if witness is not None:
        seen = await _reproduce(rule, witness)
        checks.append(seen)
        if not seen["passed"]:
            return {"status": "rejected", "checks": checks, "spread": []}
        try:
            fresh = _is_new(await build_deck(witness["source"], witness["entry"], rules=[*known, rule]), family)
        except NotAskable:
            fresh = True
        checks.append(_row("new", fresh))
        if not fresh:
            return {"status": "rejected", "checks": checks, "spread": []}
    spread = []
    for item in corpus:
        try:
            deck = await build_deck(item["source"], item["entry"], rules=[*known, rule])
        except NotAskable:
            continue
        mine = [v["id"] for v in deck.variants if v["family"] == family]
        if not mine:
            continue
        spread.append(await _measure(item, deck, mine, known, users, slip))
        if len(spread) >= limit:
            break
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


async def _reproduce(rule: Rule, witness: dict) -> dict:
    """在当时那道题的情形下，按这种理解得到的结果必须与原代码不同；给了当时的回答时还要一致。"""
    try:
        seen = await outcomes_at(witness["source"], witness["entry"], witness.get("knobs", {}), [rule])
    except NotAskable as error:
        return _row("reproduces", False, reason=error.text())
    for version in seen["versions"]:
        if version["outcome"] == seen["real"]:
            continue
        if witness.get("said") is None or version["outcome"] == witness["said"]:
            return _row("reproduces", True, variant=version["variant"].id)
    return _row("reproduces", False)


async def _measure(item, deck, mine, known, users, slip) -> dict:
    try:
        before = await build_deck(item["source"], item["entry"], rules=known)
    except NotAskable:
        before = None
    others = [v["id"] for v in deck.variants if v["id"] not in mine][:4]
    old = {v["id"] for v in before.variants} if before else set()
    others = [o for o in others if o in old]

    def average(where, ids):
        return sum(rate(where, i, users=max(4, users // 2), slip=slip)["identified"] for i in ids) / len(ids) if ids else 1.0

    return {
        "name": item["name"], "identified": sum(rate(deck, i, users=users, slip=slip)["identified"] for i in mine) / len(mine),
        "alarm_before": rate(before, SELF, users=users * 2, slip=slip)["flagged"] if before else 0.0,
        "alarm_after": rate(deck, SELF, users=users * 2, slip=slip)["flagged"],
        "others_before": average(before, others) if before else 1.0, "others_after": average(deck, others),
    }
