"""内置观察接口的认证、输入和独立判断。"""
import asyncio
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workflows.receipt_review import compare


@pytest.mark.parametrize(("predicted", "observed", "prior", "snapshot", "run", "expected"), [
    ("fail", "pass", "supported", "shipping-v1", "shipping-v1", "retract"),
    ("pass", "fail", "supported", "stock-v1", "stock-v1", "retract"),
    ("pass", "pass", "supported", "stock-v1", "stock-v1", "confirm"),
    ("pass", "fail", "contradicted", "stock-v1", "stock-v1", "confirm"),
    ("unknown", "pass", "supported", "stock-v1", "stock-v1", "unresolved"),
    ("pass", "unknown", "supported", "stock-v1", "stock-v1", "unresolved"),
    ("pass", "pass", "supported", "stock-v1", "shipping-v1", "unresolved"),
])
def test_binary_review(predicted, observed, prior, snapshot, run, expected):
    assert compare({"predicted": predicted, "observed": observed}, prior, snapshot, run)[0] == expected


def test_endpoint_auth_and_input_isolation(monkeypatch):
    import server
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "s" * 64)
    calls = []
    async def review(inputs):
        calls.append(inputs)
        return {"change": "retract"}
    monkeypatch.setattr(server.runtime, "review_observation", review)
    async def run():
        body = {"receipt_id": "example-" + "a" * 32, "prior_snapshot": "shipping-v1",
                "run_snapshot": "shipping-v1", "predicted": "fail", "observed": "pass"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            assert (await client.post("/observation-review", json=body)).status_code == 401
            headers = {"Authorization": "Bearer " + "s" * 64}
            for extra in ({"answer": "private"}, {"receipt_id": "other"}, {"predicted": True}, {"run_snapshot": "other"}):
                assert (await client.post("/observation-review", json={**body, **extra}, headers=headers)).status_code == 422
            assert not calls
            assert (await client.post("/observation-review", json=body, headers=headers)).status_code == 200
    asyncio.run(run())
    assert len(calls) == 1 and calls[0]["comparison"]["receipt_id"] == "example-" + "a" * 32

def test_real_runner_releases_after_success_and_cancellation(monkeypatch):
    from openjiuwen.core.runner.runner import Runner

    from workflows import runtime as module
    monkeypatch.setattr(module, "load_dotenv", lambda *a, **kw: False)
    original_run, original_release = Runner.run_workflow, Runner.release
    released = []
    entered = None
    async def run(self, *args, **kwargs):
        assert "timeout" not in kwargs
        if entered is not None:
            entered.set()
            # Delegate to the real SDK before the caller cancels.
        return await original_run(*args, **kwargs)
    async def release(self, session):
        released.append(session)
        return await original_release(session)
    monkeypatch.setattr(Runner, "run_workflow", classmethod(run))
    monkeypatch.setattr(Runner, "release", classmethod(release))
    async def exercise():
        nonlocal entered
        host = module.WorkflowRuntime()
        await host.start()
        packet = {"checked": {"ok": True, "payload": {"evidence_ids": ["r"]}},
                  "receipt_ids": ["r"], "comparison": {"receipt_id": "r", "predicted": "fail", "observed": "pass"},
                  "prior_verdict": "supported", "prior_snapshot": "v", "run_snapshot": "v"}
        try:
            assert (await host.review_observation(packet))["change"] == "retract"
            entered = asyncio.Event()
            task = asyncio.create_task(host.review_observation(packet))
            await asyncio.wait_for(entered.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            entered = None
            assert (await host.review_observation(packet))["change"] == "retract"
            assert len(released) == len(set(released)) == 3
        finally:
            await host.stop()
    asyncio.run(exercise())
