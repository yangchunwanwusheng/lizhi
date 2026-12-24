"""面试间旁边的一小行：检查员正在跑哪一句。结论先由面试官说出来，之后这里才给。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.domain import live_check, service

router = APIRouter(prefix="/interview-checks", tags=["LiveCheck"])


@router.get("/{mission_id}/{session_id}")
async def list_checks(mission_id: str, session_id: str, user: Annotated[User, Depends(get_required_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    await service.owned(db, mission_id, user.id)
    return await live_check.view(db, user.id, mission_id, session_id)
