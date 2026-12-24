"""Issue #83: Vibe 纯文字建议、边界咨询与服务端帮助记录区分。"""

import asyncio
import os
import socket
from uuid import uuid4

import httpx
import pytest
import uvicorn

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import workbench_proposals
from proofpilot.domain.models import Mission
from proofpilot.domain.repository import records_for
from proofpilot.domain.workbench_tasks import TICKET_TASK, TICKET_TASKS

WORKBENCH = "/api/workbench"
STARTER = TICKET_TASKS[TICKET_TASK]["starter"]
PASSING = TICKET_TASKS[TICKET_TASK]["demo_source"]
INVALID_IMPORT = "import os\ndef submit_ticket_with_retry(requests, gateway_outcomes):\n    return []\n"


@pytest.fixture(params=["sqlite", "postgresql"])
async def live_api(request, tmp_path):
    """用回环 HTTP 访问隔离数据库和真实应用。"""
    url = f"sqlite+aiosqlite:///{(tmp_path / 'workbench_advice.db').as_posix()}"
    if request.param == "postgresql":
        url = os.getenv("WORKBENCH_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("需要专用 PostgreSQL 测试数据库")
    await db_manager.close()
    db_manager.initialize(url)
    await db_manager.create_tables()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(create_app(), lifespan="off", log_level="error"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    if serving.done():
                        serving.result()
                    await asyncio.sleep(0.01)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{listener.getsockname()[1]}", timeout=30) as client:
                yield client
        finally:
            server.should_exit = True
            await serving
            await db_manager.close()


async def workspace(client):
    """创建隔离用户和任务。"""
    login = await client.post("/api/auth/demo")
    login.raise_for_status()
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    mission = await client.post(
        "/api/proofpilot/missions",
        json={"title": "Vibe 文字建议测试", "role_id": "agent-app-dev", "daily_minutes": 30},
    )
    mission.raise_for_status()
    mid = mission.json()["id"]
    async with db_manager.get_async_session_context() as db:
        uid = (await db.get(Mission, mid)).user_id
    return mid, uid


async def register_home(client, mid, **kwargs):
    context = {
        "mission_id": mid,
        "challenge_id": uuid4().hex,
        "entry_source": "home",
        "mode": "vibe",
        "task_id": TICKET_TASK,
        **kwargs,
    }
    resp = await client.post(f"{WORKBENCH}/challenges", json=context)
    assert resp.status_code == 200, resp.text
    return context, resp.json()


def set_fake_llm(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1")
    monkeypatch.setenv("LLM_API_KEY", "fixture")
    monkeypatch.setenv("LLM_MODEL", "fixture")


@pytest.mark.asyncio
async def test_vibe_advice_matrix_and_assistance_distinction(live_api, monkeypatch):
    """覆盖同码有/无说明、仅文字、显式纯咨询忽略代码、有效/非法改码、幂等冲突与帮助记录区分。"""
    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", "10")
    set_fake_llm(monkeypatch)
    client = live_api
    mid, _ = await workspace(client)
    ctx, _ = await register_home(client, mid, mode="vibe")
    url = f"{WORKBENCH}/vibe/propose"
    base = {
        "mission_id": mid,
        "challenge_id": ctx["challenge_id"],
        "source": STARTER,
        "instruction": "只列出超时后重试的边界，不要修改代码",
    }

    next_payload = {"value": None}

    async def model(**_kwargs):
        usage = {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20, "usage_complete": True}
        val = next_payload["value"]
        if val == "timeout":
            raise TimeoutError()
        return val, usage

    monkeypatch.setattr(workbench_proposals, "call_llm_json", model)

    # 1) 同源码 + 有效说明 -> advised（无 source / unified_diff / proposal_id）
    next_payload["value"] = {"source": STARTER, "summary": "边界：请求已建单但响应超时时，重试必须携带同一幂等键。"}
    same_with_summary_req = {**base, "request_id": uuid4().hex}
    r1 = (await client.post(url, json=same_with_summary_req)).json()
    assert r1["status"] == "advised" and r1["ast_valid"] is True
    assert r1["advice_id"] and "幂等键" in r1["summary"]
    assert "source" not in r1 and "unified_diff" not in r1 and "proposal_id" not in r1
    assert r1["vibe_quota"]["used"] == 1
    # 幂等重放
    assert (await client.post(url, json=same_with_summary_req)).json() == r1
    # 同键切换 intent 冲突 409
    assert (await client.post(url, json={**same_with_summary_req, "intent": "advice"})).status_code == 409

    # 2) 同源码 + 空说明 -> no_change
    next_payload["value"] = {"source": STARTER, "summary": "   "}
    r2 = (await client.post(url, json={**base, "request_id": uuid4().hex})).json()
    assert r2["status"] == "no_change" and r2["vibe_quota"]["used"] == 1

    # 3) 仅文字说明（无 source 字段）-> advised
    next_payload["value"] = {"summary": "建议补测空请求列表与全部失败两个场景。"}
    r3 = (await client.post(url, json={**base, "request_id": uuid4().hex})).json()
    assert r3["status"] == "advised" and r3["advice_id"]
    assert "source" not in r3 and "proposal_id" not in r3
    assert r3["vibe_quota"]["used"] == 2

    # 4) 显式 intent="advice" 即使模型附带合法改码，也不得生成可应用提案
    next_payload["value"] = {"source": PASSING, "summary": "注意区分重试前与重试后的终态。"}
    r4 = (await client.post(url, json={**base, "intent": "advice", "request_id": uuid4().hex})).json()
    assert r4["status"] == "advised" and r4["advice_id"]
    assert "source" not in r4 and "unified_diff" not in r4 and "proposal_id" not in r4
    assert r4["vibe_quota"]["used"] == 3

    # 5) 畸形代码改动不得降级成 advised
    next_payload["value"] = {"source": INVALID_IMPORT, "summary": "顺便加了个 import os"}
    r5 = (await client.post(url, json={**base, "intent": "code", "request_id": uuid4().hex})).json()
    assert r5["status"] == "ast_rejected" and r5["ast_valid"] is False
    assert r5["vibe_quota"]["used"] == 3

    # 6) 服务超时 -> interrupted_unknown
    next_payload["value"] = "timeout"
    r6 = (await client.post(url, json={**base, "intent": "advice", "request_id": uuid4().hex})).json()
    assert r6["status"] == "interrupted_unknown" and r6["vibe_quota"]["used"] == 3

    for value in ("not-an-object", {"summary": "   "}, {"source": PASSING}):
        next_payload["value"] = value
        request = {**base, "intent": "advice", "request_id": uuid4().hex}
        failed = (await client.post(url, json=request)).json()
        assert failed["message"] == "模型未返回可用的文字建议。"
        assert failed["vibe_quota"]["used"] == 3
        assert "advice_id" not in failed and "proposal_id" not in failed
        assert (await client.post(url, json=request)).json() == failed

    # 7) 只有文字建议时，提交（即使切回 mode=code）仍保留 ai_assisted=True，但 provided_proposals=0 / applied_proposals=0
    bad_accept = await client.post(
        f"{WORKBENCH}/submit",
        json={
            **ctx,
            "mode": "code",
            "request_id": uuid4().hex,
            "source": PASSING,
            "accepted_proposal_ids": [r1["advice_id"]],
        },
    )
    assert bad_accept.status_code == 404

    sub_advice_only = (
        await client.post(
            f"{WORKBENCH}/submit",
            json={**ctx, "mode": "code", "request_id": uuid4().hex, "source": PASSING},
        )
    ).json()
    assert sub_advice_only["ai_assisted"] is True
    assert sub_advice_only["hinted"] is True
    assert sub_advice_only["provided_advice"] == 3
    assert sub_advice_only["provided_proposals"] == 0
    assert sub_advice_only["applied_proposals"] == 0
    assert not sub_advice_only.get("vibe_trace")

    # 8) 有效改码 -> proposed，且服务端事件区分 workbench_advice 与 workbench_proposal
    next_payload["value"] = {"source": PASSING, "summary": "补齐重试与幂等逻辑"}
    r7 = (await client.post(url, json={**base, "intent": "code", "request_id": uuid4().hex})).json()
    assert r7["status"] == "proposed" and r7["proposal_id"] and r7["unified_diff"]
    sub_with_code = (
        await client.post(
            f"{WORKBENCH}/submit",
            json={
                **ctx,
                "mode": "vibe",
                "request_id": uuid4().hex,
                "source": PASSING,
                "accepted_proposal_ids": [r7["proposal_id"]],
            },
        )
    ).json()
    assert sub_with_code["ai_assisted"] is True
    assert sub_with_code["provided_advice"] == 3
    assert sub_with_code["provided_proposals"] == 1
    assert sub_with_code["applied_proposals"] == 1

    # 9) 离线演示文字建议不占在线配额，但记录 workbench_advice 并置 ai_assisted=True
    ctx2, _ = await register_home(client, mid, mode="vibe")
    demo_adv = (
        await client.post(
            url,
            json={
                "mission_id": mid,
                "challenge_id": ctx2["challenge_id"],
                "source": STARTER,
                "instruction": "请只列出当前代码容易忽略的边界条件，不要修改代码。",
                "intent": "advice",
                "allow_offline_demo": True,
                "request_id": uuid4().hex,
            },
        )
    ).json()
    assert demo_adv["status"] == "advised" and demo_adv["provider_status"] == "offline_demo"
    assert demo_adv["vibe_quota"]["used"] == 0
    assert "source" not in demo_adv and "proposal_id" not in demo_adv
    demo_sub = (
        await client.post(
            f"{WORKBENCH}/submit",
            json={**ctx2, "mode": "code", "request_id": uuid4().hex, "source": PASSING},
        )
    ).json()
    assert demo_sub["ai_assisted"] is True
    assert demo_sub["provided_advice"] == 1
    assert demo_sub["provided_proposals"] == 0
    assert demo_sub["applied_proposals"] == 0

    async with db_manager.get_async_session_context() as db:
        rows = await records_for(db, mid)
        advice_events = [r for r in rows if r.kind == "event" and r.data.get("action") == "workbench_advice"]
        proposal_events = [r for r in rows if r.kind == "event" and r.data.get("action") == "workbench_proposal"]
        assert len(advice_events) == 4
        assert len(proposal_events) == 1
