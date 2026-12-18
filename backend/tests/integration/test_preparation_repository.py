"""读取公开仓库得到的代码位置，经真实 HTTP、真实后台作业和临时数据库验证后进入交接包。

只把访问代码托管平台的那一步换成固定结果，其余（命令校验、作业执行、结果入库、交接包投影）都走真实代码。
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import select
from test_preparation_api import client as client
from test_preparation_api import get_pack, prepared

from proofpilot.core.db import db_manager
from proofpilot.core.jobs import BackgroundJobRecord
from proofpilot.domain import jobs
from proofpilot.domain.repository_adapters.errors import RepositoryNotFoundError

pytestmark = pytest.mark.integration

REPOSITORY_URL = "https://github.com/some-owner/some-repo"
COMMIT = "0f3a" * 10
NOT_FOUND = "GitHub上找不到该仓库或资源，请确认地址公开可访问。原有记录仍保留，可稍后重试。"


def _snapshot(url: str, claim: str) -> dict:
    """固定版本的仓库快照：两处代码位置。"""
    files = (("src/retry.py", 3, 9, "retry"), ("src/orders.py", 41, 48, "create_order"))
    return {
        "url": url,
        "platform": "github.com",
        "repository": "some-owner/some-repo",
        "commit": COMMIT,
        "scanned_files": len(files),
        "candidate_files": len(files),
        "total_tree_files": len(files),
        "truncated": False,
        "retrieval_mode": "test",
        "query_tokens": 0,
        "evidence": [
            {
                "path": path,
                "commit": COMMIT,
                "line_start": start,
                "line_end": end,
                "url": f"{url}/blob/{COMMIT}/{path}#L{start}-L{end}",
                "symbol": symbol,
                "kind": "function",
                "excerpt": f"def {symbol}():\n    ...",
                "status": "candidate",
            }
            for path, start, end, symbol in files
        ],
        "claim_audit": {},
        "counterfactual_probes": [],
        "scope": "测试用的固定结果",
    }


async def command(client, headers, mission_id: str, action: str, payload: dict):
    return await client.post(
        f"/api/proofpilot/missions/{mission_id}/commands",
        json={"request_id": uuid.uuid4().hex, "action": action, "payload": payload},
        headers=headers,
    )


async def read_repository(client, headers, mission_id: str, material_ids: list[str], url: str = REPOSITORY_URL):
    return await command(
        client,
        headers,
        mission_id,
        "repository",
        {"url": url, "claim_ids": material_ids, "source_kind": "user_project"},
    )


async def settled(client, headers, mission_id: str) -> dict:
    """等后台读取结束并返回交接包；10 秒内不结束就原样返回，让断言暴露卡住的读取。"""
    pack = await get_pack(client, headers, mission_id)
    for _ in range(100):
        if all(read["status"] not in {"pending", "running"} for read in pack["repository_reads"]):
            return pack
        await asyncio.sleep(0.1)
        pack = await get_pack(client, headers, mission_id)
    return pack


async def test_code_locations_are_attached_to_the_project_material(client, monkeypatch):
    headers, mission_id, pack = await prepared(client, "prep-repo-read")
    project = await client.post(
        f"/api/preparation/{mission_id}/materials",
        params={"category": "project", "request_id": uuid.uuid4().hex},
        files={"file": ("项目说明.txt", "多智能体协同调度的设计与实现。".encode(), "text/plain")},
        headers=headers,
    )
    assert project.status_code == 200, project.text
    material_id = project.json()["materials"][1]["id"]
    assert (
        await client.post(
            f"/api/preparation/{mission_id}/materials/{material_id}/repo",
            json={"request_id": uuid.uuid4().hex, "url": REPOSITORY_URL},
            headers=headers,
        )
    ).status_code == 200

    gate = asyncio.Event()

    async def slow_snapshot(url: str, claim: str) -> dict:
        await gate.wait()
        return _snapshot(url, claim)

    monkeypatch.setattr(jobs, "snapshot", slow_snapshot)
    commanded = await read_repository(client, headers, mission_id, [material_id])
    assert commanded.status_code == 200, commanded.text

    # 读取进行中：交接包报出进行状态和对应的材料，这段时间里材料不能改。
    reading = await get_pack(client, headers, mission_id)
    for _ in range(100):
        if reading["repository_reads"] and reading["repository_reads"][0]["status"] == "running":
            break
        await asyncio.sleep(0.05)
        reading = await get_pack(client, headers, mission_id)
    assert [(read["status"], read["material_ids"]) for read in reading["repository_reads"]] == [
        ("running", [material_id])
    ]
    blocked = await client.post(
        f"/api/preparation/{mission_id}/materials",
        params={"category": "project", "request_id": uuid.uuid4().hex},
        files={"file": ("补充材料.txt", "改不动".encode(), "text/plain")},
        headers=headers,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "proofpilot.mission.busy"

    gate.set()
    done = await settled(client, headers, mission_id)

    (read,) = done["repository_reads"]
    assert read["status"] == "success" and read["repository"] == "some-owner/some-repo" and read["commit"] == COMMIT
    assert read["material_ids"] == [material_id] and read["evidence_count"] == 2
    # 代码位置带着固定版本、文件、行段和链接；来源未经用户确认，不能支撑能力结论。
    (material_view,) = [item for item in done["materials"] if item["id"] == material_id]
    assert [(item["path"], item["line_start"], item["line_end"]) for item in material_view["evidence"]] == [
        ("src/retry.py", 3, 9),
        ("src/orders.py", 41, 48),
    ]
    assert material_view["evidence_state"] == "code"
    assert material_view["repo_url"] == REPOSITORY_URL
    assert read["review_status"] == "draft" and read["supports_evidence"] is False

    confirmed = await command(client, headers, mission_id, "confirm_source", {"record_id": read["source_id"]})
    assert confirmed.status_code == 200, confirmed.text
    (reviewed,) = (await get_pack(client, headers, mission_id))["repository_reads"]
    assert reviewed["review_status"] == "reviewed" and reviewed["supports_evidence"] is True


async def test_a_failed_read_shows_the_controlled_message_and_the_material_stays_self_reported(client, monkeypatch):
    headers, mission_id, pack = await prepared(client, "prep-repo-failed")
    material_id = pack["materials"][0]["id"]

    async def not_found(url: str, claim: str) -> dict:
        raise RepositoryNotFoundError(NOT_FOUND)

    monkeypatch.setattr(jobs, "snapshot", not_found)
    commanded = await read_repository(client, headers, mission_id, [material_id])
    assert commanded.status_code == 200, commanded.text

    done = await settled(client, headers, mission_id)

    (read,) = done["repository_reads"]
    assert read["status"] == "failed" and "找不到该仓库" in read["message"]
    assert read["commit"] is None and read["source_id"] is None
    (material,) = done["materials"]
    assert material["evidence"] == [] and material["evidence_state"] == "self_only"


async def test_deleting_the_material_removes_its_code_locations_and_the_read(client, monkeypatch):
    """材料删除会沿引用链清掉它的代码位置与来源；没有对应材料的读取不再列出。"""
    headers, mission_id, pack = await prepared(client, "prep-repo-deleted")
    material_id = pack["materials"][0]["id"]

    async def instant(url: str, claim: str) -> dict:
        return _snapshot(url, claim)

    monkeypatch.setattr(jobs, "snapshot", instant)
    assert (await read_repository(client, headers, mission_id, [material_id])).status_code == 200
    done = await settled(client, headers, mission_id)
    (read,) = done["repository_reads"]
    assert read["evidence_count"] == 2

    removed = await command(client, headers, mission_id, "delete_record", {"record_id": material_id})
    assert removed.status_code == 200, removed.text

    gone = await get_pack(client, headers, mission_id)

    assert gone["materials"] == [] and gone["repository_reads"] == []


async def test_a_read_needs_a_public_repository_address_and_materials_of_this_mission(client, monkeypatch):
    headers, mission_id, pack = await prepared(client, "prep-repo-scope")
    called = []

    async def spy(url: str, claim: str) -> dict:
        called.append(url)
        return _snapshot(url, claim)

    monkeypatch.setattr(jobs, "snapshot", spy)
    material_id = pack["materials"][0]["id"]
    other_headers, other_mission, other_pack = await prepared(client, "prep-repo-other")
    foreign = other_pack["materials"][0]["id"]

    for url, target_ids, fragment in (
        ("http://github.com/some-owner/some-repo", [material_id], "公开仓库根地址"),
        (f"{REPOSITORY_URL}/tree/main/src", [material_id], "公开仓库根地址"),
        (REPOSITORY_URL, [], "claim_ids"),
        (REPOSITORY_URL, [foreign], "项目主张"),
    ):
        rejected = await read_repository(client, headers, mission_id, target_ids, url)

        assert rejected.status_code == 422, rejected.text
        assert fragment in rejected.json()["message"]

    # 被拒绝的请求没有派发任何后台作业。
    assert called == []
    assert (await get_pack(client, headers, mission_id))["repository_reads"] == []
    async with db_manager.get_async_session_context() as db:
        jobs_of_mission = await db.scalar(
            select(BackgroundJobRecord.id).where(BackgroundJobRecord.payload["mission_id"].as_string() == mission_id)
        )
    assert jobs_of_mission is None
