"""执行器版本握手阻止混合部署时产生错标成绩。"""

import httpx
import pytest

from proofpilot.api import challenge_runner
from proofpilot.domain.challenges import TASKS


@pytest.mark.asyncio
async def test_runner_requires_matching_version_before_execution(monkeypatch):
    """旧 worker 缺版本或新版 worker 版本不一致时不执行。"""
    monkeypatch.setenv("CHALLENGE_RUNNER_TOKEN", "x" * 32)
    calls = []

    async def execute(task, source):
        calls.append(source)
        return {"execution": "completed", "passed": True}

    monkeypatch.setattr(challenge_runner, "execute", execute)
    task_id = "agent-idem-recovery-train"
    headers = {"Authorization": "Bearer " + "x" * 32}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=challenge_runner.app), base_url="http://runner") as client:
        missing = await client.post("/evaluate", headers=headers, json={"task_id": task_id, "source": "SELECT 1"})
        wrong = await client.post("/evaluate", headers=headers, json={"task_id": task_id, "source": "SELECT 1", "grade_version": "old"})
        good = await client.post("/evaluate", headers=headers, json={"task_id": task_id, "source": "SELECT 1", "grade_version": TASKS[task_id]["grade_version"]})
    assert missing.status_code == 422
    assert wrong.status_code == 409
    assert calls == ["SELECT 1"]
    assert good.json()["grade_version"] == TASKS[task_id]["grade_version"]
