"""从主线迁移的归档撤权与学习卡访问测试。使用独立PostgreSQL schema和当前登录入口。"""

import asyncio
import os
import socket
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
import uvicorn
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from proofpilot.api.main import create_app
from proofpilot.core.db import Base, get_db
from proofpilot.core.jobs import BackgroundJobRecord
from proofpilot.domain.models import Record

pytestmark = pytest.mark.integration
BASE = {"title": "面试准备", "jd": "", "interview_date": "", "daily_minutes": 30, "mode": "training"}


@asynccontextmanager
async def _isolated_app(url):
    schema = f"lizhi_review_{uuid4().hex}"
    postgres = url.startswith("postgresql+asyncpg:")
    options = {"server_settings": {"search_path": schema}} if postgres else {}
    engine = create_async_engine(url, connect_args=options)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            if postgres:
                await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            await conn.run_sync(Base.metadata.create_all)

        async def sessions():
            async with factory() as session:
                yield session

        app = create_app()
        app.dependency_overrides[get_db] = sessions
        yield app, factory
    finally:
        try:
            if postgres:
                async with engine.begin() as conn:
                    await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        finally:
            await engine.dispose()


def _postgres_url():
    url = os.getenv("WORKBENCH_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("需要专用PostgreSQL测试数据库")
    assert url.startswith("postgresql+asyncpg:")
    return url


@asynccontextmanager
async def _archive_client():
    async with _isolated_app(_postgres_url()) as (app, factory):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/") as client:
            login = await client.post("auth/demo")
            login.raise_for_status()
            client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
            yield client, factory


@pytest.fixture(params=["sqlite", "postgresql"])
async def learning_client(request, tmp_path):
    url = (
        _postgres_url()
        if request.param == "postgresql"
        else f"sqlite+aiosqlite:///{(tmp_path / 'cards.db').as_posix()}"
    )
    async with _isolated_app(url) as (app, _), _tcp_client(app) as client:
        yield client


@asynccontextmanager
async def _tcp_client(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if serving.done():
                        serving.result()
                    await asyncio.sleep(0.01)
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{listener.getsockname()[1]}", trust_env=False, timeout=30
            ) as client:
                yield client
        finally:
            server.should_exit = True
            await serving


async def test_ordinary_journey(learning_client):
    client = learning_client
    secret, other_secret = uuid4().hex, uuid4().hex
    assert (
        await client.post("/api/auth/register", json={"username": "fixture", "password": secret})
    ).status_code == 201
    response = await client.post("/api/auth/login", json={"username": "fixture", "password": secret})
    assert response.status_code == 200
    client.headers["Authorization"] = "Bearer " + response.json()["access_token"]
    response = await client.post(
        "/api/proofpilot/missions",
        json={
            "title": "基础题验证",
            "role_id": "agent-app-dev",
            "daily_minutes": 120,
            "experience": "我在项目中使用工具调用实现查询，并测试了错误处理和权限校验。",
        },
    )
    assert response.status_code == 201, response.text
    mission = response.json()
    path = "/api/proofpilot/missions/" + mission["id"]

    async def command(action, payload):
        result = await client.post(
            path + "/commands", json={"action": action, "payload": payload, "request_id": uuid4().hex}
        )
        assert result.status_code == 200, result.text
        return result.json()

    material = next(r for r in mission["records"] if r["kind"] == "material")
    mission = await command("confirm_material", {"record_id": material["id"], "text": material["data"]["text"]})
    assert any(a.get("track") == "foundational" for a in mission["plan"]["actions"] + mission["plan"]["alternatives"])
    mission = await command("interview", {"track": "foundational"})
    question = next(r for r in mission["records"] if r["kind"] == "question")
    card_path = path + "/questions/" + question["id"] + "/learning-card"
    assert (await client.get(card_path)).status_code == 404
    assert (await client.get("/api/proofpilot/learning/cards/" + question["data"]["skill_id"])).status_code == 404
    await command("answer", {"question_id": question["id"], "text": "先校验权限，再调用工具并检查返回结果。"})
    fresh = await client.get(path)
    assert fresh.status_code == 200
    assert any(r["kind"] == "answer" and r["data"]["question_id"] == question["id"] for r in fresh.json()["records"])
    card = await client.get(card_path)
    assert card.status_code == 200 and card.json()["skill_id"] == question["data"]["skill_id"]
    assert card.json()["sources"] and card.json()["attribution"]
    other_mission = await client.post(
        "/api/proofpilot/missions", json={"title": "第二个任务", "role_id": "agent-app-dev", "daily_minutes": 120}
    )
    assert other_mission.status_code == 201
    other_path = "/api/proofpilot/missions/" + other_mission.json()["id"]
    assert (await client.get(other_path + "/questions/" + question["id"] + "/learning-card")).status_code == 404
    # 通过正式设置接口切换模式，核对同一作答的反馈锁。
    values = {"title": mission["title"], "role": mission["role"], "role_id": "agent-app-dev", "daily_minutes": 120}
    changed = await client.put(path, json={**values, "mode": "practice"})
    assert changed.status_code == 200, changed.text
    assert (await client.get(card_path)).status_code == 404
    changed = await client.put(path, json={**values, "mode": "training"})
    assert changed.status_code == 200, changed.text
    assert (await client.get(card_path)).status_code == 200
    assert (
        await client.post("/api/auth/register", json={"username": "other", "password": other_secret})
    ).status_code == 201
    other = await client.post("/api/auth/login", json={"username": "other", "password": other_secret})
    assert other.status_code == 200
    client.headers["Authorization"] = "Bearer " + other.json()["access_token"]
    assert (await client.get(path)).status_code == 404
    assert (await client.get(card_path)).status_code == 404
    del client.headers["Authorization"]
    assert (await client.get(path)).status_code == 401


async def test_archive_explicit_revocation_preserves_independent_records_and_report():
    """旧删除命令是显式撤权，旧回执重放不扩大删除范围。"""
    async with _archive_client() as (client, factory):
        mid = (await client.post("/proofpilot/missions", json={**BASE, "role": "Python 后端"})).json()["id"]
        path = f"/proofpilot/missions/{mid}"
        async with factory() as session:
            session.add_all(
                [
                    Record(
                        id="revoke-material",
                        mission_id=mid,
                        kind="material",
                        data={"name": "撤回材料", "text": "撤回材料正文", "confirmed": True},
                    ),
                    Record(
                        id="keep-material",
                        mission_id=mid,
                        kind="material",
                        data={"name": "保留材料", "text": "独立材料正文", "confirmed": True},
                    ),
                    Record(
                        id="keep-source", mission_id=mid, kind="source", data={"url": "https://example.com/independent"}
                    ),
                    Record(
                        id="revoke-source", mission_id=mid, kind="source", data={"url": "https://example.com/revoked"}
                    ),
                    Record(
                        id="unrelated-action", mission_id=mid, kind="action", data={"action": "repository", "input": {}}
                    ),
                    Record(
                        id="related-question",
                        mission_id=mid,
                        kind="question",
                        data={"question": "关联问题", "mode": "training", "context_ids": ["revoke-material"]},
                    ),
                    Record(
                        id="related-answer",
                        mission_id=mid,
                        kind="answer",
                        data={"question_id": "related-question", "text": "关联回答", "mode": "training"},
                    ),
                ]
            )
            await session.commit()

        async def command(request_id, action, payload):
            return await client.post(
                path + "/commands", json={"request_id": request_id, "action": action, "payload": payload}
            )

        assert (await command("archive-001", "archive", {})).status_code == 200
        assert (
            await command(
                "edit-archive-1", "confirm_material", {"record_id": "keep-material", "text": "不应修改的材料文字"}
            )
        ).status_code == 409
        before = await client.get(path + "/report")
        assert "撤回材料正文" in before.text and "关联回答" in before.text
        assert (await command("revoke-old-1", "delete_record", {"record_id": "revoke-material"})).status_code == 200
        assert (await command("revoke-old-1", "delete_record", {"record_id": "revoke-material"})).status_code == 200
        assert (await command("revoke-old-1", "delete_record", {"record_id": "keep-material"})).status_code == 409
        after = await client.get(path + "/report")
        assert after.status_code == 200
        assert "撤回材料正文" not in after.text and "关联回答" not in after.text
        assert "独立材料正文" in after.text and "example.com/independent" in after.text
        async with factory() as session:
            ids = set((await session.scalars(select(Record.id).where(Record.mission_id == mid))).all())
            assert {"keep-material", "keep-source"} <= ids
            assert not {"revoke-material", "related-question", "related-answer", "unrelated-action"} & ids
        assert (await command("revoke-source-1", "delete_record", {"record_id": "revoke-source"})).status_code == 200
        final = await client.get(path + "/report")
        assert "example.com/revoked" not in final.text
        assert "独立材料正文" in final.text and "example.com/independent" in final.text
        assert (await client.delete(path)).status_code == 204


async def test_revocation_keeps_job_and_notice_but_clears_retry_action():
    """真实作业及失败提示仍可读，但对应操作输入不再存在。"""
    async with _archive_client() as (client, factory):
        mid = (await client.post("/proofpilot/missions", json={**BASE, "role": "Python 后端"})).json()["id"]
        path = f"/proofpilot/missions/{mid}"
        async with factory() as session:
            session.add_all(
                [
                    Record(
                        id="source-to-revoke",
                        mission_id=mid,
                        kind="material",
                        data={"name": "材料", "text": "待撤回内容", "confirmed": True},
                    ),
                    Record(
                        id="job-action",
                        mission_id=mid,
                        kind="action",
                        data={"job_id": "failed-job", "action": "assess", "input": {"target_id": "q1"}},
                    ),
                    Record(
                        id="job-notice",
                        mission_id=mid,
                        kind="notice",
                        data={"job_id": "failed-job", "text": "操作未完成，可重试。"},
                    ),
                    BackgroundJobRecord(
                        id="failed-job",
                        name="评估",
                        type="proofpilot_action",
                        status="failed",
                        payload={"mission_id": mid},
                        error="failure",
                    ),
                ]
            )
            await session.commit()
        before = (await client.get(path)).json()
        assert any(r["id"] == "job-action" for r in before["records"])
        response = await client.post(
            path + "/commands",
            json={
                "request_id": "revoke-job-1",
                "action": "delete_record",
                "payload": {"record_id": "source-to-revoke"},
            },
        )
        assert response.status_code == 200
        after = (await client.get(path)).json()
        assert [(j["id"], j["status"]) for j in after["jobs"]] == [("failed-job", "failed")]
        assert any(r["id"] == "job-notice" for r in after["records"])
        assert not any(r["kind"] == "action" for r in after["records"])
        async with factory() as session:
            job = await session.get(BackgroundJobRecord, "failed-job")
            assert job is not None and job.status == "failed"
            assert await session.get(Record, "job-action") is None
            assert await session.get(Record, "job-notice") is not None


async def test_archive_does_not_add_material_parse_failure():
    """归档后解析失败不会写入可见材料失败记录。"""
    async with _archive_client() as (client, factory):
        mid = (await client.post("/proofpilot/missions", json={**BASE, "role": "Python 后端"})).json()["id"]
        path = f"/proofpilot/missions/{mid}"
        assert (
            await client.post(
                path + "/commands", json={"request_id": "archive-002", "action": "archive", "payload": {}}
            )
        ).status_code == 200
        response = await client.post(path + "/materials", files={"file": ("bad.exe", b"MZ test")})
        assert response.status_code == 422
        async with factory() as session:
            rows = (
                await session.scalars(
                    select(Record).where(Record.mission_id == mid, Record.kind == "material_parse_failure")
                )
            ).all()
            assert rows == []


async def test_active_parse_failure_remains_visible():
    """活跃任务仍保留原有解析失败审计。"""
    async with _archive_client() as (client, factory):
        mid = (await client.post("/proofpilot/missions", json={**BASE, "role": "Python 后端"})).json()["id"]
        path = f"/proofpilot/missions/{mid}"
        response = await client.post(path + "/materials", files={"file": ("bad.exe", b"MZ test")})
        assert response.status_code == 422
        async with factory() as session:
            rows = (
                await session.scalars(
                    select(Record).where(Record.mission_id == mid, Record.kind == "material_parse_failure")
                )
            ).all()
            assert len(rows) == 1 and rows[0].data["code"] == "unsupported"


@pytest.mark.parametrize("first_action", ["archive", "delete_record"])
async def test_archive_and_revocation_serialize_in_both_orders(first_action, monkeypatch):
    """两条真实命令竞争任务锁，任一先后顺序均保留用户撤权。"""
    from proofpilot.domain import commands

    original_owned = commands.owned
    acquired = asyncio.Event()
    release = asyncio.Event()

    async def controlled_owned(*args, **kwargs):
        mission = await original_owned(*args, **kwargs)
        if asyncio.current_task().get_name() == "first-command":
            acquired.set()
            await release.wait()
        return mission

    monkeypatch.setattr(commands, "owned", controlled_owned)
    async with _archive_client() as (client, factory):
        mid = (await client.post("/proofpilot/missions", json={**BASE, "role": "Python 后端"})).json()["id"]
        async with factory() as session:
            session.add(
                Record(
                    id="race-material",
                    mission_id=mid,
                    kind="material",
                    data={"name": "材料", "text": "待撤回正文", "confirmed": True},
                )
            )
            await session.commit()
        url = f"/proofpilot/missions/{mid}/commands"
        payloads = {
            "archive": {"request_id": "race-archive-1", "action": "archive", "payload": {}},
            "delete_record": {
                "request_id": "race-revoke-1",
                "action": "delete_record",
                "payload": {"record_id": "race-material"},
            },
        }
        second_action = "delete_record" if first_action == "archive" else "archive"
        first = asyncio.create_task(client.post(url, json=payloads[first_action]), name="first-command")
        await asyncio.wait_for(acquired.wait(), timeout=10)
        second = asyncio.create_task(client.post(url, json=payloads[second_action]))
        await asyncio.sleep(0.1)
        assert not second.done()
        release.set()
        responses = await asyncio.gather(first, second)
        assert [response.status_code for response in responses] == [200, 200]
        report = await client.get(f"/proofpilot/missions/{mid}/report")
        assert report.json()["status"] == "archived"
        assert "待撤回正文" not in report.text
