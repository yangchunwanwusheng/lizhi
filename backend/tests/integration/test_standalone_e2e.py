"""ProofPilot 2.0 独立轻量后端端到端集成测试（零 Docker、SQLite + 本地隔离沙盒）。"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager


@pytest.mark.asyncio
async def test_standalone_full_flow_auth_mission_sandbox_and_isolation(tmp_path):
    db_file = (tmp_path / "e2e.db").as_posix()
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{db_file}")
    await db_manager.create_tables()

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. 健康检查
        health = await client.get("/api/system/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # 2. 匿名拒绝
        assert (await client.get("/api/proofpilot/missions")).status_code == 401

        # 3. 零门槛体验登录 & 第二个独立用户注册
        demo = await client.post("/api/auth/demo")
        assert demo.status_code == 200
        h1 = {"Authorization": f"Bearer {demo.json()['access_token']}"}

        user2 = await client.post("/api/auth/register", json={"username": "alice_dev", "password": "password123"})
        assert user2.status_code == 201
        h2 = {"Authorization": f"Bearer {user2.json()['access_token']}"}

        # 4. 读取岗位目录并创建 Agent 应用开发任务
        roles = await client.get("/api/proofpilot/roles", headers=h1)
        assert roles.status_code == 200
        assert any(r["role_id"] == "agent-app-dev" for r in roles.json()["roles"])

        created = await client.post(
            "/api/proofpilot/missions",
            headers=h1,
            json={
                "title": "Agent 应用开发冲刺",
                "role_id": "agent-app-dev",
                "jd": "负责 Tool Calling、RAG 检索过滤与幂等作业恢复",
                "daily_minutes": 45,
                "mode": "training",
            },
        )
        assert created.status_code == 201
        mission_id = created.json()["id"]

        # 5. 跨用户 404 隔离验证
        assert (await client.get(f"/api/proofpilot/missions/{mission_id}", headers=h2)).status_code == 404
        assert (await client.get(f"/api/studio/report/{mission_id}", headers=h2)).status_code == 404
        scan = {"resume_text": "核对任务中的项目主张", "mission_id": mission_id}
        assert (await client.post("/api/studio/quickscan", headers=h2, json=scan)).status_code == 404

        # 6. 运行真实 Python 工程沙盒题（零 Docker 本地子进程隔离执行！）
        good_code = (
            "def process_deliveries(records):\n"
            "    seen = {}\n"
            "    out = []\n"
            "    effects = []\n"
            "    for mission_id, request_id, fingerprint in records:\n"
            "        key = (mission_id, request_id)\n"
            "        if key not in seen:\n"
            "            seen[key] = fingerprint\n"
            "            out = out + ['accept']\n"
            "            effects = effects + [[mission_id, request_id, fingerprint]]\n"
            "        elif seen[key] == fingerprint:\n"
            "            out = out + ['replay']\n"
            "        else:\n"
            "            out = out + ['conflict']\n"
            "    return [out, effects]\n"
        )
        run_resp = await client.post(
            f"/api/proofpilot/missions/{mission_id}/commands",
            headers=h1,
            json={
                "request_id": "req-py-sandbox-0001",
                "action": "submit",
                "payload": {
                    "task_id": "agent-python-idempotent-deliveries",
                    "source": good_code,
                },
            },
        )
        assert run_resp.status_code == 200

        # 轮询直到异步作业完成
        detail = None
        for _ in range(40):
            await asyncio.sleep(0.15)
            d = await client.get(f"/api/proofpilot/missions/{mission_id}", headers=h1)
            assert d.status_code == 200
            detail = d.json()
            attempts = [r for r in detail["records"] if r["kind"] == "attempt"]
            if attempts:
                break
        assert detail is not None
        attempts = [r for r in detail["records"] if r["kind"] == "attempt"]
        assert len(attempts) == 1
        assert attempts[0]["data"]["passed"] is True
        assert attempts[0]["data"]["execution"] == "completed"

        # 7. 读取结构化报告
        rep = await client.get(f"/api/proofpilot/missions/{mission_id}/report", headers=h1)
        assert rep.status_code == 200
        assert "report" in rep.json()

    await db_manager.close()
