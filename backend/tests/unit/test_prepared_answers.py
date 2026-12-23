"""受控测试语音准备的计费、请求生命周期和失效边界。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from proofpilot.domain import studio_workflow
from proofpilot.domain.answer_preparation import PreparedAnswers, Submission


@pytest.fixture
def key():
    return Submission(8, "mission", "session", 1, "first")


async def test_commit_first_thwarts_delayed_preparation(key):
    pool = PreparedAnswers()
    calls = []

    async def run():
        calls.append(1)
        return {}

    assert pool.claim(key, "packet") is None
    assert not pool.start(key, "packet", run)
    assert not calls
    await pool.release()


async def test_only_same_identity_can_claim_or_cancel_and_confirmed_task_is_not_cancelled(key):
    pool = PreparedAnswers()
    gate = asyncio.Event()

    async def run():
        await gate.wait()
        return {"ok": True}

    assert pool.start(key, "same", run)
    assert not pool.cancel(replace(key, owner=9))
    assert not pool.cancel(replace(key, mission="another"))
    assert not pool.cancel(replace(key, session="new"))
    assert not pool.cancel(replace(key, revision=2))
    assert pool.waiting(key)
    same = pool.claim(key, "same")
    assert not pool.cancel(key)
    gate.set()
    assert await same == {"ok": True}
    await pool.release()


async def test_expiry_cancels_unused_work_while_retaining_no_answer(key):
    pool = PreparedAnswers(ttl=0.05)
    gone = asyncio.Event()

    async def run():
        try:
            await asyncio.Event().wait()
        finally:
            gone.set()

    assert pool.start(key, "packet", run)
    await asyncio.wait_for(gone.wait(), timeout=2)
    assert not pool.waiting(key)
    await pool.release()


async def test_stale_context_is_never_reused_and_busy_pool_cannot_launch_more(key):
    pool = PreparedAnswers(capacity=1)
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def run():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    assert pool.start(key, "first-context", run)
    await started.wait()
    assert not pool.start(replace(key, mission="another"), "first-context", run)
    with pytest.raises(HTTPException) as exc:
        pool.claim(key, "changed-context")
    assert exc.value.status_code == 409
    assert exc.value.headers["X-Preparation-State"] == "missing"
    await pool.release()
    assert cancelled.is_set()


async def test_rapid_cancellation_does_not_generate_for_every_fragment(key):
    pool = PreparedAnswers()

    async def run():
        await asyncio.Event().wait()

    # 停两次又接着说，真说完时还有一份可用。再多就不收了。
    for name in ("first", "second", "third"):
        k = replace(key, submission_id=name)
        assert pool.start(k, "sample", run)
        assert pool.cancel(k)
    assert not pool.start(replace(key, submission_id="fourth"), "sample", run)
    assert pool.start(replace(key, revision=2), "sample", run)
    await pool.release()


async def test_remote_cancel_uses_original_workflow_id_and_no_new_generation(monkeypatch):
    events = []
    entered = asyncio.Event()
    factory = httpx.AsyncClient

    async def handle(request):
        events.append((request.method, request.url.path))
        assert request.headers["Authorization"] == "Bearer local-only"
        if request.method == "DELETE":
            return httpx.Response(200, json={"stopped": True})
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(
        studio_workflow, "get_settings",
        lambda: SimpleNamespace(jiuwen_url="http://local-test", jiuwen_service_token="local-only"),
    )
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: factory(transport=httpx.MockTransport(handle), **kw))
    job = asyncio.create_task(studio_workflow.invoke_workflow({"request_id": "one", "purpose": "live_turn"}))
    await asyncio.wait_for(entered.wait(), timeout=2)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert events == [("POST", "/interview"), ("DELETE", "/requests/one")]


async def test_one_owner_cannot_disable_preparation_for_other_accounts(key):
    pool = PreparedAnswers()
    for i in range(1050):
        pool.cancel(replace(key, owner=99, submission_id=str(i)))

    async def run():
        return {}

    assert not pool.start(replace(key, owner=99), "busy", run)
    assert pool.start(key, "available", run)
    await pool.release()


@pytest.mark.parametrize("other_owners", [False, True])
async def test_saturated_cancellation_keeps_the_paid_task_identity(key, other_owners):
    pool = PreparedAnswers()

    async def run():
        return {}

    assert pool.start(key, "packet", run)
    for i in range(1050):
        pool.cancel(replace(key, owner=i if other_owners else key.owner, submission_id=str(i)))
    assert pool.cancel(key)
    with pytest.raises(HTTPException) as error:
        pool.claim(key, "packet")
    assert error.value.status_code == 409
    await pool.release()


@pytest.mark.parametrize("body", [b"not-json", b"null", b"[]"])
async def test_bad_workflow_payload_is_a_gateway_error(monkeypatch, body):
    factory = httpx.AsyncClient

    async def handle(request):
        return httpx.Response(200, content=body)

    monkeypatch.setattr(
        studio_workflow, "get_settings",
        lambda: SimpleNamespace(jiuwen_url="http://local-test", jiuwen_service_token="local-only"),
    )
    monkeypatch.setattr(studio_workflow.httpx, "AsyncClient", lambda **kw: factory(transport=httpx.MockTransport(handle)))
    with pytest.raises(HTTPException) as error:
        await studio_workflow.invoke_workflow({"request_id": "one", "purpose": "live_turn"})
    assert error.value.status_code == 502
