"""旧记忆镜像的无正文回执。只有用户操作才发请求，不从镜像读回训练材料。"""

import asyncio
import hashlib
import os
from datetime import timedelta
from uuid import uuid4

import httpx
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base
from proofpilot.core.errors import StateConflictError

TIMEOUT_SECONDS = 5


class MirrorReceipt(Base):
    """仅为设置了镜像的条目建回执。投递删除后仍可按账号检查未完成清理。"""

    __tablename__ = "proofpilot_memory_mirrors"

    memory_id = Column(String(32), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), nullable=False, index=True)
    destination = Column(String(64), nullable=False)
    operation = Column(String(8), nullable=False)
    attempt_id = Column(String(32), nullable=False, default=lambda: uuid4().hex)
    status = Column(String(16), nullable=False, default="pending")
    reason = Column(String(32), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    def public_status(self):
        """HTTP受理不表示远端已完成存储或物理清除。"""
        return {
            "operation": self.operation,
            "status": self.status,
            "reason": self.reason,
            "updated_at": format_utc_datetime(self.updated_at),
        }


def new_receipt(user_id, mission_id, memory_id):
    """在外部请求前固化目的地，不保存地址、令牌或用户输入。"""
    url = _destination()
    if not url:
        return None
    return MirrorReceipt(
        user_id=user_id,
        mission_id=mission_id,
        memory_id=memory_id,
        destination=hashlib.sha256(url.encode()).hexdigest(),
        operation="upsert",
    )


async def cleanup_status(db: AsyncSession, user_id: int, mission_id: str | None = None):
    """用户只能查看自己的清理回执，包括已删除投递的待办。"""
    query = select(MirrorReceipt).where(MirrorReceipt.user_id == user_id, MirrorReceipt.operation == "forget")
    if mission_id is not None:
        query = query.where(MirrorReceipt.mission_id == mission_id)
    rows = await db.scalars(query.order_by(MirrorReceipt.updated_at.desc()))
    return [{"id": row.memory_id, "mission_id": row.mission_id, **row.public_status()} for row in rows]


async def mark_mission_cleanup(db: AsyncSession, user_id: int, mission_id: str) -> int:
    """与投递级联删除同事务撤销所有镜像写入回执；由本人决定是否逐条请求远端清理。"""
    scope = (MirrorReceipt.user_id == user_id, MirrorReceipt.mission_id == mission_id)
    await db.execute(
        update(MirrorReceipt)
        .where(*scope, MirrorReceipt.operation == "upsert")
        .values(operation="forget", status="unconfirmed", reason="mission_removed", attempt_id=uuid4().hex)
    )
    return await db.scalar(
        select(func.count()).select_from(MirrorReceipt).where(*scope, MirrorReceipt.status != "accepted")
    )


async def request_cleanup(db: AsyncSession, user_id: int, memory_id: str, *, mission_id: str | None = None):
    """首次遗忘与本地清除同时提交。显式重试仅限当前账号已经遗忘的条目。"""
    scope = [MirrorReceipt.user_id == user_id, MirrorReceipt.memory_id == memory_id]
    if mission_id is not None:
        scope.append(MirrorReceipt.mission_id == mission_id)
        eligible = MirrorReceipt.operation == "upsert"
    else:
        scope.append(MirrorReceipt.operation == "forget")
        # 崩溃中断的请求在一次完整超时窗口后可以由本人重新发起。
        eligible = (MirrorReceipt.status == "unconfirmed") | (
            (MirrorReceipt.status == "pending")
            & (MirrorReceipt.updated_at < utc_now() - timedelta(seconds=TIMEOUT_SECONDS))
        )
    attempt = await db.scalar(
        update(MirrorReceipt)
        .where(*scope, eligible)
        .values(operation="forget", status="pending", reason=None, attempt_id=uuid4().hex)
        .returning(MirrorReceipt)
    )
    if attempt is None:
        prior = await db.scalar(select(MirrorReceipt).where(*scope))
        await db.commit()
        return prior.public_status() if prior else None
    await db.commit()
    return await deliver(db, attempt, {"id": memory_id})


async def deliver(db: AsyncSession, receipt: MirrorReceipt, item: dict):
    """只核验当前尝试的HTTP结果。迟到的写入不能复活本地原话或冒充最后一次清理。"""
    reason = await _sync_remote_memory(receipt, item)
    scope = (MirrorReceipt.memory_id == receipt.memory_id, MirrorReceipt.user_id == receipt.user_id)
    current = await db.scalar(
        update(MirrorReceipt)
        .where(*scope, MirrorReceipt.attempt_id == receipt.attempt_id)
        .values(status="unconfirmed" if reason else "accepted", reason=reason)
        .returning(MirrorReceipt)
        .execution_options(populate_existing=True)
    )
    if current is not None:
        await db.commit()
        return current.public_status()
    if receipt.operation == "upsert":
        # 遗忘在写请求返回前发生，远端处理顺序未知，即使收到过清理受理也应再次核对。
        await db.execute(
            update(MirrorReceipt)
            .where(*scope, MirrorReceipt.operation == "forget")
            .values(status="unconfirmed", reason="late_write", attempt_id=uuid4().hex)
        )
    await db.commit()
    raise StateConflictError("记忆已更新，请查看当前清理状态。")


def _destination():
    """目的地只来自部署配置。"""
    return os.environ.get("JIUWEN_MEMORY_URL", "").strip().rstrip("/")


async def _sync_remote_memory(receipt, item):
    """保留旧部署的HTTP桥接协议。只记录受控故障类型，不保存响应正文。"""
    url = _destination()
    if not url:
        return "disabled"
    if hashlib.sha256(url.encode()).hexdigest() != receipt.destination:
        return "destination_changed"
    try:
        async with (
            asyncio.timeout(TIMEOUT_SECONDS),
            httpx.AsyncClient(timeout=TIMEOUT_SECONDS, trust_env=False) as client,
        ):
            response = await client.post(
                f"{url}/v1/memory/{receipt.operation}",
                json={"scope": f"u:{receipt.user_id}:m:{receipt.mission_id}", "item": item},
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return f"http_{exc.response.status_code}"
    except (TimeoutError, httpx.TimeoutException):
        return "timeout"
    except (httpx.InvalidURL, httpx.UnsupportedProtocol):
        return "invalid_url"
    except httpx.RequestError:
        return "network"
    return None
