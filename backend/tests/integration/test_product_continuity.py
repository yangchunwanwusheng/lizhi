"""一份材料的两个目标、回场证据和同题复练不能串场。"""

from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager


@pytest_asyncio.fixture
async def browser(tmp_path, monkeypatch):
    for key in ("JIUWEN_URL", "JIUWEN_SERVICE_TOKEN", "LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'studio.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/"
        ) as http:
            http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]
            m = (await http.post("proofpilot/missions", json={"title": "A", "role": "后端开发"})).json()["id"]
            profile = {"role": "后端开发", "company": "甲公司", "jd": "负责检索评估、订单系统和队列投递"}
            text = "我负责订单工具重试，不负责检索。"
            raw = await http.post(
                "studio/quickscan", json={"mission_id": m, "resume_text": text, "demo_preset": "demo-agent-platform"}
            )
            scan = raw.json()["scan_id"]
            saved = (
                await http.put(
                    f"studio/dossiers/{m}",
                    json={
                        **profile,
                        "scan_id": scan,
                        "example": True,
                        "priority": "队列投递",
                        "projects": [{"name": "订单助手", "contribution": text}],
                        "links": ["https://example.org/jobs/1"],
                        "sources": ["原简历", "甲公司职位要求"],
                    },
                )
            ).json()
            yield http, m, profile, saved["id"], scan
    finally:
        await db_manager.close()


async def test_copy_reuses_project_but_keeps_target_and_answers_private(browser):
    http, mid, profile, version, scan = browser
    url = f"studio/dossiers/{mid}/copy"
    request = {"version": version, "request_id": uuid4().hex}
    res = await http.post(url, json=request)
    assert res.status_code == 200, res.text
    copied = res.json()
    assert (await http.post(url, json=request)).json()["mission"] == copied["mission"]
    assert copied["mission"] != mid and copied["profile"]["scan_id"] != scan
    for key in ["company", "jd", "priority", "links"]:
        assert not copied["profile"][key]
    assert copied["profile"]["projects"][0]["contribution"] == "我负责订单工具重试，不负责检索。"
    state = (await http.get("studio/state/" + copied["mission"])).json()
    assert not state["counterfactual_turns"]
    assert state["scan_result"]["scan_id"] == copied["profile"]["scan_id"]
    assert state["scan_result"]["counterfactual_probes"]
    assert (await http.post(url, json={**request, "version": uuid4().hex})).status_code == 409
    http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]
    assert (await http.post(url, json=request)).status_code in (403, 404)


async def test_delivery_list_has_dates_and_a_deleted_delivery_leaves_it(browser):
    http, mid, profile, version, scan = browser
    item = (await http.get("studio/dossiers")).json()["items"][0]
    assert item["saved_at"].endswith("Z") and "practiced_at" not in item
    plan = {
        "profile": {**profile, "track": "rounds"}, "live": {}, "minutes": 15, "dossier_id": version,
        "scan_id": scan, "stages": [{"id": "knowledge", "minutes": 15}],
    }
    started = await http.post(
        "studio/interview-session/" + mid,
        json={"operation": "start", "expected_revision": 0, "duration_minutes": 15, "plan": plan},
    )
    assert started.is_success, started.text
    item = (await http.get("studio/dossiers")).json()["items"][0]
    assert item["practiced_at"].endswith("Z")
    assert (await http.delete("proofpilot/missions/" + mid)).status_code == 204
    assert not (await http.get("studio/dossiers")).json()["items"]


@pytest.mark.parametrize("mode,decision", [("code", "enter"), ("vibe", "enter"), ("code", "decline")])
async def test_manual_switch_offers_the_task(browser, mode, decision):
    c, mid, profile, version, scan = browser
    url = f"studio/interview-session/{mid}"
    plan = {
        "profile": {**profile, "track": "rounds"}, "live": {}, "minutes": 30, "dossier_id": version, "scan_id": scan,
        "stages": [{"id": "knowledge", "minutes": 12}, {"id": mode, "minutes": 18}],
    }
    start = await c.post(url, json={"operation": "start", "expected_revision": 0, "duration_minutes": 30, "plan": plan})
    start.raise_for_status()
    moved = await c.post(url, json={"operation": "next", "expected_revision": start.json()["revision"]})
    moved.raise_for_status()
    state = (await c.get("studio/state/" + mid)).json()
    session = state["interview_session"]
    stage = session["agenda"]["plan"]["stages"][1]
    assert stage["task_summary"] and stage.get("entry_turn_id")
    turn, = state["counterfactual_turns"]
    assert turn["turn_id"] == stage["entry_turn_id"] and turn["next_action"] == "challenge"
    assert turn["control"] and not turn["answer"] and not turn["answer_position"]
    invite = {"turn_id": turn["turn_id"], "expected_revision": session["revision"],
              "workbench": True, "mode": mode, "decision": decision}
    result = await c.post(url + "/challenge", json=invite)
    result.raise_for_status()
    assert (await c.post(url + "/challenge", json=invite)).status_code == 409
    if decision == "enter":
        challenge = result.json()["challenge"]
        assert challenge["workbench"] and challenge["lab_id"] == stage["lab_id"] and challenge["mode"] == mode
    else:
        reply = await c.post(url + "/answer", json={"session_id": session["session_id"], "answer": "我先试试空输入。",
                             "expected_revision": result.json()["revision"], "client_submission_id": uuid4().hex})
        reply.raise_for_status()
        assert reply.json()["next_action"] != "challenge"


async def test_linked_live_invitation_is_atomic_and_returns_to_right_prompt(browser):
    c, mid, profile, version, scan = browser
    url = f"studio/interview-session/{mid}"
    plan = {
        "profile": {**profile, "track": "rounds"},
        "live": {},
        "minutes": 45,
        "dossier_id": version,
        "scan_id": scan,
        "stages": [
            {"id": "knowledge", "minutes": 18},
            {"id": "code", "minutes": 16},
            {"id": "questions", "minutes": 11},
        ],
    }
    s = (
        await c.post(url, json={"operation": "start", "expected_revision": 0, "duration_minutes": 45, "plan": plan})
    ).json()

    async def answer(s, text):
        body = {
            "client_submission_id": uuid4().hex,
            "answer": text,
            "session_id": s["session_id"],
            "expected_revision": s["revision"],
        }
        res = await c.post(url + "/answer", json=body)
        res.raise_for_status()
        assert (await c.post(url + "/answer", json=body)).json()["turn_id"] == res.json()["turn_id"]
        return res.json(), (await c.get("studio/state/" + mid)).json()["interview_session"]

    t, s = await answer(s, "通过事务写入订单，按请求号去重。")
    t, s = await answer(s, "我想用重复投递验证。")
    assert t["next_action"] == "challenge"
    assert s["agenda"]["index"] == 1 and s["agenda"]["plan"]["stages"][1]["entry_turn_id"] == t["turn_id"]
    invitation = {"turn_id": t["turn_id"], "workbench": True, "expected_revision": s["revision"], "mode": "code"}
    result = (await c.post(url + "/challenge", json=invitation)).json()
    assert result["challenge"]["counts_in_session"]
    assert (await c.post(url + "/challenge", json=invitation)).status_code == 409
    saved = await c.post(
        "workbench/skip",
        json={"mission_id": mid, "mode": "code", "request_id": uuid4().hex, "challenge_id": result["challenge"]["id"]},
    )
    assert saved.is_success
    state = (await c.get("studio/state/" + mid)).json()
    last = state["counterfactual_turns"][-1]
    assert last["challenge_left"] and not last.get("challenge_receipt")
    t2, s2 = await answer(state["interview_session"], "通过同一请求号只处理一次。")
    assert t2["next_action"] != "challenge"
    assert t2["question"] == last["followup_question"]
    await c.post(url, json={"operation": "finish", "expected_revision": s2["revision"]})
    req = {"answer": "更正我的解释，按任务和请求号共同去重。", "request_id": uuid4().hex}
    retry = f"studio/report/{mid}/turns/{t2['turn_id']}/practice"
    assert (await c.post(retry, json=req)).is_success
    assert (await c.post(retry, json=req)).is_success
    assert (await c.post(retry, json={**req, "answer": "新的一份重答"})).status_code == 409
    report = (await c.get("studio/report/" + mid)).json()
    assert len(report["interview_review"]["turns"][-1]["answers"]) == 1
    assert (await c.get("studio/dossiers")).json()["items"][0]["finished"] == 1


async def test_focused_rehearsal_uses_one_frozen_question_and_never_another_target(browser):
    c, mid, profile, version, scan = browser
    url = f"studio/interview-session/{mid}"
    plan = {
        "profile": {**profile, "track": "rounds"},
        "live": {"kind": "challenge"},
        "minutes": 3,
        "dossier_id": version,
        "scan_id": scan,
        "stages": [{"id": "resume", "minutes": 3}],
    }
    state = (
        await c.post(url, json={"operation": "start", "expected_revision": 0, "duration_minutes": 3, "plan": plan})
    ).json()
    original = (
        await c.post(
            url + "/answer",
            json={
                "expected_revision": state["revision"],
                "session_id": state["session_id"],
                "answer": "我采用去重逻辑。",
                "client_submission_id": uuid4().hex,
            },
        )
    ).json()
    preview = f"studio/interview-plan/{mid}"
    focus = {**plan, "review_from": original["turn_id"]}
    query = {k: v for k, v in focus.items() if k != "stages"}
    assert (await c.post(preview, json=query)).status_code == 409
    ended = (await c.post(url, json={"operation": "finish", "expected_revision": original["session_revision"]})).json()
    fresh = await c.post(preview, json=query)
    assert fresh.is_success, fresh.text
    assert fresh.json()["stages"] == [{"id": "resume", "minutes": 3}]
    assert "我采用去重逻辑" not in str(fresh.json()["material"])
    fake = {**query, "review_from": uuid4().hex}
    assert (await c.post(preview, json=fake)).status_code == 409
    copied = (await c.post(f"studio/dossiers/{mid}/copy", json={"version": version, "request_id": uuid4().hex})).json()
    assert (
        await c.post(
            "studio/interview-plan/" + copied["mission"],
            json={**query, "dossier_id": copied["id"], "scan_id": copied["profile"]["scan_id"]},
        )
    ).status_code == 409
    start = {"operation": "start", "duration_minutes": 3, "expected_revision": ended["revision"], "plan": focus}
    wrong = {**start, "plan": {**focus, "stages": [{"id": "intro", "minutes": 3}]}}
    assert (await c.post(url, json=wrong)).status_code == 409
    again = (await c.post(url, json=start)).json()
    assert again["session_id"] != state["session_id"]
    assert again["agenda"]["plan"]["stages"][0]["opening"] == original["question"]
    assert again["agenda"]["plan"]["material"]["rehearsal"]["turn_id"] == original["turn_id"]
    second = (
        await c.post(
            url + "/answer",
            json={
                "expected_revision": again["revision"],
                "session_id": again["session_id"],
                "answer": "我设计了按请求号判重的唯一索引。",
                "client_submission_id": uuid4().hex,
            },
        )
    ).json()
    assert second["question"] == original["question"] and second["turn_id"] != original["turn_id"]


async def test_rehearsing_the_first_question_of_a_stage_leaves_out_the_handover(browser):
    """“好，这块我清楚了，接下来聊聊你做过的项目”是接上一段的，单练这一题时没有上一段。"""
    c, mid, profile, version, scan = browser
    url = f"studio/interview-session/{mid}"
    base = {"profile": {**profile, "track": "rounds"}, "dossier_id": version, "scan_id": scan}
    stages = [{"id": "intro", "minutes": 5}, {"id": "resume", "minutes": 7}, {"id": "questions", "minutes": 3}]
    s = (await c.post(url, json={"operation": "start", "expected_revision": 0, "duration_minutes": 15,
                                 "plan": {**base, "live": {}, "minutes": 15, "stages": stages}})).json()
    plain = s["agenda"]["plan"]["stages"][1]["opening"]
    moved = (await c.post(url, json={"operation": "next", "expected_revision": s["revision"]})).json()
    asked = (await c.post(url + "/answer", json={
        "expected_revision": moved["revision"], "session_id": s["session_id"], "answer": "我采用去重逻辑。",
        "client_submission_id": uuid4().hex})).json()
    assert asked["question"] != plain and asked["question"].endswith(plain)
    ended = (await c.post(url, json={"operation": "finish", "expected_revision": asked["session_revision"]})).json()
    again = await c.post(url, json={
        "operation": "start", "duration_minutes": 3, "expected_revision": ended["revision"],
        "plan": {**base, "live": {"kind": "challenge"}, "minutes": 3, "review_from": asked["turn_id"],
                 "stages": [{"id": "resume", "minutes": 3}]}})
    assert again.is_success, again.text
    plan = again.json()["agenda"]["plan"]
    assert plan["stages"][0]["opening"] == plan["material"]["rehearsal"]["question"] == plain
