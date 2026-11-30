import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain.models import Record


@pytest.mark.asyncio
async def test_ungraded_answers_and_legacy_scores_across_reads(tmp_path, monkeypatch):
    for key in (
        "BASE_URL",
        "LLM_BASE_URL",
        "API_URL",
        "API_KEY",
        "SILICONFLOW_API_KEY",
        "LLM_API_KEY",
        "MODEL",
        "LLM_MODEL",
    ):
        monkeypatch.setenv(key, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'feedback.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            login = await client.post(
                "/api/auth/register", json={"username": "feedback-reader", "password": "test-only-feedback-case"}
            )
            assert login.status_code == 201
            client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            mission = await client.post(
                "/api/proofpilot/missions",
                json={
                    "title": "能力反馈回读",
                    "role_id": "agent-app-dev",
                    "daily_minutes": 30,
                },
            )
            mid = mission.json()["id"]
            scan = (
                await client.post(
                    "/api/studio/quickscan",
                    json={
                        "mission_id": mid,
                        "demo_preset": "demo-agent-platform",
                        "resume_text": "核对事务提交与队列入队。",
                    },
                )
            ).json()
            probe = scan["counterfactual_probes"][0]
            route = "/api/studio/counterfactual/evaluate"
            payload = {
                "mission_id": mid,
                "scan_id": scan["scan_id"],
                "probe_index": 0,
                "probe_id": probe["probe_id"],
                "unified_diff": probe["unified_diff"],
                "question": probe["question"],
                "answer": "如果消息先发出，而订单事务随后回滚，下游会收到找不到订单的任务。",
            }
            state_route = f"/api/studio/state/{mid}"
            tracks_before = (await client.get(state_route)).json()["bora"]["skill_tracks"]
            premature = await client.post(route, json={**payload, "question": "尚未展示的预测题目？"})
            assert premature.status_code == 409
            first = await client.post(route, json=payload)
            assert first.status_code == 200, first.text
            result = first.json()
            assert result["verdict"] == "ungraded"
            prompt = result["verify_prompt"]
            assert set(prompt) == {"question", "choices"} and len(prompt["choices"]) == 4
            free = await client.post(
                route,
                json={
                    **payload,
                    "question": prompt["question"],
                    "answer": "我需要再确认消费者何时读取。",
                    "history": [{"question": payload["question"], "answer": payload["answer"]}],
                },
            )
            assert free.status_code == 200 and free.json()["verdict"] == "ungraded"
            card = (await client.get("/api/studio/reference-cards")).json()["cards"][0]
            ref = await client.post(
                "/api/studio/reference/evaluate",
                json={
                    "mission_id": mid,
                    "card_id": card["id"],
                    "question": "要如何验证这种设计？",
                    "answer": "先比较重复请求的结果。",
                },
            )
            assert ref.status_code == 200 and ref.json()["verdict"] == "ungraded"
            old = {
                "probe_id": "previous-probe",
                "verdict": "supported",
                "usage": {"mode": "offline_deterministic"},
                "question": "旧版本的问题？",
                "answer": "保留的旧回答",
                "summary": "旧匹配判分3/3",
                "followup_question": "旧追问？",
            }
            async with db_manager.get_async_session_context() as db:
                row = Record(mission_id=mid, kind="counterfactual_turn", data=old)
                db.add(row)
                await db.commit()
                row_id = row.id
            state = (await client.get(state_route)).json()
            assert state["bora"]["skill_tracks"] == tracks_before
            assert state["counterfactual_turns"][-1]["verdict"] == "ungraded"
            assert state["counterfactual_turns"][-1]["followup_question"] == "旧追问？"
            report = (await client.get(f"/api/studio/report/{mid}")).json()
            assert "旧匹配判分3/3" not in report["markdown"]
            assert "保留的旧回答" in report["markdown"]
            assert report["reference_evals"][-1]["verdict"] == "ungraded"
            async with db_manager.get_async_session_context() as db:
                assert (await db.get(Record, row_id)).data == old
    finally:
        await db_manager.close()
