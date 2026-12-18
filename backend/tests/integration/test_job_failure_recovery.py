"""后台作业以受控错误失败时必须留下失败结局：作业进入终态、留下面向用户的提示，任务恢复可编辑。"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import select
from test_preparation_api import client as client  # 复用“临时数据库 + 真实应用”的夹具
from test_preparation_api import prepared, upload

from proofpilot.core.db import db_manager
from proofpilot.core.jobs import BackgroundJobRecord
from proofpilot.domain import jobs
from proofpilot.domain.models import Record
from proofpilot.domain.repository_adapters.errors import RepositoryNotFoundError

pytestmark = pytest.mark.integration

REPOSITORY_URL = "https://github.com/some-owner/some-repo"


async def wait_for_job(mission_id: str) -> dict | None:
    """等这个任务的后台作业离开进行中状态；10 秒内没有结局就把它当前的状态原样返回。"""
    state = None
    for _ in range(100):
        async with db_manager.get_async_session_context() as db:
            job = await db.scalar(
                select(BackgroundJobRecord).where(BackgroundJobRecord.payload["mission_id"].as_string() == mission_id)
            )
            state = None if job is None else {"id": job.id, "status": job.status, "error": job.error}
        if state is not None and state["status"] not in {"pending", "running"}:
            break
        await asyncio.sleep(0.1)
    return state


async def test_a_controlled_failure_ends_the_job_and_frees_the_mission(client, monkeypatch):
    headers, mission_id, pack = await prepared(client, "job-failure-controlled")
    material_id = pack["materials"][0]["id"]

    async def not_found(url: str, claim: str) -> dict:
        raise RepositoryNotFoundError("GitHub上找不到该仓库或资源，请确认地址公开可访问")

    monkeypatch.setattr(jobs, "snapshot", not_found)
    commanded = await client.post(
        f"/api/proofpilot/missions/{mission_id}/commands",
        json={
            "request_id": uuid.uuid4().hex,
            "action": "repository",
            "payload": {"url": REPOSITORY_URL, "claim_ids": [material_id], "source_kind": "user_project"},
        },
        headers=headers,
    )
    assert commanded.status_code == 200, commanded.text

    job = await wait_for_job(mission_id)

    # 作业必须以失败收场，而不是永远停在“处理中”。
    assert job is not None and job["status"] == "failed", job
    async with db_manager.get_async_session_context() as db:
        notices = (
            await db.scalars(select(Record).where(Record.mission_id == mission_id, Record.kind == "notice"))
        ).all()
    assert [(row.data["job_id"], row.data["error_code"]) for row in notices] == [
        (job["id"], "proofpilot.repository.not_found")
    ]
    assert "找不到该仓库" in notices[0].data["text"]

    # 失败之后任务恢复可编辑。
    followup = await upload(client, headers, mission_id, "补充材料", "补充材料.txt", "project")
    assert followup.status_code == 200, followup.text
