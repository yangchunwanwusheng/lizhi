"""ProofPilot 2.0 独立轻量后端端到端集成测试（零 Docker、SQLite + 本地隔离沙盒）。"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core import auth
from proofpilot.core.auth import create_access_token, hash_password
from proofpilot.core.config import get_settings
from proofpilot.core.db import User, db_manager
from proofpilot.domain.models import Mission, Record


@pytest.mark.asyncio
@pytest.mark.parametrize("was_admin", [False, True])
async def test_shared_demo_identity_retired_without_removing_history(tmp_path, was_admin):
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'upgrade.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with db_manager.get_async_session_context() as db:
            previous = User(username="demo", password_hash=hash_password("fixture-password"), is_admin=was_admin)
            db.add(previous)
            await db.commit()
            previous_id = previous.id
            previous_token = create_access_token(previous)
            mission = Mission(user_id=previous_id, title="旧版训练", role="agent-app-dev")
            db.add(mission)
            await db.flush()
            record = Record(mission_id=mission.id, kind="event", data={"message": "旧版训练记录"})
            db.add(record)
            await db.commit()
            mission_id, record_id = mission.id, record.id
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            credentials = {"username": "demo", "password": "fixture-password"}
            assert (await client.post("/api/auth/register", json=credentials)).status_code == 409
            assert (await client.post("/api/auth/login", json=credentials)).status_code == 401
            assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {previous_token}"})).status_code == 401
            visitor = (await client.post("/api/auth/demo")).json()["user"]
            assert visitor["id"] != previous_id and visitor["is_admin"] is False
        async with db_manager.get_async_session_context() as db:
            assert (await db.get(User, previous_id)).username == "demo"
            assert (await db.get(Mission, mission_id)).user_id == previous_id
            assert (await db.get(Record, record_id)).data == {"message": "旧版训练记录"}
    finally:
        await db_manager.close()


@pytest.mark.asyncio
async def test_a_clock_that_slips_back_a_few_seconds_does_not_sign_people_out(tmp_path, monkeypatch):
    """容器和虚拟机的时钟会往回跳几秒：刚签发的令牌照样能用。差得太远的、真过期的仍然不认。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'clock.db').as_posix()}")
    await db_manager.create_tables()
    real = auth.utc_now
    try:
        async with db_manager.get_async_session_context() as db:
            user = await auth.create_guest(db)

        def signed(seconds):
            monkeypatch.setattr(auth, "utc_now", lambda: real() + timedelta(seconds=seconds))
            return {"Authorization": f"Bearer {create_access_token(user)}"}

        lifetime = get_settings().jwt_expire_hours * 3600
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            seen = {name: (await client.get("/api/auth/me", headers=signed(shift))).status_code
                    for name, shift in (("现在", 0), ("快6秒", 6), ("快10分钟", 600), ("过期1分钟", -lifetime - 60))}
        assert seen == {"现在": 200, "快6秒": 200, "快10分钟": 401, "过期1分钟": 401}
    finally:
        await db_manager.close()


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
        assert demo.json()["user"]["is_admin"] is False
        second_guest = (await client.post("/api/auth/demo")).json()
        assert second_guest["user"]["id"] != demo.json()["user"]["id"]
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
