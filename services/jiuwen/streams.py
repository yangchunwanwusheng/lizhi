"""多智能体新能力的流式入口。每发生一步就推一行JSON，业务后端边收边核对。"""

import asyncio
import contextlib
import json
import logging
import os
import re

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from mindiff import Bench
from pydantic import BaseModel, ConfigDict, Field

from agents import belief, duel, echo, plain
from workflows.usage import ModelUsage, current_usage

logger = logging.getLogger("proofpilot.jiuwen.stream")
LAB_WAIT = 25


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Spoken(Strict):
    who: str = Field(pattern="^(me|them)$")
    text: str = Field(min_length=1, max_length=6000)


class Point(Strict):
    id: str = Field(pattern=r"^p[1-9]$")
    text: str = Field(min_length=2, max_length=200)


class Question(Strict):
    id: str = Field(pattern=r"^p[1-9]$")
    question: str = Field(min_length=2, max_length=200)
    truth: str = Field(min_length=2, max_length=200)
    wrong: list[str] = Field(min_length=2, max_length=2)


class EchoRequest(Strict):
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    lines: list[Spoken] = Field(min_length=1, max_length=400)
    points: list[Point] = Field(min_length=1, max_length=4)
    questions: list[Question] | None = None


class LabResult(Strict):
    """业务后端在沙箱里跑完检查员设计的输入后交回的记录。跑不起来时只给原因。"""

    scenarios: list[dict] = Field(default_factory=list, max_length=8)
    outcomes: list[dict] = Field(default_factory=list, max_length=800)
    variants: list[dict] = Field(default_factory=list, max_length=90)
    why: str = Field(default="", max_length=300)


class PlainRequest(Strict):
    """一道题的签名、情形和可能的结果。不含源码，也不说哪个结果是真的。"""

    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    head: str = Field(min_length=1, max_length=1600)
    conditions: list[str] = Field(min_length=1, max_length=16)
    options: list[str] = Field(min_length=2, max_length=6)


class DuelRequest(Strict):
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    claim: str = Field(min_length=4, max_length=600)
    bench: dict = Field(description="业务后端在受限的进程里执行得到的全部情形，这里只读取，不执行用户代码")
    notes: str = Field(default="", max_length=4000)


class MendRequest(Strict):
    """对质里站不住的一句话，和推翻它的情形。还原员据此找出本人以为的写法。"""

    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    claim: str = Field(min_length=2, max_length=600)
    whole: str = Field(default="", max_length=600)
    bench: dict
    proof: list[int] = Field(min_length=1, max_length=8)
    fine: list[int] = Field(default_factory=list, max_length=20)
    should: str = Field(default="", max_length=400)
    because: str = Field(default="", max_length=600)


class EditRun(Strict):
    """一处改动在全部情形里的表现。cells只有和原代码不同的情形：[情形, 结果]。"""

    text: str = Field(max_length=200_000)
    line: int
    ran: list[int] = Field(max_length=2000)
    cells: list[tuple[int, int]] = Field(max_length=2000)
    outcomes: list[dict] = Field(max_length=2000)


class RuleReport(Strict):
    status: str = Field(pattern="^(admitted|personal|rejected)$")
    checks: list[dict] = Field(max_length=10)
    spread: list[dict] = Field(max_length=10)


class MendResult(Strict):
    """业务后端在沙箱里跑完交回的：一处改动，或者一条规则的检验报告。做不成时只给原因。"""

    edit: EditRun | None = None
    report: RuleReport | None = None
    why: str = Field(default="", max_length=300)


def _reason(error: Exception) -> str:
    """只给出类别。正文和供应商原话不进日志，也不回传。"""
    while error is not None:
        name = type(error).__name__
        code = getattr(error, "status_code", None)
        if "Timeout" in name:
            return "timeout"
        if code == 429:
            return "busy"
        if "Connection" in name or "Connect" in name:
            return "connect"
        if code is not None:
            return "provider"
        error = error.__cause__
    return "failed"


def _setting(name: str) -> str:
    return re.sub(r"\s+", "", os.environ.get(name, ""))


def mount(app: FastAPI, runtime, authenticate) -> None:
    """与面试服务共用Runner和鉴权，各自限流，不占实时通话的位置。"""

    def stream(kind: str, seats: asyncio.Semaphore, request_id: str, model: str, produce, span: float = 120):
        if seats.locked():
            raise HTTPException(429, "现在人多，请稍后再试")

        async def events():
            # 名额在真正开始推送时才占用。客户端提前断开时生成器不会启动，也就不会漏放。
            async with seats:
                meter = ModelUsage(model=model or os.environ.get("MODEL", ""))
                token = current_usage.set(meter)
                try:
                    async with asyncio.timeout(span), contextlib.aclosing(produce()) as items:
                        async for item in items:
                            yield (json.dumps(item, ensure_ascii=False) if item else "") + "\n"  # 空行只表示还在忙，免得对方等不及
                    yield json.dumps({"event": "end", "engine": "openjiuwen", "usage": meter.snapshot(), "model": meter.model}, ensure_ascii=False) + "\n"
                except Exception as error:  # noqa: BLE001 流已开始，只能用一行事件说明失败
                    logger.warning("%s failed request_id=%s cause=%s", kind, request_id, type(error).__name__)
                    yield json.dumps({"event": "failed", "why": _reason(error), "usage": meter.snapshot()}, ensure_ascii=False) + "\n"
                finally:
                    current_usage.reset(token)

        return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    listeners = asyncio.Semaphore(int(os.environ.get("STUDIO_ECHO_SEATS") or 3))
    checkers = asyncio.Semaphore(int(os.environ.get("STUDIO_DUEL_SEATS") or 3))
    writers = asyncio.Semaphore(int(os.environ.get("STUDIO_PLAIN_SEATS") or 6))
    menders = asyncio.Semaphore(int(os.environ.get("STUDIO_MEND_SEATS") or 2))
    benches: dict[str, asyncio.Future] = {}

    @app.post("/echo")
    async def after_you_leave(body: EchoRequest, authorization: str = Header(default="")):
        authenticate(authorization)
        model = _setting("STUDIO_ECHO_MODEL")
        return stream("echo", listeners, body.request_id, model, lambda: echo.run(
            runtime.runner, lines=[x.model_dump() for x in body.lines], points=[x.model_dump() for x in body.points],
            questions=[x.model_dump() for x in body.questions] if body.questions else None, model=model, seed=body.request_id))

    @app.post("/plain")
    async def say_it_plainly(body: PlainRequest, authorization: str = Header(default="")):
        """把一道题说成人话。措辞对不上原来的结果时say为空，调用方用原文。"""
        authenticate(authorization)
        if writers.locked():
            raise HTTPException(429, "现在人多，请稍后再试")
        model = _setting("STUDIO_PLAIN_MODEL")
        async with writers:
            meter = ModelUsage(model=model or os.environ.get("MODEL", ""))
            token = current_usage.set(meter)
            say, why = None, ""
            try:
                async with asyncio.timeout(30):
                    say = await plain.question(body.head, body.conditions, body.options, model=model)
                why = "" if say else "blurred"
            except Exception as error:  # noqa: BLE001 措辞只是锦上添花，失败时给出类别，由调用方退回原文
                logger.warning("plain failed request_id=%s cause=%s", body.request_id, type(error).__name__)
                why = _reason(error)
            finally:
                current_usage.reset(token)
        return {"say": say, "why": why, "usage": meter.snapshot(), "model": meter.model}

    def lab(ticket: str, patience: float = LAB_WAIT):
        """登记一次实验并等结果。凭据只用一次，过时作废。"""
        future = benches[ticket] = asyncio.get_running_loop().create_future()

        async def wait():
            try:
                return await asyncio.wait_for(future, patience)
            finally:
                benches.pop(ticket, None)

        return wait()

    def handed(ticket: str, found: BaseModel) -> dict:
        future = benches.get(ticket)
        if future is None or future.done():
            raise HTTPException(404, "这次实验已经结束")
        future.set_result(found.model_dump())
        return {"ok": True}

    @app.post("/duel/labs/{ticket}")
    async def hand_in(ticket: str, body: LabResult, authorization: str = Header(default="")):
        authenticate(authorization)
        return handed(ticket, body)

    @app.post("/mend/labs/{ticket}")
    async def hand_in_mend(ticket: str, body: MendResult, authorization: str = Header(default="")):
        authenticate(authorization)
        return handed(ticket, body)

    def known(bench: dict) -> Bench:
        try:
            return Bench(**bench)
        except TypeError:
            raise HTTPException(422, "执行记录的格式不对") from None

    @app.post("/mend")
    async def rebuild(body: MendRequest, authorization: str = Header(default="")):
        """把说错的一句话还原成本人以为的写法。和对质分开，慢一点也不耽误结论。"""
        authenticate(authorization)
        bench = known(body.bench)
        if any(not 0 <= i < len(bench.scenarios) for i in (*body.proof, *body.fine)):
            raise HTTPException(422, "没有这种情形")
        return stream("mend", menders, body.request_id, "", lambda: belief.restore(
            runtime.runner, claim=body.claim, whole=body.whole, bench=bench, proof=body.proof, fine=body.fine, should=body.should, because=body.because,
            model=_setting("STUDIO_DUEL_MODEL"), reviewer=_setting("STUDIO_DUEL_REVIEWER"), lab=lab), span=belief.SPAN)

    @app.post("/duel")
    async def face_the_code(body: DuelRequest, authorization: str = Header(default="")):
        authenticate(authorization)
        bench = known(body.bench)
        return stream("duel", checkers, body.request_id, "", lambda: duel.trial(
            runtime.runner, claim=body.claim, bench=bench, notes=body.notes, model=_setting("STUDIO_DUEL_MODEL"), reviewer=_setting("STUDIO_DUEL_REVIEWER"),
            judge=_setting("STUDIO_DUEL_JUDGE"), lab=lab), span=duel.SPAN * 3)
