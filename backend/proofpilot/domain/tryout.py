"""试用：从记录里看出来的一条，先在下一场隔一问用一次，面完把两边的数摆给他看，留不留由他定。

只数得出来的事：讲清、说一半、说不上来、反问题意。场次少，不说有没有效果。全部由已保存的轮次推出来，随时能重算。
"""

from __future__ import annotations

import re

from sqlalchemy import select

from proofpilot.core.db import db_manager
from proofpilot.domain import approach_rules as rules
from proofpilot.domain.approach import WHOLE, Approach, quoted, retire, visible

WENT = ("clear", "half", "stuck", "unclear")  # 讲清、说一半、说不上来、反问题意
FEW = 2  # 两边各不到这么多问，这一场不算数
MOST = 4  # 凑不够可比的问题，最多试这么多场
GAP = 1 / 3  # 两边差到这个份上才说得上好或差
_MISSED = re.compile(r"没(?:太|怎么|大)?(?:听|看)(?:太)?(?:懂|明白)|(?:不|没)(?:太)?(?:懂|明白)(?:你|您)")
_WINDY = re.compile(r"(?:问题?|题目?|(?:你|您)(?:说|问|讲)得?|这(?:个问题|一?问|句话?))[^，。]{0,6}(?:太|有点|有些|好)(?:长|绕|啰嗦|复杂)|^\W*(?:太|有点|有些)(?:长|绕|啰嗦)(?:了|啊|吧)*\W*$")


def mark(data: dict, known, turns) -> None:
    """把这一轮接着问出去的那一问用没用新问法记下来，面完好数。"""
    if known and known.tryout and _counts(data, known.trying, turns):
        data["decision"] = {**(data.get("decision") or {}), "tryout": dict(known.tryout)}


def _counts(data, knob, turns) -> bool:
    """这一问算不算数。写好的转场、换环节、等他想、道别都不是面试官现想的，不算。"""
    decision = data.get("decision") or {}
    if data.get("move_to") or data.get("next_action") in {"wait", "finish", "advance"} or decision.get("intent") in rules._LEAVING or data.get("stage_id") == "questions":
        return False
    if knob in {"hint", "offer"}:  # 只有他卡住、要帮一把的时候才看得出用没用
        return bool((decision.get("help") or {}).get("level") or rules.signs_of(data) & {"stuck", "askhint"})
    if data.get("control") or decision.get("wording") != "generated":
        return False
    # 他当场说了想怎么问，往后都按他说的来，两边一样，比不出什么。
    here = [t for t in turns if t.get("session_id") == data.get("session_id") and not t.get("retracted")]
    return knob != "form" or not any((t.get("decision") or {}).get("style") for t in [*here, data])


def valid(turn) -> bool:
    return not any(turn.get(k) for k in ("retracted", "corrected_by", "muted", "withdrawn"))


def pairs(plan, turns) -> list[dict]:
    """这一场算数的每一问：问的什么，用没用，他接得怎么样。"""
    from proofpilot.domain.reporting.questions import bare_question

    tried = plan.get("tryout") or {}
    here = [t for t in turns if t.get("session_id") == plan.get("session_id") and not t.get("retracted") and not t.get("corrected_by")]
    found = []
    for i, turn in enumerate(here):
        mine = (turn.get("decision") or {}).get("tryout") or {}
        if valid(turn) and mine and mine.get("id") == tried.get("id"):
            answer = _answered(turn, here[i + 1:])
            asked = bare_question(turn.get("followup_question") or "", (turn["decision"].get("reply") or ""))  # 前面顺口应他的那句不是题
            helped = (turn["decision"].get("help") or {}).get("level")
            found.append({"question": asked, "used": mine["used"], "went": _went(answer, helped), "said": rules.spoken(answer) if answer else ""})
    return found


def _answered(asked, later):
    """对着这一问说的第一句。说要想一想的往后看，换了题的不算。"""
    for turn in later:
        if not valid(turn) or turn.get("stage_id") != asked.get("stage_id") or turn.get("question") != asked.get("followup_question"):
            return None
        if turn.get("next_action") != "wait" and "wait" not in rules.signs_of(turn):
            return turn
    return None


def _went(turn, helped) -> str:
    if turn is None:
        return "none"
    signs = rules.signs_of(turn)
    if signs & {"reask", "term"}:
        return "unclear"
    if signs & {"stuck", "askhint"}:
        return "stuck"
    if turn.get("revised_at"):
        return "revised"
    if helped or turn.get("assisted"):
        return "helped"
    clarity = (turn.get("decision") or {}).get("clarity")
    return clarity if clarity in WENT and not turn.get("control") else "none"


def count(rows) -> dict:
    """两边各问了几问，各是什么样。没记上他接得怎么样的不进来。"""
    def side(used):
        here = [r["went"] for r in rows if r["used"] is used and r["went"] in WENT]
        return {"asked": len(here), **{k: here.count(k) for k in WENT}}

    return {"used": side(True), "plain": side(False)}


def tally(turns) -> dict:
    """一场里开口几次，几次说不上来或要提示，几次要时间想或没说完就被接走。整场都用的那几条，靠这个和学到它的那一场比。"""
    signs = [rules.signs_of(t) for t in turns if valid(t) and rules.spoken(t) and t.get("stage_id") != "questions"]
    return {"spoke": len(signs), "lost": sum(bool(s & {"stuck", "askhint"}) for s in signs), "rushed": sum(bool(s & {"wait", "cut"}) for s in signs)}


def beside(knob, before, now) -> str:
    """整场都用，没有另一半可比，只能摆出两场各是多少。题不一样，不说好坏。"""
    kind, what = ("rushed", "要时间想，或者没说完就被接走") if knob == "patience" else ("lost", "说不上来，或者要提示")
    if knob not in {"level", "patience"} or min((before or {}).get("spoke", 0), now["spoke"]) < FEW:
        return "这一条整场都用了，没有另一半可比。"
    return f"这一条整场都用了，只能和学到它的那场比：那场你开口{before['spoke']}次，有{before[kind]}次{what}；这场{now['spoke']}次里有{now[kind]}次。两场的题不一样，只当参考。"


def complaint(rows) -> str:
    """他对着用了新问法的那一问说没听懂、太长、太绕。返回原话。"""
    return next((r["said"][:60].rstrip("。") for r in rows if r["used"] and (_WINDY.search(r["said"]) or r["went"] == "unclear" and _MISSED.search(r["said"]))), "")


def rule(tries: list[dict], said: str = "") -> tuple[str, bool, str]:
    """他没点的时候怎么办：(状态, 要不要等他定, 给他看的一句)。"""
    if said:
        return "off", False, f"你对着新问法的一问说“{said}”，先停用了。想留还可以留。"
    good = [t for t in tries if t["counts"]]
    if not good:
        return ("off", False, f"试了{len(tries)}场，能比的问题都太少，没有留下。") if len(tries) >= MOST else ("trying", False, "这一场能比的问题太少，不算数，下一场再试。")
    used, plain = ({k: sum(t[side][k] for t in good) for k in ("asked", *WENT)} for side in ("used", "plain"))
    missed = [side["stuck"] + side["unclear"] for side in (used, plain)]
    if missed[0] - missed[1] >= 2 and missed[0] / used["asked"] - missed[1] / plain["asked"] >= GAP:
        return "off", False, f"用了的{used['asked']}问里有{missed[0]}问没接住，没用的{plain['asked']}问里有{missed[1]}问，先停用了。想留还可以留。"
    if len(good) < 2:
        return "trying", False, "你不点的话，下一场再试一次。"
    if missed[0] <= missed[1] and used["clear"] / used["asked"] - plain["clear"] / plain["asked"] >= GAP:
        return "trying", True, "两场里用了的讲清的多一些。留不留等你定，你不点就先不用。"
    return "off", False, "试了两场，看不出差别，没有留下。想留还可以留。"


def result(sid, rows):
    found = count(rows)
    return {"session_id": sid, **found, "counts": min(found["used"]["asked"], found["plain"]["asked"]) >= FEW}


def decide(row, tries, said=""):
    """初次结算和撤回后重算共用。本人已经定下的，只更新次数。"""
    row.effect = {**(row.effect or {}), "tries": tries}
    if row.state != "trying" and row.effect.get("by") != "tryout":
        return
    row.effect = {k: v for k, v in row.effect.items() if k not in {"line", "by", "ask"}}
    row.state = "trying"
    if not tries:
        row.effect.pop("stopped_at", None)
        return
    state, ask, line = rule(tries, said) if row.knob not in WHOLE else ("trying", True, "留不留等你定，你不点就先不用。")
    if state == "off":
        retire(row, line, by="tryout")
    else:
        row.effect = {**{k: v for k, v in row.effect.items() if k != "stopped_at"}, "line": line, "ask": ask}


async def settle(user_id: int, plan, turns) -> None:
    """面完把这一场的数记到那一条上，再按规矩办。他已经点过的，不动他的决定。"""
    if not (tried := (plan or {}).get("tryout")):
        return
    rows = pairs(plan, turns)
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(Approach).where(Approach.id == tried["id"], Approach.user_id == user_id).with_for_update())
        if row is None:
            return
        sid = plan["session_id"]
        tries = [t for t in (row.effect or {}).get("tries", ()) if t["session_id"] != sid]
        decide(row, [*tries, result(sid, rows)], complaint(rows))
        await db.commit()


async def view(db, user_id: int, plan, turns) -> dict | None:
    """面完给他看的那一屏：两边各多少，每一问用没用、他接得怎么样，还能点什么。面完马上就有，不等学习跑完。"""
    if not (tried := plan.get("tryout")):
        return None
    row = await db.scalar(select(Approach).where(Approach.id == tried["id"], Approach.user_id == user_id))
    if row is None:
        return None
    seen = await visible(db, [row])
    if not seen:
        return None
    row = seen[0]
    rows, effect = pairs(plan, turns), row.effect or {}
    tries = effect.get("tries") or ()
    done = effect.get("by") == "self" or any(t["session_id"] == plan["session_id"] for t in tries)
    many = sum(bool(t.get("counts")) for t in tries) > 1
    here = [t for t in turns if t.get("session_id") == plan.get("session_id") and valid(t)]
    return {
        "id": row.id, "line": row.line, "why": row.trial.get("reason", "").replace("这一场", "前面那场", 1),
        "quotes": quoted(row),
        "state": row.state, **count(rows), "rows": [{k: r[k] for k in ("question", "used", "went")} for r in rows],
        "note": beside(tried["knob"], effect.get("base"), tally(here)) if not tried["order"] else "两场加起来问的也不多，只当参考。" if many else "只有一场，问的也不多，只当参考。",
        "verdict": effect.get("line", "") if done else "", "can": [a for a, state in (("keep", "on"), ("drop", "off")) if row.state != state],
    }
