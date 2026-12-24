"""Vibe AI 提示次数限额、并发竞争、每日预算去重与非自主练习终态边界。"""

import asyncio
import os
import socket
from uuid import uuid4

import httpx
import pytest
import uvicorn
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import workbench_proposals
from proofpilot.domain.budget import ledger
from proofpilot.domain.models import Mission
from proofpilot.domain.repository import owned, records_for
from proofpilot.domain.studio_budget import remaining_for_studio
from proofpilot.domain.workbench import register_interview_challenge
from proofpilot.domain.workbench_tasks import TICKET_TASK, TICKET_TASKS

WORKBENCH = "/api/workbench"
PASSING = TICKET_TASKS[TICKET_TASK]["demo_source"]
INVALID = "import os\ndef submit_ticket_with_retry(requests, gateway_outcomes):\n    return []\n"


@pytest.fixture(params=["sqlite", "postgresql"])
async def live_api(request, tmp_path):
    """用回环 HTTP 访问隔离数据库和真实应用。"""
    url = f"sqlite+aiosqlite:///{(tmp_path / 'workbench_quota.db').as_posix()}"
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
    """创建隔离用户和任务，返回 mission_id、user_id 与鉴权头。"""
    login = await client.post("/api/auth/demo")
    login.raise_for_status()
    auth = {"Authorization": f"Bearer {login.json()['access_token']}"}
    client.headers.update(auth)
    mission = await client.post(
        "/api/proofpilot/missions",
        json={
            "title": "配额与重交测试",
            "role_id": "agent-app-dev",
            "daily_minutes": 30,
        },
    )
    mission.raise_for_status()
    mid = mission.json()["id"]
    async with db_manager.get_async_session_context() as db:
        uid = (await db.get(Mission, mid)).user_id
    return mid, uid, auth


async def register_home(client, mid, **kwargs):
    """登记自主练习挑战。"""
    context = {
        "mission_id": mid,
        "challenge_id": uuid4().hex,
        "entry_source": "home",
        "mode": "vibe",
        "task_id": TICKET_TASK,
        **kwargs,
    }
    return context, await client.post(f"{WORKBENCH}/challenges", json=context)


async def start_interview(client, mid):
    """启动面试场次。"""
    response = await client.post(
        f"/api/studio/interview-session/{mid}",
        json={"operation": "start", "expected_revision": 0, "duration_minutes": 30},
    )
    response.raise_for_status()
    return response.json()


async def issue_interview(mid, uid, session_id, mode="vibe"):
    """通过服务端入口登记锁定面试挑战。"""
    async with db_manager.get_async_session_context() as db:
        context = await register_interview_challenge(
            db,
            mission_id=mid,
            user_id=uid,
            challenge_id=uuid4().hex,
            task_id=TICKET_TASK,
            interview_session_id=session_id,
            stage_id="code",
            mode=mode,
        )
    return {"mission_id": mid, "challenge_id": context["challenge_id"]}


def set_offline_llm(monkeypatch):
    """显式清空 LLM 环境变量，避免 .env 影响测试。"""
    for key in (
        "LLM_BASE_URL",
        "BASE_URL",
        "API_URL",
        "LLM_API_KEY",
        "API_KEY",
        "SILICONFLOW_API_KEY",
        "LLM_MODEL",
        "MODEL",
    ):
        monkeypatch.setenv(key, "")


def set_fake_llm(monkeypatch):
    """设置本地占位 LLM 配置。"""
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1")
    monkeypatch.setenv("LLM_API_KEY", "fixture")
    monkeypatch.setenv("LLM_MODEL", "fixture")


@pytest.mark.asyncio
async def test_vibe_quota_true_concurrency_last_slot(live_api, monkeypatch):
    """两个独立连接并发竞争最后一个名额时，仅一次请求进入模型并入账。"""
    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", "1")
    set_fake_llm(monkeypatch)

    mid, uid, auth = await workspace(live_api)
    ctx, registered = await register_home(live_api, mid, mode="vibe")
    assert registered.status_code == 200
    assert registered.json()["vibe_quota"] == {"limit": 1, "used": 0, "remaining": 1}

    calls = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def model(**_kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await asyncio.wait_for(release.wait(), 5)
        return (
            {"source": PASSING + "\n# concurrent\n", "summary": "并发测试"},
            {"prompt_tokens": 11, "completion_tokens": 9, "total_tokens": 20, "usage_complete": True},
        )

    monkeypatch.setattr(workbench_proposals, "call_llm_json", model)

    base_payload = {
        "mission_id": mid,
        "challenge_id": ctx["challenge_id"],
        "source": TICKET_TASKS[TICKET_TASK]["starter"],
        "instruction": "实现重试逻辑",
    }
    url = f"{WORKBENCH}/vibe/propose"
    base_url = str(live_api.base_url)

    async with (
        httpx.AsyncClient(base_url=base_url, headers=auth, timeout=15) as c1,
        httpx.AsyncClient(base_url=base_url, headers=auth, timeout=15) as c2,
    ):
        task1 = asyncio.create_task(c1.post(url, json={**base_payload, "request_id": uuid4().hex}))
        await asyncio.wait_for(started.wait(), 3)
        task2 = asyncio.create_task(c2.post(url, json={**base_payload, "request_id": uuid4().hex}))
        await asyncio.sleep(0.05)
        release.set()
        r1, r2 = await asyncio.gather(task1, task2)

    assert sorted([r1.status_code, r2.status_code]) == [200, 429]
    ok_resp = r1 if r1.status_code == 200 else r2
    limited_resp = r1 if r1.status_code == 429 else r2

    assert ok_resp.json()["status"] == "proposed"
    assert ok_resp.json()["vibe_quota"] == {"limit": 1, "used": 1, "remaining": 0}
    assert limited_resp.json()["code"] == "vibe_prompt_limit"
    assert limited_resp.json()["vibe_quota"] == {"limit": 1, "used": 1, "remaining": 0}
    assert calls == 1

    async with db_manager.get_async_session_context() as db:
        balance = await ledger.view(db, await owned(db, mid, uid))
        vibe_entries = [
            entry
            for entry in balance["entries"]
            if entry["account"] == "tokens" and entry["detail"].get("source") == "workbench_vibe"
        ]
        assert len(vibe_entries) == 1
        assert balance["accounts"]["tokens"]["reserved"] == 0
        assert balance["accounts"]["tokens"]["committed"] == 20


@pytest.mark.asyncio
async def test_vibe_quota_counting_matrix_zero_limit_and_user_isolation(live_api, monkeypatch):
    """核对各类请求是否计次、零配额配置、空白配额回退及跨用户隔离。"""
    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", "5")
    set_offline_llm(monkeypatch)

    mid, uid, _ = await workspace(live_api)
    ctx, registered = await register_home(live_api, mid, mode="vibe")
    assert registered.status_code == 200
    assert registered.json()["vibe_quota"] == {"limit": 5, "used": 0, "remaining": 5}

    url = f"{WORKBENCH}/vibe/propose"
    starter = TICKET_TASKS[TICKET_TASK]["starter"]
    base = {
        "mission_id": mid,
        "challenge_id": ctx["challenge_id"],
        "source": starter,
        "instruction": "补充重试",
    }

    # 空白、超长、未配置、离线演示均不计入在线次数
    assert (await live_api.post(url, json={**base, "request_id": uuid4().hex, "instruction": " \t\n "})).status_code == 422
    assert (await live_api.post(url, json={**base, "request_id": uuid4().hex, "instruction": "x" * 1501})).status_code == 422

    unconf = await live_api.post(url, json={**base, "request_id": uuid4().hex})
    assert unconf.status_code == 200 and unconf.json()["status"] == "unconfigured"
    assert unconf.json()["vibe_quota"]["used"] == 0

    demo = await live_api.post(url, json={**base, "request_id": uuid4().hex, "allow_offline_demo": True})
    assert demo.status_code == 200 and demo.json()["provider_status"] == "offline_demo"
    assert demo.json()["vibe_quota"]["used"] == 0

    # 在线调用矩阵：no_change / invalid_proposal / ast_rejected / interrupted_unknown 均释放提示占位，供应商用量照常结算
    set_fake_llm(monkeypatch)
    behavior = ["no_change"]
    calls = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def model(**_kwargs):
        nonlocal calls
        calls += 1
        mode = behavior[0]
        usage = {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10, "usage_complete": True}
        if mode == "no_change":
            return {"source": starter, "summary": "   "}, usage
        if mode == "invalid":
            return "not-a-dict", usage
        if mode == "ast":
            return {"source": INVALID, "summary": "非法导入"}, usage
        started.set()
        await asyncio.wait_for(release.wait(), 5)
        return {"source": PASSING, "summary": "被中断"}, usage

    monkeypatch.setattr(workbench_proposals, "call_llm_json", model)

    r_no_change = (await live_api.post(url, json={**base, "request_id": uuid4().hex})).json()
    assert r_no_change["status"] == "no_change" and r_no_change["vibe_quota"]["used"] == 0

    behavior[0] = "invalid"
    r_invalid = (await live_api.post(url, json={**base, "request_id": uuid4().hex})).json()
    assert r_invalid["status"] == "invalid_proposal" and r_invalid["vibe_quota"]["used"] == 0

    behavior[0] = "ast"
    r_ast = (await live_api.post(url, json={**base, "request_id": uuid4().hex})).json()
    assert r_ast["status"] == "ast_rejected" and r_ast["vibe_quota"]["used"] == 0

    behavior[0] = "hang"
    hanging_req = {**base, "request_id": uuid4().hex}
    owner = asyncio.create_task(live_api.post(url, json=hanging_req))
    try:
        await asyncio.wait_for(started.wait(), 3)
        expired_now = workbench_proposals.utc_now() + workbench_proposals.PROPOSAL_LEASE
        with monkeypatch.context() as mp:
            mp.setattr(workbench_proposals, "utc_now", lambda: expired_now)
            async with db_manager.get_async_session_context() as db:
                await workbench_proposals.recover_expired(db, uid, mid)
    finally:
        release.set()
        await owner

    replayed = (await live_api.post(url, json=hanging_req)).json()
    assert replayed["status"] == "interrupted_unknown"
    assert replayed["vibe_quota"]["used"] == 0
    assert calls == 4

    # 预算不足返回 409，不增加配额，也不调用模型
    monkeypatch.setenv(ledger.LIMIT_ENV["tokens"], "1")
    budget_denied = await live_api.post(url, json={**base, "request_id": uuid4().hex})
    assert budget_denied.status_code == 409 and budget_denied.json()["code"] == ledger.CODE_BUDGET_EXCEEDED
    assert calls == 4
    view = await live_api.get(f"{WORKBENCH}/challenges/{ctx['challenge_id']}", params={"mission_id": mid})
    assert view.json()["vibe_quota"] == {"limit": 5, "used": 0, "remaining": 5}

    # 跨用户隔离：User B 无法读取或请求 User A 的挑战，自身挑战配额独立
    monkeypatch.delenv(ledger.LIMIT_ENV["tokens"], raising=False)
    async with httpx.AsyncClient(base_url=str(live_api.base_url), timeout=30) as user_b:
        mid_b, _, _ = await workspace(user_b)
        assert (
            await user_b.get(f"{WORKBENCH}/challenges/{ctx['challenge_id']}", params={"mission_id": mid})
        ).status_code == 404
        assert (await user_b.post(url, json={**base, "request_id": uuid4().hex})).status_code == 404
        _, reg_b = await register_home(user_b, mid_b, mode="vibe")
        assert reg_b.status_code == 200
        assert reg_b.json()["vibe_quota"] == {"limit": 5, "used": 0, "remaining": 5}

    # 空白配额环境变量回退默认值 5
    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", "   ")
    view_default = await live_api.get(f"{WORKBENCH}/challenges/{ctx['challenge_id']}", params={"mission_id": mid})
    assert view_default.json()["vibe_quota"]["limit"] == 5

    # 配额为 0 时直接拒绝在线请求（已有 4 次使用记录与全新挑战均 remaining=0），但离线演示仍可用
    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", "0")
    zero_denied = await live_api.post(url, json={**base, "request_id": uuid4().hex})
    assert zero_denied.status_code == 429 and zero_denied.json()["code"] == "vibe_prompt_limit"
    assert zero_denied.json()["vibe_quota"] == {"limit": 0, "used": 0, "remaining": 0}
    zero_ctx, zero_reg = await register_home(live_api, mid, mode="vibe")
    assert zero_reg.json()["vibe_quota"] == {"limit": 0, "used": 0, "remaining": 0}
    zero_base = {**base, "challenge_id": zero_ctx["challenge_id"]}
    zero_fresh_denied = await live_api.post(url, json={**zero_base, "request_id": uuid4().hex})
    assert zero_fresh_denied.status_code == 429 and zero_fresh_denied.json()["code"] == "vibe_prompt_limit"
    assert zero_fresh_denied.json()["vibe_quota"] == {"limit": 0, "used": 0, "remaining": 0}
    assert calls == 4
    zero_demo = await live_api.post(url, json={**zero_base, "request_id": uuid4().hex, "allow_offline_demo": True})
    assert zero_demo.status_code == 200 and zero_demo.json()["provider_status"] == "offline_demo"


@pytest.mark.asyncio
async def test_resubmit_same_code_daily_budget_and_non_home_boundaries(live_api, monkeypatch):
    """自主练习重复提交同题分钟数只扣一次，跳过/归档/面试/复盘保持单次终态边界。"""
    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", "1")
    set_fake_llm(monkeypatch)
    calls = 0

    async def model(**_kwargs):
        nonlocal calls
        calls += 1
        return (
            {"source": PASSING + f"\n# v{calls}\n", "summary": "提案"},
            {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10, "usage_complete": True},
        )

    monkeypatch.setattr(workbench_proposals, "call_llm_json", model)

    client = live_api
    mid, uid, _ = await workspace(client)
    home_ctx, _ = await register_home(client, mid, mode="code")
    submit_url = f"{WORKBENCH}/submit"
    run_url = f"{WORKBENCH}/run"
    propose_url = f"{WORKBENCH}/vibe/propose"

    req1 = {**home_ctx, "request_id": uuid4().hex, "source": INVALID}
    req2 = {**home_ctx, "request_id": uuid4().hex, "source": PASSING}
    req3 = {**home_ctx, "request_id": uuid4().hex, "source": PASSING}
    s1 = (await client.post(submit_url, json=req1)).json()
    s2 = (await client.post(submit_url, json=req2)).json()
    s3 = (await client.post(submit_url, json=req3)).json()

    assert not s1["passed"] and s1["execution"] == "invalid_source"
    assert s2["passed"] and s3["passed"]
    assert len({s1["record_id"], s2["record_id"], s3["record_id"]}) == 3

    subs = (
        await client.get(f"{WORKBENCH}/submissions", params={"mission_id": mid, "challenge_id": home_ctx["challenge_id"]})
    ).json()["submissions"]
    assert {item["record_id"] for item in subs} == {s1["record_id"], s2["record_id"], s3["record_id"]}

    # 重放旧请求不覆盖最新成绩
    assert (await client.post(submit_url, json=req1)).json() == s1
    latest_view = await client.get(f"{WORKBENCH}/challenges/{home_ctx['challenge_id']}", params={"mission_id": mid})
    assert latest_view.json()["result"] == s3

    # 每日预算：同一挑战重交 3 次只扣 1 次 8 分钟，执行次数扣 2 次（s1 为 invalid_source）
    async with db_manager.get_async_session_context() as db:
        mission = await owned(db, mid, uid)
        balance = await ledger.view(db, mission)
        attempts = [row for row in await records_for(db, mid) if row.kind == "attempt"]
        remaining = remaining_for_studio(balance, attempts)
        assert remaining["minutes"] == balance["accounts"]["minutes"]["remaining"] - 8
        assert remaining["executions"] == balance["accounts"]["executions"]["remaining"] - 2

    # 跳过的自主练习保持关闭
    skipped_ctx, _ = await register_home(client, mid, mode="vibe")
    assert (await client.post(f"{WORKBENCH}/skip", json={**skipped_ctx, "request_id": uuid4().hex})).is_success
    assert (await client.post(submit_url, json={**skipped_ctx, "request_id": uuid4().hex, "source": PASSING})).status_code == 409
    assert (await client.post(run_url, json={**skipped_ctx, "source": PASSING})).status_code == 409
    assert (
        await client.post(
            propose_url,
            json={**skipped_ctx, "request_id": uuid4().hex, "source": PASSING, "instruction": "尝试"},
        )
    ).status_code == 409

    continuing = await client.get(f"{WORKBENCH}/challenges", params={"mission_id": mid})
    assert continuing.is_success
    assert home_ctx["challenge_id"] in continuing.text
    assert skipped_ctx["challenge_id"] not in continuing.text

    # report 复练保持单次终态
    report_ctx = {
        "mission_id": mid,
        "challenge_id": uuid4().hex,
        "entry_source": "report",
        "mode": "vibe",
        "task_id": TICKET_TASK,
        "parent_attempt_id": s2["record_id"],
    }
    assert (await client.post(f"{WORKBENCH}/challenges", json=report_ctx)).status_code == 200
    assert (await client.post(submit_url, json={**report_ctx, "request_id": uuid4().hex, "source": PASSING})).is_success
    assert (await client.post(submit_url, json={**report_ctx, "request_id": uuid4().hex, "source": PASSING})).status_code == 409
    assert (await client.post(run_url, json={**report_ctx, "source": PASSING})).status_code == 409
    assert (
        await client.post(
            propose_url,
            json={**report_ctx, "request_id": uuid4().hex, "source": PASSING, "instruction": "尝试"},
        )
    ).status_code == 409

    # interview 挑战保留配额与单次终态
    clock = await start_interview(client, mid)
    interview_ctx = await issue_interview(mid, uid, clock["session_id"], mode="vibe")
    p1 = await client.post(
        propose_url,
        json={**interview_ctx, "request_id": uuid4().hex, "source": PASSING, "instruction": "面试提示1"},
    )
    assert p1.status_code == 200 and p1.json()["vibe_quota"]["remaining"] == 0
    p2 = await client.post(
        propose_url,
        json={**interview_ctx, "request_id": uuid4().hex, "source": PASSING, "instruction": "面试提示2"},
    )
    assert p2.status_code == 429 and p2.json()["code"] == "vibe_prompt_limit"
    assert (await client.post(submit_url, json={**interview_ctx, "request_id": uuid4().hex, "source": PASSING})).is_success
    assert (await client.post(submit_url, json={**interview_ctx, "request_id": uuid4().hex, "source": PASSING})).status_code == 409
    assert (await client.post(run_url, json={**interview_ctx, "source": PASSING})).status_code == 409
    assert (
        await client.post(
            propose_url,
            json={**interview_ctx, "request_id": uuid4().hex, "source": PASSING, "instruction": "提交后提示"},
        )
    ).status_code == 409

    # 已归档任务中先前已提交过的自主练习也不得再写
    async with db_manager.get_async_session_context() as db:
        mission_row = await db.scalar(select(Mission).where(Mission.id == mid))
        mission_row.status = "archived"
        await db.commit()
    assert (await client.post(submit_url, json={**home_ctx, "request_id": uuid4().hex, "source": PASSING})).status_code == 409
    assert (await client.post(run_url, json={**home_ctx, "source": PASSING})).status_code == 409
    assert (
        await client.post(
            propose_url,
            json={**home_ctx, "request_id": uuid4().hex, "source": PASSING, "instruction": "归档后提示"},
        )
    ).status_code == 409
