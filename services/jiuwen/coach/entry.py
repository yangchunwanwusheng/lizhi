"""学习的流式入口，和排练专用的生成入口。两样都不占正在面试的人的位置。"""

import asyncio
import contextlib
import json
import logging
import os

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field

from coach.crew import Crew, Dial, Line, Session, Strict
from coach.training import learn
from streams import _reason, _setting
from workflows.contracts import Request, generation_model
from workflows.usage import ModelUsage, current_usage

logger = logging.getLogger("proofpilot.jiuwen.coach")
SPAN, PATIENCE = 170, 60
os.environ.setdefault("TQDM_DISABLE", "1")  # Trainer会往终端画进度条


class Study(Strict):
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    lines: list[Line] = Field(min_length=1, max_length=60)
    using: list[str] = Field(max_length=20)
    told: list[str] = Field(max_length=12)
    menu: list[Dial] = Field(min_length=1, max_length=60)
    slots: int = Field(ge=1, le=5)
    most: int = Field(ge=1, le=5)


def mount(app: FastAPI, runtime, authenticate, explain) -> None:
    learners = asyncio.Semaphore(int(os.environ.get("STUDIO_COACH_SEATS") or 2))
    stages = asyncio.Semaphore(int(os.environ.get("STUDIO_REHEARSAL_SEATS") or 6))
    benches: dict[str, asyncio.Future] = {}

    def lab(ticket):
        """先登记再发出去，免得对方答得太快。凭据只用一次，过时作废。"""
        future = benches[ticket] = asyncio.get_running_loop().create_future()

        async def wait():
            try:
                return await asyncio.wait_for(future, PATIENCE)
            finally:
                benches.pop(ticket, None)

        return wait()

    async def steps(body: Study):
        async with Crew(runtime.runner, lab, model=_setting("STUDIO_COACH_MODEL"), judge=_setting("STUDIO_COACH_JUDGE")) as crew:
            work = asyncio.create_task(learn(crew, Session(**body.model_dump(include=set(Session.model_fields))), wishes=body.told, slots=body.slots, most=body.most))
            try:
                while not (work.done() and crew.events.empty()):
                    step = asyncio.create_task(crew.events.get())
                    done, _ = await asyncio.wait({step, work}, timeout=8, return_when=asyncio.FIRST_COMPLETED)
                    if step in done:
                        yield step.result()
                        continue
                    step.cancel()
                    if not done:
                        yield None
                    elif not crew.events.empty():
                        continue
                await work
            finally:
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)

    @app.post("/coach")
    async def study(body: Study, authorization: str = Header(default="")):
        authenticate(authorization)
        if learners.locked():
            raise HTTPException(429, "现在人多，请稍后再试")

        async def events():
            async with learners:
                meter = ModelUsage(model=_setting("STUDIO_COACH_MODEL") or os.environ.get("MODEL", ""))
                token = current_usage.set(meter)
                try:
                    async with asyncio.timeout(SPAN), contextlib.aclosing(steps(body)) as items:
                        async for item in items:
                            yield (json.dumps(item, ensure_ascii=False) if item else "") + "\n"
                    yield json.dumps({"event": "end", "engine": "openjiuwen", "usage": meter.snapshot(), "model": meter.model}, ensure_ascii=False) + "\n"
                except Exception as error:  # noqa: BLE001 流已开始，只能用一行事件说明失败
                    logger.warning("coach failed request_id=%s cause=%s", body.request_id, type(error).__name__)
                    yield json.dumps({"event": "failed", "why": _reason(error), "usage": meter.snapshot()}, ensure_ascii=False) + "\n"
                finally:
                    current_usage.reset(token)

        return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/coach/labs/{ticket}")
    async def hand_in(ticket: str, body: dict, authorization: str = Header(default="")):
        """业务后端交回办好的事。内容由它负责，这里只转给等着的那一位。"""
        authenticate(authorization)
        future = benches.get(ticket)
        if future is None or future.done():
            raise HTTPException(404, "这件事已经不等了")
        future.set_result(body)
        return {"ok": True}

    @app.post("/coach/turns")
    async def rehearse(body: Request, authorization: str = Header(default="")):
        """排练时说的那句话。和现场跑同一张图，只是另排一队，慢了就等。"""
        authenticate(authorization)
        if body.purpose != "live_turn" or not body.request_id:
            raise HTTPException(422, "这里只排练面试官的话")
        async with stages:
            meter = ModelUsage(model=generation_model(body))
            token = current_usage.set(meter)
            try:
                result = await asyncio.wait_for(runtime.execute(body), body.budget.total_timeout_s)
                result["usage"].update(meter.snapshot())
                return result
            except Exception as error:  # noqa: BLE001 HTTP边界不回传供应商正文
                failure = explain(error, body)
                return JSONResponse(status_code=failure.status_code, content={"detail": failure.detail}, headers=failure.headers)
            finally:
                current_usage.reset(token)
