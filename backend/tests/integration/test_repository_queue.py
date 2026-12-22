"""以临时数据库和实际HTTP入口核查准备任务、撤销、版本及投递范围。"""
import asyncio
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


@pytest_asyncio.fixture
async def client(tmp_path):
    """新建隔离库，关闭前排空本应用的抓取任务。"""
    await db_manager.close()
    db_manager.initialize("sqlite+aiosqlite:///" + (tmp_path / "reads.db").as_posix())
    await db_manager.create_tables()
    app = create_app()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/") as c:
            c.headers["Authorization"] = "Bearer " + (await c.post("auth/demo")).json()["access_token"]
            mid = (await c.post("proofpilot/missions", json={"title": "仓库验证", "role": "开发"})).json()["id"]
            yield c, mid
    finally:
        await app.state.repositories.release()
        await db_manager.close()


async def test_two_readers_cancel_replay_and_isolation(client, monkeypatch):
    """第三仓排队。取消一仓仍可读另一仓，快照只属于原用户。"""
    c, mid = client
    base = "studio/repositories/" + mid
    urls = ["https://github.com/test/" + name for name in ("one", "two", "three")]
    gate = asyncio.Event()
    started = []
    entered = asyncio.Event()

    async def read(owner, url, claim):
        started.append(url)
        if len(started) >= 2:
            entered.set()
        await gate.wait()
        return {"commit": "a"*40, "repository": url.split("/")[-1], "repo_url": url,
                "audits": [], "evidence_origin": "repository", "read_scope": {"scope": "已读取两个文件。"}}

    monkeypatch.setattr(studio, "_build_repository", read)
    body = {"request_id": uuid4().hex, "urls": urls + [urls[0]], "claim": "我负责前端结果确认"}
    jobs = (await c.post(base + "/prepare", json=body)).json()
    assert len(jobs) == 3
    await asyncio.wait_for(entered.wait(), 3)
    assert len(started) == 2
    same = (await c.post(base + "/prepare", json=body)).json()
    assert {j["id"] for j in jobs} == {j["id"] for j in same}
    assert (await c.post(base + "/prepare", json={**body, "claim": "不同岗位不同要求"})).status_code == 409
    assert (await c.post(base + "/" + jobs[0]["id"] + "/cancel")).json()["status"] == "cancelled"
    gate.set()
    for _ in range(100):
        result = (await c.get(base)).json()
        if all(j["status"] == "success" for j in result):
            break
        await asyncio.sleep(.025)
    assert len(result) == 2 and len(started) == 3
    assert {j["url"] for j in result} == set(urls[1:])
    chosen = result[0]
    assert (await c.get(base + "/snapshot/" + chosen["scan_id"])).json()["commit"] == "a"*40
    assert not (await c.get("studio/state/" + mid)).json()["scan_result"]
    profile = {"role": "开发", "projects": [{"id": "self", "name": "同名", "contribution": body["claim"],
                                          "repository_scan": chosen["scan_id"]}], "links": [chosen["url"]]}
    assert (await c.put("studio/dossiers/" + mid, json={**profile, "links": []})).status_code == 422
    assert (await c.put("studio/dossiers/" + mid, json=profile)).status_code == 200
    c.headers["Authorization"] = "Bearer " + (await c.post("auth/demo")).json()["access_token"]
    assert (await c.get(base)).status_code == 404
    assert (await c.get(base + "/snapshot/" + chosen["scan_id"])).status_code == 404
