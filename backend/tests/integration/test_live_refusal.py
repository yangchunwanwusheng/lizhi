"""真实HTTP和SQLite持久化拒谈控制，模型调用用本机夹具。"""
from types import SimpleNamespace

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue, live_dialogue


@pytest.mark.asyncio
async def test_refusal_control_survives_persisted_turn_and_is_not_replayed(tmp_path, monkeypatch):
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'refusal.db').as_posix()}")
    await db_manager.create_tables()
    monkeypatch.setattr(live_dialogue, 'get_settings', lambda: SimpleNamespace(jiuwen_configured=True))
    seen = []

    async def generate(purpose, mission, instruction, evidence, **extra):
        assert purpose == 'live_turn'
        seen.append((evidence, extra['history']))
        if len(seen) == 1:
            return {'action':'pivot', 'line':'聊聊你做的记录。', 'evidence_ids':['reply'], 'refusal_closed':True, 'engine':'test'}
        assert '虚构客户秘密' not in str([evidence, extra['history']])
        assert '本场控制提醒' in str(extra['history'])
        assert '本人主动重新开放' in str(extra['history'])
        return {'action':'observe', 'line':'记录了哪些字段？', 'evidence_ids':['reply'], 'engine':'test'}

    monkeypatch.setattr(interview_dialogue, '_generate', generate)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url='http://test') as client:
            token = (await client.post('/api/auth/demo')).json()['access_token']
            client.headers['Authorization'] = 'Bearer ' + token
            mission = await client.post('/api/proofpilot/missions', json={'title':'本地控制回归', 'role_id':'agent-app-dev', 'daily_minutes':30})
            assert mission.status_code == 201, mission.text
            mid = mission.json()['id']
            path = f'/api/studio/interview-session/{mid}'
            start = await client.post(path, json={'operation':'start', 'duration_minutes':15, 'expected_revision':0,
                'plan':{'profile':{'role':'开发工程师', 'contribution':'我负责本地记录。'}, 'minutes':15,
                    'live':{'kind':'full'}, 'stages':[{'id':'resume','minutes':15}]}})
            assert start.status_code == 200, start.text
            sid = start.json()['session_id']
            first = await client.post(path+'/answer', json={'session_id':sid,'expected_revision':1,'answer':'虚构客户秘密不方便透露。'})
            assert first.status_code == 200, first.text
            assert first.json()['decision']['refusal_closed'] is True
            second = await client.post(path+'/answer', json={'session_id':sid,'expected_revision':2,'answer':'我负责本地记录。'})
            assert second.status_code == 200, second.text
            assert len(seen) == 2
    finally:
        await db_manager.close()
