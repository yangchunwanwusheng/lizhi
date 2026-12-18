"""场次内的双向视频。摄像头帧只在内存中消费，数据通道回报实际收帧数。"""

import asyncio
import base64
import hmac
import logging
import os
import time
from typing import Literal

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.contrib.media import MediaStreamError
from av import VideoFrame
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.domain import service, studio_interview
from proofpilot.domain.interviewer_portrait import portrait
from proofpilot.domain.repository import records_for

router = APIRouter()
peers: dict[tuple[str, str], RTCPeerConnection] = {}
closing: set[asyncio.Task[None]] = set()
logger = logging.getLogger(__name__)


class Offer(BaseModel):
    """浏览器产生的SDP提议。"""

    sdp: str = Field(min_length=16, max_length=100_000)
    portrait: Literal["teal", "auburn", "studio"] = "teal"


class Interviewer(VideoStreamTrack):
    """按实时播报状态渲染面试官。"""

    speaking = False
    opening: int | None = None
    auburn = False

    def update_speech(self, message: str | bytes) -> None:
        """只接受播报状态和合成声道量化后的四档口型。"""
        if message in ("speaking", "listening"):
            self.speaking = message == "speaking"
            self.opening = None
        elif message in ("opening:0", "opening:1", "opening:2", "opening:3"):
            self.speaking = True
            self.opening = int(message[-1])

    async def recv(self):
        pts, base = await self.next_timestamp()
        frame = VideoFrame.from_image(portrait(float(pts * base), self.speaking, self.opening, auburn=self.auburn))
        frame.pts, frame.time_base = pts, base
        return frame


def release_video(mission_id: str, session_id: str) -> None:
    """先解绑当前对端。旧连接退出不会阻塞场次确认，也不能碰后续连接。"""
    if pc := peers.pop((mission_id, session_id), None):
        task = asyncio.create_task(_finish_close(pc))
        closing.add(task)
        task.add_done_callback(closing.discard)


async def _finish_close(pc: RTCPeerConnection) -> None:
    """持续跟踪关闭中的席位，记录慢关闭和异常，不输出连接参数。"""
    slow = asyncio.get_running_loop().call_later(5, logger.warning, "interview video close pending after 5s")
    try:
        await pc.close()
    except Exception as exc:
        logger.warning("interview video close failed: %s", type(exc).__name__)
    finally:
        slow.cancel()


def ice_servers(session_id):
    """为部署方配置的TURN签发限时凭据。浏览器与面试端共用中继。"""
    url = os.environ.get("INTERVIEW_TURN_URL", "")
    secret = os.environ.get("INTERVIEW_TURN_SECRET", "")
    if not url and not secret:
        return []
    if not secret or not url.startswith(("turn:", "turns:")):
        raise HTTPException(503, "视频中继配置不完整")
    username = f"{int(time.time()) + 7200}:{session_id}"
    credential = base64.b64encode(hmac.digest(secret.encode(), username.encode(), "sha1")).decode()
    return [{"urls": url, "username": username, "credential": credential}]


async def active_session(
    mission_id: str, session_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    """只有拥有该任务且正在面试的用户可以协商媒体。"""
    await service.owned(db, mission_id, user.id)
    clock = studio_interview.latest_clock(await records_for(db, mission_id))
    if not clock or clock["session_id"] != session_id or clock["status"] != "running":
        raise HTTPException(409, "请先恢复原面试场次")


@router.get("/interview-session/{mission_id}/{session_id}/ice", dependencies=[Depends(active_session)])
async def video_config(session_id: str):
    return {"iceServers": ice_servers(session_id)}


@router.post("/interview-session/{mission_id}/{session_id}/video", dependencies=[Depends(active_session)])
async def answer(
    mission_id: str,
    session_id: str,
    offer: Offer,
):
    """为当前场次协商可关闭摄像头的视频及控制通道。"""
    if "m=video " not in offer.sdp or any(line.startswith("m=audio ") for line in offer.sdp.splitlines()):
        raise HTTPException(422, "视频连接只接受视频与控制通道")
    key = (mission_id, session_id)
    release_video(*key)
    if len(peers) + len(closing) >= 24:
        raise HTTPException(429, "视频席位已满")
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(**item) for item in ice_servers(session_id)]))
    peers[key] = pc
    avatar = Interviewer()
    avatar.auburn = offer.portrait == "auburn"
    channel = None
    frames = 0
    tasks = set()

    async def consume(track):
        nonlocal frames
        try:
            while peers.get(key) is pc:
                await track.recv()
                if peers.get(key) is not pc:
                    break
                frames += 1
                if (frames == 1 or frames % 30 == 0) and channel and channel.readyState == "open":
                    channel.send(str(frames))
        except MediaStreamError:
            pass

    @pc.on("track")
    def track_received(track):
        if track.kind == "video":
            task = asyncio.create_task(consume(track))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    @pc.on("datachannel")
    def opened(ch):
        nonlocal channel
        channel = ch

        @ch.on("message")
        def update(message):
            avatar.update_speech(message)

    timeout = asyncio.get_running_loop().call_later(30, lambda: asyncio.create_task(pc.close()))

    @pc.on("connectionstatechange")
    async def changed():
        if pc.connectionState == "connected":
            timeout.cancel()
        if pc.connectionState in {"failed", "closed"}:
            timeout.cancel()
            if peers.get(key) is pc:
                peers.pop(key)
            for task in list(tasks):
                task.cancel()
            if pc.connectionState == "failed":
                await pc.close()

    try:
        await pc.setRemoteDescription(RTCSessionDescription(sdp=offer.sdp, type="offer"))
        if offer.portrait != "studio":
            pc.addTrack(avatar)
        await pc.setLocalDescription(await pc.createAnswer())
    except (ValueError, TypeError) as exc:
        await pc.close()
        raise HTTPException(422, "视频协商失败") from exc
    except BaseException:
        await pc.close()
        raise
    if peers.get(key) is not pc:
        raise HTTPException(409, "视频连接已结束或已由新连接接替。")
    return {"sdp": pc.localDescription.sdp, "type": "answer"}
