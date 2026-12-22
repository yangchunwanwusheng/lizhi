"""投递内公开仓库准备。使用现有持久作业表，运行期间不占用业务事务。"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from urllib.parse import urlencode

import httpx
from datetime import UTC, timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, update

from proofpilot.core.datetime import utc_now
from proofpilot.core.db import db_manager
from proofpilot.core.jobs import BackgroundJobRecord as Job
from proofpilot.domain.evidence import repository_identity
from proofpilot.domain.repository_adapters.base import JsonClient
from proofpilot.domain.repository_adapters.errors import PlatformError
from proofpilot.domain.material_lineage import scan_sources
from proofpilot.domain.models import Record
from proofpilot.domain.repository import owned
from proofpilot.domain.workbench_repository import lock_mission_write

KIND = "studio_repository"
ACTIVE = ("pending", "running")
TIMEOUT = 45
logger = logging.getLogger(__name__)


def _scope(mid):
    """所有作业查询固定业务类型和投递。"""
    return select(Job).where(Job.type == KIND, Job.payload["mission_id"].as_string() == mid)


async def revoke_jobs(db, mid, removed=(), *, cancel_pending=True):
    """删除或撤回时不再排队读取，清除作业正文。迟到的执行结果仍须通过状态校验。"""
    for job in await db.scalars(_scope(mid).with_for_update()):
        if not (cancel_pending and job.status in ACTIVE or (job.result or {}).get("scan_id") in removed):
            continue
        job.cancel_requested, job.status, job.completed_at = 1, "cancelled", utc_now()
        job.payload = {k: v for k, v in job.payload.items() if k != "claim"}
        job.result, job.message = None, "材料已变化，本次读取已取消。"


def describe(job):
    """正文与个人声明不进入轮询响应。"""
    info = job.to_summary_dict()
    info["url"] = job.payload["url"]
    if job.status == "success" and job.result:
        info.update(job.result)
    return info


class RepositoryQueue:
    """同一用户最多两个仓库并行，文件由已有限流器继续按平台分配。"""

    def __init__(self):
        self.running = {}
        self.slots = {}
        self.total = asyncio.Semaphore(8)

    async def submit(self, db, mid, owner, urls, claim, key, build, *, material_ids=None):
        """逐仓登记，一次提交。相同批次与内容回读原记录。"""
        mission = await lock_mission_write(db, mid, owner)
        if mission.status == "archived":
            raise HTTPException(409, "已归档投递不能读取仓库。")
        unique = {}
        try:
            for url in urls:
                host, org, name = repository_identity(url)
                unique.setdefault((host, org, name), f"https://{host}/{org}/{name}")
        except ValueError:
            raise HTTPException(422, "请使用公开仓库的根地址。") from None
        batch = hashlib.sha256(f"{mid}:{key}".encode()).hexdigest()
        prior = list(await db.scalars(_scope(mid).where(Job.payload["batch"].as_string() == batch).order_by(Job.created_at)))
        sources = await scan_sources(db, mission, material_ids, claim)
        fingerprint = hashlib.sha256(repr((list(unique), claim, sources["material_ids"])).encode()).hexdigest()
        if prior:
            if any(j.payload["fingerprint"] != fingerprint for j in prior):
                raise HTTPException(409, "该请求已用于其他材料。")
            return [describe(j) for j in prior]
        active = await db.scalar(select(func.count()).select_from(_scope(mid).where(Job.status.in_(ACTIVE)).subquery()))
        if active + len(unique) > 8:
            raise HTTPException(429, "已有仓库正在准备，请完成或取消后再添加。")
        jobs = []
        for index, url in enumerate(unique.values()):
            job = Job(id=uuid4().hex, type=KIND, name=url.split("/")[-1], status="pending",
                      message="排队中", timeout_seconds=TIMEOUT,
                      dedupe_key=hashlib.sha256(f"{batch}:{index}".encode()).hexdigest(),
                      payload={"mission_id": mid, "owner": owner, "url": url, "claim": claim,
                               "batch": batch, "fingerprint": fingerprint, "scan_sources": sources,
                               "material_revision": mission.material_revision})
            db.add(job)
            jobs.append(job)
        await db.commit()
        for job in jobs:
            self._dispatch(job, build)
        return [describe(j) for j in jobs]

    def _dispatch(self, job, build):
        if job.id in self.running:
            return
        task = asyncio.create_task(self._execute(job.id, job.payload, build), name="repository-" + job.id[:8])
        self.running[job.id] = task
        task.add_done_callback(lambda finished: self._finished(job.id, finished))

    def _finished(self, key, task):
        self.running.pop(key, None)
        if not task.cancelled() and (error := task.exception()):
            logger.warning("repository_worker task=%s error=%s", key[:8], type(error).__name__)

    async def _execute(self, job_id, data, build):
        owner = data["owner"]
        sem, users = self.slots.get(owner, (asyncio.Semaphore(2), 0))
        self.slots[owner] = sem, users + 1
        worker = uuid4().hex
        try:
            async with sem, self.total:
                async with db_manager.get_async_session_context() as db:
                    now = utc_now()
                    acquired = await db.execute(update(Job).where(
                        Job.id == job_id, Job.type == KIND, Job.status == "pending", Job.cancel_requested == 0,
                    ).values(status="running", started_at=now, worker_id=worker, attempt_count=Job.attempt_count + 1,
                             lease_expires_at=now + timedelta(seconds=TIMEOUT + 5), message="核对提交、目录和相关文件"))
                    await db.commit()
                    if acquired.rowcount != 1:
                        return
                payload, message = None, ""
                try:
                    async with asyncio.timeout(TIMEOUT):
                        payload = await build(owner, data["url"], data["claim"])
                except TimeoutError:
                    message = "仓库读取超过45秒，可继续口述或重新读取。"
                except HTTPException as exc:
                    message = str(exc.detail)
                except Exception as exc:
                    logger.warning("repository_extract task=%s error=%s", job_id[:8], type(exc).__name__)
                    message = "未取得完整快照，可改用本机文件。"
                await _finish(job_id, worker, data, payload, message)
        finally:
            count = self.slots[owner][1] - 1
            if count:
                self.slots[owner] = sem, count
            else:
                self.slots.pop(owner, None)

    async def list(self, db, mid, owner, build):
        """恢复已登记但尚未派发的公开读取。租约失效不自动重新外呼。"""
        mission = await owned(db, mid, owner)
        if mission.status == "archived":
            return []
        jobs = list(await db.scalars(_scope(mid).order_by(Job.created_at.desc(), Job.id.desc()).limit(24)))
        expired = False
        for job in jobs:
            if job.status == "pending":
                self._dispatch(job, build)
            if job.status == "running" and job.lease_expires_at and job.lease_expires_at.replace(tzinfo=UTC) < utc_now():
                changed = await db.execute(update(Job).where(Job.id == job.id, Job.status == "running",
                                          Job.worker_id == job.worker_id).values(
                    status="failed", message="读取服务已中断，请重新读取。", completed_at=utc_now(),
                    payload={k: v for k, v in job.payload.items() if k != "claim"}))
                expired |= bool(changed.rowcount)
        if expired:
            await db.commit()
        return [describe(j) for j in jobs if j.status != "cancelled"]

    async def cancel(self, db, mid, owner, job_id):
        """先提交取消标记，再停止本实例的在途请求。完成结果须在档案里显式移除。"""
        await lock_mission_write(db, mid, owner)
        job = await db.scalar(_scope(mid).where(Job.id == job_id).with_for_update())
        if not job:
            raise HTTPException(404, "找不到这份材料。")
        if job.status == "success":
            raise HTTPException(409, "读取已完成。只有你确认的版本才会用于面试。")
        if job.status != "cancelled":
            job.cancel_requested = 1
            job.status = "cancelled"
            job.completed_at = utc_now()
            job.payload = {k: v for k, v in job.payload.items() if k != "claim"}
            await db.commit()
        if task := self.running.get(job_id):
            task.cancel()
        return describe(job)

    async def release(self):
        """停机先停止网络请求，未完成租约在读回时可见。"""
        tasks = list(self.running.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _finish(job_id, worker, data, payload, message):
    """持久化内容与成功回执同事务。丢失租约或撤权后不能发布。"""
    async with db_manager.get_async_session_context() as db:
        mission = await lock_mission_write(db, data["mission_id"], data["owner"])
        job = await db.scalar(_scope(mission.id).where(Job.id == job_id).with_for_update())
        if not job or job.worker_id != worker or job.status != "running" or job.cancel_requested:
            return
        job.completed_at = utc_now()
        job.payload = {k: v for k, v in job.payload.items() if k != "claim"}
        if (mission.status == "archived" or job.lease_expires_at.replace(tzinfo=UTC) < job.completed_at
                or data.get("material_revision", mission.material_revision) != mission.material_revision):
            job.status, job.message = "cancelled", "读取已失效。"
        elif payload is None:
            job.status, job.message = "failed", message
        else:
            scan_id = uuid4().hex
            db.add(Record(id=scan_id, kind="studio_scan", mission_id=mission.id,
                          data={**payload, "intake_job": job_id, "scan_sources": data.get("scan_sources", {})}))
            job.result = {"scan_id": scan_id, "commit": payload["commit"], "read_scope": payload["read_scope"]}
            job.status, job.message, job.progress = "success", "等你确认项目和版本", 100
        await db.commit()


async def candidates(name: str):
    """只将明确选择的公开项目名发送到GitHub，不读取用户资料，不代选同名候选。"""
    if not re.fullmatch(r"[\w.-]{2,70}", name) or re.search(r"(?i)sk-|token|password|\d{10}", name):
        raise HTTPException(422, "只填写不带链接、凭据或联系方式的公开项目名。")
    params = urlencode({"q": name + " in:name is:public", "per_page": 5})
    try:
        async with asyncio.timeout(8), httpx.AsyncClient(timeout=7, trust_env=False) as client:
            data = await JsonClient(client, "GitHub", None).get_json("https://api.github.com/search/repositories?" + params)
    except (PlatformError, TimeoutError) as exc:
        raise HTTPException(503, str(exc) if isinstance(exc, PlatformError) else "候选检索超时，请直接粘贴仓库根地址。") from None
    result = []
    items = data.get("items") if isinstance(data, dict) else None
    for entry in items[:5] if isinstance(items, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("full_name"), str):
            continue
        url = "https://github.com/" + entry["full_name"]
        try:
            _, owner, project = repository_identity(url)
        except ValueError:
            continue
        result.append({"url": url, "owner": owner, "name": project,
                       "language": str(entry.get("language") or "")[:50],
                       "description": str(entry.get("description") or "")[:220]})
    return result
