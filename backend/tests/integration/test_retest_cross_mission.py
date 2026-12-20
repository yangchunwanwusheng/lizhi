"""同账号跨投递独立复测的提交时证据。"""

import asyncio
import os
from uuid import uuid4

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


@pytest.mark.asyncio
@pytest.mark.parametrize("concurrent", [False, True])
@pytest.mark.parametrize("elective,branch", [(False, False), (False, True), (True, False)])
async def test_cross_mission_retest_is_not_independent_twice(tmp_path, monkeypatch, concurrent, elective, branch):
    monkeypatch.setenv("JIUWEN_URL", "")

    async def execute(task, source):
        return {
            "passed": True,
            "execution": "completed",
            "tests": [],
            "feedback": "模拟通过",
            "output": "",
            "sql_observations": {},
        }

    monkeypatch.setattr(studio, "sandbox_execute", execute)
    await db_manager.close()
    db_manager.initialize(
        os.environ.get("LIZHI_RETEST_TEST_DB") or f"sqlite+aiosqlite:///{(tmp_path / 'retest.db').as_posix()}"
    )
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:

            async def login():
                client.headers["Authorization"] = (
                    "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]
                )

            async def new_case():
                mid = (
                    await client.post(
                        "/api/proofpilot/missions",
                        json={
                            "title": "任务",
                            "role_id": "agent-app-dev",
                            "daily_minutes": 45,
                        },
                    )
                ).json()["id"]
                plan = {
                    "profile": {"role": "应用开发", "contribution": "负责评估工具"},
                    "live": {"kind": "challenge", "practice": "oral"},
                    "minutes": 3,
                    "stages": [{"id": "resume", "minutes": 3}],
                }
                start = await client.post(
                    f"/api/studio/interview-session/{mid}",
                    json={"operation": "start", "duration_minutes": 3, "expected_revision": 0, "plan": plan},
                )
                assert start.status_code == 200, start.text
                clock = start.json()
                answer = await client.post(
                    f"/api/studio/interview-session/{mid}/answer",
                    json={
                        "session_id": clock["session_id"],
                        "expected_revision": clock["revision"],
                        "answer": "我负责整理评估样本。",
                        "interaction_mode": "text",
                        "client_submission_id": uuid4().hex,
                    },
                )
                assert answer.status_code == 200, answer.text
                turn = answer.json()["turn_id"]
                finish = await client.post(
                    f"/api/studio/interview-session/{mid}",
                    json={"operation": "finish", "expected_revision": answer.json()["session_revision"]},
                )
                assert finish.status_code == 200, finish.text
                if branch:
                    # 从真实已完成场次启动分支，分支原答可复盘但不属于个人经历来源。
                    branch_plan = {**plan, "review_from": turn, "context": {"mode": "branch"}}
                    branch_start = await client.post(
                        f"/api/studio/interview-session/{mid}",
                        json={
                            "operation": "start",
                            "duration_minutes": 3,
                            "expected_revision": finish.json()["revision"],
                            "plan": branch_plan,
                        },
                    )
                    assert branch_start.status_code == 200, branch_start.text
                    branch_clock = branch_start.json()
                    branch_answer = await client.post(
                        f"/api/studio/interview-session/{mid}/answer",
                        json={
                            "session_id": branch_clock["session_id"],
                            "expected_revision": branch_clock["revision"],
                            "answer": "这次我重新整理评估样本。",
                            "interaction_mode": "text",
                            "client_submission_id": uuid4().hex,
                        },
                    )
                    assert branch_answer.status_code == 200, branch_answer.text
                    turn = branch_answer.json()["turn_id"]
                    branch_finish = await client.post(
                        f"/api/studio/interview-session/{mid}",
                        json={"operation": "finish", "expected_revision": branch_answer.json()["session_revision"]},
                    )
                    assert branch_finish.status_code == 200, branch_finish.text
                retry = await client.post(
                    f"/api/studio/report/{mid}/turns/{turn}/practice", json={"answer": "我会核对样本范围。"}
                )
                assert retry.status_code == 201, retry.text
                if not elective:
                    from proofpilot.domain.models import Record

                    async with db_manager.get_async_session_context() as db:
                        row = await db.get(Record, turn)
                        row.data = {**row.data, "skill_domain": lab["skill_id"]}
                        await db.commit()
                    if branch:
                        from proofpilot.domain import coach
                        from proofpilot.domain.repository import records_for

                        async with db_manager.get_async_session_context() as db:
                            assert turn not in coach.eligible_turns(await records_for(db, mid))
                return mid, turn

            async def run(mid, turn, lab, request_id):
                return await client.post(
                    "/api/studio/labs/run",
                    json={
                        "mission_id": mid,
                        "lab_id": lab["id"],
                        "source": lab["starter"],
                        "review_turn_id": turn,
                        "request_id": request_id,
                        "elective_retest": elective,
                    },
                )

            async def phase(mid, turn):
                report = (await client.get(f"/api/studio/report/{mid}")).json()
                row = next(t for t in report["interview_review"]["turns"] if t["turn_id"] == turn)
                return [a["review_phase"] for a in row["attempts"]]

            await login()
            labs = (await client.get("/api/studio/labs")).json()["labs"]
            lab = next(
                x for x in labs if x["independent_retest"] and studio._all_studio_labs()[x["id"]]["kind"] == "python"
            )
            first, first_turn = await new_case()
            second, second_turn = await new_case()
            token, token2 = uuid4().hex, uuid4().hex
            if concurrent:
                responses = await asyncio.gather(
                    run(first, first_turn, lab, token), run(second, second_turn, lab, token2)
                )
                assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
                assert sorted([(await phase(first, first_turn))[0], (await phase(second, second_turn))[0]]) == [
                    "independent",
                    "retest_practice",
                ]
            else:
                assert (await run(first, first_turn, lab, token)).status_code == 200
                assert (await run(second, second_turn, lab, token2)).status_code == 200
                assert await phase(first, first_turn) == ["independent"]
                assert await phase(second, second_turn) == ["retest_practice"]
            before_replay = await phase(second, second_turn)
            assert (await run(second, second_turn, lab, token2)).status_code == 200
            assert await phase(second, second_turn) == before_replay
            if not concurrent:
                assert (await run(first, first_turn, lab, uuid4().hex)).status_code == 200
                assert await phase(first, first_turn) == ["independent", "retest_practice"]
            await login()
            assert (await run(second, second_turn, lab, uuid4().hex)).status_code == 404
            other, other_turn = await new_case()
            assert (await run(other, other_turn, lab, uuid4().hex)).status_code == 200
            assert await phase(other, other_turn) == ["independent"]
    finally:
        await db_manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["correction", "retract"])
@pytest.mark.parametrize("elective,independent", [(False, False), (False, True), (True, True)])
@pytest.mark.parametrize("when", ["before", "during", "after"])
async def test_source_corrected_during_retest_does_not_save(tmp_path, monkeypatch, change, elective, independent, when):
    """判题期间原答失效后不能落下关联结果。"""
    from proofpilot.domain.models import Record

    monkeypatch.setenv("JIUWEN_URL", "")
    await db_manager.close()
    db_manager.initialize(
        os.environ.get("LIZHI_RETEST_TEST_DB") or f"sqlite+aiosqlite:///{(tmp_path / 'race.db').as_posix()}"
    )
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            client.headers["Authorization"] = "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]
            mid = (
                await client.post(
                    "/api/proofpilot/missions", json={"title": "任务", "role_id": "agent-app-dev", "daily_minutes": 45}
                )
            ).json()["id"]
            plan = {
                "profile": {"role": "应用开发", "contribution": "负责评估工具"},
                "live": {"kind": "challenge", "practice": "oral"},
                "minutes": 3,
                "stages": [{"id": "resume", "minutes": 3}],
            }
            start = await client.post(
                f"/api/studio/interview-session/{mid}",
                json={"operation": "start", "duration_minutes": 3, "expected_revision": 0, "plan": plan},
            )
            assert start.status_code == 200, start.text
            clock = start.json()
            sid = clock["session_id"]
            answer = await client.post(
                f"/api/studio/interview-session/{mid}/answer",
                json={
                    "session_id": sid,
                    "expected_revision": clock["revision"],
                    "answer": "我负责整理评估样本。",
                    "interaction_mode": "text",
                    "client_submission_id": uuid4().hex,
                },
            )
            assert answer.status_code == 200, answer.text
            tid = answer.json()["turn_id"]
            finished = await client.post(
                f"/api/studio/interview-session/{mid}",
                json={"operation": "finish", "expected_revision": answer.json()["session_revision"]},
            )
            assert finished.status_code == 200, finished.text
            assert (
                await client.post(
                    f"/api/studio/report/{mid}/turns/{tid}/practice", json={"answer": "我会核对样本范围。"}
                )
            ).status_code == 201

            labs = (await client.get("/api/studio/labs")).json()["labs"]
            lab = next(
                x
                for x in labs
                if bool(x["independent_retest"]) == independent
                and studio._all_studio_labs()[x["id"]]["kind"] == "python"
            )
            if not elective:
                # 历史同域复测由原题的结构化题域关联，不要求作为个人经历来源。
                async with db_manager.get_async_session_context() as db:
                    origin = await db.get(Record, tid)
                    origin.data = {**origin.data, "skill_domain": lab["skill_id"]}
                    await db.commit()

            async def invalidate():
                invalidation = (
                    {"correction_of": tid}
                    if change == "correction"
                    else {
                        "parent_turn_id": tid,
                        "return_receipt_id": "receipt",
                        "previous_assessment_review": {"change": "retract", "turn_id": tid, "receipt_id": "receipt"},
                    }
                )
                async with db_manager.get_async_session_context() as db:
                    db.add(
                        Record(
                            mission_id=mid,
                            kind="counterfactual_turn",
                            data={
                                "session_id": sid,
                                **invalidation,
                                "stage_id": "resume",
                                "question": "更正",
                                "answer": "只做过分类。",
                            },
                        )
                    )
                    await db.commit()

            calls = []

            async def execute(task, source):
                calls.append(True)
                if when == "during":
                    await invalidate()
                return {"passed": True, "execution": "completed", "tests": [], "feedback": "模拟通过", "output": ""}

            monkeypatch.setattr(studio, "sandbox_execute", execute)
            if when == "before":
                await invalidate()
            payload = {
                "mission_id": mid,
                "lab_id": lab["id"],
                "source": lab["starter"],
                "review_turn_id": tid,
                "request_id": uuid4().hex,
                "elective_retest": elective,
            }
            result = await client.post("/api/studio/labs/run", json=payload)
            if when == "after":
                assert result.status_code == 200, result.text
                await invalidate()
                replay = await client.post("/api/studio/labs/run", json=payload)
                assert replay.status_code == 200, replay.text
                assert replay.json()["execution"] == result.json()["execution"]
                changed = await client.post("/api/studio/labs/run", json={**payload, "source": "不同代码"})
                assert changed.status_code == 409
                fresh = await client.post("/api/studio/labs/run", json={**payload, "request_id": uuid4().hex})
                assert fresh.status_code == 409
            else:
                assert result.status_code == 409, result.text
            assert len(calls) == (0 if when == "before" else 1)
            from sqlalchemy import select

            async with db_manager.get_async_session_context() as db:
                attempts = (await db.scalars(select(Record).filter_by(mission_id=mid, kind="attempt"))).all()
                assert len(attempts) == (1 if when == "after" else 0)
    finally:
        await db_manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["correction", "retract", "archive"])
@pytest.mark.parametrize("when", ["before", "after"])
async def test_text_reanswer_keeps_committed_receipt_but_rejects_invalid_origin(tmp_path, monkeypatch, change, when):
    """原答失效后不新增重答，已提交的同一请求仍可安全重放。"""
    from sqlalchemy import select

    from proofpilot.domain.models import Record

    monkeypatch.setenv("JIUWEN_URL", "")
    await db_manager.close()
    db_manager.initialize(
        os.environ.get("LIZHI_RETEST_TEST_DB") or f"sqlite+aiosqlite:///{(tmp_path / 'text.db').as_posix()}"
    )
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            client.headers["Authorization"] = "Bearer " + (await client.post("/api/auth/demo")).json()["access_token"]
            mid = (
                await client.post(
                    "/api/proofpilot/missions", json={"title": "任务", "role_id": "agent-app-dev", "daily_minutes": 45}
                )
            ).json()["id"]
            plan = {
                "profile": {"role": "应用开发", "contribution": "负责评估工具"},
                "live": {"kind": "challenge", "practice": "oral"},
                "minutes": 3,
                "stages": [{"id": "resume", "minutes": 3}],
            }
            start = await client.post(
                f"/api/studio/interview-session/{mid}",
                json={"operation": "start", "duration_minutes": 3, "expected_revision": 0, "plan": plan},
            )
            assert start.status_code == 200, start.text
            clock = start.json()
            sid = clock["session_id"]
            answer = await client.post(
                f"/api/studio/interview-session/{mid}/answer",
                json={
                    "session_id": sid,
                    "expected_revision": clock["revision"],
                    "answer": "我负责整理评估样本。",
                    "interaction_mode": "text",
                    "client_submission_id": uuid4().hex,
                },
            )
            assert answer.status_code == 200, answer.text
            tid = answer.json()["turn_id"]
            finished = await client.post(
                f"/api/studio/interview-session/{mid}",
                json={"operation": "finish", "expected_revision": answer.json()["session_revision"]},
            )
            assert finished.status_code == 200, finished.text
            endpoint = f"/api/studio/report/{mid}/turns/{tid}/practice"
            payload = {"answer": "我会核对样本范围。", "request_id": uuid4().hex}
            if when == "after":
                saved = await client.post(endpoint, json=payload)
                assert saved.status_code == 201, saved.text
            if change == "archive":
                archived = await client.post(
                    f"/api/proofpilot/missions/{mid}/commands",
                    json={"action": "archive", "request_id": uuid4().hex, "payload": {}},
                )
                assert archived.status_code == 200, archived.text
            else:
                invalidation = (
                    {"correction_of": tid}
                    if change == "correction"
                    else {
                        "parent_turn_id": tid,
                        "return_receipt_id": "receipt",
                        "previous_assessment_review": {"change": "retract", "turn_id": tid, "receipt_id": "receipt"},
                    }
                )
                async with db_manager.get_async_session_context() as db:
                    db.add(
                        Record(
                            mission_id=mid,
                            kind="counterfactual_turn",
                            data={
                                "session_id": sid,
                                **invalidation,
                                "stage_id": "resume",
                                "question": "更正",
                                "answer": "只做过分类。",
                            },
                        )
                    )
                    await db.commit()
            if when == "after":
                replay = await client.post(endpoint, json=payload)
                assert replay.status_code == 201 and replay.json()["id"] == saved.json()["id"], replay.text
                changed = await client.post(endpoint, json={**payload, "answer": "不同的回答"})
                assert changed.status_code == 409
            fresh = await client.post(endpoint, json={**payload, "request_id": uuid4().hex})
            assert fresh.status_code == 409, fresh.text
            legacy = await client.post(endpoint, json={"answer": "不带标识的重答。"})
            assert legacy.status_code == 409, legacy.text
            async with db_manager.get_async_session_context() as db:
                attempts = (await db.scalars(select(Record).filter_by(mission_id=mid, kind="review_practice"))).all()
                assert len(attempts) == (1 if when == "after" else 0)
    finally:
        await db_manager.close()
