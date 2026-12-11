"""同场实战往返。可用 PP_TEST_CHALLENGE_DB 指向独立的测试 PostgreSQL。"""

import asyncio
import os

import httpx
import pytest
from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


@pytest.mark.asyncio
async def test_challenge_is_tied_to_original_turn_and_completed_once(tmp_path, monkeypatch):
    await db_manager.close()
    url = os.environ.get("PP_TEST_CHALLENGE_DB") or f"sqlite+aiosqlite:///{(tmp_path / 'handoff.db').as_posix()}"
    db_manager.initialize(url)
    await db_manager.create_tables()

    async def review(**_):
        return {"verdict": "insufficient", "gaps": ["需要核对顺序"], "followup_question": "哪条记录能验证？"}

    monkeypatch.delenv("JIUWEN_URL", raising=False)
    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", review)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            login = await client.post("/api/auth/demo")
            client.headers["Authorization"] = "Bearer " + login.json()["access_token"]

            async def post(path, **payload):
                response = await client.post(path, json=payload)
                assert response.is_success, response.text
                return response.json()

            mission = await post(
                "/api/proofpilot/missions", title="实战回场", role_id="agent-app-dev", daily_minutes=30
            )
            mid = mission["id"]
            session_path = f"/api/studio/interview-session/{mid}"
            state_path = f"/api/studio/state/{mid}"
            scan_body = {
                "mission_id": mid,
                "demo_preset": "demo-agent-platform",
                "resume_text": "核对提交和入队先后顺序。",
            }
            scan = await post("/api/studio/quickscan", **scan_body)
            idx, probe = next(
                (i, p) for i, p in enumerate(scan["counterfactual_probes"]) if p["mutation_type"] == "order_swap"
            )
            session = await post(session_path, operation="start", expected_revision=0, duration_minutes=30)
            ice = session_path + "/" + session["session_id"] + "/ice"
            assert (await client.get(ice)).json()["iceServers"] == []
            monkeypatch.setenv("INTERVIEW_TURN_URL", "turn:relay.example.invalid:3478")
            monkeypatch.setenv("INTERVIEW_TURN_SECRET", "synthetic-local-test-secret")
            relay = (await client.get(ice)).json()["iceServers"][0]
            assert relay["username"].endswith(":" + session["session_id"]) and len(relay["credential"]) == 28
            assert "synthetic-local-test-secret" not in str(relay)
            assert (await client.get(ice, headers={"Authorization": ""})).status_code == 401
            monkeypatch.delenv("INTERVIEW_TURN_URL")
            monkeypatch.delenv("INTERVIEW_TURN_SECRET")
            answer = dict(
                mission_id=mid,
                session_id=session["session_id"],
                scan_id=scan["scan_id"],
                probe_index=idx,
                probe_id=probe["probe_id"],
                unified_diff=probe["unified_diff"],
                question=probe["question"],
                answer="我需要看运行结果。",
            )
            playback = {"first_signal_ms": 1100, "first_ack_ms": 1400, "first_text_ms": 1400,
                        "end_ms": 1810, "outcome": "words"}
            invalid = {**answer, "voice_playbacks": [{**playback, "end_ms": 10}]}
            assert (await client.post("/api/studio/counterfactual/evaluate", json=invalid)).status_code == 422
            first = await post("/api/studio/counterfactual/evaluate", **answer, interaction_mode="voice",
                               voice_playbacks=[playback])
            opening = dict(turn_id=first["turn_id"], expected_revision=2)
            pending = await post(session_path + "/challenge", **opening)
            challenge = pending["challenge"]
            assert pending["status"] == "paused"
            assert (await client.post(session_path + "/challenge", json=opening)).status_code == 409
            assert (await client.post("/api/studio/counterfactual/evaluate", json=answer)).status_code == 409
            await post("/api/studio/quickscan", **scan_body)
            assert (await client.get(state_path)).json()["scan_result"]["scan_id"] == scan["scan_id"]
            attempt = dict(
                lab_id=challenge["lab_id"],
                mission_id=mid,
                source="def process_deliveries(records):\n    return [[], []]",
                challenge_id=challenge["id"],
            )
            assert (
                await client.post("/api/studio/labs/run", json={**attempt, "challenge_id": "0" * 32})
            ).status_code == 409
            await post("/api/studio/labs/run", **attempt, complete_challenge=False, hinted=True)
            trial = (await client.get(state_path)).json()
            assert trial["interview_session"]["status"] == "paused" and trial["lab_attempts"] == []
            responses = await asyncio.gather(*(client.post("/api/studio/labs/run", json=attempt) for _ in range(2)))
            assert all(response.status_code in {200, 409} for response in responses)
            actual = next(response.json() for response in responses if response.status_code == 200)
            assert actual["execution"] == "completed" and not actual["passed"]
            replay = await post("/api/studio/labs/run", **attempt)
            assert replay["tests"] == actual["tests"]
            assert (
                await client.post("/api/studio/labs/run", json={**attempt, "source": attempt["source"] + "\n"})
            ).status_code == 409
            restored = (await client.get(state_path)).json()
            result = restored["counterfactual_turns"][-1]
            assert len(restored["lab_attempts"]) == 1 and result["challenge_receipt"]["hinted"]
            assert result["challenge_receipt"]["trial_count"] == 1
            assert (
                restored["interview_session"]["session_id"] == session["session_id"]
                and restored["interview_session"]["status"] == "running"
            )
            assert restored["scan_result"]["scan_id"] == scan["scan_id"]
            assert "1/5" in result["followup_question"]
            await post(
                "/api/studio/counterfactual/evaluate",
                **{
                    **answer,
                    "question": result["followup_question"],
                    "history": [{"question": answer["question"], "answer": answer["answer"]}],
                    "answer": "输入非空时我仍然返回了空列表。",
                },
            )
            timeline = (await client.get(state_path)).json()["interview_timelines"]
            assert [s["session_id"] for s in timeline] == [session["session_id"]]
            answer_event, entered, returned, followup = timeline[0]["events"]
            assert answer_event["voice_playbacks"] == [playback]
            assert "voice_playbacks" not in followup
            assert [e["stage"] for e in timeline[0]["events"]] == [
                "answer", "practice_opened", "practice_returned", "return_followup"
            ]
            assert entered["challenge_id"] == returned["challenge_id"] == challenge["id"]
            assert followup["receipt_id"] == returned["receipt_id"] and returned["hinted"]
            assert followup["previous_turn_id"] == answer_event["turn_id"] == first["turn_id"]
            report = (await client.get(f"/api/studio/report/{mid}")).json()
            assert report["interview_timelines"] == timeline and "回场追问" in report["markdown"]
    finally:
        await db_manager.close()
