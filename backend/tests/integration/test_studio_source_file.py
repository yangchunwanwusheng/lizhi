"""核验用户提交的源码文件、固定摘录和任务归属。"""

import hashlib

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


@pytest.mark.asyncio
async def test_scan_selected_file_and_read_report(tmp_path, monkeypatch):
    async def unexpected_network(*args, **kwargs):
        pytest.fail("读取已选文件时尝试访问仓库或模型")

    monkeypatch.setattr(studio, "expand_query_bilingual_llm", unexpected_network)
    monkeypatch.setattr(studio.evidence_mod, "snapshot", unexpected_network)
    source = "\ufeff# 计算\u2028说明\r\n\r\ndef adjust_slots(n):\r\n    # 取值\x85说明\r\n    return n + 2 if n >= 0 else 0\r\n"
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'source.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:

            async def register(name):
                response = await client.post(
                    "/api/auth/register", json={"username": name, "password": "only-a-test-1130"}
                )
                return {"Authorization": f"Bearer {response.json()['access_token']}"}

            owner = await register("local-source-reader")
            other = await register("local-source-other")
            mission = await client.post(
                "/api/proofpilot/missions",
                headers=owner,
                json={
                    "title": "核对本地文件",
                    "role_id": "agent-app-dev",
                    "daily_minutes": 30,
                },
            )
            mid = mission.json()["id"]
            route = "/api/studio/quickscan"
            payload = {
                "mission_id": mid,
                "resume_text": "assert adjust_slots(3) == 5\nassert adjust_slots(3) == 6",
                "source_file": {"name": "slots (1).py", "text": source},
            }
            result = await client.post(route, headers=owner, json=payload)
            assert result.status_code == 200, result.text
            scan = result.json()
            assert scan["evidence_origin"] == "file"
            assert scan["source_file_sha256"] == digest
            assert scan["commit"] == "" and scan["repo_url"] == ""
            assert scan["counterfactual_probes"]
            assert {(p["line_start"], p["line_end"]) for p in scan["counterfactual_probes"]} == {(3, 5)}
            report = (await client.get(f"/api/studio/report/{mid}", headers=owner)).json()
            review = report["source_review"]
            assert review["source_file_sha256"] == digest and digest in report["markdown"]
            assert [row["example_check"]["status"] for row in review["claims"]] == ["matches", "differs"]
            for row in review["claims"]:
                (span,) = row["evidence"]
                assert (span["path"], span["line_start"], span["line_end"]) == ("slots (1).py", 3, 5)
                assert span["excerpt"].split("\n") == source.split("\r\n")[2:5]
                assert not span.get("url")
            assert (await client.get(f"/api/studio/report/{mid}", headers=other)).status_code == 404
            assert (await client.post(route, headers=other, json=payload)).status_code == 404
            matched = await client.post(route, headers=owner, json={
                **payload,
                "source_file": {"name": "sources.py", "text":
                    "def visible(row):\n    return row.get('status') == 'active'\n\n"
                    "def increment(n):\n    return n + 1\n"},
                "resume_text": "assert visible({'status': 'draft'}) == False\nassert increment(2) == 3",
            })
            assert matched.status_code == 200, matched.text
            refreshed = (await client.get(f"/api/studio/report/{mid}", headers=owner)).json()
            catalog = (await client.get("/api/studio/labs")).json()["labs"]
            assert refreshed["source_review"]["practice_choices"] == [
                {"id": lab["id"], "title": lab["title"]} for lab in catalog if lab["split"] == "train"
            ]
            assert all("practice_labs" not in row for row in refreshed["source_review"]["claims"])
            assert refreshed["bora"]["skill_tracks"]["rag"]["clean_correct"] == 0
            for change in (
                {"repo_url": "https://github.com/pypa/sampleproject"},
                {"demo_preset": "demo-agent-platform"},
                {"mission_id": None},
                {"source_file": {"name": "../slots.py", "text": source}},
                {"source_file": {"name": "slots.py", "text": "汉" * 22000}},
            ):
                assert (await client.post(route, headers=owner, json={**payload, **change})).status_code == 422
    finally:
        await db_manager.close()
