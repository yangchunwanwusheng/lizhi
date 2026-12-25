"""把回放那一场里的一次核对，在看的人自己的电脑上再跑一遍。

听懂他说的话、想好该试哪种情形，当时用了模型；执行这一步不用，所以没有密钥也能跑。
只跑recorded/retry.py这一段，情形也只有固定的几种，不收代码。
"""

from __future__ import annotations

import asyncio
import re
import time
from functools import cache
from hashlib import sha256
from importlib.resources import files

from fastapi import HTTPException
from mindiff import Deck, NotAskable, replay
from mindiff.analysis import cut, failures_for, hints_for
from mindiff.render import outcome_view

from proofpilot.domain.mind_sandbox import WAIT, Slot
from proofpilot.domain.sandbox_runner import JudgeUnavailable

ENTRY = "fetch_order"
# 只记怎么安排这次请求，执行记录一概不存，引擎换了版本也是现跑。写法要是不认了，test_sample_rerun.py会报出来。
CASES = {
    "refused": ("每次请求都连不上", {"!client.get": {"raise": "ConnectionError"}}),
    "timeout": ("每次请求都超时", {"!client.get": {"raise": "TimeoutError"}}),
    "recovers": ("第一次超时，第二次查到", {"!client.get#1": {"raise": "TimeoutError"}}),
}
BUSY = "这次没跑起来，电脑可能正忙。等几秒，再点一次。"
_lanes: dict[asyncio.AbstractEventLoop, asyncio.Semaphore] = {}


@cache
def deck() -> Deck:
    source = (files("proofpilot.domain") / "recorded" / "retry.py").read_text(encoding="utf-8")
    piece = cut(source, ENTRY)
    return Deck(
        source_hash=sha256(piece.text.encode()).hexdigest(), entry=ENTRY, origin_line=piece.origin_line, function_text=piece.function_text,
        text=piece.text, first_line=piece.first_line, last_line=piece.last_line, variants=[], scenarios=[], outcomes=[],
        hints=hints_for(piece), handled=failures_for(piece),
    )


def tell(outcome: dict) -> str:
    """照执行记录说一句话：调了几次、中间等了多久、最后怎样。"""
    calls = sum(kind == "call" for kind, *_ in outcome["e"])
    waits = [f"{much}秒" for kind, _, much in outcome["e"] if kind == "sleep"]
    end = outcome_view(outcome)["head"]
    if outcome["o"] == "return" and (found := re.search(r"client\.get\(\)(?:#(\d+))?", outcome["v"])):
        end = f"返回第{found[1] or 1}次查到的订单"
    parts = [f"`client.get`调了{calls}次", *(["中间等了" + "和".join(waits)] if waits else []), ("最后" if calls > 1 else "") + end]
    if calls == 1 and outcome["o"] == "raise":
        parts.append("没有重试")
    return "，".join(parts) + "。"


async def run(case: str) -> dict:
    """现场执行，不读缓存。"""
    scene, knobs = CASES[case]
    piece = deck()
    lane = _lanes.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(1))  # 不登录就能点，一次只占一个执行名额，别挤着正在练的人
    try:
        await asyncio.wait_for(lane.acquire(), WAIT)
    except TimeoutError:
        raise HTTPException(503, BUSY) from None
    try:
        async with Slot():
            began = time.perf_counter()
            done = await replay(piece, knobs)
            spent = round((time.perf_counter() - began) * 1000)
    except (JudgeUnavailable, NotAskable) as error:
        raise HTTPException(503, BUSY) from error
    finally:
        lane.release()
    outcome = done["result"]
    return {
        "case": case, "scene": scene, "code": {"text": piece.function_text, "line": piece.origin_line},
        "lines": [piece.origin_line + n - 1 for n in done["lines"]], "calls": sum(kind == "call" for kind, *_ in outcome["e"]),
        "result": outcome_view(outcome)["head"], "text": tell(outcome), "ms": spent,
    }
