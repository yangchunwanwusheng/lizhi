"""用回环HTTP桥接服务验证记忆镜像，测试不会访问已配置的外部地址。"""

import asyncio
import os
import socket
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi import Response

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import memory_mirror
from proofpilot.domain.memory import AgentMemoryItem


@pytest.fixture(params=["sqlite", "postgresql"])
async def workspace(request, tmp_path, monkeypatch):
    """只用一次性账号和合成材料，SQL专用测试地址由运行者提供。"""
    database = f"sqlite+aiosqlite:///{(tmp_path / 'memory.db').as_posix()}"
    if request.param == "postgresql":
        database = os.getenv("PROOFPILOT_MEMORY_TEST_DATABASE")
        if not database:
            pytest.skip("未设置专用PostgreSQL测试库")
    await db_manager.close()
    db_manager.initialize(database)
    await db_manager.create_tables()
    await db_manager.create_tables()
    app = create_app()
    mirror = SimpleNamespace(calls=[], code=200, hold=False, entered=asyncio.Event(), release=asyncio.Event())

    @app.post("/v1/memory/{operation}")
    async def mirror_endpoint(operation: str, payload: dict):
        """模拟HTTP应答与乱序交付，不对镜像是否真正擦除作假设。"""
        mirror.calls.append((operation, payload))
        if operation == "upsert" and mirror.hold:
            mirror.entered.set()
            await mirror.release.wait()
        return Response(content="镜像内部错误不得透出", status_code=mirror.code)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", int(os.getenv("PROOFPILOT_MEMORY_TEST_PORT", "0"))))
        listener.listen()
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setenv("JIUWEN_MEMORY_URL", origin)
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if serving.done():
                        serving.result()
                    await asyncio.sleep(0.01)
            async with httpx.AsyncClient(base_url=origin + "/api/", trust_env=False, timeout=10) as client:
                await login(client)
                mission = await client.post("proofpilot/missions", json={"title": "合成案例", "role": "开发"})
                mission.raise_for_status()
                mid = mission.json()["id"]
                yield client, mirror, mid, f"studio/memory/{mid}"
        finally:
            mirror.release.set()
            server.should_exit = True
            await serving
            await db_manager.close()


async def login(client):
    """使用独立体验身份。"""
    token = (await client.post("auth/demo")).json()["access_token"]
    client.headers["Authorization"] = "Bearer " + token


async def add(client, url):
    """添加一条明确授权的旧版记忆。"""
    res = await client.post(url, json={"content": "仅负责回放脚本", "source_ref": "合成原话"})
    res.raise_for_status()
    return res.json()


async def test_local_only_never_backfills_untracked_data(workspace, monkeypatch):
    """旧数据无回执时，不能依据今天的配置确定历史镜像目的地。"""
    client, mirror, _, url = workspace
    with monkeypatch.context() as local:
        local.setenv("JIUWEN_MEMORY_URL", "")
        item = await add(client, url)
    assert item["backend"] == "local-scoped-store"
    assert item["remote_sync"]["status"] == "untracked"
    reply = (await client.delete(f"{url}/{item['id']}")).json()
    assert reply["forgotten"] and reply["remote_sync"]["status"] == "untracked"
    assert not mirror.calls
    assert (await client.get(url)).json() == {"memories": [], "remote_cleanup": []}


async def test_non_success_is_durable_forget_erases_body_and_retry_checks_scope(workspace, monkeypatch):
    """失败只保留类别，切换镜像地址与账号均不能重发。"""
    client, mirror, mid, url = workspace
    mirror.code = 403
    item = await add(client, url)
    key = item["id"]
    retry = f"studio/memory-cleanup/{key}/retry"
    assert item["remote_sync"]["reason"] == "http_403"
    assert item["remote_sync"]["status"] == "unconfirmed"
    assert (await client.get(url)).json()["memories"][0]["remote_sync"] == item["remote_sync"]
    assert (await client.post(retry)).status_code == 404
    assert len(mirror.calls) == 1
    assert mirror.calls[0][1]["scope"].endswith(":m:" + mid)
    mirror.code = 503
    res = await client.delete(f"{url}/{key}")
    assert res.json()["forgotten"] and res.json()["remote_sync"]["reason"] == "http_503"
    assert "镜像内部错误" not in res.text
    assert mirror.calls[1] == ("forget", {"scope": mirror.calls[0][1]["scope"], "item": {"id": key}})
    assert (await client.delete(f"{url}/{key}")).json() == res.json()
    async with db_manager.get_async_session_context() as db:
        row = await db.get(AgentMemoryItem, key)
        assert (row.status, row.content, row.source_ref) == ("forgotten", "", "")
    data = (await client.get(url)).json()
    assert data["memories"] == [] and data["remote_cleanup"][0]["reason"] == "http_503"
    assert "回放脚本" not in str(data)
    owner = client.headers["Authorization"]
    await login(client)
    assert (await client.post(retry)).status_code == 404
    assert (await client.get("studio/memory-cleanup")).json()["remote_cleanup"] == []
    assert (await client.get(url)).status_code == 404
    client.headers["Authorization"] = owner
    with monkeypatch.context() as moved:
        moved.setenv("JIUWEN_MEMORY_URL", str(client.base_url))
        assert (await client.post(retry)).json()["remote_sync"]["reason"] == "destination_changed"
        moved.setenv("JIUWEN_MEMORY_URL", "")
        assert (await client.post(retry)).json()["remote_sync"]["reason"] == "disabled"
    assert len(mirror.calls) == 2
    mirror.code = 202
    assert (await client.post(retry)).json()["remote_sync"]["status"] == "accepted"
    assert (await client.post(retry)).json()["remote_sync"]["status"] == "accepted"
    assert len(mirror.calls) == 3


async def test_mission_delete_marks_cleanup_without_sending_or_losing_receipt(workspace):
    """整投递删除只保留无正文待办，用户可在投递不存在时重试。"""
    client, mirror, mid, url = workspace
    key = (await add(client, url))["id"]
    removed = await client.delete(f"proofpilot/missions/{mid}")
    assert removed.status_code == 204 and removed.headers["X-Memory-Cleanup-Pending"] == "1"
    assert len(mirror.calls) == 1
    async with db_manager.get_async_session_context() as db:
        assert await db.get(AgentMemoryItem, key) is None
    pending = (await client.get("studio/memory-cleanup")).json()["remote_cleanup"]
    assert len(pending) == 1 and pending[0]["id"] == key and pending[0]["reason"] == "mission_removed"
    res = await client.post(f"studio/memory-cleanup/{key}/retry")
    assert res.json()["remote_sync"]["status"] == "accepted"
    assert mirror.calls[-1][1]["item"] == {"id": key}


async def test_late_write_cannot_restore_deleted_memory_or_report_old_cleanup_as_current(workspace):
    """写入在遗忘后才返回，标记待核对，旧提交不能再次交付正文。"""
    client, mirror, _, url = workspace
    mirror.hold = True
    pending = asyncio.create_task(client.post(url, json={"content": "已失效的旧内容"}))
    await asyncio.wait_for(mirror.entered.wait(), 4)
    key = mirror.calls[0][1]["item"]["id"]
    res = await client.delete(f"{url}/{key}")
    assert res.json()["remote_sync"]["status"] == "accepted"
    mirror.release.set()
    late = await pending
    assert late.status_code == 409 and "已失效" not in late.text
    data = (await client.get(url)).json()
    assert data["memories"] == [] and data["remote_cleanup"][0]["reason"] == "late_write"
    assert len(mirror.calls) == 2


async def test_timeout_is_visible_without_rolling_back_local_state(workspace, monkeypatch):
    """远端超时不会抹去本地选择，也不能标作已同步。"""
    client, mirror, _, url = workspace
    monkeypatch.setattr(memory_mirror, "TIMEOUT_SECONDS", 0.35)
    mirror.hold = True
    item = await add(client, url)
    mirror.release.set()
    assert item["remote_sync"]["reason"] == "timeout"
    assert (await client.get(url)).json()["memories"][0]["id"] == item["id"]
