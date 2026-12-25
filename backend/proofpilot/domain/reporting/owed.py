"""面试官当场没敢说准、说好复盘再对的那几句，在这里逐句回话。

每句单独判断两次，互相看不到：一次和面试时一样看一眼，一次换复盘用的模型，先把成立和不成立的情形都想到再选。
两次一致才说站不站得住；说得出要看什么就说条件；再不行就直说还是定不了。
后来真跑过的以跑出来的为准，写在当场核对那一节，这里不重复。
"""

from __future__ import annotations

import asyncio

from proofpilot.domain import guide, interview_probes
from proofpilot.domain.reporting import grounds, questions

_WEIGH = "\n先在holds写他说的在什么情形下成立，在fails写什么情形下不成立、或者和哪条事实相反，再选。两种情形都常见的选unclear，because写要看哪个条件。"


def asked(turns, ran=None):
    """还欠着回话的几轮，连同他问的是哪段话。撤回、更正过的和他标了不用的不算。"""
    replaced = {t["correction_of"] for t in turns if t.get("correction_of") and not t.get("retracted")}
    found, last = [], ""
    for turn in turns:
        said = (turn.get("answer") or turn.get("control_text") or "").strip()
        if turn.get("retracted") or turn.get("muted") or turn["turn_id"] in replaced or not said:
            continue
        if any(line in (turn.get("followup_question") or "") for line in guide.UNSURE["check"]) and not grounds.proven([turn], ran):
            heard = guide.read(said, turn.get("question") or "")
            # 整段只有一句“这样对吗”，问的是他上一次说的。
            found.append((turn, last if last and heard.pure and heard.asks == "check" else said))
        if turn.get("answer") and not turn.get("control"):
            last = turn["answer"]
    return found


async def look(plan, turns, ran=None, before=None):
    """每句一条回话。没对成的verdict留空，等他点补做。before是上次的结果，对成过的不重做。"""
    done = {row["turn_id"]: row for row in before or () if row["verdict"]}

    async def settle(turn, said):
        return done.get(turn["turn_id"]) or {"turn_id": turn["turn_id"], "said": _part(said), **await _weigh(plan, turn, said)}

    return list(await asyncio.gather(*(settle(turn, said) for turn, said in asked(turns, ran))))


def _part(said):
    """他问的那几句，连同问的是哪句话。前面讲别的不摆出来，要看全可以回到那一问。"""
    lines = guide.sentences(said)
    asks = guide.questions(said)
    last = max((i for i, line in enumerate(lines) if any(ask in line or line in ask for ask in asks)), default=None)
    if last is None:
        return said
    first = last
    while first and any(ask in lines[first] or lines[first] in ask for ask in asks):
        first -= 1
    return "".join(lines[first:])


async def _weigh(plan, turn, said):
    shown = questions.of(turn)
    source = "\n".join(e["excerpt"] for e in grounds.evidence(plan, [turn]) if e["id"] in {"code", "diff"})
    facts = f"面试官问的是：{(shown.get('asked') or shown['question'])[:600]}" + (f"\n这道题的代码：\n{source}" if source else "")
    glance, careful = await asyncio.gather(
        interview_probes.judge(guide.SECOND_LOOK, facts, said, short=True),
        interview_probes.judge(guide.SECOND_LOOK + _WEIGH, facts, said, short=True, careful=True))
    return _reply(careful, glance) if glance and careful else {"verdict": "", "text": "这次没对成。"}


def _reply(careful, glance):
    """两次判断合成一句回话。"""
    kinds = {careful["verdict"], glance["verdict"]}
    why = next((w for view in (careful, glance) if view["verdict"] != "right" and (w := guide.because(view))), "")
    if kinds == {"right"}:
        return {"verdict": "right", "text": "单独对了两遍，都认为站得住。"}
    if kinds <= {"right", "short"}:
        return {"verdict": "right", "text": "单独对了两遍，说的没有错" + (f"，题目问到的还差一处：{why}。" if why else "。")}
    if kinds == {"wrong"}:
        return {"verdict": "wrong", "text": "单独对了两遍，都认为不成立" + (f"：{why}。" if why else "。")}
    if said := next((s for view in (careful, glance) if view["verdict"] == "unclear" and (s := guide.depends(view))), ""):
        return {"verdict": "unclear", "text": f"还是没法一口说准。{said}"}
    return {"verdict": "unclear", "text": "对了两遍还是定不了。先别当成已经确认的，真跑一遍或者查官方文档最稳。"}
