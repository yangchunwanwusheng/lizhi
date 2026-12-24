"""面法的查看和停用。学习结果只给本人看，由本人决定用不用。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.domain import approach

router = APIRouter(prefix="/approaches", tags=["Approaches"])
UserDep = Annotated[User, Depends(get_required_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


@router.get("")
async def list_approaches(user: UserDep, db: Db, mission_id: str | None = None):
    query = select(approach.Approach).where(approach.Approach.user_id == user.id)
    if mission_id:
        query = query.where(approach.Approach.mission_id == mission_id)
    rows = await db.scalars(query.order_by(approach.Approach.created_at.desc()).limit(100))
    return {"items": [approach.public(row) for row in rows]}
