"""你走之后：选一段话，猜几件事能传到，再听没看过简历的人怎么转述。"""

import logging
from collections import OrderedDict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import get_db
from proofpilot.domain import cloud_speech, echo, relay
from proofpilot.domain.withheld import COVER

router = APIRouter(prefix="/echo", tags=["echo"])
logger = logging.getLogger(__name__)
_clips: OrderedDict[tuple[str, str, int], bytes] = OrderedDict()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Edit(Strict):
    line: int = Field(ge=0, le=400)
    text: str = Field(min_length=2, max_length=6000)


class Start(Strict):
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    kind: Literal["session", "talk", "sample"] = "talk"
    mission_id: str | None = Field(None, max_length=32)
    session_id: str | None = Field(None, max_length=64)
    sample: str = Field("", max_length=40)
    text: str = Field("", max_length=40_000)
    points: list[str] = Field(default_factory=list, max_length=4)
    guess: int | None = Field(None, ge=0, le=4)
    previous_id: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    gap_id: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    edits: list[Edit] = Field(default_factory=list, max_length=12)


class Mark(Strict):
    point: str = Field(pattern=r"^p[1-9]$")
    listener: Literal["lead", "hr", "peer"] | None = None


@router.get("/samples")
async def samples():
    """示例原话和要点，不需要登录。"""
    return {"items": [{k: s[k] for k in ("name", "title", "summary", "text", "points")} | {"recorded": bool(s.get("recorded"))} for s in echo.samples()]}


@router.get("/samples/{name}/recorded")
async def recorded(name: str):
    """一次真实运行留下的记录。界面会写明日期和模型，不冒充现场结果。"""
    found = echo.sample(name)
    if not found.get("recorded"):
        raise HTTPException(404, "这个示例没有存过记录。")
    return {**echo.picture(found["recorded"]), "recorded": found["recorded"]["log"].get("model") or True}


@router.get("/sources/{mission_id}")
async def sources(mission_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    return await echo.sources(db, user.id, mission_id)


@router.get("")
async def index(mission_id: str | None = None, user=Depends(get_required_user), db=Depends(get_db)):
    items = await echo.listing(db, user.id, mission_id)
    await db.commit()
    return {"items": items}


@router.post("", status_code=202)
async def start(body: Start, user=Depends(get_required_user), db=Depends(get_db)):
    if any(not 2 <= len(p.strip()) <= 200 for p in body.points):
        raise HTTPException(422, "每件事写成一句话，不超过200个字。")
    row = await echo.start(db, user.id, body)
    fresh = row.state == "running" and row.id not in relay.jobs and not row.log.get("notes")
    out = await echo.view(db, row)
    await db.commit()
    if fresh:
        echo.launch(row)
    return out


@router.get("/{run_id}")
async def read(run_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    row = await echo.find(db, run_id, user.id)
    relay.settle_stale(row)
    out = await echo.view(db, row)
    await db.commit()
    return out


@router.post("/{run_id}/keep")
async def keep(run_id: str, body: Mark, user=Depends(get_required_user), db=Depends(get_db)):
    row = await echo.find(db, run_id, user.id, lock=True)
    await echo.keep(db, row, body.point)
    out = await echo.view(db, row)
    await db.commit()
    return out


@router.post("/{run_id}/dispute")
async def dispute(run_id: str, body: Mark, user=Depends(get_required_user), db=Depends(get_db)):
    row = await echo.find(db, run_id, user.id, lock=True)
    await echo.dispute(db, row, body.point, body.listener or "")
    out = await echo.view(db, row)
    await db.commit()
    return out


@router.post("/{run_id}/stop")
async def stop(run_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    owner = user.id
    await echo.find(db, run_id, owner)
    await db.rollback()  # 等待后台任务收尾时不占着连接，之后重新读取
    await relay.stop(run_id)
    return await echo.view(db, await echo.find(db, run_id, owner))


@router.delete("/{run_id}", status_code=204)
async def remove(run_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    row = await echo.find(db, run_id, user.id, lock=True)
    await db.delete(row)
    await db.commit()
    for who in echo.LISTENERS:
        for key in [k for k in _clips if k[:2] == (run_id, who)]:
            _clips.pop(key)


@router.get("/{run_id}/voice/{listener}")
async def voice(run_id: str, listener: Literal["lead", "hr", "peer"], user=Depends(get_required_user), db=Depends(get_db)):
    """把一位听众的转述念出来。每段只合成一次，留在内存里。"""
    row = await echo.find(db, run_id, user.id)
    note = (row.log.get("notes") or {}).get(listener)
    if note is None:
        raise HTTPException(404, "这位听众还没说话。")
    shown = await echo.view(db, row)  # 他撤回的话，念的时候也不念
    said = next(n["lines"] for n in shown["notes"] if n["listener"] == listener)
    text = "".join(x["say"].replace(COVER, "") for x in said)[:400].replace("TA", "他")  # 读音相同，避免逐个字母念
    if not text.strip():
        raise HTTPException(404, "这一段引的话你已经撤回，不再念了。")
    await db.rollback()
    key = (run_id, listener, hash(text))
    if key not in _clips:
        if not cloud_speech.configured():
            raise HTTPException(503, "没有接上语音，可以直接看文字。")
        audio = cloud_speech.synthesize(text, echo.VOICES[listener], continuous=True, instruction=(
            "你刚面试完一个人，他已经离开。你正和同事私下聊起他，语气随意自然，像平时说话，不要播音腔。"))
        try:
            _clips[key] = b"".join([part async for part in audio])
        except Exception as error:  # noqa: BLE001 只回传可行动的说明
            logger.warning("echo.voice error=%s", type(error).__name__)
            raise HTTPException(503, "这段暂时念不出来，可以直接看文字。") from None
        while len(_clips) > 48:
            _clips.popitem(last=False)
    _clips.move_to_end(key)
    return Response(_clips[key], media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=3600"})
