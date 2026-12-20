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
@pytest.mark.parametrize("elective", [False, True])
async def test_cross_mission_retest_is_not_independent_twice(tmp_path, monkeypatch, concurrent, elective):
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
async def test_source_corrected_during_retest_does_not_save(tmp_path, monkeypatch, change):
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

            async def execute(task, source):
                # 模拟另一个事务在沙盒运行期间使原答失效。
                invalidation = {"correction_of": tid} if change == "correction" else {
                    "parent_turn_id": tid, "return_receipt_id": "receipt",
                    "previous_assessment_review": {"change": "retract", "turn_id": tid, "receipt_id": "receipt"},
                }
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
                return {"passed": True, "execution": "completed", "tests": [], "feedback": "模拟通过", "output": ""}

            monkeypatch.setattr(studio, "sandbox_execute", execute)
            labs = (await client.get("/api/studio/labs")).json()["labs"]
            lab = next(
                x for x in labs if x["independent_retest"] and studio._all_studio_labs()[x["id"]]["kind"] == "python"
            )
            result = await client.post(
                "/api/studio/labs/run",
                json={
                    "mission_id": mid,
                    "lab_id": lab["id"],
                    "source": lab["starter"],
                    "review_turn_id": tid,
                    "request_id": uuid4().hex,
                    "elective_retest": True,
                },
            )
            assert result.status_code == 409, result.text
            from sqlalchemy import select

            async with db_manager.get_async_session_context() as db:
                assert not (await db.scalars(select(Record).filter_by(mission_id=mid, kind="attempt"))).all()
    finally:
        await db_manager.close()
