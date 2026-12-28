"""面法的查看和停用。学习结果只给本人看，由本人决定用不用。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.core.errors import ResourceNotFoundError, StateConflictError
from proofpilot.domain import approach, approach_study
from proofpilot.domain.models import Mission, Record

router = APIRouter(prefix="/approaches", tags=["Approaches"])
UserDep = Annotated[User, Depends(get_required_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["on", "off", "forget", "keep", "drop"]


class Feedback(BaseModel):
    """面完点的几下，都可以不点。help问的是下次希望提示少一点还是多一点。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    pace: Literal["slow", "ok", "fast"] | None = None
    depth: Literal["easy", "ok", "hard"] | None = None
    help: Literal["less", "ok", "more"] | None = None
    best_turn: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    worst_turn: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    note: str | None = Field(default=None, max_length=300)


async def _plan(db, user_id: int, session_id: str) -> Record:
    """别人的场次和不存在的场次说法一样。"""
    row = await db.scalar(select(Record).join(Mission, Mission.id == Record.mission_id).where(
        Mission.user_id == user_id, Record.kind == "interview_plan", Record.data["session_id"].as_string() == session_id))
    if row is None:
        raise ResourceNotFoundError("找不到这一场面试。")
    return row


@router.get("")
async def list_approaches(user: UserDep, db: Db, mission_id: str | None = None):
    query = approach.scoped(approach.Approach, user.id, mission_id)
    if mission_id:
        query = query.where(select(Mission.id).filter_by(user_id=user.id, id=mission_id).exists())
    rows = await approach.visible(db, list(await db.scalars(query.order_by(approach.Approach.created_at.desc()))))
    return {"items": [approach.public(row) for row in rows]}


@router.get("/sessions/{session_id}")
async def learning(session_id: str, user: UserDep, db: Db):
    """这一场学到哪一步、留下什么、什么没通过。"""
    plan = await _plan(db, user.id, session_id)
    found = await approach_study.progress(db, user.id, session_id, plan)
    await db.commit()
    return found


@router.post("/sessions/{session_id}/feedback", status_code=202)
async def feedback(session_id: str, body: Feedback, user: UserDep, db: Db):
    """点的几下和正在学的一起算。已经学完了就单独补上。"""
    plan = await _plan(db, user.id, session_id)
    if not plan.data.get("live"):
        raise StateConflictError("这种练习没有面试官，不用调整面法。")
    finished = await db.scalar(select(Record.id).where(
        Record.mission_id == plan.mission_id, Record.kind == "event", Record.data["session_id"].as_string() == session_id,
        Record.data["status"].as_string() == "finished"))
    if finished is None:
        raise StateConflictError("这一场还没结束。面完再来点。")
    await approach_study.give_feedback(db, user.id, session_id, plan.mission_id, body.model_dump(exclude_none=True))
    return await approach_study.progress(db, user.id, session_id, await _plan(db, user.id, session_id))


@router.post("/{approach_id}")
async def choose(approach_id: str, body: Choice, user: UserDep, db: Db):
    """停用、重新用上或忘掉，试用完的留着或不要，都从下一场算起。"""
    related = []
    row = await approach.choose(db, user.id, approach_id, body.action, related=related)
    await db.commit()
    shown = await approach.visible(db, [row, *related] if row else related)
    items = {r.id: approach.public(r) for r in shown}
    result = items.pop(approach_id, {"id": approach_id, "state": row.state if row else "forgotten"})
    return {**result, "related": list(items.values())}
