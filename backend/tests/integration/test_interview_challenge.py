"""同场实战往返。可用 PP_TEST_CHALLENGE_DB 指向独立的测试 PostgreSQL。"""

import asyncio
import os
from types import SimpleNamespace

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


def test_waiting_for_an_answer_is_not_a_failed_technical_observation():
    turn = SimpleNamespace(kind="counterfactual_turn", id="pending", data={
        "session_id": "s", "verdict": "insufficient", "probe_id": "example", "scan_id": "scan",
        "probe_index": 0, "answer_seconds": 30, "next_action": "wait", "gaps": ["尚未发言完毕"],
        "followup_question": "可以继续想。", "answer": "撤回刚才那句话，我再想想。",
    })
    assert studio._extract_observations_from_records([turn]) == ([], set())
    shown, = studio._interview_turns([turn])
    assert shown["verdict"] == "ungraded" and not shown["gaps"]
    assert shown["followup_question"] == turn.data["followup_question"]
    assert turn.data["verdict"] == "insufficient" and turn.data["gaps"]
    scan = {"scan_id": "scan", "counterfactual_probes": [{}, {}]}
    pacing = studio.studio_interview.next_probe(30, 120, [shown, shown], scan)
    assert pacing["probe_index"] == 0 and pacing["kind"] == "probe"
    assert studio.studio_interview.next_probe(30, 1800, [shown], scan)["kind"] == "close"
    turn.data["next_action"] = "clarify"
    assert studio._extract_observations_from_records([turn])[0][0]["passed"] is False


@pytest.mark.parametrize("verdict", ["supported", "contradicted"])
def test_retracted_turn_is_historical_only(verdict):
    """已撤回的原判不能继续给候选人加分或扣分。"""
    prior = SimpleNamespace(kind="counterfactual_turn", id="original", data={
        "session_id": "s", "verdict": verdict, "probe_id": "example", "scan_id": "scan",
    })
    followup = SimpleNamespace(kind="counterfactual_turn", id="next", data={
        "session_id": "s", "verdict": "insufficient", "probe_id": "example", "scan_id": "scan",
        "parent_turn_id": "original", "return_receipt_id": "receipt",
        "previous_assessment_review": {"change": "retract", "turn_id": "original", "receipt_id": "receipt"},
    })
    records = [prior, followup]
    observations, passed = studio._extract_observations_from_records(records)
    assert len(observations) == 1 and not passed
    assert studio._interview_turns(records)[0]["retracted"]
    assert "retracted" not in prior.data
    followup.data["session_id"] = "other"
    assert len(studio._extract_observations_from_records(records)[0]) == 2
    followup.data.update(session_id="s", return_receipt_id="other")
    assert len(studio._extract_observations_from_records(records)[0]) == 2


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
                        "first_playback_match_ms": 1550, "end_ms": 1810, "outcome": "words"}
            for timestamp in (1399, 1811):
                bad_match = {**answer, "voice_playbacks": [{**playback, "first_playback_match_ms": timestamp}]}
                assert (await client.post("/api/studio/counterfactual/evaluate", json=bad_match)).status_code == 422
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


@pytest.mark.asyncio
async def test_project_example_uses_only_the_frozen_case_and_original_turn(tmp_path, monkeypatch):
    """项目断言只对该场次有效，数据库保存的预期不能被工作台改写。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'project.db').as_posix()}")
    await db_manager.create_tables()

    async def review(**_):
        return {"verdict": "contradicted", "gaps": [], "followup_question": "怎样核对实际结果？"}

    monkeypatch.delenv("JIUWEN_URL", raising=False)
    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", review)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            client.headers["Authorization"] = "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]

            async def post(path, **payload):
                response = await client.post(path, json=payload)
                assert response.is_success, response.text
                return response.json()

            mid = (await post("/api/proofpilot/missions", title="样例核对", role_id="agent-app-dev", daily_minutes=30))["id"]
            path = "/api/studio/interview-session/" + mid
            original = "def retry(status):\n    return 500 <= status <= 599"
            source = {"name": "retry.py", "text": "import time\n\n" + original + "\n\ndef other():\n    return 8"}
            scan = await post("/api/studio/quickscan", mission_id=mid, source_file=source,
                              resume_text="assert retry(599) == True\nassert retry(600) == True")
            probe = scan["counterfactual_probes"][0]
            assert probe["before_code"] == original
            lab_id = probe["lab_id"]
            trial = {"mission_id": mid, "source": original, "lab_id": lab_id}
            assert (await client.post("/api/studio/labs/run", json=trial)).status_code == 404
            assert all(lab["id"] != lab_id for lab in (await client.get("/api/studio/labs")).json()["labs"])
            session = await post(path, operation="start", expected_revision=0, duration_minutes=30)
            answer = await post("/api/studio/counterfactual/evaluate", mission_id=mid, session_id=session["session_id"],
                                scan_id=scan["scan_id"], probe_index=0, probe_id=probe["probe_id"],
                                unified_diff=original, question=probe["question"], answer="我预测全部通过。")
            pause = await post(path + "/challenge", turn_id=answer["turn_id"], expected_revision=2)
            challenge = pause["challenge"]
            assert challenge["project_lab"]["test_count"] == 2 and challenge["source"] == original
            await post("/api/studio/quickscan", mission_id=mid, source_file=source, resume_text="assert retry(600) == False")
            result = await post("/api/studio/labs/run", **trial, challenge_id=challenge["id"], tests=[])
            assert result["execution"] == "completed" and not result["passed"]
            assert [test["actual_preview"] for test in result["tests"]] == ["True", "False"]
            state = (await client.get("/api/studio/state/" + mid)).json()
            turn = state["counterfactual_turns"][-1]
            assert "retry(600)" in turn["followup_question"]
            assert turn["challenge_receipt"]["run_snapshot"] == probe["assessment_snapshot"]
            assert "contrast" not in turn["challenge_receipt"]
            assert state["interview_session"]["session_id"] == session["session_id"]
    finally:
        await db_manager.close()


@pytest.mark.asyncio
async def test_additional_prediction_is_scoped_to_an_issued_return_question(tmp_path, monkeypatch):
    """回场使用新输入的真实运行结果，不能伪造输入、重写初次提交或对历史回答重复判分。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'contrast.db').as_posix()}")
    await db_manager.create_tables()

    async def review(**_):
        return {"verdict": "supported", "gaps": [], "followup_question": "哪一行代码决定结果？"}

    monkeypatch.delenv("JIUWEN_URL", raising=False)
    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", review)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            client.headers["Authorization"] = "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]

            async def post(path, **payload):
                response = await client.post(path, json=payload)
                assert response.is_success, response.text
                return response.json()

            mid = (await post("/api/proofpilot/missions", title="回场预测", role_id="agent-app-dev", daily_minutes=30))["id"]
            path = f"/api/studio/interview-session/{mid}"
            evaluate = "/api/studio/counterfactual/evaluate"
            source = "def size(text):\n    return (len(text) + 3) // 4"
            scan = await post("/api/studio/quickscan", mission_id=mid, source_file={"name": "count.py", "text": source},
                              resume_text="assert size('Agent') == 2")
            probe = scan["counterfactual_probes"][0]
            session = await post(path, operation="start", expected_revision=0, duration_minutes=30)
            base = dict(mission_id=mid, session_id=session["session_id"], scan_id=scan["scan_id"], probe_index=0,
                        probe_id=probe["probe_id"], unified_diff=source)
            first = dict(question=probe["question"], answer="我预测全部通过。")
            assert (await client.post(evaluate, json={**base, **first, "contrast_prediction": "2"})).status_code == 409
            turn = await post(evaluate, **base, **first)
            challenge = (await post(path + "/challenge", expected_revision=2, turn_id=turn["turn_id"]))["challenge"]
            result = await post("/api/studio/labs/run", mission_id=mid, source=source, lab_id=challenge["lab_id"],
                                challenge_id=challenge["id"])
            assert result["passed"]
            state = (await client.get(f"/api/studio/state/{mid}")).json()
            receipt = state["counterfactual_turns"][0]["challenge_receipt"]
            assert receipt["contrast"]["input"] == "Agen"
            payload = dict(**base, history=[first], question=receipt["question"], answer="我认为仍然得到2。")
            assert (await client.post(evaluate, json={**payload, "contrast_prediction": "size('A')"})).status_code == 422
            second = await post(evaluate, **payload, contrast_prediction="2")
            check = second["new_input_check"]
            assert not check["matched"] and check["actual"] == "1" and check["source_receipt"] == receipt["attempt_id"]
            assert check["check_snapshot"] != check["original_snapshot"] == probe["assessment_snapshot"]
            assert (await client.post(evaluate, json={**payload, "contrast_prediction": "1"})).status_code == 409
            report = (await client.get(f"/api/studio/report/{mid}")).json()
            assert report["interview_timelines"][0]["events"][-1]["new_input_check"] == check
            assert "回场新输入（单独核对）" in report["markdown"]
            assert len(report["attempts"]) == 1 and report["attempts"][0]["passed"]
    finally:
        await db_manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", ["confirm", "correct", None])
async def test_rule_confirmation_is_scoped_and_separate_from_lab(tmp_path, monkeypatch, choice):
    """模型只提出解释。只有用户确认并作出具体预测，才运行服务端选定的输入。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'rule.db').as_posix()}")
    await db_manager.create_tables()
    monkeypatch.delenv("JIUWEN_URL", raising=False)

    async def review(**request):
        draft = {"verdict": "supported", "gaps": [], "followup_question": "哪一行代码决定结果？"}
        if not request["history"]:
            draft.update(retained_quote="四的倍数", next_action="advance", rule_expression="x % 4 == 0",
                         rule_summary="只看是否为四的倍数", assessment_snapshot=probe["assessment_snapshot"])
            studio.source_practice.offer_rule_check(draft, probe, request["answer"])
        return draft

    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", review)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            client.headers["Authorization"] = "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]

            async def post(path, **payload):
                response = await client.post(path, json=payload)
                assert response.is_success, response.text
                return response.json()

            mid = (await post("/api/proofpilot/missions", title="复述核对", role_id="agent-app-dev", daily_minutes=30))["id"]
            source = "def leap(y):\n    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)"
            scan = await post("/api/studio/quickscan", mission_id=mid, source_file={"name": "a.py", "text": source},
                              resume_text="assert leap(2024) == True")
            probe = scan["counterfactual_probes"][0]
            session = await post(f"/api/studio/interview-session/{mid}", operation="start",
                                 expected_revision=0, duration_minutes=30)
            evaluate = "/api/studio/counterfactual/evaluate"
            base = dict(mission_id=mid, session_id=session["session_id"], scan_id=scan["scan_id"],
                        probe_index=0, probe_id=probe["probe_id"], unified_diff=source)
            first = dict(question=probe["question"], answer="我认为四的倍数就算。")
            assert (await client.post(evaluate, json={**base, **first, "rule_response": "confirm"})).status_code == 409
            turn = await post(evaluate, **base, **first)
            assert turn["verdict"] == "ungraded" and turn["rule_offer"]["input"] == 2100
            follow = dict(**base, history=[first], question=turn["followup_question"], answer="这一年能被四整除。")
            for edit, code in [
                (dict(rule_response="correct", contrast_prediction="True"), 409),
                (dict(contrast_prediction="True"), 409),
                (dict(rule_response="confirm", contrast_prediction="leap(2100)"), 422),
                (dict(rule_response="confirm", answer="是的。"), 422),
                (dict(answer="嗯，对"), 422),
            ]:
                assert (await client.post(evaluate, json={**follow, **edit})).status_code == code

            if choice == "confirm":
                follow.update(contrast_prediction="True", contrast_input=2024)
            elif choice == "correct":
                follow.update(answer="我更正一下，还要单独判断整百年份。")
            second = await post(evaluate, **follow, rule_response=choice)
            assert second["rule_response"] == (choice or "unconfirmed")
            assert (await client.post(evaluate, json={**follow, "rule_response": choice})).status_code == 409
            report = (await client.get(f"/api/studio/report/{mid}")).json()
            assert not report["attempts"]
            event = report["interview_timelines"][0]["events"][-1]
            assert event["previous_turn_id"] == turn["turn_id"]
            assert "回场新输入" not in report["markdown"]
            if choice == "confirm":
                check = second["new_input_check"]
                assert check == event["new_input_check"] and check["source_turn"] == turn["turn_id"]
                assert check["call"] == "leap(2100)" and check["actual"] == "False" and not check["matched"]
                assert check["check_snapshot"] != check["original_snapshot"] == probe["assessment_snapshot"]
                assert "口答新输入（单独核对）" in report["markdown"]
            else:
                assert "new_input_check" not in event and "new_input_check" not in second
                assert ("本人已更正复述" if choice else "复述未获确认") in report["markdown"]
    finally:
        await db_manager.close()
