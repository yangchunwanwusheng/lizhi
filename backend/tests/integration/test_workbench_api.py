"""真实 HTTP、沙盒与两种数据库的工作台契约。"""

import asyncio
import json
import os
import socket
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import sandbox_runner
from proofpilot.domain.budget import ledger
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.repository import owned, records_for
from proofpilot.domain.studio_budget import remaining_for_studio
from proofpilot.domain.workbench import register_interview_challenge
from proofpilot.domain.workbench_tasks import CATALOG, LEGACY_TICKET_TASK, TICKET_REPRACTICE, TICKET_TASK, TICKET_TASKS

WORKBENCH = "/api/workbench"
PASSING = TICKET_TASKS[TICKET_TASK]["demo_source"]
RETEST = "lab-py-tool-guard-retest-1"
INVALID = "import os\ndef submit_ticket_with_retry(requests, gateway_outcomes):\n    return []\n"


@pytest.fixture(params=["sqlite", "postgresql"])
async def live_api(request, tmp_path):
    """用回环 HTTP 访问隔离数据库和真实应用。"""
    url = f"sqlite+aiosqlite:///{(tmp_path / 'workbench.db').as_posix()}"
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
    """创建真实的候选人和拥有者隔离的任务。"""
    login = await client.post("/api/auth/demo")
    login.raise_for_status()
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    mission = await client.post(
        "/api/proofpilot/missions",
        json={
            "title": "工单实战",
            "role_id": "agent-app-dev",
            "daily_minutes": 30,
        },
    )
    mission.raise_for_status()
    mid = mission.json()["id"]
    async with db_manager.get_async_session_context() as db:
        uid = (await db.get(Mission, mid)).user_id
    return mid, uid


async def register_home(client, mid, **kwargs):
    """登记普通题并返回挑战与 API 响应。"""
    context = {
        "mission_id": mid,
        "challenge_id": uuid4().hex,
        "entry_source": "home",
        "mode": "code",
        "task_id": TICKET_TASK,
        **kwargs,
    }
    return context, await client.post(f"{WORKBENCH}/challenges", json=context)


async def records(mid):
    """重新读取已提交到数据库的记录。"""
    async with db_manager.get_async_session_context() as db:
        return await records_for(db, mid)


async def change_session(client, mid, operation, revision):
    """通过面试端点提交时钟状态。"""
    payload = {"operation": operation, "expected_revision": revision}
    if operation == "start":
        payload["duration_minutes"] = 30
    response = await client.post(f"/api/studio/interview-session/{mid}", json=payload)
    response.raise_for_status()
    return response.json()


async def issue(mid, uid, session_id, mode="code"):
    """通过面试模块可调用的服务端入口发出挑战。"""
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


@pytest.mark.asyncio
async def test_practice_receipts_budget_and_ownership(live_api):
    """试跑无作答，正式判分按最终代码写入且可重放。"""
    client = live_api
    mid, uid = await workspace(client)
    tasks = (await client.get(f"{WORKBENCH}/tasks")).json()["tasks"]
    assert TICKET_TASK in {task["id"] for task in tasks} and RETEST not in {task["id"] for task in tasks}
    _, restricted = await register_home(client, mid, task_id=RETEST)
    assert restricted.status_code == 400, restricted.text
    _, forged = await register_home(client, mid, entry_source="interview", mode_locked=True)
    assert forged.status_code == 403

    ctx, first = await register_home(client, mid)
    assert first.status_code == 200, first.text
    ch = ctx["challenge_id"]
    same = await client.post(f"{WORKBENCH}/challenges", json=ctx)
    assert same.json() == first.json()
    different = await client.post(f"{WORKBENCH}/challenges", json={**ctx, "mode": "vibe"})
    assert different.status_code == 409

    operation = {"mission_id": mid, "challenge_id": ch, "mode": "vibe", "task_id": RETEST}
    for source in (PASSING, INVALID):
        response = await client.post(f"{WORKBENCH}/run", json={**operation, "source": source})
        assert response.status_code == 200, response.text
        assert response.json()["passed"] == (source == PASSING)
        assert "达到重试上限" not in response.text
    assert not any(row.kind == "attempt" for row in await records(mid))

    payload = {**operation, "request_id": uuid4().hex, "source": PASSING + "\n# 最终版本\n"}
    response = await client.post(f"{WORKBENCH}/submit", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["passed"] and result["mode"] == "vibe"
    assert "最终版本" in result["starter_diff"] and result["source"] == payload["source"]
    assert (await client.post(f"{WORKBENCH}/submit", json=payload)).json() == result
    assert (await client.post(f"{WORKBENCH}/submit", json={**payload, "source": INVALID})).status_code == 409
    assert (await client.post(f"{WORKBENCH}/skip", json={**operation, "request_id": uuid4().hex})).status_code == 409
    restored = await client.get(f"{WORKBENCH}/challenges/{ch}", params={"mission_id": mid})
    assert restored.json()["result"] == result
    history = await client.get(f"{WORKBENCH}/submissions", params={"mission_id": mid, "challenge_id": ch})
    assert history.json()["submissions"] == [result]
    async with db_manager.get_async_session_context() as db:
        mission = await owned(db, mid, uid)
        found = [row for row in await records_for(db, mid) if row.kind == "attempt"]
        assert [row.id for row in found] == [result["record_id"]]
        assert "mode" not in found[0].data and found[0].data["workbench_mode"] == "vibe"
        balance = await ledger.view(db, mission)
        remaining = remaining_for_studio(balance, found)
        assert remaining["minutes"] == balance["accounts"]["minutes"]["remaining"] - 8
        assert remaining["executions"] == balance["accounts"]["executions"]["remaining"] - 1

    studio = (await client.get(f"/api/studio/state/{mid}")).json()
    assert TICKET_TASK not in studio["passed_lab_ids"]
    assert all(item["task_id"] != TICKET_TASK for item in studio["lab_attempts"])

    other_mid, _ = await workspace(client)
    for path, mission in (
        (f"challenges/{ch}", mid),
        (f"challenges/{ch}", other_mid),
        (f"submissions/{result['record_id']}", other_mid),
        ("submissions", mid),
    ):
        assert (await client.get(f"{WORKBENCH}/{path}", params={"mission_id": mission})).status_code == 404


@pytest.mark.asyncio
async def test_home_resubmission_keeps_attempts_and_latest_result(live_api):
    """自主练习交卷后可调试、切换模式和重交，重放旧请求不覆盖新成绩。"""
    client = live_api
    mid, _ = await workspace(client)
    base, _ = await register_home(client, mid)
    first = {**base, "request_id": uuid4().hex, "source": INVALID}
    second = {**base, "request_id": uuid4().hex, "source": PASSING, "mode": "vibe"}
    url = f"{WORKBENCH}/submit"
    old = (await client.post(url, json=first)).json()
    assert not old["passed"]
    assert (await client.post(f"{WORKBENCH}/run", json={**base, "source": PASSING})).json()["passed"]
    latest = (await client.post(url, json=second)).json()
    assert latest["passed"] and latest["record_id"] != old["record_id"]
    assert (await client.post(url, json=first)).json() == old
    assert (await client.post(url, json=second)).json() == latest
    params = {"mission_id": mid, "challenge_id": base["challenge_id"]}
    history = (await client.get(f"{WORKBENCH}/submissions", params=params)).json()["submissions"]
    assert {item["record_id"] for item in history} == {old["record_id"], latest["record_id"]}
    restored = await client.get(f"{WORKBENCH}/challenges/{base['challenge_id']}", params={"mission_id": mid})
    assert restored.json()["result"] == latest
    items = (await client.get(f"{WORKBENCH}/library")).json()["items"]
    assert len(items) == 1 and items[0]["passed"] and items[0]["mode"] == "vibe"


@pytest.mark.asyncio
async def test_vibe_advice_followup_in_resumed_interview(live_api):
    """从面试发题，咨询后手写通过，再读面试状态核对原题的返场追问。"""
    client = live_api
    mid, _ = await workspace(client)
    path = f"/api/studio/interview-session/{mid}"

    async def post(url, **body):
        response = await client.post(url, json=body)
        response.raise_for_status()
        return response.json()

    plan = {
        "profile": {"role": "AI应用开发"}, "minutes": 10,
        "stages": [{"id": "vibe", "minutes": 5}, {"id": "questions", "minutes": 5}],
    }
    session = await post(path, operation="start", duration_minutes=10, expected_revision=0, plan=plan)
    first = await post(path + "/answer", session_id=session["session_id"], expected_revision=1, answer="先测重复投递。")
    opened = await post(path + "/challenge", expected_revision=2, turn_id=first["turn_id"], workbench=True)
    lab = opened["challenge"]
    assert lab["lab_id"] == "agent-python-idempotent-deliveries"
    ctx = dict(mission_id=mid, challenge_id=lab["id"])
    advice = await post(
        f"{WORKBENCH}/vibe/propose", **ctx, request_id=uuid4().hex, intent="advice",
        source=CATALOG[lab["lab_id"]]["starter"], instruction="检查重复投递的边界", allow_offline_demo=True,
    )
    assert advice["status"] == "advised"
    source = """def process_deliveries(records):
    seen = {}
    results = []
    effects = []
    for task, request, content in records:
        key = (task, request)
        if key in seen:
            results.append("replay" if seen[key] == content else "conflict")
        else:
            seen[key] = content
            effects.append([task, request, content])
            results.append("accept")
    return [results, effects]
"""
    saved = await post(f"{WORKBENCH}/submit", **ctx, request_id=uuid4().hex, source=source)
    assert saved["passed"] and saved["ai_assisted"] and saved["provided_advice"] == 1
    assert saved["applied_proposals"] == saved["provided_proposals"] == 0
    state = (await client.get(f"/api/studio/state/{mid}")).json()
    assert state["interview_session"]["status"] == "running"
    turn = state["counterfactual_turns"][0]
    receipt = turn["challenge_receipt"]
    assert receipt["attempt_id"] == saved["record_id"] and receipt["hinted"]
    expected = f"这次通过了{saved['total_count']}项中的{saved['passed_count']}项。看过文字建议后，你会另外补哪个例子来核对它？"
    assert turn["followup_question"] == receipt["question"] == expected


@pytest.mark.asyncio
async def test_interview_order_and_single_terminal(live_api, monkeypatch):
    """结束面试和挑战终结经真实双连接裁决，先终结的结果仍可回放。"""
    client = live_api
    mid, uid = await workspace(client)
    clock = await change_session(client, mid, "start", 0)
    first = await issue(mid, uid, clock["session_id"])
    second = await issue(mid, uid, clock["session_id"])
    third = await issue(mid, uid, clock["session_id"])
    fourth = await issue(mid, uid, clock["session_id"])
    for endpoint in ("run", "submit", "skip"):
        rejected = await client.post(
            f"{WORKBENCH}/{endpoint}",
            json={
                **first,
                "mode": "vibe",
                "mode_locked": False,
                "source": PASSING,
                "request_id": uuid4().hex,
            },
        )
        assert rejected.status_code == 403

    payload = {**first, "request_id": uuid4().hex, "source": PASSING}
    skipped_payload = {**first, "request_id": uuid4().hex}
    submitted, skipped = await asyncio.gather(
        client.post(f"{WORKBENCH}/submit", json=payload),
        client.post(f"{WORKBENCH}/skip", json=skipped_payload),
    )
    assert sorted((submitted.status_code, skipped.status_code)) == [200, 409]
    winner_payload = payload if submitted.is_success else skipped_payload
    winner_path = "submit" if submitted.is_success else "skip"
    winner = (submitted if submitted.is_success else skipped).json()
    second_result = await client.post(
        f"{WORKBENCH}/skip", json={**second, "request_id": uuid4().hex, "reason": "继续口答"}
    )
    assert second_result.is_success and second_result.json()["challenge_id"] != winner["challenge_id"]

    submit_first = {**fourth, "request_id": uuid4().hex, "source": PASSING}
    saved = await client.post(f"{WORKBENCH}/submit", json=submit_first)
    assert saved.is_success and saved.json()["passed"]

    started, release = asyncio.Event(), asyncio.Event()
    real_execute = sandbox_runner.execute

    async def wait_before_sandbox(task, source):
        started.set()
        await release.wait()
        return await real_execute(task, source)

    monkeypatch.setattr(sandbox_runner, "execute", wait_before_sandbox)
    finish = asyncio.create_task(
        client.post(f"{WORKBENCH}/submit", json={**third, "request_id": uuid4().hex, "source": PASSING})
    )
    try:
        await asyncio.wait_for(started.wait(), 3)
        clock = await change_session(client, mid, "finish", clock["revision"])
        assert clock["status"] == "finished"
    finally:
        release.set()
        rejected = await finish
    assert rejected.status_code == 409
    assert (await client.post(f"{WORKBENCH}/{winner_path}", json=winner_payload)).json() == winner
    rows = [row for row in await records(mid) if row.data.get("source_channel") == "workbench"]
    assert (await client.post(f"{WORKBENCH}/submit", json=submit_first)).json() == saved.json()
    assert {row.id for row in rows} == {
        winner["record_id"],
        second_result.json()["record_id"],
        saved.json()["record_id"],
    }
    cards = await client.get(
        f"{WORKBENCH}/challenges", params={"mission_id": mid, "interview_session_id": clock["session_id"]}
    )
    by_challenge = {card["challenge_id"]: card["result"] for card in cards.json()["challenges"]}
    assert by_challenge == {
        first["challenge_id"]: winner,
        second["challenge_id"]: second_result.json(),
        third["challenge_id"]: None,
        fourth["challenge_id"]: saved.json(),
    }
    assert next(row for row in rows if row.id == second_result.json()["record_id"]).kind == "skip"

    # 第二场开始后，第一场仍按自身状态裁决。
    await change_session(client, mid, "start", clock["revision"])
    response = await client.post(f"{WORKBENCH}/skip", json={**third, "request_id": uuid4().hex})
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_report_origin_and_old_retest(live_api):
    """从旧实验作答和口头回答分别关联复练，保留独立复测入口。"""
    client = live_api
    mid, _ = await workspace(client)
    missing = await register_home(client, mid, entry_source="report", task_id=TICKET_REPRACTICE)
    assert missing[1].status_code == 400
    fixture = await client.get("/api/studio/labs")
    old_task = next(task for task in fixture.json()["labs"] if task["independent_retest"])
    response = await client.post(
        "/api/studio/labs/run",
        json={
            "mission_id": mid,
            "lab_id": old_task["id"],
            "source": old_task["starter"],
        },
    )
    assert response.status_code == 200, response.text
    async with db_manager.get_async_session_context() as db:
        old_attempt = await db.scalar(select(Record).filter_by(mission_id=mid, kind="attempt"))
        assert old_attempt.data["independent_retest"]
        parent_id = old_attempt.id
        answer = Record(mission_id=mid, kind="answer", data={"answer": "重试即可"})
        db.add(answer)
        await db.commit()
        turn_id = answer.id

    for lineage in ({"parent_attempt_id": parent_id}, {"source_turn_id": turn_id}):
        ctx, response = await register_home(
            client,
            mid,
            entry_source="report",
            task_id=TICKET_REPRACTICE,
            source_report_id=mid,
            source_feedback_id="report-feedback",
            **lineage,
        )
        assert response.status_code == 200, response.text
        finished = await client.post(
            f"{WORKBENCH}/submit",
            json={
                **ctx,
                "request_id": uuid4().hex,
                "source": TICKET_TASKS[TICKET_REPRACTICE]["demo_source"],
            },
        )
        assert finished.status_code == 200 and finished.json()["passed"], finished.text
        assert finished.json()["return_to"] == {"tab": "report", "anchor": "report-feedback"}
        history = await client.get(f"{WORKBENCH}/submissions", params={"mission_id": mid, **lineage})
        assert history.json()["submissions"] == [finished.json()]
    ctx, response = await register_home(
        client, mid, entry_source="report", source_turn_id=turn_id, task_id=TICKET_REPRACTICE, mode_locked=True
    )
    assert response.is_success and response.json()["mode_locked"]
    assert response.json()["return_to"] == {"tab": "report", "anchor": f"turn-{turn_id}"}
    different_mode = await client.post(f"{WORKBENCH}/run", json={**ctx, "mode": "vibe", "source": PASSING})
    assert different_mode.status_code == 403
    replay = await client.post(f"{WORKBENCH}/challenges", json={**ctx, "source_report_id": mid})
    assert replay.json() == response.json()
    result = await client.post(f"{WORKBENCH}/skip", json={**ctx, "request_id": uuid4().hex})
    assert result.is_success and result.json()["source_report_id"] == mid
    studio = (await client.get(f"/api/studio/state/{mid}")).json()
    assert old_task["id"] in {item["task_id"] for item in studio["lab_attempts"]}
    _, bad_kind = await register_home(client, mid, entry_source="report", source_turn_id=parent_id)
    assert bad_kind.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout", [True, False])
async def test_provider_interruption_is_not_a_bad_proposal(live_api, monkeypatch, timeout):
    """中断时只结算一次未知用量，重试读取同一回执，不生成虚假提案。"""
    from types import SimpleNamespace

    from proofpilot.domain import workbench_proposals

    mid, _ = await workspace(live_api)
    ctx, registered = await register_home(live_api, mid)
    payload = {
        "mission_id": mid,
        "challenge_id": ctx["challenge_id"],
        "source": registered.json()["task"]["starter"],
        "request_id": uuid4().hex,
        "instruction": "保留函数签名",
    }
    calls = []

    async def interrupted(**kwargs):
        calls.append(kwargs)
        if timeout:
            raise TimeoutError
        return None, {"mode": "llm_fallback", "usage_complete": False, "error": "ConnectError"}

    monkeypatch.setattr(workbench_proposals, "get_settings", lambda: SimpleNamespace(llm_configured=True))
    monkeypatch.setattr(workbench_proposals, "call_llm_json", interrupted)
    url = f"{WORKBENCH}/vibe/propose"
    result = (await live_api.post(url, json=payload)).json()
    assert result["status"] == "interrupted_unknown"
    assert not result.get("proposal_id") and not result["usage"]["usage_complete"]
    assert (await live_api.post(url, json=payload)).json() == result
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_proposals_replay_and_assistance(live_api, monkeypatch):
    """离线与真实拟真供应商响应经同一 HTTP 与账本路径保存。"""
    from dataclasses import replace

    from proofpilot.core.config import get_settings
    from proofpilot.domain import llm_client, workbench_proposals

    client = live_api
    mid, uid = await workspace(client)
    ctx, registered = await register_home(client, mid)
    assert registered.is_success
    body = {
        "mission_id": mid,
        "challenge_id": ctx["challenge_id"],
        "source": registered.json()["task"]["starter"],
        "request_id": uuid4().hex,
        "instruction": "按情况先判断是否要重试",
    }
    url = f"{WORKBENCH}/vibe/propose"
    offline_settings = replace(get_settings(), llm_base_url="", llm_api_key="", llm_model="")
    assert (await client.post(url, json={**body, "instruction": "  "})).status_code == 422
    monkeypatch.setattr(workbench_proposals, "get_settings", lambda: offline_settings)
    result = (await client.post(url, json=body)).json()
    assert result["status"] == "unconfigured" and not result.get("proposal_id")
    assert result["vibe_quota"]["used"] == 0
    demo = {**body, "request_id": uuid4().hex, "allow_offline_demo": True}
    result = (await client.post(url, json=demo)).json()
    assert result["provider_status"] == "offline_demo" and result["usage"]["total_tokens"] == 0
    assert result["vibe_quota"]["used"] == 0
    assert (await client.post(url, json=demo)).json() == result

    second, second_response = await register_home(client, mid)
    assert second_response.is_success
    wrong = await client.post(
        f"{WORKBENCH}/submit",
        json={
            **second,
            "request_id": uuid4().hex,
            "source": result["source"],
            "accepted_proposal_ids": [result["proposal_id"]],
        },
    )
    assert wrong.status_code == 404
    final = await client.post(
        f"{WORKBENCH}/submit",
        json={
            **ctx,
            "request_id": uuid4().hex,
            "source": result["source"] + "\n# checked\n",
            "accepted_proposal_ids": [result["proposal_id"]],
        },
    )
    assert final.is_success and final.json()["mode"] == "code" and final.json()["ai_assisted"]
    assert "# checked" in final.json()["human_post_edit_diff"]
    assert final.json()["provided_proposals"]==1
    assert final.json()["applied_proposals"]==1
    # 看过方案并未直接采用。保留帮助的事实，不能编造采纳轨迹或计为独立复测。
    extra, _ = await register_home(client,mid)
    shown = await client.post(url,json={**demo,"challenge_id":extra["challenge_id"],"request_id":uuid4().hex})
    assert shown.json()["status"]=="proposed"
    viewed=await client.post(f"{WORKBENCH}/submit",json={**extra,"request_id":uuid4().hex,"source":demo["source"]})
    assert viewed.is_success and viewed.json()["provided_proposals"]==1
    assert viewed.json()["ai_assisted"] and viewed.json()["applied_proposals"]==0
    assert not viewed.json().get("vibe_trace") and not viewed.json().get("human_post_edit_diff")

    async with db_manager.get_async_session_context() as db:
        balance = await ledger.view(db, await owned(db, mid, uid))
        assert balance["accounts"]["tokens"]["committed"] == 0

    clock = await change_session(client, mid, "start", 0)
    locked = await issue(mid, uid, clock["session_id"])
    assert (await client.post(url, json={**demo, **locked, "request_id": uuid4().hex})).status_code == 403

    provider = FastAPI()
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []
    behavior = ["invalid"]

    @provider.post("/v1/chat/completions")
    async def completion(request: Request):
        payload = await request.json()
        calls.append(payload)
        if behavior[0] in {"invalid", "blocked"}:
            entered.set()
            await release.wait()
        output = '{"source": "import os"}' if behavior[0] == "ast" else "not JSON"
        envelope = {"choices": [{"message": {"content": output}}]}
        if behavior[0] != "missing":
            envelope["usage"] = {"prompt_tokens": 23, "completion_tokens": 7}
        return envelope

    body = {**body, "challenge_id": second["challenge_id"], "request_id": uuid4().hex}
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        settings = replace(
            offline_settings,
            llm_base_url=f"http://127.0.0.1:{listener.getsockname()[1]}",
            llm_api_key="test-fixture",
            llm_model="test-fixture",
        )
        monkeypatch.setattr(workbench_proposals, "get_settings", lambda: settings)
        monkeypatch.setattr(llm_client, "get_settings", lambda: settings)
        server = uvicorn.Server(uvicorn.Config(provider, lifespan="off", log_level="error"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(0.01)
            owner = asyncio.create_task(client.post(url, json=body))
            await asyncio.wait_for(entered.wait(), 3)
            retry = await client.post(url, json=body)
            assert retry.json()["status"] == "in_progress"
            assert retry.json()["vibe_quota"]["used"] == 1
            conflict = await client.post(url, json={**body, "instruction": "异载荷"})
            assert conflict.status_code == 409
            release.set()
            invalid = (await owner).json()
            assert invalid["status"] == "invalid_proposal" and invalid["usage"]["usage_complete"]
            assert (await client.post(url, json=body)).json() == invalid
            assert len(calls) == 1 and calls[0]["max_tokens"] == workbench_proposals.MAX_OUTPUT_TOKENS

            behavior[0] = "ast"
            ast = (await client.post(url, json={**body, "request_id": uuid4().hex})).json()
            assert ast["status"] == "ast_rejected" and ast["ast_valid"] is False
            async with db_manager.get_async_session_context() as db:
                balance = await ledger.view(db, await owned(db, mid, uid))
                assert balance["accounts"]["tokens"]["reserved"] == 0
                assert balance["accounts"]["tokens"]["committed"] == 60

            behavior[0] = "missing"
            missing = (await client.post(url, json={**body, "request_id": uuid4().hex})).json()
            assert missing["usage"]["usage_complete"] is False
            async with db_manager.get_async_session_context() as db:
                balance = await ledger.view(db, await owned(db, mid, uid))
                assert balance["flags"]["missing_usage"]
                assert remaining_for_studio(balance, await records_for(db, mid))["tokens"] is None

            behavior[0] = "blocked"
            entered.clear()
            release.clear()
            interrupted = {**body, "request_id": uuid4().hex}
            owner = asyncio.create_task(client.post(url, json=interrupted))
            await asyncio.wait_for(entered.wait(), 3)
            expires = workbench_proposals.utc_now() + workbench_proposals.PROPOSAL_LEASE
            monkeypatch.setattr(workbench_proposals, "utc_now", lambda: expires)
            expired = await client.get(f"/api/studio/state/{mid}")
            assert expired.is_success, expired.text
            async with db_manager.get_async_session_context() as db:
                balance = await ledger.view(db, await owned(db, mid, uid))
                assert balance["accounts"]["tokens"]["reserved"] == 0
                request_row = await db.scalar(
                    select(Record).filter_by(mission_id=mid, request_id=f"wb:prop_req:{interrupted['request_id']}")
                )
                assert request_row.data["status"] == "interrupted_unknown"
            replay = (await client.post(url, json=interrupted)).json()
            assert replay["status"] == "interrupted_unknown"
            assert (await client.post(url, json=interrupted)).json() == replay
            release.set()
            assert (await owner).json() == replay
            assert len(calls) == 4
            async with db_manager.get_async_session_context() as db:
                balance = await ledger.view(db, await owned(db, mid, uid))
                token_entries = [row for row in balance["entries"] if row["account"] == "tokens"]
                assert balance["accounts"]["tokens"]["reserved"] == 0
                assert len(token_entries) == 4
                assert sum(row["detail"].get("amount_status") == "unknown" for row in token_entries) == 2

            monkeypatch.setenv(ledger.LIMIT_ENV["tokens"], "1")
            rejected = await client.post(url, json={**body, "request_id": uuid4().hex})
            assert rejected.status_code == 409 and rejected.json()["code"] == ledger.CODE_BUDGET_EXCEEDED
            assert len(calls) == 4
            assert (await client.post(url, json=body)).json()["vibe_quota"]["used"] == 0
        finally:
            release.set()
            server.should_exit = True
            await serving


@pytest.mark.asyncio
async def test_vibe_last_prompt_and_resubmit(live_api, monkeypatch):
    """并发竞争最后一个名额时只发出一次请求。提交、重载、回查均不重置。"""
    from proofpilot.domain import workbench_proposals

    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", "2")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1")
    monkeypatch.setenv("LLM_API_KEY", "fixture")
    monkeypatch.setenv("LLM_MODEL", "fixture")
    client = live_api
    mid, _ = await workspace(client)
    ctx, registered = await register_home(client, mid, mode="vibe")
    assert registered.json()["vibe_quota"] == {"used": 0, "limit": 2, "remaining": 2}
    calls = 0
    started, release = asyncio.Event(), asyncio.Event()

    async def model(**_kwargs):
        """保持最后一次生成处于在途状态。"""
        nonlocal calls
        calls += 1
        if calls == 2:
            started.set()
            await asyncio.wait_for(release.wait(), 5)
        return {"source": PASSING, "summary": "检查重复请求是否沿用原编号。"}, {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}

    monkeypatch.setattr(workbench_proposals, "call_llm_json", model)
    url = f"{WORKBENCH}/vibe/propose"
    first = {**ctx, "source": PASSING, "request_id": uuid4().hex, "instruction": "检查重试"}
    assert (await client.post(url, json=first)).json()["vibe_quota"]["remaining"] == 1
    submit = {**ctx, "source": PASSING, "request_id": uuid4().hex}
    assert (await client.post(f"{WORKBENCH}/submit", json=submit)).is_success
    last = {**first, "request_id": uuid4().hex}
    owner = asyncio.create_task(client.post(url, json=last))
    try:
        await asyncio.wait_for(started.wait(), 3)
        response = await client.post(url, json={**first, "request_id": uuid4().hex})
        assert response.status_code == 429 and response.json()["code"] == "vibe_prompt_limit"
        assert response.json()["vibe_quota"]["remaining"] == 0
        assert (await client.post(url, json=last)).json()["status"] == "in_progress"
    finally:
        release.set()
        completed = await owner
    assert completed.json()["vibe_quota"]["used"] == 2
    assert (await client.post(url, json=first)).json()["vibe_quota"]["remaining"] == 0
    demo = {**first, "request_id": uuid4().hex, "allow_offline_demo": True}
    assert (await client.post(url, json=demo)).json()["provider_status"] == "offline_demo"
    again = {**submit, "mode": "code", "request_id": uuid4().hex}
    assert (await client.post(f"{WORKBENCH}/submit", json=again)).is_success
    view = await client.get(f"{WORKBENCH}/challenges/{ctx['challenge_id']}", params={"mission_id": mid})
    assert view.json()["vibe_quota"] == {"limit": 2, "used": 2, "remaining": 0}
    _, other = await register_home(client, mid)
    assert other.json()["vibe_quota"]["remaining"] == 2
    assert calls == 2


@pytest.mark.asyncio
async def test_old_ticket_challenge_keeps_its_original_result_contract(live_api):
    """保留更新前已登记挑战的题面和判分规则。"""
    client = live_api
    mid, _ = await workspace(client)
    ctx, response = await register_home(client, mid)
    assert response.is_success
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(Record).filter_by(mission_id=mid, request_id=f"wb:ch:{ctx['challenge_id']}"))
        row.data = {key: value for key, value in row.data.items() if key != "task_revision"}
        await db.commit()
    restored = await client.get(f"{WORKBENCH}/challenges/{ctx['challenge_id']}", params={"mission_id": mid})
    assert restored.json()["task"]["starter"] == LEGACY_TICKET_TASK["starter"]
    finished = await client.post(
        f"{WORKBENCH}/submit",
        json={
            **ctx,
            "request_id": uuid4().hex,
            "source": LEGACY_TICKET_TASK["demo_source"],
        },
    )
    assert finished.is_success and finished.json()["passed"], finished.text


@pytest.mark.asyncio
@pytest.mark.parametrize("recovery_path", ["challenge", "new_proposal"])
async def test_other_workbench_entries_reconcile_expired_reservation(live_api, monkeypatch, recovery_path):
    """挑战查询和新请求能接管过期预留，原请求键不依赖浏览器存储。"""
    from dataclasses import replace

    from proofpilot.core.config import get_settings
    from proofpilot.domain import workbench_proposals

    client = live_api
    mid, uid = await workspace(client)
    ctx, launched = await register_home(client, mid, mode="vibe")
    assert launched.is_success
    request = {
        "mission_id": mid,
        "challenge_id": ctx["challenge_id"],
        "request_id": uuid4().hex,
        "source": launched.json()["task"]["starter"],
        "instruction": "检查幂等",
        "history": [],
        "allow_offline_demo": False,
        "last_run_result": None,
    }
    configured = replace(get_settings(), llm_base_url="http://127.0.0.1", llm_api_key="test", llm_model="test")
    monkeypatch.setattr(workbench_proposals, "get_settings", lambda: configured)
    calls = 0

    async def process_lost(**_kwargs):
        """模拟占额提交后执行进程中断。"""
        nonlocal calls
        calls += 1
        raise asyncio.CancelledError

    monkeypatch.setattr(workbench_proposals, "call_llm_json", process_lost)
    async with db_manager.get_async_session_context() as db:
        with pytest.raises(asyncio.CancelledError):
            await workbench_proposals.propose(db, uid, **request)
        before = await ledger.view(db, await owned(db, mid, uid))
        assert before["accounts"]["tokens"]["reserved"] > 0

    later = workbench_proposals.utc_now() + workbench_proposals.PROPOSAL_LEASE
    monkeypatch.setattr(workbench_proposals, "utc_now", lambda: later)
    if recovery_path == "challenge":
        recovered = await client.get(f"{WORKBENCH}/challenges/{ctx['challenge_id']}", params={"mission_id": mid})
        assert recovered.is_success
    else:
        next_proposal = await client.post(
            f"{WORKBENCH}/vibe/propose",
            json={
                **request,
                "request_id": uuid4().hex,
                "allow_offline_demo": True,
            },
        )
        assert next_proposal.is_success and next_proposal.json()["provider_status"] == "offline_demo"

    async with db_manager.get_async_session_context() as db:
        after = await ledger.view(db, await owned(db, mid, uid))
        assert after["accounts"]["tokens"]["reserved"] == 0 and after["flags"]["missing_usage"]
    replay = await client.post(f"{WORKBENCH}/vibe/propose", json=request)
    assert replay.json()["status"] == "interrupted_unknown" and calls == 1


@pytest.mark.asyncio
async def test_demo_interview_issue_is_opt_in_and_owner_scoped(live_api, monkeypatch):
    """演示发题默认隐藏，启用后沿已有面试归属、状态和题目约束写入。"""
    client = live_api
    endpoint = f"{WORKBENCH}/demo/interview-challenge"
    monkeypatch.delenv("PROOFPILOT_WORKBENCH_DEMO", raising=False)
    assert (await client.get("/api/system/ready")).json()["workbench_demo_enabled"] is False
    assert (await client.post(endpoint, json={})).status_code == 404

    mid, _ = await workspace(client)
    clock = await change_session(client, mid, "start", 0)
    body = {"mission_id": mid, "interview_session_id": clock["session_id"], "mode": "code"}
    assert (await client.post(endpoint, json=body)).status_code == 404
    monkeypatch.setenv("PROOFPILOT_WORKBENCH_DEMO", "0")
    assert (await client.get("/api/system/ready")).json()["workbench_demo_enabled"] is False
    assert (await client.post(endpoint, json=body)).status_code == 404

    monkeypatch.setenv("PROOFPILOT_WORKBENCH_DEMO", " 1 ")
    assert (await client.get("/api/system/ready")).json()["workbench_demo_enabled"] is True
    auth_header = client.headers.pop("Authorization")
    assert (await client.post(endpoint, json=body)).status_code == 401
    client.headers["Authorization"] = auth_header
    _, forged = await register_home(client, mid, entry_source="interview", mode_locked=True)
    assert forged.status_code == 403
    assert (await client.post(endpoint, json={**body, "task_id": RETEST})).status_code == 400
    assert (await client.post(endpoint, json={**body, "interview_session_id": uuid4().hex})).status_code == 404

    first_response = await client.post(endpoint, json=body)
    assert first_response.is_success, first_response.text
    first = first_response.json()
    assert first["task_id"] == TICKET_TASK and first["entry_source"] == "interview"
    assert first["mode_locked"] is True and first["mode"] == "code" and first["result"] is None
    proposal = await client.post(
        f"{WORKBENCH}/vibe/propose",
        json={
            "mission_id": mid,
            "challenge_id": first["challenge_id"],
            "mode": "vibe",
            "request_id": uuid4().hex,
            "source": "",
            "instruction": "生成演示",
            "allow_offline_demo": True,
        },
    )
    assert proposal.status_code == 403

    paused = await change_session(client, mid, "pause", clock["revision"])
    second_response = await client.post(endpoint, json={**body, "mode": "vibe", "challenge_brief": "恢复测试"})
    assert second_response.is_success, second_response.text
    second = second_response.json()
    assert second["challenge_id"] != first["challenge_id"] and second["mode_locked"] and second["mode"] == "vibe"
    for expected in (first, second):
        restored = await client.get(f"{WORKBENCH}/challenges/{expected['challenge_id']}", params={"mission_id": mid})
        assert restored.json() == expected
    listed = await client.get(
        f"{WORKBENCH}/challenges",
        params={
            "mission_id": mid,
            "interview_session_id": clock["session_id"],
        },
    )
    assert listed.json()["challenges"] == [first, second]

    submitted = await client.post(
        f"{WORKBENCH}/submit",
        json={
            "mission_id": mid,
            "challenge_id": first["challenge_id"],
            "request_id": uuid4().hex,
            "source": PASSING,
        },
    )
    skipped = await client.post(
        f"{WORKBENCH}/skip",
        json={
            "mission_id": mid,
            "challenge_id": second["challenge_id"],
            "request_id": uuid4().hex,
        },
    )
    assert submitted.is_success and submitted.json()["passed"]
    assert skipped.is_success and skipped.json()["status"] == "skipped"
    back = await client.get(
        f"{WORKBENCH}/challenges",
        params={
            "mission_id": mid,
            "interview_session_id": clock["session_id"],
        },
    )
    assert [card["result"] for card in back.json()["challenges"]] == [submitted.json(), skipped.json()]

    await change_session(client, mid, "finish", paused["revision"])
    assert (await client.post(endpoint, json=body)).status_code == 409
    other_mission, _ = await workspace(client)
    for mission_id in (mid, other_mission):
        assert (await client.post(endpoint, json={**body, "mission_id": mission_id})).status_code == 404
    events = [row for row in await records(mid) if row.data.get("action") == "workbench_challenge"]
    assert {row.data["context"]["challenge_id"] for row in events} == {first["challenge_id"], second["challenge_id"]}


@pytest.mark.asyncio
async def test_official_verdict_and_legacy_handback(live_api, monkeypatch):
    """验证六种判定、隐藏边界、持久化和不重跑的旧版回场。"""
    client = live_api
    mid, _ = await workspace(client)
    ctx, registered = await register_home(client, mid, task_id="python-boundary")
    registered.raise_for_status()
    ch = ctx["challenge_id"]
    operation = {"mission_id": mid, "challenge_id": ch}
    source = "def maximum(xs):\n    return max(xs) if xs else None"
    partial = "def maximum(xs):\n    return max(xs) if xs else 0"
    for code, verdict, count in (
        (source, "AC", 10),
        (partial, "WA", 9),
        ("def maximum(", "CE", 0),
        ("def maximum(xs): return 1 / 0", "RE", 0),
        ("def maximum(xs): print(xs)", "OLE", 0),
        ("def maximum(xs):\n    while True: pass", "TLE", 0),
    ):
        response = await client.post(
            f"{WORKBENCH}/run", json={**operation, "source": code, "custom_cases": None}, timeout=20
        )
        response.raise_for_status()
        result = response.json()
        assert (result["verdict"], result["passed_count"], result["total_count"]) == (verdict, count, 10)
        assert result["passed"] is (verdict == "AC")
        public = {"name": "空列表", "passed": verdict == "AC"}
        if not count:
            public["not_run"] = True
        else:
            public.update(expected_preview="null", actual_preview="null" if verdict == "AC" else "0")
        assert result["tests"] == [public]
        assert set(result["hidden_summary"]) == {"total", "passed"}
        assert not {"actual", "expected", "actual_preview", "expected_preview"}.intersection(result)
        assert result["hidden_summary"] == {"total": 9, "passed": 9 if count else 0}
        for private in ("隐藏边界", "全负数", "Traceback", "ZeroDivisionError", "diagnostic", '"actual":', '"expected":' ):
            assert private not in response.text

    payload = {**operation, "source": partial, "request_id": uuid4().hex}
    response = await client.post(f"{WORKBENCH}/submit", json=payload)
    response.raise_for_status()
    original = response.json()
    stats = {"verdict": "WA", "passed_count": 9, "total_count": 10}
    async with db_manager.get_async_session_context() as db:
        row = await db.get(Record, original["record_id"])
        assert stats.items() <= row.data.items()
        assert stats.items() <= row.data["run_result"].items()
        legacy = {key: value for key, value in row.data.items() if key not in stats}
        legacy["run_result"] = {k: v for k, v in legacy["run_result"].items() if k not in stats}
        row.data = legacy
        await db.commit()

    async def no_rerun(*args, **kwargs):
        """重放不得调用执行器。"""
        pytest.fail("旧记录被重新判分")

    monkeypatch.setattr(sandbox_runner, "execute", no_rerun)
    params = {"mission_id": mid}
    detail = await client.get(f"{WORKBENCH}/submissions/{original['record_id']}", params=params)
    assert detail.json() == original
    history = await client.get(f"{WORKBENCH}/submissions", params=params)
    assert history.json()["submissions"] == [original]
    restored = await client.get(f"{WORKBENCH}/challenges/{ch}", params=params)
    assert restored.json()["result"] == original
    assert (await client.post(f"{WORKBENCH}/submit", json=payload)).json() == original
    assert all("verdict" not in row.data for row in await records(mid) if row.kind == "attempt")


@pytest.mark.asyncio
async def test_custom_debug_limits_and_isolation(live_api):
    """调试只执行自定义输入，验证可选期望值、字节上限、原值比对和输出分类。"""
    client = live_api
    mid, _ = await workspace(client)
    ctx, response = await register_home(client, mid, task_id="python-boundary")
    response.raise_for_status()
    base = {"mission_id": mid, "challenge_id": ctx["challenge_id"]}
    echo = "def maximum(xs): return xs['value']"

    async def debug(cases, code=echo):
        """从真实 HTTP 接口请求一次调试。"""
        return await client.post(f"{WORKBENCH}/run", json={**base, "source": code, "custom_cases": cases}, timeout=20)

    case = {"input": [{"value": None}]}
    result = (await debug([case] * 5)).json()
    assert (result["verdict"], result["passed_count"], result["total_count"]) == ("OK", 0, 0)
    assert result["custom"] and not result["passed"] and len(result["custom_results"]) == 5
    assert result["tests"] == [] and result["hidden_summary"] == {"total": 0, "passed": 0}
    item = result["custom_results"][0]
    assert item["passed"] is None and not item["has_expected"] and "expected" not in item
    result = (await debug([case, {**case, "expected": None}, {**case, "expected": 0}])).json()
    assert (result["verdict"], result["passed_count"], result["total_count"]) == ("WA", 1, 2)
    second = result["custom_results"][1]
    assert second["has_expected"] and second["expected"] is second["actual"] is None and second["passed"]
    assert result["custom_results"][2]["passed"] is False

    text = "测" * 2001
    single = {"input": [0], "name": "长结果", "expected": text}
    result = (await debug([single], "def maximum(xs): return '测' * 2001")).json()
    preview = result["custom_results"][0]
    assert result["verdict"] == "AC" and preview["passed"]
    assert preview["actual_truncated"] and preview["actual"] == text[:2000]
    assert preview["name"] == single["name"] and preview["input"] == [0]

    empty_size = len(json.dumps([{"input": [""]}], separators=(",", ":")).encode())
    value = "中" + "a" * (8192 - empty_size - 3)
    bounded = "def maximum(xs): return len(xs)"
    assert (await debug([{"input": [value]}], bounded)).json()["verdict"] == "OK"
    nested = 1
    for _ in range(120):
        nested = [nested]
    deep = await debug([{"input": [nested]}], "def maximum(xs): return xs")
    assert deep.json()["custom_results"][0]["actual"] == nested
    for bad in ([], [case] * 6, [{"input": [value + "x"]}], [{"input": "invalid"}]):
        assert (await debug(bad, bounded)).status_code in {400, 422}

    for code, verdict in (
        ("def maximum(x, y): return 1", "CE"),
        ("def maximum(xs):\n    while True: pass", "TLE"),
        ("def maximum(xs): return 1 / 0", "RE"),
        ("def maximum(xs): return {1}", "OLE"),
        ("def maximum(xs): return '中' * 11000", "OLE"),
        ("def maximum(xs): return input()", "OLE"),
        ("def maximum(xs): return float('nan')", "OLE"),
    ):
        response = await debug([case], code)
        assert response.json()["verdict"] == verdict, response.text
        assert response.json()["passed_count"] == 0 and not response.json()["passed"]
        assert response.json()["custom_results"] == [] and "Traceback" not in response.text
    assert not any(row.kind == "attempt" for row in await records(mid))
    response = await client.post(
        f"{WORKBENCH}/submit", json={**base, "source": echo, "request_id": uuid4().hex, "custom_cases": [case]}
    )
    assert response.json()["verdict"] == "RE" and response.json()["total_count"] == 10
    assert "custom_results" not in response.json()
    further_debug = await debug([case])
    assert further_debug.is_success and further_debug.json()["verdict"] == "OK"
    assert len([row for row in await records(mid) if row.kind == "attempt"]) == 1


@pytest.mark.asyncio
async def test_interview_debug_and_public_examples(live_api):
    """七题有公开样例，运行和暂停期间调试均不消耗提交机会。"""
    client = live_api
    mid, uid = await workspace(client)
    tasks = (await client.get(f"{WORKBENCH}/tasks")).json()["tasks"]
    assert len(tasks) == 7
    for task in tasks:
        bank = CATALOG[task["id"]]
        assert bank["kind"] == "python" and not bank["independent_retest"]
        public = [item for item in bank["tests"] if item.get("public")] or bank["tests"][:1]
        assert task["examples"] == [{k: item[k] for k in ("name", "input", "expected")} for item in public]
        assert task["examples"] and "tests" not in task and "demo_source" not in task

    clock = await change_session(client, mid, "start", 0)
    first = await issue(mid, uid, clock["session_id"])
    other = await issue(mid, uid, clock["session_id"])
    custom = {"source": PASSING, "custom_cases": [{"input": [[], {}], "expected": [[], []]}]}
    payload = {**first, **custom}
    assert (await client.post(f"{WORKBENCH}/run", json={**payload, "mode": "vibe"})).status_code == 403
    for phase in ("running", "paused"):
        if phase == "paused":
            clock = await change_session(client, mid, "pause", clock["revision"])
        official = await client.post(f"{WORKBENCH}/run", json={**first, "source": PASSING})
        assert official.json()["verdict"] == "AC" and official.json()["total_count"] == 5
        for _ in range(2):
            result = (await client.post(f"{WORKBENCH}/run", json=payload)).json()
            assert result["verdict"] == "AC" and result["total_count"] == 1
    assert not any(row.kind == "attempt" for row in await records(mid))
    submitted = await client.post(f"{WORKBENCH}/submit", json={**payload, "request_id": uuid4().hex})
    assert submitted.json()["verdict"] == "AC" and submitted.json()["total_count"] == 5
    assert (await client.post(f"{WORKBENCH}/run", json=payload)).status_code == 409
    skipped = await issue(mid, uid, clock["session_id"])
    skip = await client.post(f"{WORKBENCH}/skip", json={**skipped, "request_id": uuid4().hex})
    assert skip.json()["status"] == "skipped" and "verdict" not in skip.json()
    assert (await client.post(f"{WORKBENCH}/run", json={**skipped, **custom})).status_code == 409
    await change_session(client, mid, "finish", clock["revision"])
    assert (await client.post(f"{WORKBENCH}/run", json={**other, **custom})).status_code == 409
    assert len([row for row in await records(mid) if row.kind == "attempt"]) == 1


@pytest.mark.asyncio
async def test_docker_requested_but_unavailable_preserves_current_attempt(live_api,monkeypatch):
    from proofpilot.domain import sandbox_runner

    client = live_api
    mid,_ = await workspace(client)
    context, response = await register_home(client, mid)
    source = response.json()["task"]["starter"]
    submitted={**context,"source":source,"request_id":uuid4().hex}
    called=[]
    async def local(*args):
        called.append(True)
        raise AssertionError("不得回落到本机执行")
    with monkeypatch.context() as setting:
        setting.setattr(sandbox_runner,"_execute_local_subprocess",local)
        original = sandbox_runner.os.path.exists
        setting.setattr(sandbox_runner.os.path,"exists",lambda p:False if p=="/var/run/docker.sock" else original(p))
        for mode in ["docker","unknown"]:
            setting.setenv("SANDBOX_MODE",mode)
            res=await client.post(f"{WORKBENCH}/submit",json=submitted)
            assert res.status_code==503
            assert "判题" in res.json()["detail"]
        assert not called
    monkeypatch.setenv("SANDBOX_MODE","local")
    assert (await client.post(f"{WORKBENCH}/submit",json=submitted)).is_success


@pytest.mark.asyncio
async def test_private_practice_library_across_targets_contains_only_list_metadata(live_api):
    client=live_api
    mid,_=await workspace(client)
    first,_=await register_home(client,mid)
    another=(await client.post("/api/proofpilot/missions",json={"title":"其他岗位","role_id":"agent-app-dev","daily_minutes":30})).json()["id"]
    second,_=await register_home(client,another,mode="vibe")
    response=await client.post(f"{WORKBENCH}/submit",json={**first,"request_id":uuid4().hex,"source":PASSING})
    assert response.is_success
    r=await client.get(f"{WORKBENCH}/library")
    assert r.status_code==200
    items=r.json()["items"]
    assert {row["mission_id"] for row in items}=={mid,another}
    assert {row["challenge_id"] for row in items}=={first["challenge_id"],second["challenge_id"]}
    assert {row["status"] for row in items}=={"submitted","open"}
    assert all(not set(row).intersection({"tests","source","hidden_summary","starter","vibe_trace"}) for row in items)
    await workspace(client)
    assert (await client.get(f"{WORKBENCH}/library")).json()["items"]==[]


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_frozen_official_cases(live_api, monkeypatch, legacy):
    """首次并发、跨连接读回、改码及重放均按挑战复用同一判题范围。"""
    client = live_api
    mid, _ = await workspace(client)
    ctx, registration = await register_home(client, mid, task_id="python-boundary")
    cid = ctx["challenge_id"]
    if legacy:
        async with db_manager.get_async_session_context() as db:
            row = await db.scalar(select(Record).filter_by(mission_id=mid, request_id=f"wb:ch:{cid}"))
            row.data = {key: value for key, value in row.data.items() if key != "frozen_task"}
            await db.commit()
    original = sandbox_runner._workbench_script
    digests = []

    def capture(source, task, tests):
        """只比较实际传给执行器的用例摘要。"""
        import hashlib

        digests.append(hashlib.sha256(json.dumps(tests, sort_keys=True).encode()).hexdigest())
        return original(source, task, tests)

    monkeypatch.setattr(sandbox_runner, "_workbench_script", capture)
    payload = {"mission_id": mid, "challenge_id": cid, "source": registration.json()["task"]["starter"]}
    if not legacy:
        bad = await client.post(f"{WORKBENCH}/run", json={**payload, "custom_cases": [{"input": []}]})
        assert bad.status_code == 400 and "第 1 条样例需要 1 个参数" in bad.text
        assert not any(r.kind == "attempt" for r in await records(mid))
        fixed = await client.post(f"{WORKBENCH}/run", json={**payload, "custom_cases": [{"input": [[]]}]})
        assert fixed.json()["verdict"] == "OK" and not fixed.json()["passed"]
        digests.clear()
    results = await asyncio.gather(*(client.post(f"{WORKBENCH}/run", json=payload) for _ in range(4)))
    for response in results:
        response.raise_for_status()
    refreshed = await client.get(f"{WORKBENCH}/challenges/{cid}", params={"mission_id": mid})
    scope = refreshed.json()["case_scope_id"]
    if not legacy:
        assert scope == registration.json()["case_scope_id"]
    assert "frozen_task" not in refreshed.text and "隐藏边界" not in refreshed.text
    submit = {**payload, "request_id": uuid4().hex}
    saved = await client.post(f"{WORKBENCH}/submit", json=submit)
    saved.raise_for_status()
    runs = [r.json() for r in [*results, saved]]
    for key in ("task_version", "case_scope_id", "source_sha256", "passed_count", "total_count"):
        assert len({r[key] for r in runs}) == 1
    assert len({r["run_id"] for r in runs}) == 5
    assert runs[0]["case_scope_id"] == scope and runs[0]["total_count"] == 10
    assert (await client.post(f"{WORKBENCH}/submit", json=submit)).json() == saved.json()
    assert len(digests) == 5 and len(set(digests)) == 1
    stored = await records(mid)
    attempt = next(r.data for r in stored if r.kind == "attempt")
    assert attempt["run_result"] == runs[0] | {"run_id": runs[-1]["run_id"]}
    frozen = next(r.data["frozen_task"] for r in stored if r.request_id == f"wb:ch:{cid}")
    assert frozen["case_scope_id"] == scope and len(frozen["tests"]) == 10
    assert "frozen_task" not in saved.text and "隐藏边界" not in saved.text
    _, other = await register_home(client, mid, task_id="python-boundary")
    assert other.json()["case_scope_id"] != scope
    correct = "def maximum(xs): return max(xs) if xs else None"
    result = (await client.post(f"{WORKBENCH}/run", json={**payload, "source": correct})).json()
    assert result["case_scope_id"] == scope and result["passed_count"] == 10
    assert result["source_sha256"] != runs[0]["source_sha256"] and len(set(digests)) == 1


def test_frozen_shortest_cases():
    """独立复测不开放工作台登记，单独验证生成器兼容性。"""
    task = CATALOG["python-retest"]
    fixed = {**task, "tests": sandbox_runner.official_cases(task), "generator_version": 1}
    assert sandbox_runner.official_case_count(fixed) == len(task["tests"]) + 6
    assert sandbox_runner.official_cases(fixed) == fixed["tests"]


@pytest.mark.asyncio
async def test_growth_uses_one_completed_result_per_scope(live_api):
    """五次新提交保留历史和开销，成长分与认证分保持单次结果。"""
    from proofpilot.api.routers import studio
    from proofpilot.domain.bora import compute_skill_tracks
    from proofpilot.domain.reporting.studio_review import project_review

    client = live_api
    mid, uid = await workspace(client)
    ctx, _ = await register_home(client, mid)

    async def submit(code):
        """始终以新请求发起正式判题。"""
        response = await client.post(
            f"{WORKBENCH}/submit", json={**ctx, "request_id": uuid4().hex, "source": code}
        )
        response.raise_for_status()
        return response.json()

    first = await submit(PASSING)
    single, _ = studio._extract_observations_from_records(await records(mid))
    assert len(single) == 1 and single[0]["passed"]
    await asyncio.gather(submit(PASSING), submit(PASSING))
    await submit(PASSING)
    latest = await submit(PASSING)
    rows = await records(mid)
    observations, _ = studio._extract_observations_from_records(rows)
    assert observations == single
    assert compute_skill_tracks(observations) == compute_skill_tracks(single)
    history = project_review(rows, [], {})["other_attempts"]
    assert len(history) == 5
    assert [a["id"] for a in history if a["counts_for_growth"]] == [latest["record_id"]]
    report = (await client.get(f"/api/studio/report/{mid}")).json()
    assert "累计提交 5 次，累计通过 5 次，计入成长轨 1 次" in report["markdown"]
    assert first["case_scope_id"] == latest["case_scope_id"]
    async with db_manager.get_async_session_context() as db:
        balance = await ledger.view(db, await owned(db, mid, uid))
        remaining = remaining_for_studio(balance, rows)
        assert remaining["minutes"] == balance["accounts"]["minutes"]["remaining"] - 8
        assert remaining["executions"] == balance["accounts"]["executions"]["remaining"] - 5

    await submit(TICKET_TASKS[TICKET_TASK]["starter"])
    wrong, _ = studio._extract_observations_from_records(await records(mid))
    assert len(wrong) == 1 and not wrong[0]["passed"]
    await submit(INVALID)
    assert studio._extract_observations_from_records(await records(mid))[0] == wrong
    report = (await client.get(f"/api/studio/report/{mid}")).json()
    assert "累计提交 7 次，累计通过 5 次，计入成长轨 1 次" in report["markdown"]
    await submit(PASSING)
    assert studio._extract_observations_from_records(await records(mid))[0] == single
    ctx, _ = await register_home(client, mid)
    await submit(PASSING)
    assert len(studio._extract_observations_from_records(await records(mid))[0]) == 2

    advice = await client.post(
        f"{WORKBENCH}/vibe/propose",
        json={
            "mission_id": mid, "challenge_id": ctx["challenge_id"], "request_id": uuid4().hex,
            "intent": "advice", "allow_offline_demo": True, "instruction": "看看边界", "source": PASSING,
        },
    )
    assert advice.json()["status"] == "advised"
    ctx["mode"] = "vibe"
    initial = await submit(PASSING)
    ctx["mode"] = "code"
    revised = await submit(PASSING.replace("offsets", "next_index"))
    for receipt in (initial, revised):
        assert receipt["passed"] and receipt["ai_assisted"] and receipt["hinted"]
        assert receipt["provided_advice"] == 1
        assert receipt["provided_proposals"] == receipt["applied_proposals"] == 0
        assert not receipt.get("vibe_trace")
    assert initial["mode"] == "vibe" and revised["mode"] == "code"
    assert initial["source_sha256"] != revised["source_sha256"]
    assert initial["case_scope_id"] == revised["case_scope_id"]
    rows = await records(mid)
    history = {a["id"]: a for a in project_review(rows, [], {})["other_attempts"]}
    assert not history[initial["record_id"]]["counts_for_growth"]
    assert history[revised["record_id"]]["counts_for_growth"]
    helped, _ = studio._extract_observations_from_records(rows)
    assert [item["hinted"] for item in helped] == [False, True]


def test_growth_scope_and_legacy_boundaries():
    """按任务、版本和范围隔离；保留帮助事实、旧记录及独立认证。"""
    from proofpilot.domain.reporting.studio_review import growth_attempts

    def attempt(key, mission="one", **updates):
        """构造已排序的提交历史。"""
        data = dict(source_channel="workbench", entry_source="home", challenge_id="same",
                    task_id=TICKET_TASK, execution="completed", task_version="v1", case_scope_id="a")
        return Record(mission_id=mission, id=key, kind="attempt", data={**data, **updates})

    rows = [
        attempt("help", ai_assisted=True), attempt("latest"), attempt("failed", execution="error"),
        attempt("version", task_version="v2"), attempt("other", case_scope_id="b"),
        attempt("user2", mission="two"), attempt("old1", case_scope_id=None), attempt("old2", case_scope_id=None),
        attempt("retest1", independent_retest=True), attempt("retest2", independent_retest=True),
    ]
    growth = growth_attempts(rows)
    assert set(growth) == {r.id for r in rows} - {"help", "failed"}
    assert growth["latest"]["hinted"] and not growth["user2"].get("hinted")
    assert not rows[1].data.get("hinted")


@pytest.mark.asyncio
async def test_debug_argument_counts(live_api):
    """调用参数按题面校验，未判分、函数声明错误和函数体异常分别处理。"""
    client = live_api
    mid, _ = await workspace(client)
    ctx, _ = await register_home(client, mid)
    base = {"mission_id": mid, "challenge_id": ctx["challenge_id"], "source": PASSING}
    valid = {"input": [[], {}]}
    for args in ([], [[]], [[], {}, 1]):
        response = await client.post(
            f"{WORKBENCH}/run", json={**base, "custom_cases": [valid, {"input": args}]}
        )
        assert response.status_code == 400
        assert f"第 2 条样例需要 2 个参数，当前提供 {len(args)} 个" in response.json()["detail"]
    for source, verdict in (
        (PASSING, "OK"),
        ("def submit_ticket_with_retry(x): return x", "CE"),
        ("def submit_ticket_with_retry(x, y): return 1 / 0", "RE"),
    ):
        run = await client.post(f"{WORKBENCH}/run", json={**base, "source": source, "custom_cases": [valid]})
        assert run.json()["verdict"] == verdict and not run.json()["passed"]
    ctx, _ = await register_home(client, mid, task_id="python-boundary")
    payload = {**base, "challenge_id": ctx["challenge_id"], "source": "def maximum(xs): return len(xs)"}
    run = await client.post(f"{WORKBENCH}/run", json={**payload, "custom_cases": [{"input": [[]], "expected": 0}]})
    assert run.json()["verdict"] == "AC"
    assert not any(r.kind == "attempt" for r in await records(mid))
