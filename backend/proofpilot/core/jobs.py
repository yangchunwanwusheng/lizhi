"""独立持久化异步作业引擎：兼容 ProofPilot 领域事务、进度、取消与原子终态回调，零 Redis 依赖。"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy import CheckConstraint, Column, DateTime, Float, Index, Integer, String, Text, UniqueConstraint, select

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import JSON_VALUE, Base, db_manager
from proofpilot.domain.errors import parse_controlled_job_error_text

_logger = logging.getLogger(__name__)
_active_tasks: dict[str, asyncio.Task[Any]] = {}


class BackgroundJobRecord(Base):
    """持久后台作业事实表，供轮询、取消与幂等收口。"""

    __tablename__ = "background_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'running', 'success', 'failed', 'cancelled')", name="ck_background_jobs_status"),
        UniqueConstraint("type", "dedupe_key", name="uq_background_jobs_active_dedupe"),
        Index("ix_background_jobs_status_lease_expires", "status", "lease_expires_at"),
    )

    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    name = Column(String(255), nullable=False)
    type = Column(String(64), nullable=False, index=True)
    status = Column(String(32), nullable=False, default="pending", index=True)
    progress = Column(Float, nullable=False, default=0.0)
    message = Column(Text, nullable=False, default="")
    payload = Column(JSON_VALUE, nullable=True)
    result = Column(JSON_VALUE, nullable=True)
    error = Column(Text, nullable=True)
    cancel_requested = Column(Integer, nullable=False, default=0)
    handler_version = Column(Integer, nullable=False, default=1)
    dedupe_key = Column(String(64), nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    worker_id = Column(String(128), nullable=True)
    heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    timeout_seconds = Column(Float, nullable=False, default=300.0)
    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    def to_observation_dict(self, *, include_result: bool = True) -> dict[str, Any]:
        controlled = None if self.status == "cancelled" else parse_controlled_job_error_text(self.error)
        if self.status == "cancelled":
            error = "任务已取消"
        elif controlled is not None:
            error = controlled[1]
        else:
            error = "任务执行失败，请查看业务资源状态或日志"
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "status": self.status,
            "progress": self.progress,
            "message": error if self.error else self.message,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
            "started_at": format_utc_datetime(self.started_at),
            "completed_at": format_utc_datetime(self.completed_at),
            "error": error if self.error else None,
            "error_code": controlled[0] if controlled is not None and self.error else None,
            "cancel_requested": bool(self.cancel_requested),
        }
        if include_result:
            data["result"] = self.result if isinstance(self.result, dict) else None
        return data

    def to_summary_dict(self) -> dict[str, Any]:
        return self.to_observation_dict(include_result=False)


@dataclass
class JobExecutionContext:
    job_id: str
    payload: dict[str, Any]

    async def set_progress(self, progress: float, message: str) -> None:
        async with db_manager.get_async_session_context() as session:
            job = await session.scalar(select(BackgroundJobRecord).where(BackgroundJobRecord.id == self.job_id))
            if job and job.status == "running":
                job.progress = max(0.0, min(100.0, float(progress)))
                job.message = message
                job.heartbeat_at = utc_now()
                await session.commit()

    async def raise_if_cancelled(self) -> None:
        async with db_manager.get_async_session_context() as session:
            job = await session.scalar(select(BackgroundJobRecord).where(BackgroundJobRecord.id == self.job_id))
            if job is None or job.cancel_requested or job.status == "cancelled":
                raise asyncio.CancelledError("Job cancelled")


async def register_job_in_session(
    session,
    *,
    name: str,
    job_type: str,
    payload: dict[str, Any],
    payload_match: dict[str, Any] | None = None,
    timeout_seconds: float | None = None,
) -> tuple[BackgroundJobRecord, bool]:
    """在领域事务中登记作业意图；返回 (job, created)。"""
    timeout = 300.0 if timeout_seconds is None or not math.isfinite(timeout_seconds) else float(timeout_seconds)
    job = BackgroundJobRecord(
        id=uuid4().hex,
        name=name,
        type=job_type,
        status="pending",
        progress=0.0,
        message="已加入执行队列",
        payload=dict(payload),
        timeout_seconds=timeout,
    )
    session.add(job)
    await session.flush()
    return job, True


async def _execute_job(job_id: str) -> None:
    """运行单个持久化作业，并在独立事务中调用 ProofPilot finish/fail 钩子。"""
    from proofpilot.domain.jobs import fail_action, finish_action, run_action

    async with db_manager.get_async_session_context() as session:
        job = await session.scalar(select(BackgroundJobRecord).where(BackgroundJobRecord.id == job_id))
        if job is None or job.status != "pending":
            return
        if job.cancel_requested:
            job.status = "cancelled"
            job.completed_at = utc_now()
            await fail_action(session, job, "cancelled")
            await session.commit()
            return
        job.status = "running"
        job.started_at = utc_now()
        job.heartbeat_at = utc_now()
        job.attempt_count += 1
        payload = dict(job.payload or {})
        await session.commit()

    ctx = JobExecutionContext(job_id=job_id, payload=payload)
    try:
        result = await run_action(ctx)
        async with db_manager.get_async_session_context() as session:
            job = await session.scalar(select(BackgroundJobRecord).where(BackgroundJobRecord.id == job_id))
            if job is None:
                return
            await finish_action(session, job, result)
            job.status = "success"
            job.progress = 100.0
            job.message = "已完成"
            job.result = result
            job.completed_at = utc_now()
            await session.commit()
    except asyncio.CancelledError:
        async with db_manager.get_async_session_context() as session:
            job = await session.scalar(select(BackgroundJobRecord).where(BackgroundJobRecord.id == job_id))
            if job is not None and job.status not in {"success", "failed", "cancelled"}:
                job.status = "cancelled"
                job.error = "任务已取消"
                job.completed_at = utc_now()
                await fail_action(session, job, "cancelled")
                await session.commit()
    except Exception as exc:
        _logger.warning("Background job %s failed: %s", job_id, exc)
        # 领域错误带 message 属性，平台适配器的受控错误只带 code；统一按 str 取面向用户的文案，
        # 这里再出错会让作业永远停在“运行中”，任务随之无法编辑。
        err_text = f"[{exc.code}] {exc}" if getattr(exc, "code", None) else str(exc)
        async with db_manager.get_async_session_context() as session:
            job = await session.scalar(select(BackgroundJobRecord).where(BackgroundJobRecord.id == job_id))
            if job is not None and job.status not in {"success", "failed", "cancelled"}:
                job.status = "failed"
                job.error = err_text
                job.completed_at = utc_now()
                await fail_action(session, job, err_text)
                await session.commit()
    finally:
        _active_tasks.pop(job_id, None)


async def dispatch_job(job_id: str) -> None:
    """将已提交的作业投递到本地 asyncio 事件循环执行。"""
    if job_id in _active_tasks:
        return
    task = asyncio.create_task(_execute_job(job_id), name=f"pp-job-{job_id[:8]}")
    _active_tasks[job_id] = task


async def request_cancel_job(session, job_id: str) -> BackgroundJobRecord | None:
    """标记作业取消意图并向正在运行的 asyncio task 发出取消信号。"""
    job = await session.scalar(select(BackgroundJobRecord).where(BackgroundJobRecord.id == job_id))
    if job is None:
        return None
    if job.status in {"pending", "running"}:
        job.cancel_requested = 1
        if job.status == "pending":
            job.status = "cancelled"
            job.completed_at = utc_now()
        task = _active_tasks.get(job_id)
        if task and not task.done():
            task.cancel()
    return job


class BackgroundJobRepository:
    """兼容原有领域服务取消入口的轻量仓储。"""

    async def request_cancel(self, job_id: str) -> BackgroundJobRecord | None:
        async with db_manager.get_async_session_context() as session:
            job = await request_cancel_job(session, job_id)
            await session.commit()
            return job

