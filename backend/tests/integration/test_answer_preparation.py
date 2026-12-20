"""语音作答预备协议：真实ASGI和隔离SQLite，模型调用仅用受控异步夹具。"""
import asyncio
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue, live_dialogue
from proofpilot.domain.models import Mission, Receipt, Record


class ControlledWorkflow:
    """可阻塞、释放或失败的本机模型替身，按调用编号区分生成结果。"""

    def __init__(self):
        self.calls = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.finished = asyncio.Event()
        self.fail = False
        self.ignore_cancel = False

    async def generate(self, purpose, mission, instruction, evidence, **extra):
        assert purpose == 'live_turn'
        number = len(self.calls) + 1
        self.calls.append({'number': number, 'answer': extra.get('answer'), 'question': extra.get('question')})
        self.started.set()
        try:
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                if not self.ignore_cancel:
                    raise
                await self.release.wait()
            if self.fail:
                raise HTTPException(504, '合成超时')
            return {'action': 'observe', 'line': f'合成追问第{number}次？', 'evidence_ids': ['reply'], 'engine': 'test'}
        finally:
            self.finished.set()


@pytest.fixture
async def protocol(tmp_path, monkeypatch):
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'prepare.db').as_posix()}")
    await db_manager.create_tables()
    monkeypatch.setenv('JIUWEN_URL', 'http://127.0.0.1:1')
    monkeypatch.setenv('JIUWEN_SERVICE_TOKEN', 'synthetic-local-only')
    monkeypatch.setattr(live_dialogue, 'get_settings', lambda: type('Settings', (), {'jiuwen_configured': True})())
    model = ControlledWorkflow()
    monkeypatch.setattr(interview_dialogue, '_generate', model.generate)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url='http://test') as client:
        auth = await client.post('/api/auth/demo')
        assert auth.status_code == 200
        owner = auth.json()
        client.headers['Authorization'] = 'Bearer ' + owner['access_token']
        created = await client.post('/api/proofpilot/missions', json={
            'title': '合成预备协议', 'role_id': 'agent-app-dev', 'daily_minutes': 30,
        })
        assert created.status_code == 201
        mid = created.json()['id']
        path = f'/api/studio/interview-session/{mid}'
        started = await client.post(path, json={
            'operation': 'start', 'duration_minutes': 15, 'expected_revision': 0,
            'plan': {'profile': {'role': '开发工程师', 'contribution': '我负责本地记录。'},
                     'minutes': 15, 'live': {'kind': 'full'}, 'stages': [{'id': 'resume', 'minutes': 15}]},
        })
        assert started.status_code == 200, started.text
        sid = started.json()['session_id']
        payload = {'session_id': sid, 'expected_revision': 1, 'client_submission_id': uuid4().hex,
                   'interaction_mode': 'voice', 'answer': '我负责本地记录和测试。'}
        try:
            yield client, model, mid, path, payload, owner
        finally:
            model.release.set()
            await asyncio.sleep(0)
    await db_manager.close()


async def snapshot(mid):
    """同场事实和幂等回执的完整内容，预备前后应完全相同。"""
    async with db_manager.get_async_session_context() as db:
        records = (await db.scalars(select(Record).where(Record.mission_id == mid).order_by(Record.id))).all()
        receipts = (await db.scalars(select(Receipt).where(Receipt.mission_id == mid).order_by(Receipt.id))).all()
        return ([(r.id, r.kind, r.request_id, r.data) for r in records],
                [(r.id, r.request_id, r.fingerprint) for r in receipts])


async def wait_started(model):
    await asyncio.wait_for(model.started.wait(), timeout=5)


def assert_queued(response):
    assert response.status_code == 202, response.text
    assert response.json() == {'prepared': True}, response.text


def assert_unsupported(response):
    assert (response.status_code == 202 and response.json() == {'prepared': False}) or response.status_code in (409, 422), response.text


def assert_no_stale(response):
    if response.status_code == 200:
        assert response.json()['followup_question'] == '合成追问第2次？', response.text
    else:
        assert response.status_code in (400, 403, 404, 409, 422, 502, 503, 504), response.text


@pytest.mark.asyncio
@pytest.mark.parametrize('medium', ['voice', 'video'])
async def test_prepare_is_nonblocking_readonly_and_same_confirmation_uses_one_generation(protocol, medium):
    client, model, mid, path, payload, _ = protocol
    payload['interaction_mode'] = medium
    before = await snapshot(mid)
    response = await asyncio.wait_for(client.post(path + '/prepare-answer', json=payload), timeout=5)
    assert_queued(response)
    await wait_started(model)
    assert await snapshot(mid) == before, '预备不能产生事实、幂等回执或推进版本'
    duplicate = await client.post(path + '/prepare-answer', json=payload)
    assert_queued(duplicate)
    assert len(model.calls) == 1
    confirmation = asyncio.create_task(client.post(path + '/answer', json=payload))
    await asyncio.sleep(0)
    model.release.set()
    final = await asyncio.wait_for(confirmation, timeout=5)
    assert final.status_code == 200, final.text
    assert final.json()['followup_question'] == '合成追问第1次？'
    assert len(model.calls) == 1
    replay = await client.post(path + '/answer', json=payload)
    assert replay.status_code == 200 and replay.json()['turn_id'] == final.json()['turn_id']
    assert len(model.calls) == 1
    records, _ = await snapshot(mid)
    assert sum(kind == 'counterfactual_turn' for _, kind, _, _ in records) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [
    {'answer': '我改成了不同的最终回答。'},
    {'board': '新的现场板书'},
    {'speech_uncertain_words': ['本地']},
    {'final_segment_chars': 3},
    {'voice_playbacks': [{'completed_chars': 0, 'end_ms': 0, 'outcome': 'ended'}]},
    {'interaction_mode': 'video'},
])
async def test_changed_final_packet_never_consumes_old_output(protocol, change):
    client, model, _, path, payload, _ = protocol
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)
    model.release.set()
    await asyncio.wait_for(model.finished.wait(), timeout=5)
    response = await client.post(path + '/answer', json={**payload, **change})
    assert_no_stale(response)
    if response.status_code == 200:
        assert len(model.calls) == 2
        assert model.calls[1]['answer'] == change.get('answer', payload['answer'])


@pytest.mark.asyncio
async def test_cancel_inflight_blocks_late_result_from_confirmation(protocol):
    client, model, mid, path, payload, _ = protocol
    model.ignore_cancel = True
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)
    cancel = await client.post(path + '/prepare-answer/cancel', json={
        k: payload[k] for k in ('session_id', 'expected_revision', 'client_submission_id')
    })
    assert cancel.status_code == 200 and cancel.json() == {'cancelled': True}
    model.release.set()
    await asyncio.wait_for(model.finished.wait(), timeout=5)
    assert not any(kind == 'counterfactual_turn' for _, kind, _, _ in (await snapshot(mid))[0])
    response = await client.post(path + '/answer', json=payload)
    assert_no_stale(response)
    if response.status_code == 200:
        assert len(model.calls) == 2


@pytest.mark.asyncio
async def test_cancel_before_prepare_prevents_delayed_request_from_resurrecting(protocol):
    client, model, mid, path, payload, _ = protocol
    before = await snapshot(mid)
    cancel = await client.post(path + '/prepare-answer/cancel', json={
        k: payload[k] for k in ('session_id', 'expected_revision', 'client_submission_id')
    })
    assert cancel.status_code == 200 and cancel.json() == {'cancelled': False}
    late = await client.post(path + '/prepare-answer', json=payload)
    assert (late.status_code == 202 and late.json() == {'prepared': False}) or late.status_code == 409
    assert model.calls == []
    assert await snapshot(mid) == before


@pytest.mark.asyncio
async def test_cross_user_and_revoked_owner_cannot_consume_prepared_result(protocol):
    client, model, mid, path, payload, owner = protocol
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)
    model.release.set()
    await asyncio.wait_for(model.finished.wait(), timeout=5)
    other = (await client.post('/api/auth/demo')).json()
    other_headers = {'Authorization': 'Bearer ' + other['access_token']}
    wrong_user = await client.post(path + '/answer', json=payload, headers=other_headers)
    assert wrong_user.status_code in (403, 404)
    wrong_prepare = await client.post(path + '/prepare-answer', json=payload, headers=other_headers)
    assert wrong_prepare.status_code in (403, 404)
    wrong_cancel = await client.post(path + '/prepare-answer/cancel', json={
        k: payload[k] for k in ('session_id', 'expected_revision', 'client_submission_id')
    }, headers=other_headers)
    assert wrong_cancel.status_code in (403, 404)
    async with db_manager.get_async_session_context() as db:
        mission = await db.get(Mission, mid)
        assert mission.user_id == owner['user']['id']
        mission.user_id = other['user']['id']
        await db.commit()
    revoked = await client.post(path + '/answer', json=payload)
    assert revoked.status_code in (403, 404)
    new_owner = await client.post(path + '/answer', json=payload, headers=other_headers)
    assert_no_stale(new_owner)
    if new_owner.status_code == 200:
        assert len(model.calls) == 2


@pytest.mark.asyncio
async def test_revision_change_and_pause_cannot_use_prepared_result(protocol):
    client, model, _, path, payload, _ = protocol
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)
    model.release.set()
    await asyncio.wait_for(model.finished.wait(), timeout=5)
    paused = await client.post(path, json={'operation': 'pause', 'expected_revision': 1})
    assert paused.status_code == 200, paused.text
    assert (await client.post(path + '/answer', json=payload)).status_code == 409
    resumed = await client.post(path, json={'operation': 'resume', 'expected_revision': 2})
    assert resumed.status_code == 200, resumed.text
    response = await client.post(path + '/answer', json={**payload, 'expected_revision': 3})
    assert_no_stale(response)
    if response.status_code == 200:
        assert len(model.calls) == 2


@pytest.mark.asyncio
async def test_unsupported_text_missing_id_correction_and_source_do_not_prepare(protocol):
    client, model, _, path, payload, _ = protocol
    for change in ({'interaction_mode': 'text'}, {'client_submission_id': None},
                   {'source_check': {'consent': True, 'prediction': 'pass', 'snapshot': 'suite:' + '0' * 64}}):
        assert_unsupported(await client.post(path + '/prepare-answer', json={**payload, **change}))
    assert model.calls == []
    model.release.set()
    first = await client.post(path + '/answer', json=payload)
    assert first.status_code == 200, first.text
    correction = {**payload, 'expected_revision': 2, 'client_submission_id': uuid4().hex,
                  'correction_of': first.json()['turn_id'], 'answer': '我更正此前回答。'}
    assert_unsupported(await client.post(path + '/prepare-answer', json=correction))
    assert len(model.calls) == 1


@pytest.mark.asyncio
async def test_preparation_error_does_not_silently_trigger_second_model_call(protocol):
    client, model, _, path, payload, _ = protocol
    model.fail = True
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)
    model.release.set()
    await asyncio.wait_for(model.finished.wait(), timeout=5)
    response = await client.post(path + '/answer', json=payload)
    assert response.status_code in (502, 503, 504), response.text
    assert response.headers["X-Preparation-State"] == "failed"
    assert len(model.calls) == 1, '原预备失败时不得自动付费再生成'


@pytest.mark.asyncio
async def test_completed_preparation_cannot_survive_explicit_cancel(protocol):
    client, model, _, path, payload, _ = protocol
    assert_queued(await client.post(path + '/prepare-answer', json=payload))
    await wait_started(model)
    model.release.set()
    await asyncio.wait_for(model.finished.wait(), timeout=5)
    cancel = await client.post(path + '/prepare-answer/cancel', json={
        k: payload[k] for k in ('session_id', 'expected_revision', 'client_submission_id')
    })
    assert cancel.status_code == 200 and cancel.json() == {'cancelled': True}
    final = await client.post(path + '/answer', json=payload)
    assert_no_stale(final)
    if final.status_code == 200:
        assert len(model.calls) == 2


@pytest.mark.asyncio
async def test_foreign_session_and_stale_revision_do_not_start_preparation(protocol):
    client, model, mid, path, payload, _ = protocol
    before = await snapshot(mid)
    for change in ({'session_id': uuid4().hex}, {'expected_revision': 99}):
        response = await client.post(path + '/prepare-answer', json={**payload, **change})
        assert_unsupported(response)
    assert model.calls == []
    assert await snapshot(mid) == before
    paused = await client.post(path, json={'operation': 'pause', 'expected_revision': 1})
    assert paused.status_code == 200, paused.text
    response = await client.post(path + '/prepare-answer', json={**payload, 'expected_revision': 2})
    assert_unsupported(response)
    assert model.calls == []


@pytest.mark.asyncio
async def test_concurrent_preparations_and_confirmations_share_one_generation(protocol):
    client, model, mid, path, payload, _ = protocol
    first, second = await asyncio.wait_for(asyncio.gather(
        client.post(path + '/prepare-answer', json=payload),
        client.post(path + '/prepare-answer', json=payload),
    ), timeout=5)
    assert_queued(first)
    assert_queued(second)
    await wait_started(model)
    assert len(model.calls) == 1
    requests = [asyncio.create_task(client.post(path + '/answer', json=payload)) for _ in range(2)]
    await asyncio.sleep(0)
    model.release.set()
    replies = await asyncio.wait_for(asyncio.gather(*requests), timeout=5)
    successes = [r for r in replies if r.status_code == 200]
    assert successes, [r.text for r in replies]
    assert all(r.json()['followup_question'] == '合成追问第1次？' for r in successes)
    assert all(r.status_code in (200, 409) for r in replies), [r.text for r in replies]
    assert len({r.json()['turn_id'] for r in successes}) == 1
    assert len(model.calls) == 1
    final = await client.post(path + '/answer', json=payload)
    assert final.status_code == 200 and final.json()['turn_id'] == successes[0].json()['turn_id']
    assert sum(kind == 'counterfactual_turn' for _, kind, _, _ in (await snapshot(mid))[0]) == 1


@pytest.mark.asyncio
async def test_offline_does_not_trigger_preparation(protocol, monkeypatch):
    client, model, mid, path, payload, _ = protocol
    monkeypatch.delenv('JIUWEN_URL', raising=False)
    monkeypatch.delenv('JIUWEN_SERVICE_TOKEN', raising=False)
    monkeypatch.setattr(live_dialogue, 'get_settings', lambda: type('Settings', (), {'jiuwen_configured': False})())
    before = await snapshot(mid)
    assert_unsupported(await client.post(path + '/prepare-answer', json=payload))
    assert model.calls == []
    assert await snapshot(mid) == before


@pytest.mark.asyncio
async def test_legacy_nonlive_session_does_not_trigger_preparation(protocol):
    client, model, _, _, _, _ = protocol
    created = await client.post('/api/proofpilot/missions', json={
        'title': '合成旧版场次', 'role_id': 'agent-app-dev', 'daily_minutes': 30,
    })
    assert created.status_code == 201
    path = '/api/studio/interview-session/' + created.json()['id']
    started = await client.post(path, json={
        'operation': 'start', 'duration_minutes': 15, 'expected_revision': 0,
        'plan': {'profile': {'role': '开发工程师'}, 'minutes': 15,
                 'stages': [{'id': 'knowledge', 'minutes': 15}]},
    })
    assert started.status_code == 200, started.text
    payload = {'session_id': started.json()['session_id'], 'expected_revision': 1,
               'client_submission_id': uuid4().hex, 'interaction_mode': 'voice', 'answer': '这是本地测试。'}
    assert_unsupported(await client.post(path + '/prepare-answer', json=payload))
    assert model.calls == []


@pytest.mark.asyncio
async def test_confirmed_provisional_id_cannot_generate_after_registry_loss(protocol):
    client, model, _, path, payload, _ = protocol
    headers = {"X-Require-Prepared": "1"}
    unavailable = await client.post(path + "/answer", json=payload, headers=headers)
    assert unavailable.status_code == 409
    assert unavailable.headers["X-Preparation-State"] == "missing"
    assert (await client.post(path + "/prepare-answer", json=payload)).json() == {"prepared": False}
    assert not model.calls
    payload = {**payload, "client_submission_id": uuid4().hex}
    assert_queued(await client.post(path + "/prepare-answer", json=payload))
    await wait_started(model)
    model.release.set()
    result = await client.post(path + "/answer", json=payload, headers=headers)
    assert result.status_code == 200
    replay = await client.post(path + "/answer", json=payload, headers=headers)
    assert replay.status_code == 200 and replay.json() == result.json()
    assert len(model.calls) == 1


@pytest.mark.asyncio
async def test_known_busy_preparation_is_recoverable_without_reissuing(protocol, monkeypatch):
    from proofpilot.domain import interview_dialogue

    client, model, _, path, payload, _ = protocol

    async def busy(*args, **kwargs):
        model.calls.append({"kind": "busy"})
        model.started.set()
        raise HTTPException(429, "合成工作流繁忙")

    monkeypatch.setattr(interview_dialogue, "_generate", busy)
    assert_queued(await client.post(path + "/prepare-answer", json=payload))
    await wait_started(model)
    for _ in range(2):
        response = await client.post(path + "/answer", json=payload, headers={"X-Require-Prepared": "1"})
        assert response.status_code == 429
        assert response.headers["X-Preparation-State"] == "failed"
    assert len(model.calls) == 1


@pytest.mark.asyncio
async def test_unexpected_prepared_error_is_safe_and_explicitly_recoverable(protocol, monkeypatch, caplog):
    from proofpilot.domain import interview_dialogue

    client, model, _, path, payload, _ = protocol

    async def malformed(*args, **kwargs):
        model.calls.append({"kind": "bad-data"})
        model.started.set()
        raise ValueError("不应回显的记录正文")

    monkeypatch.setattr(interview_dialogue, "_generate", malformed)
    assert_queued(await client.post(path + "/prepare-answer", json=payload))
    await wait_started(model)
    response = await client.post(path + "/answer", json=payload, headers={"X-Require-Prepared": "1"})
    assert response.status_code == 502 and response.headers["X-Preparation-State"] == "failed"
    assert "不应回显" not in response.text + caplog.text
    assert len(model.calls) == 1
