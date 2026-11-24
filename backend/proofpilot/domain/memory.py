"""openJiuwen Agent Memory 适配层：任务内学习上下文、用户纠偏与一键遗忘治理。

核心边界（严格遵守架构事实）：
- Agent Memory 仅承载用户确认的目标偏好、项目背景纠偏、薄弱点提示等“软学习上下文”；
- 客观成绩、独立复测曝光、预算账本永远由关系型数据库拥有，Memory 绝不可改写客观成绩；
- 支持按 mission/user 严格隔离、随时纠正覆盖、以及一键遗忘（立即从后续模型上下文剔除）；
- 当环境配置了外部 openJiuwen Agent Memory 服务（JIUWEN_MEMORY_URL）时自动双写同步，
  本地 Quickstart 模式使用持久化数据库表 `proofpilot_agent_memories` 无缝运行。
"""

from __future__ import annotations

import os
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, select
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base


class AgentMemoryItem(Base):
    """持久化的受控 Agent Memory 条目（支持纠偏、撤销与可观测溯源）。"""

    __tablename__ = "proofpilot_agent_memories"

    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    category = Column(String(32), nullable=False, default="correction")  # "correction" | "weakness" | "preference"
    content = Column(Text, nullable=False)
    source_ref = Column(String(120), nullable=False, default="user_input")
    status = Column(String(16), nullable=False, default="active")  # "active" | "forgotten"
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "mission_id": self.mission_id,
            "category": self.category,
            "content": self.content,
            "source_ref": self.source_ref,
            "status": self.status,
            "created_at": format_utc_datetime(self.created_at),
            "backend": "openjiuwen-memory-sync" if os.environ.get("JIUWEN_MEMORY_URL") else "local-scoped-store",
        }


async def list_memories(db: AsyncSession, user_id: int, mission_id: str, *, include_forgotten: bool = False) -> list[dict[str, Any]]:
    query = select(AgentMemoryItem).where(
        AgentMemoryItem.user_id == user_id,
        AgentMemoryItem.mission_id == mission_id,
    )
    if not include_forgotten:
        query = query.where(AgentMemoryItem.status == "active")
    rows = (await db.scalars(query.order_by(AgentMemoryItem.created_at.desc()))).all()
    return [row.to_dict() for row in rows]


async def add_memory(
    db: AsyncSession,
    *,
    user_id: int,
    mission_id: str,
    category: str,
    content: str,
    source_ref: str = "user_input",
) -> dict[str, Any]:
    item = AgentMemoryItem(
        id=uuid4().hex,
        user_id=user_id,
        mission_id=mission_id,
        category=category if category in {"correction", "weakness", "preference"} else "correction",
        content=content.strip()[:1000],
        source_ref=source_ref[:120],
        status="active",
    )
    db.add(item)
    await db.commit()
    await db.refresh(item)
    await _sync_remote_memory("upsert", user_id=user_id, mission_id=mission_id, item=item.to_dict())
    return item.to_dict()


async def forget_memory(db: AsyncSession, *, user_id: int, mission_id: str, memory_id: str) -> bool:
    item = await db.scalar(
        select(AgentMemoryItem).where(
            AgentMemoryItem.id == memory_id,
            AgentMemoryItem.user_id == user_id,
            AgentMemoryItem.mission_id == mission_id,
        )
    )
    if item is None:
        return False
    item.status = "forgotten"
    await db.commit()
    await _sync_remote_memory("forget", user_id=user_id, mission_id=mission_id, item={"id": memory_id})
    return True


async def _sync_remote_memory(op: str, *, user_id: int, mission_id: str, item: dict[str, Any]) -> None:
    """若部署了 openJiuwen Agent Memory 服务则异步镜像同步，失败不破坏本地事实一致性。"""
    remote_url = os.environ.get("JIUWEN_MEMORY_URL", "").strip().rstrip("/")
    if not remote_url:
        return
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            await client.post(
                f"{remote_url}/v1/memory/{op}",
                json={"scope": f"u:{user_id}:m:{mission_id}", "item": item},
            )
    except httpx.HTTPError:
        pass
