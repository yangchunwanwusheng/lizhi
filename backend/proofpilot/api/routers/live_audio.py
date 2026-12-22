"""面试实时听写和流式播报。仅接受已登录用户本场的音频。"""

import asyncio
import logging
import os
from typing import Literal
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.responses import Response, StreamingResponse

from proofpilot.core.auth import get_required_user
from proofpilot.core.config import get_settings
from proofpilot.core.db import db_manager
from proofpilot.domain import cloud_speech as speech
from proofpilot.domain.models import Record
from proofpilot.domain.repository import owned
from proofpilot.domain.workbench_repository import interview_clock

router = APIRouter(prefix="/studio/live")
log = logging.getLogger(__name__)


# 由单个听写连接拥有，不缓存问题、答案或密钥。跨进程时照常按需建立播报连接。
_channels: dict[tuple[int, str, str, str], speech.PreparedVoice] = {}


class CompleteClip(Response):
    """先交付已完成的语音，HTTP发送中断时也关闭合成连接。"""

    media_type = "audio/mpeg"

    def __init__(self, content, audio):
        super().__init__(content=content, headers={"Cache-Control": "no-store"})
        self.audio = audio

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.audio.aclose()


VoiceRole = Literal["技术一面", "技术二面", "综合面"]
SAMPLES = {
    "技术一面": "你好，我们从你最近做的项目开始。你在里面负责哪一部分？",
    "技术二面": "如果现在再做一次，你会保留哪个决定？",
    "综合面": "我想听听你的想法。什么样的团队更适合你？",
}
_previews: dict[tuple[str, str], bytes] = {}
_preview_locks: dict[tuple[str, str], asyncio.Lock] = {}


@router.get("/preview")
async def preview(role: VoiceRole, _user=Depends(get_required_user)):
    """固定示例与实战使用同一音色，按本服务角色去重，不接受档案或自定义文本。"""
    key = (os.getenv("STUDIO_TTS_MODEL", ""), role)
    async with _preview_locks.setdefault(key, asyncio.Lock()):
        if key not in _previews:
            audio = speech.complete_clip(SAMPLES[role], role)
            try:
                _previews[key] = await anext(audio)
            except Exception as exc:
                log.warning("tts.preview error=%s", type(exc).__name__)
                raise HTTPException(503, "暂时无法试听，请检查语音配置，或先使用文字。") from None
            finally:
                await audio.aclose()
        return Response(
            content=_previews[key], media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=300"}
        )


class Say(BaseModel):
    continuous: bool = Field(default=False, strict=True)
    buffered: bool = Field(default=False, strict=True)
    channel: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    text: str = Field(min_length=1, max_length=1500)
    role: VoiceRole


async def require_active(db, mission_id, sid, user):
    await owned(db, mission_id, user.id)
    clock = await interview_clock(db, mission_id, sid)
    if not clock or clock["status"] != "running":
        raise HTTPException(409, "请先恢复本场面试")


async def selected_terms(db, mission_id: str, sid: str) -> tuple[str, ...]:
    """鉴权后只读取同一投递下本场的冻结计划，原始材料留在本地。"""
    query = (
        select(Record.data)
        .filter_by(mission_id=mission_id, kind="interview_plan")
        .where(Record.data["session_id"].as_string() == sid)
        .limit(1)
    )
    return speech.session_terms(await db.scalar(query))


@router.post("/{mission_id}/{sid}/say")
async def say(mission_id: str, sid: str, body: Say, user=Depends(get_required_user)):
    async with db_manager.get_async_session_context() as db:
        await require_active(db, mission_id, sid, user)
    slot = _channels.get((user.id, mission_id, sid, body.channel)) if body.channel else None
    if body.buffered or body.continuous:
        audio = speech.complete_clip(body.text, body.role, prepared=slot, buffered=body.buffered)
    else:
        audio = speech.synthesize(body.text, body.role, prepared=slot)
    try:
        first = (
            await anext(audio) if body.buffered or body.continuous else await asyncio.wait_for(anext(audio), timeout=15)
        )
    except Exception as error:
        log.warning("tts.open error=%s", type(error).__name__)
        raise HTTPException(503, "面试官语音暂时不可用，可以看字幕继续。") from None

    if body.continuous and not body.buffered:
        return CompleteClip(first, audio)

    async def chunks():
        try:
            yield first
            async for chunk in audio:
                yield chunk
        finally:
            await audio.aclose()

    return StreamingResponse(
        chunks(),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "X-Audio-Rate": "24000"},
    )


async def pump_input(client, recognizer, slot=None):
    """按音频帧转发，停止时通知服务端结束识别。"""
    while True:
        message = await asyncio.wait_for(client.receive(), 35)
        if message["type"] == "websocket.disconnect":
            return
        frame = message.get("bytes")
        if frame is None:
            if message.get("text") == "prepare_voice" and slot is not None:
                # 用户在工作台确认提交前通常已静默数分钟。预热连接不发送题面、不创建合成任务。
                slot.prepare()
                continue
            if message.get("text") == "stop":
                await recognizer.finish()
            return
        if len(frame) > 16384 or len(frame) % 2:
            raise speech.SpeechFailure("invalid_frame")
        await recognizer.push(frame)


async def pump_output(client, recognizer, slot):
    """转发全部识别事件，空终稿不另开播报连接。"""
    async for result in recognizer.events():
        if result["type"] == "end" or (result["type"] == "final" and result.get("text")):
            slot.prepare()
        await client.send_json(result)


_dictating: set[int] = set()


@router.websocket("/dictate")
async def dictate(client: WebSocket):
    """只把话变成字，不要求已有面试。每人同时一路，最长4分钟，声音不留存。"""
    origin = client.headers.get("origin", "")
    if urlparse(origin).netloc != client.headers.get("host") and origin not in get_settings().cors_origins:
        await client.close(code=1008)
        return
    await client.accept()
    owner = None
    try:
        init = await asyncio.wait_for(client.receive_json(), 7)
        if not isinstance(init, dict) or init.get("consent") is not True:
            await client.close(code=1008)
            return
        async with db_manager.get_async_session_context() as db:
            user = await get_required_user("Bearer " + str(init.get("token", "")), db)
            who = user.id
        if who in _dictating:
            await client.close(code=1013)
            return
        _dictating.add(who)
        owner = who
        async with asyncio.timeout(240), speech.listen_stream("") as recognizer:
            await client.send_json({"type": "ready"})

            async def words():
                async for result in recognizer.events():
                    await client.send_json(result)

            heard, talking = asyncio.create_task(words()), asyncio.create_task(pump_input(client, recognizer))
            try:
                await asyncio.wait({heard, talking}, return_when=asyncio.FIRST_COMPLETED)
                if talking.done():
                    talking.result()
                    await asyncio.wait({heard}, timeout=4)
                if heard.done():
                    heard.result()
            finally:
                for task in (heard, talking):
                    task.cancel()
                await asyncio.gather(heard, talking, return_exceptions=True)
    except WebSocketDisconnect:
        return
    except Exception as error:  # noqa: BLE001 连接已建立，只能用关闭码说明
        log.warning("asr.dictate error=%s", type(error).__name__)
        try:
            await client.close(code=1011)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return
    finally:
        if owner is not None:
            _dictating.discard(owner)
    try:
        await client.close()
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.websocket("/{mission_id}/{sid}/listen")
async def listen(client: WebSocket, mission_id: str, sid: str):
    origin = client.headers.get("origin", "")
    if urlparse(origin).netloc != client.headers.get("host") and origin not in get_settings().cors_origins:
        await client.close(code=1008)
        return
    await client.accept()
    try:
        init = await asyncio.wait_for(client.receive_json(), 7)
        if not isinstance(init, dict) or init.get("consent") is not True:
            await client.close(code=1008)
            return
        async with db_manager.get_async_session_context() as db:
            user = await get_required_user("Bearer " + str(init.get("token", "")), db)
            if retry_id := init.get("review_turn_id"):
                await owned(db, mission_id, user.id)
                if not isinstance(retry_id, str) or len(retry_id) != 32:
                    raise HTTPException(422, "无效原答")
                turn = await db.get(Record, retry_id)
                if (
                    not turn
                    or turn.kind != "counterfactual_turn"
                    or turn.mission_id != mission_id
                    or turn.data.get("session_id") != sid
                    or turn.data.get("control")
                ):
                    raise HTTPException(404, "没有对应的原答")
            else:
                await require_active(db, mission_id, sid, user)
            selected = await selected_terms(db, mission_id, sid)
        async with speech.listen_stream(
            "RAG，Agent，openJiuwen，API，MCP，Redis，MySQL，幂等，召回率，索引，检索，重试", selected=selected
        ) as recognizer:
            channel = uuid4().hex
            key = (user.id, mission_id, sid, channel)
            await client.send_json({"type": "ready", "channel": channel})
            slot = _channels[key] = speech.PreparedVoice()
            slot.prepare()
            tasks = [
                asyncio.create_task(pump_input(client, recognizer, None if retry_id else slot)),
                asyncio.create_task(pump_output(client, recognizer, slot)),
            ]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED, timeout=3900)
                for task in done:
                    task.result()
            finally:
                _channels.pop(key, None)
                slot.close()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except WebSocketDisconnect:
        return
    except Exception as error:
        log.warning("asr.connection error=%s", type(error).__name__)
        try:
            await client.close(code=1011)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return
    try:
        await client.close()
    except (WebSocketDisconnect, RuntimeError):
        pass
