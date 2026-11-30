from datetime import date, datetime, timedelta

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.datetime import SHANGHAI_TZ, UTC
from proofpilot.core.db import db_manager
from proofpilot.domain import budget
from proofpilot.domain.models import Record


@pytest.mark.asyncio
async def test_cockpit_uses_todays_ledger_and_direct_submissions(tmp_path, monkeypatch):
    day = date(2026, 12, 1)
    monkeypatch.setattr(budget.ledger, "local_day", lambda now=None: day)
    monkeypatch.setenv("PROOFPILOT_DAILY_EXECUTIONS", "2")
    monkeypatch.setenv("PROOFPILOT_DAILY_TOKEN_LIMIT", "1000")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'budget.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            login = await client.post("/api/auth/demo")
            client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            mission = await client.post("/api/proofpilot/missions", json={
                "title": "训练日预算", "role_id": "agent-app-dev", "daily_minutes": 30})
            mid = mission.json()["id"]
            boundary = datetime(2026, 12, 1, tzinfo=SHANGHAI_TZ).astimezone(UTC)
            training = {"task_id": "lab-py-rag-closure-train", "passed": True, "hinted": False,
                        "minutes": 8, "execution": "completed"}
            usage = {"mode": "llm_live", "usage_complete": True, "prompt_tokens": 52, "completion_tokens": 9}
            async with db_manager.get_async_session_context() as db:
                for kind, data, timestamp in [
                    ("attempt", training, boundary - timedelta(microseconds=1)),
                    ("attempt", training, boundary),
                    ("reference_eval", {"minutes": 4, "usage": usage}, boundary),
                    ("attempt", {**training, "mode": "training"}, boundary),
                ]:
                    db.add(Record(mission_id=mid, kind=kind, data=data, created_at=timestamp))
                await budget.charge(db, mid, account="minutes", amount=8, key="command")
                await budget.reserve(db, mid, account="minutes", amount=10, key="pending")
                await budget.charge(db, mid, account="executions", amount=1, key="command-exec")
                await budget.reserve(db, mid, account="tokens", amount=100, key="model")
                await db.commit()

            for route in ("bora", "state", "report"):
                response = await client.get(f"/api/studio/{route}/{mid}")
                assert response.status_code == 200, response.text
                data = response.json() if route == "bora" else response.json()["bora"]
                assert data["budget_remaining"] == {"minutes": 0, "executions": 0, "tokens": 839}
                assert data["selected"] is None and data["stop_code"] == "budget_exhausted"
            session = await client.post(f"/api/studio/interview-session/{mid}", json={
                "operation": "start", "duration_minutes": 180, "expected_revision": 0})
            assert session.status_code == 200
            assert session.json()["status"] == "running" and session.json()["duration_minutes"] == 180
            day += timedelta(days=1)
            fresh = (await client.get(f"/api/studio/state/{mid}")).json()
            assert fresh["bora"]["budget_remaining"] == {"minutes": 30, "executions": 2, "tokens": 1000}
            assert fresh["interview_session"]["status"] == "running"
    finally:
        await db_manager.close()
