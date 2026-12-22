"""真实API和独立数据库连接验证取证名额。模型边界使用本地替身。"""
import asyncio
import os
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue
from proofpilot.domain.answer_preparation import PreparedAnswers
from proofpilot.domain.models import Mission, Record


@pytest_asyncio.fixture(params=["sqlite", "postgresql"])
async def bounded_client(request, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_EVIDENCE_SELECTION", "1")
    monkeypatch.setenv("STUDIO_INTERACTION_POLICY", "host-v4")
    monkeypatch.setenv("JIUWEN_URL", "")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "")
    monkeypatch.delenv("PROOFPILOT_REVOCATION_JOURNAL", raising=False)
    await db_manager.close()
    if request.param == "postgresql":
        url = os.environ.get("TEST_TAKEOVER_POSTGRES_URL")
        if not url:
            pytest.skip("需要本轮独立PostgreSQL")
        if not url.startswith("postgresql+asyncpg://bench:") or "@127.0.0.1:" not in url or not url.endswith("/takeover"):
            raise ValueError("只允许本轮回环takeover测试库")
    else:
        url = f"sqlite+aiosqlite:///{(tmp_path / 'limits.db').as_posix()}"
    db_manager.initialize(url)
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as c:
            login = (await c.post("/api/auth/demo")).json()
            c.headers["Authorization"] = "Bearer " + login["access_token"]
            m = await c.post("/api/proofpilot/missions",
                             json={"title": "合成额度", "role_id": "agent-app-dev", "daily_minutes": 30})
            assert m.status_code == 201
            mid = m.json()["id"]
            d = await c.put(f"/api/studio/dossiers/{mid}", json={
                "role": "应用开发", "jd": "核对结果", "projects": [
                    {"id": "p1", "name": "订单台", "contribution": "我负责页面状态展示。"}]})
            assert d.status_code == 200
            start = await c.post(f"/api/studio/interview-session/{mid}", json={
                "operation": "start", "duration_minutes": 15, "expected_revision": 0,
                "plan": {"profile": {"role": "应用开发", "jd": "核对结果"}, "dossier_id": d.json()["id"],
                         "live": {"kind": "challenge", "practice": "oral"}, "evidence_mode": "bounded",
                         "minutes": 15, "stages": [{"id": "resume", "minutes": 15, "project_index": 0}]}})
            assert start.status_code == 200, start.text
            yield c, mid, start.json()
    finally:
        await db_manager.close()


def payload(clock, text="我先核对页面状态。"):
    return {"session_id": clock["session_id"], "expected_revision": clock["revision"],
            "client_submission_id": uuid4().hex, "interaction_mode": "text", "answer": text}


async def selections(mid):
    async with db_manager.get_async_session_context() as db:
        return (await db.scalars(select(Record).filter_by(mission_id=mid, kind="evidence_selection"))).all()


@pytest.mark.asyncio
async def test_failed_selection_spends_slot_and_never_refunds(bounded_client, monkeypatch):
    c, mid, clock = bounded_client
    reservations = []

    async def failing(mission, plan, stage, turns, question, body, timing, exercises):
        reservations.append(await timing["reserve_selection"]())
        raise HTTPException(502 if reservations[-1] else 409, "合成取证失败")

    monkeypatch.setattr(interview_dialogue, "respond", failing)
    path = f"/api/studio/interview-session/{mid}"
    for expected in (502, 502, 409):
        r = await c.post(path + "/answer", json=payload(clock))
        assert r.status_code == expected, r.text
        # 同一版本的失败不释放名额。通过真实控制推进版本后再尝试。
        if expected != 409:
            control = await c.post(path + "/control", json={
                "session_id": clock["session_id"], "expected_revision": clock["revision"],
                "client_submission_id": uuid4().hex, "action": "clarify_goal"})
            assert control.status_code == 200, control.text
            state = (await c.get(f"/api/studio/state/{mid}")).json()
            clock["revision"] = state["interview_session"]["revision"]
    assert reservations == [True, True, False]
    assert len(await selections(mid)) == 2


@pytest.mark.asyncio
async def test_independent_connections_reserve_once_for_same_revision(bounded_client, monkeypatch):
    _, mid, clock = bounded_client
    entered, release = asyncio.Event(), asyncio.Event()
    reservations = []

    async def controlled(mission, plan, stage, turns, question, body, timing, exercises):
        granted = await timing["reserve_selection"]()
        reservations.append(granted)
        if not granted:
            raise HTTPException(409, "合成重复请求")
        entered.set()
        await release.wait()
        return {"answer": body.answer, "question": question, "followup_question": "再核对哪个状态？",
                "next_action": "clarify", "decision": {"intent": "ask",
                "context_summary": {"mode": "delegated"}}}

    monkeypatch.setattr(interview_dialogue, "respond", controlled)

    async def worker():
        async with db_manager.get_async_session_context() as db:
            mission = await db.get(Mission, mid)
            body = studio.StageAnswer(**payload(clock))
            try:
                await studio._answer_stage(mission, body, db, PreparedAnswers())
                return 200
            except HTTPException as exc:
                return exc.status_code

    first = asyncio.create_task(worker())
    try:
        await asyncio.wait_for(entered.wait(), 5)
        second = await asyncio.wait_for(worker(), 5)
    finally:
        release.set()
    assert await asyncio.wait_for(first, 5) == 200
    assert second == 409 and reservations == [True, False]
    assert len(await selections(mid)) == 1


@pytest.mark.asyncio
async def test_source_change_during_selection_rejects_late_answer(bounded_client, monkeypatch):
    c, mid, clock = bounded_client
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed(mission, plan, stage, turns, question, body, timing, exercises):
        assert await timing["reserve_selection"]()
        entered.set()
        await release.wait()
        return {"answer": body.answer, "question": question, "followup_question": "核对结果？",
                "next_action": "clarify", "decision": {"intent": "ask"}}

    monkeypatch.setattr(interview_dialogue, "respond", delayed)
    path = f"/api/studio/interview-session/{mid}/answer"
    pending = asyncio.create_task(c.post(path, json=payload(clock)))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        # 新档案替代已绑定版本，迟到的结果必须被拒绝。
        saved = await c.put(f"/api/studio/dossiers/{mid}", json={
            "base_id": clock["agenda"]["plan"]["material"]["dossier_id"],
            "role": "应用开发", "jd": "核对结果", "projects": [
                {"id": "p1", "name": "订单台", "contribution": "我只负责页面提示。"}]})
        assert saved.status_code == 200, saved.text
    finally:
        release.set()
    r = await asyncio.wait_for(pending, 5)
    assert r.status_code == 409, r.text
    assert len(await selections(mid)) == 1
    state = (await c.get(f"/api/studio/state/{mid}")).json()
    assert not state["counterfactual_turns"]
