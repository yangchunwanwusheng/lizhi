"""Exercise the actual Studio session, workbench and reporting endpoints in order."""

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS


@pytest.mark.asyncio
async def test_finish_before_retest_preserves_first_observation(tmp_path, monkeypatch):
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'forecast.db').as_posix()}")
    await db_manager.create_tables()
    monkeypatch.delenv("JIUWEN_URL", raising=False)

    async def draft(**_):
        return {
            "verdict": "supported",
            "gaps": [],
            "followup_question": "你会如何验证？",
            "assessment_snapshot": probe["assessment_snapshot"],
        }

    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", draft)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            client.headers["Authorization"] = "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]

            async def post(path, **payload):
                response = await client.post(path, json=payload)
                assert response.is_success, response.text
                return response.json()

            async def report():
                response = await client.get(f"/api/studio/report/{mid}")
                assert response.is_success, response.text
                return response.json()

            mid = (await post("/api/proofpilot/missions", title="未来复测", role_id="agent-app-dev", daily_minutes=30))[
                "id"
            ]
            path = f"/api/studio/interview-session/{mid}"
            source = "def audit_eval_summary(attempts):\n    return {}"
            scan = await post(
                "/api/studio/quickscan",
                mission_id=mid,
                resume_text="评测样本核对",
                source_file={"name": "audit.py", "text": source},
            )
            probe = scan["counterfactual_probes"][0]
            started = await post(path, operation="start", expected_revision=0, duration_minutes=30)
            first = await post(
                "/api/studio/counterfactual/evaluate",
                mission_id=mid,
                session_id=started["session_id"],
                scan_id=scan["scan_id"],
                probe_index=0,
                probe_id=probe["probe_id"],
                unified_diff=source,
                question=probe["question"],
                answer="我预测全部通过。",
            )
            opened = await post(path + "/challenge", expected_revision=2, turn_id=first["turn_id"])
            run = await post(
                "/api/studio/labs/run",
                mission_id=mid,
                lab_id=probe["lab_id"],
                challenge_id=opened["challenge"]["id"],
                source=source,
            )
            assert not run["passed"] and run["execution"] == "completed"
            assert not (await report())["transfer_forecasts"]
            await post(path, operation="finish", expected_revision=4, transfer_forecasts=[{"probability": 0.99}])
            (pending,) = (await report())["transfer_forecasts"]
            assert pending["status"] == "pending" and "probability" not in pending and "brier" not in pending
            target = pending["lab_id"]
            assert target == "lab-py-eval-audit-retest-1"
            check = dict(mission_id=mid, lab_id=target, source=MINI_AGENT_LABS[target]["starter"])
            first_run = await post("/api/studio/labs/run", **check, forecast_event="other", task_digest="forged")
            assert first_run["execution"] == "completed" and not first_run["passed"]
            before = await report()
            (item,) = before["transfer_forecasts"]
            assert item["digest"] == pending["digest"] and item["probability"] == 0.4
            assert item["brier"] == 0.16 and item["status"] == "observed"
            assert item["evidence"][0]["turn_id"] == first["turn_id"]
            assert item["digest"] in before["markdown"]
            await post("/api/studio/labs/run", **check, hinted=True)
            assert (await report())["transfer_forecasts"] == [item]
    finally:
        await db_manager.close()
