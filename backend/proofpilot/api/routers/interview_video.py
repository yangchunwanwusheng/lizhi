"""场次内的双向视频。摄像头帧只在内存中消费，数据通道回报实际收帧数。"""

import asyncio
import base64
import hmac
import math
import os
import time

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.contrib.media import MediaStreamError
from av import VideoFrame
from fastapi import APIRouter, Depends, HTTPException
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.domain import service, studio_interview
from proofpilot.domain.repository import records_for

router = APIRouter()
peers: dict[tuple[str, str], RTCPeerConnection] = {}


class Offer(BaseModel):
    """浏览器产生的SDP提议。"""

    sdp: str = Field(min_length=16, max_length=100_000)


class Interviewer(VideoStreamTrack):
    """按实时播报状态渲染面试官。"""

    speaking = False

    async def recv(self):
        pts, base = await self.next_timestamp()
        phase = float(pts * base)
        image = Image.new("RGB", (320, 224), "#283548")
        d = ImageDraw.Draw(image)
        d.ellipse((87, 166, 233, 302), fill="#597894")
        d.rounded_rectangle((101, 32, 219, 169), radius=45, fill="#dfab89")
        d.pieslice((99, 23, 221, 110), 180, 360, fill="#383235")
        for x in (135, 183):
            height = 1 if phase % 4.3 < 0.13 else 5
            d.ellipse((x - 3, 93, x + 3, 93 + height), fill="#332b31")
        opening = int(5 + 4 * math.sin(phase * 19)) if self.speaking else 1
        d.ellipse((148, 134 - opening, 172, 135 + opening), fill="#704448")
        frame = VideoFrame.from_image(image)
        frame.pts, frame.time_base = pts, base
        return frame


async def close_video(mission_id: str, session_id: str):
    """在场次暂停、结束或进入实战时释放对端。"""
    if pc := peers.pop((mission_id, session_id), None):
        await pc.close()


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
    await close_video(*key)
    if len(peers) >= 24:
        raise HTTPException(429, "视频席位已满")
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(**item) for item in ice_servers(session_id)]))
    peers[key] = pc
    avatar = Interviewer()
    channel = None
    frames = 0
    tasks = set()

    async def consume(track):
        nonlocal frames
        try:
            while True:
                await track.recv()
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
            if message in ("speaking", "listening"):
                avatar.speaking = message == "speaking"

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
        pc.addTrack(avatar)
        await pc.setLocalDescription(await pc.createAnswer())
    except (ValueError, TypeError) as exc:
        await pc.close()
        raise HTTPException(422, "视频协商失败") from exc
    except BaseException:
        await pc.close()
        raise
    return {"sdp": pc.localDescription.sdp, "type": "answer"}
