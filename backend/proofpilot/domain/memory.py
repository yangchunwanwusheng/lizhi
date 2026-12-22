"""openJiuwen Agent Memory 适配层：任务内学习上下文、用户纠偏与一键遗忘治理。

核心边界（严格遵守架构事实）：
- Agent Memory 仅承载用户确认的目标偏好、项目背景纠偏、薄弱点提示等“软学习上下文”；
- 客观成绩、独立复测曝光、预算账本永远由关系型数据库拥有，Memory 绝不可改写客观成绩；
- 支持按 mission/user 严格隔离、随时纠正覆盖、以及一键遗忘（立即从后续模型上下文剔除）；
- 本地表决定可见范围。配置了旧HTTP镜像时单独报告受理情况，不把远端当作事实来源。
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base
from proofpilot.domain import memory_mirror, revocations

UNTRACKED = {"status": "untracked", "reason": "no_receipt"}


class AgentMemoryItem(Base):
    """持久化的受控 Agent Memory 条目（支持纠偏、撤销与可观测溯源）。"""

    __tablename__ = "proofpilot_agent_memories"

    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(
        String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True
    )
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
            "content": self.content if self.status == "active" else "",
            "source_ref": self.source_ref if self.status == "active" else "",
            "status": self.status,
            "created_at": format_utc_datetime(self.created_at),
            "backend": "local-scoped-store",
        }


async def list_memories(
    db: AsyncSession, user_id: int, mission_id: str, *, include_forgotten: bool = False
) -> list[dict[str, Any]]:
    """只读当前用户在当前投递的本地条目，镜像状态不改变其可见性。"""
    mirror = memory_mirror.MirrorReceipt
    query = (
        select(AgentMemoryItem, mirror)
        .outerjoin(
            mirror,
            and_(mirror.memory_id == AgentMemoryItem.id, mirror.user_id == user_id, mirror.mission_id == mission_id),
        )
        .where(AgentMemoryItem.user_id == user_id, AgentMemoryItem.mission_id == mission_id)
    )
    if not include_forgotten:
        query = query.where(AgentMemoryItem.status == "active")
    rows = await db.execute(query.order_by(AgentMemoryItem.created_at.desc()))
    return [
        {**item.to_dict(), "remote_sync": receipt.public_status() if receipt else UNTRACKED} for item, receipt in rows
    ]


async def add_memory(
    db: AsyncSession,
    *,
    user_id: int,
    mission_id: str,
    category: str,
    content: str,
    source_ref: str = "user_input",
) -> dict[str, Any]:
    """在发起镜像请求之前提交原始条目与待处理回执。"""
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
    receipt = memory_mirror.new_receipt(user_id, mission_id, item.id)
    if receipt is not None:
        db.add(receipt)
    await db.commit()
    value = item.to_dict()
    status = await memory_mirror.deliver(db, receipt, value) if receipt else UNTRACKED
    return {**value, "remote_sync": status}


async def forget_memory(db: AsyncSession, *, user_id: int, mission_id: str, memory_id: str) -> dict | None:
    """先清除本地正文与来源，远端故障不撤销本地遗忘。"""
    forgotten = await db.scalar(
        update(AgentMemoryItem)
        .where(
            AgentMemoryItem.id == memory_id,
            AgentMemoryItem.user_id == user_id,
            AgentMemoryItem.mission_id == mission_id,
        )
        .values(status="forgotten", content="", source_ref="")
        .returning(AgentMemoryItem.id)
    )
    if forgotten is None:
        return None
    await revocations.remember("memory", user_id, mission_id, memory_id)
    status = await memory_mirror.request_cleanup(db, user_id, memory_id, mission_id=mission_id)
    return {"forgotten": True, "id": memory_id, "remote_sync": status or UNTRACKED}
