import asyncio

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager


@pytest.mark.asyncio
async def test_two_submissions_to_same_round_preserve_one_answer(tmp_path, monkeypatch):
    """两个客户端同时看到同一道题，数据库只保存成功提交的一轮。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'interview.db').as_posix()}")
    await db_manager.create_tables()
    evaluating = asyncio.Barrier(2)

    async def evaluate(**kwargs):
        await asyncio.wait_for(evaluating.wait(), timeout=5)
        return {"verdict": "uncertain", "followup_question": "请给出一个可检查的步骤。"}

    monkeypatch.setattr(studio, "evaluate_counterfactual_answer", evaluate)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            login = await client.post("/api/auth/demo")
            client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            mission = await client.post("/api/proofpilot/missions", json={"title": "对话复测", "role_id": "agent-app-dev"})
            mission_id = mission.json()["id"]
            scan = await client.post("/api/studio/quickscan", json={
                "mission_id": mission_id, "demo_preset": "demo-agent-platform", "resume_text": "检查项目的提交和任务处理。",
            })
            probe = scan.json()["counterfactual_probes"][0]
            payload = {
                "mission_id": mission_id, "scan_id": scan.json()["scan_id"], "probe_index": 0,
                "probe_id": probe["probe_id"], "question": probe["question"], "unified_diff": probe["unified_diff"],
            }
            responses = await asyncio.gather(*(
                client.post("/api/studio/counterfactual/evaluate", json={**payload, "answer": answer})
                for answer in ("我先检查提交。", "我先检查记录。")
            ))
            assert sorted(r.status_code for r in responses) == [200, 409]
            state = await client.get(f"/api/studio/state/{mission_id}")
            assert len(state.json()["counterfactual_turns"]) == 1
    finally:
        await db_manager.close()
