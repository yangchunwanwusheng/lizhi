import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


@pytest.mark.asyncio
async def test_paced_interview_lifecycle_and_isolation(tmp_path, monkeypatch):
    """真实 HTTP 恢复计时与跨场对话，超时后短追问仍可作答。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'pacing.db').as_posix()}")
    await db_manager.create_tables()
    now = [datetime(2026, 11, 30, tzinfo=UTC)]
    monkeypatch.setattr(studio, "utc_now", lambda: now[0])

    async def evaluate(**kwargs):
        return {"verdict": "uncertain", "gaps": ["缺少验证"], "followup_question": "如何验证这一步？"}

    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", evaluate)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            login = await client.post("/api/auth/demo")
            client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            mission = (
                await client.post(
                    "/api/proofpilot/missions",
                    json={"title": "计时复测", "role_id": "agent-app-dev", "daily_minutes": 30},
                )
            ).json()
            mid = mission["id"]
            scan = (
                await client.post(
                    "/api/studio/quickscan",
                    json={
                        "mission_id": mid,
                        "demo_preset": "demo-agent-platform",
                        "resume_text": "检查项目的提交和任务处理。",
                    },
                )
            ).json()
            probe = scan["counterfactual_probes"][0]
            endpoint = f"/api/studio/interview-session/{mid}"

            async def operation(name, revision, duration=None):
                payload = {"operation": name, "expected_revision": revision}
                if duration is not None:
                    payload["duration_minutes"] = duration
                response = await client.post(endpoint, json=payload)
                assert response.status_code == 200, response.text
                return response.json()

            session = await operation("start", 0, 60)
            first_id = session["session_id"]
            assert session["duration_minutes"] == 60
            now[0] += timedelta(minutes=10)
            session = await operation("pause", session["revision"])
            assert session["elapsed_seconds"] == 600
            now[0] += timedelta(hours=2)
            state = (await client.get(f"/api/studio/state/{mid}")).json()
            assert state["interview_session"]["elapsed_seconds"] == 600
            assert state["mission"]["daily_minutes"] == 30
            session = await operation("resize", session["revision"], 180)
            session = await operation("resume", session["revision"])
            now[0] += timedelta(minutes=190)
            state = (await client.get(f"/api/studio/state/{mid}")).json()
            assert state["interview_session"]["status"] == "running"
            assert state["interview_session"]["pacing"]["kind"] == "close"
            payload = {
                "mission_id": mid,
                "session_id": first_id,
                "scan_id": scan["scan_id"],
                "probe_index": 0,
                "probe_id": probe["probe_id"],
                "unified_diff": probe["unified_diff"],
                "question": probe["question"],
                "answer": "先检查提交记录是否存在。",
            }
            response = await client.post("/api/studio/counterfactual/evaluate", json=payload)
            assert response.status_code == 200, response.text
            short = response.json()["followup_question"]
            response = await client.post(
                "/api/studio/counterfactual/evaluate",
                json={
                    **payload,
                    "question": short,
                    "answer": "检查记录与任务状态是否一致。",
                    "history": [{"question": payload["question"], "answer": payload["answer"]}],
                },
            )
            assert response.status_code == 200, response.text
            state = (await client.get(f"/api/studio/state/{mid}")).json()
            assert [t["session_id"] for t in state["counterfactual_turns"]] == [first_id, first_id]
            session = await operation("finish", state["interview_session"]["revision"])
            assert session["status"] == "finished"
            session = await operation("start", session["revision"], 300)
            assert session["duration_minutes"] == 300 and session["session_id"] != first_id
            response = await client.post(
                "/api/studio/counterfactual/evaluate", json={**payload, "session_id": session["session_id"]}
            )
            assert response.status_code == 200, response.text
            state = (await client.get(f"/api/studio/state/{mid}")).json()
            assert state["counterfactual_turns"][-1]["session_id"] == session["session_id"]
            evaluating, release = asyncio.Event(), asyncio.Event()

            async def delayed_evaluate(**kwargs):
                evaluating.set()
                await asyncio.wait_for(release.wait(), timeout=5)
                return {"verdict": "uncertain", "followup_question": "如何验证这一步？"}

            monkeypatch.setattr(studio, "evaluate_counterfactual_answer", delayed_evaluate)
            latest = state["counterfactual_turns"][-1]
            pending = asyncio.create_task(
                client.post(
                    "/api/studio/counterfactual/evaluate",
                    json={
                        **payload,
                        "session_id": session["session_id"],
                        "question": latest["followup_question"],
                        "history": [{"question": payload["question"], "answer": payload["answer"]}],
                    },
                )
            )
            await asyncio.wait_for(evaluating.wait(), timeout=5)
            await operation("finish", state["interview_session"]["revision"])
            release.set()
            response = await pending
            assert response.status_code == 409, response.text
    finally:
        await db_manager.close()
