"""检查口答选题、同范围实战和回场之间的身份关联。"""

from types import SimpleNamespace

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager
from proofpilot.domain import source_practice


@pytest.mark.asyncio
async def test_boundary_is_reconstructed_before_execution_and_does_not_overwrite_examples(tmp_path, monkeypatch):
    """仅替代模型输出，其他步骤走真实路由和沙盒。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'boundary.db').as_posix()}")
    await db_manager.create_tables()
    monkeypatch.setattr(studio, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))

    async def assess(body, probe, prior, *_args, **_kwargs):
        result = dict(
            verdict="supported",
            gaps=[],
            next_action="advance",
            retained_quote=body.answer,
            rule_expression="x // 3",
            rule_summary="输入整除三",
            assessment_snapshot=probe["assessment_snapshot"],
        )
        if prior is None:
            source_practice.offer_rule_check(result, probe, body.answer)
        else:
            result.update(route_basis="verify_boundary", next_action="challenge")
            source_practice.apply_plan(result, probe, prior["pending_case"])
            result["followup_question"] = result["next_step"]
        return result

    monkeypatch.setattr(studio, "assess_turn", assess)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            client.headers["Authorization"] = "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]

            async def post(url, **payload):
                r = await client.post(url, json=payload)
                assert r.is_success, r.text
                return r.json()

            mid = (await post("/api/proofpilot/missions", title="边界测试", role_id="agent-app-dev", daily_minutes=30))[
                "id"
            ]
            src = "def pages(n):\n    return (n + 2) // 3"
            scan = await post(
                "/api/studio/quickscan",
                mission_id=mid,
                resume_text="assert pages(3) == 1",
                source_file={"name": "size.py", "text": src},
            )
            probe = scan["counterfactual_probes"][0]
            session_path = f"/api/studio/interview-session/{mid}"
            clock = await post(session_path, operation="start", duration_minutes=30, expected_revision=0)
            url = "/api/studio/counterfactual/evaluate"
            common = dict(
                mission_id=mid,
                session_id=clock["session_id"],
                scan_id=scan["scan_id"],
                probe_index=0,
                probe_id=probe["probe_id"],
                unified_diff=src,
            )
            first = dict(question=probe["question"], answer="输入整除三")
            turn = await post(url, **common, **first)
            assert turn["rule_offer"]["input"] == 4
            second = dict(
                **common,
                history=[first],
                question=turn["followup_question"],
                answer="我认为这里就是一。",
                contrast_prediction="1",
                contrast_mode="adaptive",
                contrast_input=3,
                rule_response="confirm",
            )
            assert (await client.post(url, json={**second, "rule_response": "correct"})).status_code == 409
            assert (await client.post(url, json={**second, "contrast_prediction": None})).status_code == 409
            decision = await post(url, **second)
            assert "new_input_check" not in decision
            assert (await client.post(url, json=second)).status_code == 409
            assert decision["case_decision"]["input"] == 4 and decision["next_action"] == "challenge"
            assert decision["assessment_snapshot"] != probe["assessment_snapshot"]
            opening = await post(session_path + "/challenge", turn_id=decision["turn_id"], expected_revision=3)
            challenge = opening["challenge"]
            assert challenge["origin"] == "interviewer" and challenge["project_lab"]["test_count"] == 1
            payload = dict(
                mission_id=mid,
                challenge_id=challenge["id"],
                lab_id=challenge["lab_id"],
                source=src,
                tests=[{"input": [3], "expected": 1}],
            )
            trial = await post("/api/studio/labs/run", **payload, complete_challenge=False)
            assert trial["tests"][0]["actual_preview"] == "2"
            run = await post("/api/studio/labs/run", **payload)
            assert not run["passed"]
            replay = await post("/api/studio/labs/run", **payload)
            receipt = replay["challenge_receipt"]
            assert receipt["run_snapshot"] == decision["assessment_snapshot"]
            assert receipt["focused_case"]["input"] == 4
            assert receipt["trial_count"] == 1 and "pages(4)" in receipt["question"]
            assert (
                await client.post("/api/studio/labs/run", json={**payload, "source": src + "\n"})
            ).status_code == 409
    finally:
        await db_manager.close()
