"""案卷页：面试官知道什么。列出全部条目，本人可以停用、更正、撤回，也能补一句话。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.core.errors import ResourceNotFoundError
from proofpilot.domain import casefile, interview_plan, revocations, studio_interview
from proofpilot.domain.repository import owned, records_for
from proofpilot.domain.workbench_repository import lock_mission_write

router = APIRouter(prefix="/casefile", tags=["Casefile"])
UserDep = Annotated[User, Depends(get_required_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    item_id: str = Field(min_length=1, max_length=96)
    action: Literal["mute", "use", "correct", "forget"]
    text: str = Field(default="", max_length=1200)


class Note(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=300)


async def _load(db, user_id, mission_id, session_id=None):
    from proofpilot.api.routers.studio import _interview_turns

    records = await records_for(db, mission_id)
    turns = _interview_turns(records)
    clock = studio_interview.latest_clock(records)
    running = clock["session_id"] if clock and clock.get("status") != "finished" else None
    wanted = session_id or running
    plan = next((r.data for r in reversed(records) if r.kind == "interview_plan" and r.data.get("session_id") == wanted), None) if wanted else None
    if session_id and plan is None:
        raise ResourceNotFoundError("找不到这一场。")
    if plan is not None and wanted == running:
        plan = interview_plan.plan_for(records, clock) or plan
    return await casefile.outline(db, user_id, mission_id, records, turns, plan), turns, running


@router.get("/{mission_id}")
async def read(mission_id: str, response: Response, user: UserDep, db: Db, session_id: str | None = None):
    await owned(db, mission_id, user.id)
    case, turns, running = await _load(db, user.id, mission_id, session_id)
    response.headers["Cache-Control"] = "private, no-store"
    return {"groups": casefile.groups(case.items),
            "budget": {"limit": casefile.BUDGET, "used": casefile.used_tokens(turns, session_id or running)}}


@router.post("/{mission_id}/choice")
async def choose(mission_id: str, body: Choice, request: Request, user: UserDep, db: Db):
    owner = user.id
    await lock_mission_write(db, mission_id, owner)
    case, turns, running = await _load(db, owner, mission_id)
    last = next((t["turn_id"] for t in reversed(turns) if t.get("session_id") == running), None) if running else None
    await casefile.choose(db, owner, mission_id, case, body.item_id, body.action, body.text, {"session": running, "turn": last})
    if body.action == "forget":
        # 撤回先记进独立日志，恢复旧备份也不会让它重新出现。
        await revocations.remember("case", owner, mission_id, body.item_id)
    await db.commit()
    if running:
        request.app.state.prepared_answers.withdraw(owner, mission_id, [running])
    case, _, _ = await _load(db, owner, mission_id)
    return casefile.public(case.item(body.item_id))


@router.post("/{mission_id}/notes")
async def note(mission_id: str, body: Note, user: UserDep, db: Db):
    owner = user.id
    await lock_mission_write(db, mission_id, owner)
    _, _, running = await _load(db, owner, mission_id)
    item_id = await casefile.add_note(db, owner, mission_id, body.text, running)
    await db.commit()
    case, _, _ = await _load(db, owner, mission_id)
    return casefile.public(case.item(item_id))
