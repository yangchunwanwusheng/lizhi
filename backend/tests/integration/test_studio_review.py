import os
from uuid import uuid4

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain.reporting.studio_review import question_sources


def test_question_source_falls_back_to_pinned_probe_without_claim():
    scan = {
        "evidence_origin": "repository",
        "repo_url": "https://atomgit.com/example/sample.git/",
        "commit": "b" * 40,
        "audits": [{"claim": "另一个文件中的主张", "evidence": [{"path": "other.py", "excerpt": "unrelated"}]}],
    }
    probe = {"path": "src/order worker.py", "line_start": 8, "line_end": 14, "before_code": "def handle():\n    pass"}
    sources = question_sources(scan, probe)
    assert len(sources) == 1
    assert sources[0]["excerpt"] == probe["before_code"]
    assert "claim" not in sources[0]
    assert sources[0]["url"] == f"https://atomgit.com/example/sample/blob/{scan['commit']}/src/order%20worker.py#L8-L14"


@pytest.mark.asyncio
@pytest.mark.parametrize("hinted", [False, True])
async def test_report_preserves_original_and_related_attempts(tmp_path, monkeypatch, hinted):
    for key in ("BASE_URL", "LLM_BASE_URL", "API_URL", "API_KEY", "SILICONFLOW_API_KEY", "LLM_API_KEY"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("SANDBOX_MODE", "local")
    await db_manager.close()
    url = os.getenv("PROOFPILOT_REVIEW_TEST_DATABASE") or f"sqlite+aiosqlite:///{(tmp_path / 'review.db').as_posix()}"
    db_manager.initialize(url)
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            login = await client.post(
                "/api/auth/register",
                json={
                    "username": f"review-{uuid4().hex[:12]}",
                    "password": "test-only-studio-review",
                },
            )
            assert login.status_code == 201
            client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            mission = {"title": "面试复盘", "role_id": "agent-app-dev", "daily_minutes": 30}
            mid = (await client.post("/api/proofpilot/missions", json=mission)).json()["id"]
            other = (await client.post("/api/proofpilot/missions", json=mission)).json()["id"]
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
            index, probe = next(
                (i, p)
                for i, p in enumerate(scan["counterfactual_probes"])
                if p["skill_domain"] == "permissions-recovery"
            )
            session_path = f"/api/studio/interview-session/{mid}"
            started = await client.post(
                session_path, json={"operation": "start", "expected_revision": 0, "duration_minutes": 15}
            )
            assert started.status_code == 200, started.text
            session_id = started.json()["session_id"]
            original = "如果先发消息而事务回滚，下游会拿到不存在的订单。"
            evaluated = await client.post(
                "/api/studio/counterfactual/evaluate",
                json={
                    "mission_id": mid,
                    "scan_id": scan["scan_id"],
                    "probe_index": index,
                    "probe_id": probe["probe_id"],
                    "unified_diff": probe["unified_diff"],
                    "question": probe["question"],
                    "answer": original,
                    "session_id": session_id,
                },
            )
            assert evaluated.status_code == 200, evaluated.text
            turn_id = evaluated.json()["turn_id"]
            finished = await client.post(
                session_path, json={"operation": "finish", "expected_revision": started.json()["revision"] + 1}
            )
            assert finished.status_code == 200 and finished.json()["status"] == "finished"
            path = f"/api/studio/report/{mid}/turns/{turn_id}/practice"
            answer = {"answer": "如果提交后入队失败，检查订单与待投递记录是否在同一事务提交。"}
            assert (await client.post(path, json={"answer": "  "})).status_code == 422
            assert (await client.post(path.replace(mid, other), json=answer)).status_code == 404
            assert (await client.post(path, json=answer)).status_code == 201

            labs = (await client.get("/api/studio/labs")).json()["labs"]
            skill = probe["skill_domain"]
            training = next(lab for lab in labs if lab["skill_id"] == skill and lab["split"] == "train")
            retest = next(lab for lab in labs if lab["skill_id"] == skill and lab["independent_retest"])
            assert training["family_id"] == retest["family_id"]
            unrelated = next(lab for lab in labs if lab["skill_id"] != skill)
            payload = {
                "lab_id": training["id"],
                "source": training["starter"],
                "mission_id": mid,
                "review_turn_id": turn_id,
            }
            lab_path = "/api/studio/labs/run"
            assert (await client.post(lab_path, json={**payload, "mission_id": other})).status_code == 404
            assert (await client.post(lab_path, json={**payload, "lab_id": unrelated["id"]})).status_code == 422
            assert (await client.post(lab_path, json={**payload, "hinted": hinted})).status_code == 200
            for _ in range(2):
                checked={**payload,"lab_id":retest["id"],"source":retest["starter"],"request_id":uuid4().hex}
                result = await client.post(lab_path, json=checked)
                assert result.status_code == 200, result.text
                assert result.json()["execution"] == "completed"
                again = await client.post(lab_path, json=checked)
                assert again.is_success and again.json()["tests"]==result.json()["tests"]
                conflict=await client.post(lab_path,json={**checked,"source":retest["starter"]+"\n#changed"})
                assert conflict.status_code==409
                assert (await client.post(lab_path,json={**checked,"mission_id":other})).status_code==404

            rerun = await client.post(
                "/api/studio/quickscan", json={"mission_id": mid, "resume_text": "新的简历材料。"}
            )
            assert rerun.status_code == 200
            report = (await client.get(f"/api/studio/report/{mid}")).json()
            assert report["source_review"]["origin"] == "none"
            assert [turn["answer"] for turn in report["turns"]] == [original]
            assert report["turns"][0]["session_id"] == session_id
            review = report["interview_review"]["turns"][0]
            assert review["source_diff"] == probe["unified_diff"]
            assert review["sources"]
            assert all(source["path"] == probe["path"] for source in review["sources"])
            assert all("url" not in source for source in review["sources"])
            assert [row["answer"] for row in review["answers"]] == [answer["answer"]]
            assert [row["review_phase"] for row in review["attempts"]] == [
                "guided" if hinted else "practice",
                "retest_practice" if hinted else "independent", "retest_practice",
            ]
            track = report["bora"]["skill_tracks"][skill]
            assert track["clean_correct"] + track["clean_incorrect"] == (0 if hinted else 1)
            assert review["attempts"][0]["submitted_source"] == training["starter"]
            assert review["attempts"][0]["tests"]
            assert answer["answer"] in report["markdown"]
            assert training["title"] in report["markdown"]
            assert retest["id"] not in {lab["id"] for lab in review["lab_choices"]}
            assert report["interview_review"]["other_attempts"] == []
    finally:
        await db_manager.close()
