"""通过实际Studio接口验证分流、恢复、时间预算和未作选择的回答。"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


@pytest.mark.parametrize(
    ("answer", "expected", "elapsed_minutes"),
    [
        ("原版无，改版有", "contrast_retry", 2),
        ("原版有，改版无", "locate_order", 2),
        ("原版无，改版无", "change_fault", 2),
        ("原版有，改版有", "change_fault", 2),
        ("我想先确认入队操作何时生效。", "clarify", 2),
        ("原版无，改版有", "finish_probe", 30),
    ],
)
async def test_session_routes_confirmed_answer_and_restores_question(
    tmp_path, monkeypatch, answer, expected, elapsed_minutes
):
    # 固定自由回答的语义初判，之后的预测、选择、持久化和回读走实际实现。
    async def initial_review(**kwargs):
        return {
            "verdict": "insufficient",
            "summary": "还需核对提交边界。",
            "gaps": [],
            "followup_question": "怎么验证？",
        }

    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", initial_review)
    now = [datetime(2026, 12, 10, 8, tzinfo=UTC)]
    monkeypatch.setattr(studio, "utc_now", lambda: now[0])
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'route.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            auth = (await client.post("/api/auth/demo")).json()
            client.headers["Authorization"] = f"Bearer {auth['access_token']}"
            mission = await client.post(
                "/api/proofpilot/missions", json={"title": "实战取证", "role_id": "agent-app-dev"}
            )
            mid = mission.json()["id"]
            scan = (
                await client.post(
                    "/api/studio/quickscan",
                    json={
                        "mission_id": mid,
                        "demo_preset": "demo-agent-platform",
                        "resume_text": "核对订单与队列的提交顺序。",
                    },
                )
            ).json()
            session = (
                await client.post(
                    f"/api/studio/interview-session/{mid}",
                    json={
                        "operation": "start",
                        "expected_revision": 0,
                        "duration_minutes": 30,
                    },
                )
            ).json()
            probe = scan["counterfactual_probes"][0]
            payload = {
                "mission_id": mid,
                "session_id": session["session_id"],
                "scan_id": scan["scan_id"],
                "probe_index": 0,
                "probe_id": probe["probe_id"],
                "unified_diff": probe["unified_diff"],
            }
            history = []

            async def submit(question, reply):
                response = await client.post(
                    "/api/studio/counterfactual/evaluate",
                    json={
                        **payload,
                        "question": question,
                        "answer": reply,
                        "history": history,
                    },
                )
                assert response.status_code == 200, response.text
                history.append({"question": question, "answer": reply})
                return response.json()

            first = await submit(probe["question"], "我会重试。")
            now[0] += timedelta(minutes=elapsed_minutes)
            second = await submit(first["verify_prompt"]["question"], answer)
            assert second["evidence_decision"]["action"] == expected
            assert "observation_receipt" not in second
            state = (await client.get(f"/api/studio/state/{mid}")).json()
            turn = state["counterfactual_turns"][-1]
            assert turn["evidence_decision"] == second["evidence_decision"]
            assert turn["followup_question"] == second["followup_question"]
            if expected == "finish_probe":
                assert turn["verdict"] == "prediction_correct"
                assert not turn.get("verify_prompt") and "重试一次" not in turn["followup_question"]
                return
            if expected == "clarify":
                assert turn["verdict"] == "ungraded" and not turn.get("verify_prompt")
                return
            question = turn["verify_prompt"]
            assert set(question) == {"question", "choices"}
            labels = {
                "contrast_retry": "甲1条，乙2条",
                "locate_order": "原版先执行commit",
                "change_fault": "原版有，改版无",
            }
            checked = await submit(question["question"], labels[expected])
            assert checked["verdict"] == "prediction_correct" and not checked.get("verify_prompt")
            if expected == "contrast_retry":
                assert "K1、K2" in checked["summary"]
                persisted = (await client.get(f"/api/studio/state/{mid}")).json()["counterfactual_turns"][-1]
                receipt = checked["observation_receipt"]
                assert receipt == persisted["observation_receipt"] and receipt["selected_condition"] == "lost_reply"
                assert [(r["stable_count"], r["fresh_count"]) for r in receipt["runs"]] == [(1, 1), (1, 1), (1, 2)]
    finally:
        await db_manager.close()
