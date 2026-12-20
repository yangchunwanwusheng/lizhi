"""准备作答的断线、失败重发及跨账户取消屏障；没有云调用。"""
import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException
from test_answer_preparation import assert_queued, snapshot, wait_started

pytest_plugins = ('test_answer_preparation',)


@pytest.mark.asyncio
async def test_disconnected_confirmation_reuses_the_original_task(protocol, monkeypatch):
    """确认已经认领后断线，同一提交重连必须得到第一次的结果。"""
    client, model, mid, path, payload, _ = protocol
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)

    # 仅在测试中观测认领时刻，防止在请求尚未进入临界区时就取消。
    registry = client._transport.app.state.prepared_answers
    original_claim = registry.claim
    claimed = asyncio.Event()

    def watch_claim(*args, **kwargs):
        value = original_claim(*args, **kwargs)
        claimed.set()
        return value

    monkeypatch.setattr(registry, 'claim', watch_claim)
    interrupted = asyncio.create_task(client.post(path + '/answer', json=payload))
    await asyncio.wait_for(claimed.wait(), timeout=5)
    interrupted.cancel()
    with pytest.raises(asyncio.CancelledError):
        await interrupted

    retry = asyncio.create_task(client.post(path + '/answer', json=payload))
    model.release.set()
    result = await asyncio.wait_for(retry, timeout=5)
    assert result.status_code == 200, result.text
    assert result.json()['followup_question'] == '合成追问第1次？'
    assert len(model.calls) == 1, '同一确认断线重发不能再次生成'
    repeated = await client.post(path + '/answer', json=payload)
    assert repeated.status_code == 200 and repeated.json()['turn_id'] == result.json()['turn_id']
    records, _ = await snapshot(mid)
    assert sum(kind == 'counterfactual_turn' for _, kind, _, _ in records) == 1


@pytest.mark.asyncio
async def test_failed_preparation_replays_error_without_second_generation(protocol):
    """同一预备失败后确认重发保留原错误，不自动购买第二次生成。"""
    client, model, _, path, payload, _ = protocol
    model.fail = True
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)
    model.release.set()
    await asyncio.wait_for(model.finished.wait(), timeout=5)
    first = await client.post(path + '/answer', json=payload)
    assert first.status_code in (502, 503, 504), first.text
    assert len(model.calls) == 1
    second = await client.post(path + '/answer', json=payload)
    assert second.status_code == first.status_code
    assert second.json() == first.json(), '同一提交应重放原错误'
    assert len(model.calls) == 1, '失败后重发不得触发第二次模型调用'


@pytest.mark.asyncio
async def test_other_account_cannot_evict_unexpired_cancellation_barrier():
    """容量已满时应拒绝新工作，不能让另一账户使未过期取消复活。"""
    from proofpilot.domain.answer_preparation import PreparedAnswers, Submission

    registry = PreparedAnswers(ttl=18)
    victim = Submission(1, uuid4().hex, uuid4().hex, 1, uuid4().hex)
    assert registry.cancel(victim) is False
    other_mission, other_session = uuid4().hex, uuid4().hex
    for _ in range(1024):
        other = Submission(2, other_mission, other_session, 1, uuid4().hex)
        try:
            registry.cancel(other)
        except HTTPException as exc:
            assert exc.status_code in (409, 429, 503), '容量不足应明确拒绝'
    calls = []

    async def local_only():
        calls.append('called')
        return {'synthetic': True}

    try:
        accepted = registry.start(victim, 'same-signature', local_only)
    except HTTPException as exc:
        assert exc.status_code in (409, 429, 503)
        accepted = False
    await asyncio.sleep(0)
    try:
        assert accepted is False, '未过期取消标识不能被其他账户挤掉'
        assert calls == [], '已取消的迟到预备不能启动模型'
    finally:
        await registry.release()
