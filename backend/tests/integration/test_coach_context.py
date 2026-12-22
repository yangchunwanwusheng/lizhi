"""对话、长期教练和新场次之间的数据隔离。"""

import os
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager


@pytest_asyncio.fixture
async def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "")
    await db_manager.close()
    url = os.environ.get("LIZHI_COACH_TEST_DB") or f"sqlite+aiosqlite:///{tmp_path.as_posix()}/coach.db"
    db_manager.initialize(url)
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as c:
            login = (await c.post("/api/auth/demo")).json()
            c.headers["Authorization"] = "Bearer " + login["access_token"]
            yield c, await mission(c)
    finally:
        await db_manager.close()


async def mission(c):
    value = await c.post(
        "/api/proofpilot/missions", json={"title": "面试训练", "role_id": "agent-app-dev", "daily_minutes": 45}
    )
    return value.json()["id"]


def plan(**extra):
    return {
        "profile": {"role": "应用开发", "contribution": "负责评估工具"},
        "live": {"kind": "challenge", "practice": "oral"},
        "minutes": 3,
        "stages": [{"id": "resume", "minutes": 3}],
        **extra,
    }


async def begin(c, mid, revision=0, **extra):
    return await c.post(
        f"/api/studio/interview-session/{mid}",
        json={"operation": "start", "expected_revision": revision, "duration_minutes": 3, "plan": plan(**extra)},
    )


@pytest.mark.asyncio
async def test_goal_privacy_and_revocation(app_client):
    c, mid = app_client
    url = f"/api/studio/coach/{mid}/items"
    data = {"request_id": uuid4().hex, "kind": "goal", "payload": {"lens": "ownership", "note": "绝不传给面试官的备注"}}
    r = await c.post(url, json=data)
    assert r.status_code == 201, r.text
    goal = r.json()
    assert (await c.post(url, json=data)).json()["id"] == goal["id"]
    assert (await c.post(url, json={**data, "payload": {"lens": "transfer"}})).status_code == 409
    item = url + "/" + goal["id"]
    ctx = {"mode": "practice", "goal_id": goal["id"], "version": 1}
    assert (await begin(c, await mission(c), context=ctx)).status_code in (404, 409)
    assert (await begin(c, mid, context={**ctx, "version": 2})).status_code == 409
    fresh = (await c.get(f"/api/studio/state/{mid}")).text
    assert "绝不传给面试官" not in fresh
    started = await begin(c, mid, context=ctx)
    assert started.status_code == 200, started.text
    assert "绝不传给面试官" not in started.text
    assert "亲自" in started.json()["agenda"]["plan"]["stages"][0]["opening"]
    assert (await c.patch(item, json={"expected_version": 1, "status": "retired"})).json()["version"] == 2
    assert (await c.patch(item, json={"expected_version": 1, "status": "active"})).status_code == 409
    assert (await c.delete(item, headers={"If-Match": "2"})).status_code == 200
    assert (await c.delete(item, headers={"If-Match": "2"})).status_code == 200
    assert not (await c.get(url)).json()["items"]
    assert (await c.post(url, json=data)).status_code == 409
    assert (await c.patch(item, json={"expected_version": 3, "status": "active"})).status_code in (404, 409)


async def answer(c, mid, session, revision, text, **options):
    """走主入口提交一次作答。"""
    return await c.post(
        f"/api/studio/interview-session/{mid}/answer",
        json={
            "session_id": session,
            "expected_revision": revision,
            "answer": text,
            "interaction_mode": "voice",
            "client_submission_id": uuid4().hex,
            **options,
        },
    )


async def completed(c, mid):
    """构造已完成、有早期线索和后来才提到的事实的三轮面试。"""
    res = await begin(c, mid)
    assert res.status_code == 200, res.text
    clock = res.json()
    sid = clock["session_id"]
    rows = []
    for i, text in enumerate(["早期上下文甲乙", "不允许提前知道的原答", "后续才有的团队顾虑"]):
        res = await answer(
            c,
            mid,
            sid,
            clock["revision"] + i,
            text,
            voice_playbacks=[{"outcome": "cancelled", "end_ms": 140, "completed_chars": 0}],
        )
        assert res.status_code == 200, res.text
        rows.append(res.json())
    finished = await c.post(
        f"/api/studio/interview-session/{mid}",
        json={"operation": "finish", "expected_revision": rows[-1]["session_revision"]},
    )
    assert finished.status_code == 200, finished.text
    return sid, rows, finished.json()["revision"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["branch", "continuation", "fresh", "practice"])
async def test_real_boundaries(app_client, monkeypatch, mode):
    """同场原题、公开交接、全新模拟和专项的模型可见范围不同。"""
    from types import SimpleNamespace

    from proofpilot.domain import interview_dialogue, live_dialogue

    c, mid = app_client
    sid, rows, rev = await completed(c, mid)
    report = (await c.get(f"/api/studio/report/{mid}")).json()
    assert report["turns"][0]["voice_playbacks"][0]["completed_chars"] == 0
    ctx = {"mode": mode}
    extra = {}
    path = f"/api/studio/coach/{mid}/items"
    if mode == "branch":
        extra["review_from"] = rows[1]["turn_id"]
    if mode == "continuation":
        ctx.update(source_session=sid, turns=[rows[2]["turn_id"]])
    if mode == "practice":
        item = await c.post(
            path,
            json={
                "request_id": uuid4().hex,
                "kind": "goal",
                "payload": {"lens": "ownership", "note": "隐藏的教练判断"},
                "source_refs": [rows[2]["turn_id"]],
            },
        )
        assert item.status_code == 201, item.text
        ctx.update(goal_id=item.json()["id"], version=1)
    res = await begin(c, mid, rev, context=ctx, **extra)
    assert res.status_code == 200, res.text
    clock = res.json()
    assert "隐藏的教练判断" not in res.text
    calls = []

    async def generate(purpose, mission_id, instruction, evidence, **kw):
        calls.append((instruction, evidence, kw))
        assert "observe" in {choice["action"] for choice in kw["candidates"]}
        return dict(action="observe", line="你是怎么安排这次工作的？", evidence_ids=["reply"], engine="openjiuwen")

    monkeypatch.setattr(interview_dialogue, "_generate", generate)
    monkeypatch.setattr(live_dialogue, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    reply = await answer(c, mid, clock["session_id"], clock["revision"], "这次的新回答")
    assert reply.status_code == 200, reply.text
    assert len(calls) == 1
    visible = str(calls[0])
    assert ("早期上下文甲乙" in visible) == (mode == "branch")
    assert ("后续才有的团队顾虑" in visible) == (mode == "continuation")
    assert "隐藏的教练判断" not in visible and "不允许提前知道的原答" not in visible
    assert ("本场可从这个角度提问" in visible) == (mode == "practice")
    if mode == "branch":
        assert reply.json()["question"] == rows[1]["question"]
        assert "尚未" not in reply.json()["answer"]


@pytest.mark.asyncio
async def test_episode_splits_and_stale_feedback(app_client, monkeypatch):
    """拆分后不可再用旧缓存，重算后仍能选择独立亮点。"""
    from proofpilot.domain import interview_dialogue

    c, mid = app_client
    sid, rows, rev = await completed(c, mid)
    report = f"/api/studio/report/{mid}"
    notes = f"{report}/sessions/{sid}/notes"
    items = f"/api/studio/coach/{mid}/items"
    calls = []

    async def generate(purpose, mid, instruction, evidence, **kw):
        assert purpose == "episode_review"
        calls.append(instruction)
        return dict(
            strength="交代了来由",
            strength_at="t1",
            priority="可否说明分工？",
            priority_at="t2",
            related=["t3"] if len(calls) == 1 else [],
            next_step="试着从自己做的事情谈起",
            example=None,
            evidence_ids=["b1"],
            retrieval_used_ids=[x["id"] for x in evidence],
        )

    monkeypatch.setattr(interview_dialogue, "_generate", generate)
    first = await c.post(notes)
    assert first.status_code == 200, first.text
    assert first.json()["related_turns"] == [rows[2]["turn_id"]]
    assert (await c.post(notes)).json() == first.json() and len(calls) == 1
    pair = [r["turn_id"] for r in rows[1:]]
    split = await c.post(items, json={"request_id": uuid4().hex, "kind": "split", "source_refs": pair, "payload": {}})
    assert split.status_code == 201, split.text
    assert (await c.get(report)).json()["session_notes"] == []
    second = await c.post(notes)
    assert second.status_code == 200, second.text
    assert len(calls) == 2
    assert '["t2","t3"]' in calls[-1] and '["t2","t3"]' not in calls[0]
    assert second.json()["related_turns"] == []
    bad = await c.post(
        items,
        json={
            "request_id": uuid4().hex,
            "kind": "story",
            "source_refs": [uuid4().hex],
            "payload": {"title": "非本人", "note": "不可见"},
        },
    )
    assert bad.status_code == 409
    other = (await c.post("/api/auth/demo")).json()
    assert (await c.get(items, headers={"Authorization": "Bearer " + other["access_token"]})).status_code == 404


@pytest.mark.asyncio
async def test_explicit_review_does_not_reuse_a_pre_grounding_cache_entry(app_client, monkeypatch):
    """主动重新请求时要用新版本，历史反馈不删除，同版连续请求只生成一次。"""
    import hashlib
    import json

    from proofpilot.api.routers.studio import _review_input
    from proofpilot.domain import interview_dialogue
    from proofpilot.domain.models import Record
    from proofpilot.domain.repository import records_for

    c, mid = app_client
    sid, _, _ = await completed(c, mid)
    async with db_manager.get_async_session_context() as db:
        records = await records_for(db, mid)
        _, plan_data, selected, retry, pairs = await _review_input(db, mid, records, sid, None)
        legacy = json.dumps(
            ["episode-v16", plan_data, selected, None, retry, pairs], ensure_ascii=False, sort_keys=True
        )
        db.add(
            Record(
                mission_id=mid,
                kind="session_notes",
                request_id=hashlib.sha256(legacy.encode()).hexdigest(),
                data={"session_id": sid, "priority": "旧版建议"},
            )
        )
        await db.commit()

    calls = []

    async def generate(*args, **kwargs):
        calls.append(sid)
        return {"session_id": sid, "priority": "重新核对后的建议"}

    monkeypatch.setattr(interview_dialogue, "coaching", generate)
    endpoint = f"/api/studio/report/{mid}/sessions/{sid}/notes"
    for _ in range(2):
        response = await c.post(endpoint)
        assert response.status_code == 200, response.text
        assert response.json()["priority"] == "重新核对后的建议"
    assert calls == [sid]


@pytest.mark.asyncio
async def test_dossier_replaced_while_answer_is_pending(app_client, monkeypatch):
    """另一个网页收回旧档案后，不得提交迟到的回答，也不得继续请求旧档案。"""
    from proofpilot.domain import interview_dialogue

    c, mid = app_client
    url = f"/api/studio/dossiers/{mid}"
    v = (
        await c.put(url, json={"role": "应用开发", "projects": [{"name": "旧档案", "contribution": "内部内容"}]})
    ).json()["id"]
    started = await begin(c, mid, dossier_id=v)
    assert started.status_code == 200, started.text
    state = started.json()
    calls = []
    actual = interview_dialogue.respond

    async def replace(*args):
        calls.append(1)
        changed = await c.put(url, json={"role": "应用开发", "base_id": v})
        assert changed.status_code == 200
        return await actual(*args)

    monkeypatch.setattr(interview_dialogue, "respond", replace)
    for text in ("口述一", "再次作答"):
        res = await answer(c, mid, state["session_id"], state["revision"], text)
        assert res.status_code == 409 and "档案" in res.text, res.text
    assert calls == [1]
    assert not (await c.get(f"/api/studio/report/{mid}")).json()["turns"]


@pytest.mark.asyncio
async def test_goal_forgotten_mid_response_does_not_commit(app_client, monkeypatch):
    """用实际HTTP删除正在使用的目标，未完成回应应失效。"""
    from proofpilot.domain import interview_dialogue

    c, mid = app_client
    path = f"/api/studio/coach/{mid}/items"
    goal = (await c.post(path, json={"kind": "goal", "payload": {"lens": "failure"}, "request_id": uuid4().hex})).json()
    state = (await begin(c, mid, context={"mode": "practice", "goal_id": goal["id"], "version": 1})).json()
    actual = interview_dialogue.respond

    async def forget(*args):
        response = await c.delete(path + "/" + goal["id"], headers={"If-Match": "1"})
        assert response.status_code == 200
        return await actual(*args)

    monkeypatch.setattr(interview_dialogue, "respond", forget)
    res = await answer(c, mid, state["session_id"], state["revision"], "故障定位")
    assert res.status_code == 409, res.text
    calls = []

    async def observe(*args):
        calls.append(1)
        return await actual(*args)

    monkeypatch.setattr(interview_dialogue, "respond", observe)
    retried = await answer(c, mid, state["session_id"], state["revision"], "重试提交")
    assert retried.status_code == 409, retried.text
    assert not calls
    assert not (await c.get(f"/api/studio/report/{mid}")).json()["turns"]


@pytest.mark.asyncio
async def test_replay_after_goal_forgotten_checks_original_session(app_client):
    """幂等重放不能绕过原场目标的最新状态，普通原场仍可重放。"""
    c, mid = app_client
    path = f"/api/studio/coach/{mid}/items"
    goal = (await c.post(path, json={"kind": "goal", "payload": {"lens": "failure"},
                                     "request_id": uuid4().hex})).json()
    state = (await begin(c, mid, context={"mode": "practice", "goal_id": goal["id"], "version": 1})).json()
    payload = {"session_id": state["session_id"], "expected_revision": state["revision"],
               "answer": "故障定位", "interaction_mode": "text", "client_submission_id": uuid4().hex}
    endpoint = f"/api/studio/interview-session/{mid}/answer"
    first = await c.post(endpoint, json=payload)
    assert first.status_code == 200, first.text
    assert (await c.post(endpoint, json=payload)).json()["turn_id"] == first.json()["turn_id"]
    assert (await c.delete(path + "/" + goal["id"], headers={"If-Match": "1"})).status_code == 200
    assert (await c.post(endpoint, json=payload)).status_code == 409
    assert (await c.post(f"/api/studio/interview-session/{mid}",
                         json={"operation": "finish", "expected_revision": first.json()["session_revision"]})).status_code == 200


@pytest.mark.asyncio
async def test_compare_only_chosen_answers_for_active_goal(app_client, monkeypatch):
    """本次专项只发本人指定的两次问答；已完成场次不可跨投递拼接。"""
    from proofpilot.domain import interview_dialogue

    c, mid = app_client
    _, before, revision = await completed(c, mid)
    items = f"/api/studio/coach/{mid}/items"
    goal = (
        await c.post(
            items,
            json={
                "kind": "goal",
                "request_id": uuid4().hex,
                "payload": {"lens": "ownership", "note": "禁止送审的教练私密提醒"},
                "source_refs": [before[0]["turn_id"]],
            },
        )
    ).json()
    ctx = dict(mode="practice", goal_id=goal["id"], version=1)
    clock = (await begin(c, mid, revision, context=ctx)).json()
    new = (await answer(c, mid, clock["session_id"], clock["revision"], "这次我负责整理坏例。")).json()
    url = items + "/" + goal["id"] + "/compare"
    pair = dict(before=before[0]["turn_id"], after=new["turn_id"], version=1)
    assert (await c.post(url, json=pair)).status_code == 409
    end = await c.post(
        f"/api/studio/interview-session/{mid}", json=dict(operation="finish", expected_revision=new["session_revision"])
    )
    assert end.status_code == 200
    seen = []

    async def compare(mid, lens, evidence):
        seen.append(evidence)
        assert lens == "ownership"
        assert "禁止送审" not in str(evidence) and "后续才" not in str(evidence)
        return {
            "observation": "这次说出了谁整理坏例。",
            "next_question": "你当时怎么选坏例？",
            "comparable": True,
            "evidence_ids": ["before", "after"],
            "retrieval_used_ids": ["before", "after"],
        }

    monkeypatch.setattr(interview_dialogue, "compare_practice", compare)
    assert (await c.post(url, json={**pair, "before": before[2]["turn_id"]})).status_code == 409
    good = await c.post(url, json=pair)
    assert good.status_code == 200, good.text
    assert (await c.post(url, json=pair)).json() == good.json()
    assert len(seen) == 1 and "早期上下文甲乙" in str(seen)
    assert "这次说出了" not in (await c.get(items)).text
    assert (
        await c.patch(items + "/" + goal["id"], json={"status": "retired", "expected_version": 1})
    ).status_code == 200
    assert (await c.post(url, json=pair)).status_code == 409
    assert len(seen) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("retire", [True, False])
async def test_review_after_practice_goal_ends_uses_only_the_finished_interview(app_client, monkeypatch, retire):
    """授权撤销后可以复盘本场原话，不重用旧专项建议，也不向生成器交付失效方向。"""
    from proofpilot.domain import interview_dialogue

    c, mid = app_client
    url = f"/api/studio/coach/{mid}/items"
    item = (
        await c.post(
            url,
            json={
                "kind": "goal",
                "payload": {"lens": "verification", "note": "私记不可入场"},
                "request_id": uuid4().hex,
            },
        )
    ).json()
    state = (await begin(c, mid, context={"mode": "practice", "goal_id": item["id"], "version": 1})).json()
    sid = state["session_id"]
    turn = (await answer(c, mid, sid, state["revision"], "我核过一次现场记录。")).json()
    finish = await c.post(
        f"/api/studio/interview-session/{mid}",
        json={"operation": "finish", "expected_revision": turn["session_revision"]},
    )
    assert finish.status_code == 200
    calls = []

    async def coaching(mission_id, plan, selected, retry, excluded_pairs):
        assert [row["answer"] for row in selected] == ["我核过一次现场记录。"]
        assert "私记不可入场" not in str(plan)
        calls.append(plan.get("review_lens"))
        return {"session_id": sid, "priority": str(len(calls)), "reviewed_turns": [turn["turn_id"]]}

    monkeypatch.setattr(interview_dialogue, "coaching", coaching)
    notes = f"/api/studio/report/{mid}/sessions/{sid}/notes"
    assert (await c.post(notes)).status_code == 200
    path = url + "/" + item["id"]
    if retire:
        assert (await c.patch(path, json={"status": "retired", "expected_version": 1})).status_code == 200
    else:
        assert (await c.delete(path, headers={"If-Match": "1"})).status_code == 200
    fresh = await c.post(notes)
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["priority"] == "2"
    assert (await c.post(notes)).json() == fresh.json()
    assert calls == ["verification", None]


@pytest.mark.asyncio
async def test_unmatched_retest_is_an_explicit_choice_without_forced_reanswer(app_client):
    """有效口述原答可以直接另选独立题，不把自选题追认为本人原有技术经历。"""
    c, mid = app_client
    _, turns, _ = await completed(c, mid)
    report = f"/api/studio/report/{mid}"
    tid = turns[0]["turn_id"]

    async def read():
        snapshot = (await c.get(report)).json()
        return next(t for t in snapshot["interview_review"]["turns"] if t["turn_id"] == tid)

    labs = (await c.get("/api/studio/labs")).json()["labs"]
    lab = next(x for x in labs if x["independent_retest"])
    payload = dict(
        mission_id=mid,
        lab_id=lab["id"],
        source=lab["starter"],
        review_turn_id=tid,
        request_id=uuid4().hex,
        elective_retest=True,
    )
    endpoint = "/api/studio/labs/run"
    assert lab["id"] in {t["id"] for t in (await read())["elective_retests"]}
    assert (await c.post(endpoint, json={**payload, "hinted": True})).status_code == 422
    assert (await c.post(f"{report}/turns/{tid}/practice", json={"answer": "补充一个例子。"})).status_code == 201
    choice = await read()
    assert not choice["lab_choices"] and lab["id"] in {t["id"] for t in choice["elective_retests"]}
    assert (await c.post(endpoint, json={**payload, "elective_retest": False})).status_code == 422
    assert (await c.post(endpoint, json={**payload, "hinted": True})).status_code == 422
    first = await c.post(endpoint, json=payload)
    assert first.status_code == 200, first.text
    assert (await c.post(endpoint, json=payload)).status_code == 200
    saved = await read()
    assert len(saved["attempts"]) == 1 and saved["attempts"][0]["elective_retest"]
    assert lab["id"] not in {t["id"] for t in saved["elective_retests"]}


@pytest.mark.asyncio
async def test_only_answered_practice_rotates_the_angle_without_sharing_previous_answers(app_client, monkeypatch):
    """同版本同目标按已作答开场轮换，空场和预览不消耗题面，工作流只收到这场资料。"""
    from types import SimpleNamespace

    from proofpilot.domain import interview_dialogue, live_dialogue

    c, mid = app_client
    items = f"/api/studio/coach/{mid}/items"
    endpoint = f"/api/studio/interview-session/{mid}"
    prompts = []
    requests = []

    async def generate(*args, **kwargs):
        requests.append(str((args, kwargs)))
        return dict(action="observe", line="你看了哪项记录？", evidence_ids=["reply"], engine="test")

    monkeypatch.setattr(live_dialogue, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    monkeypatch.setattr(interview_dialogue, "_generate", generate)
    rev = 0
    for group in range(2):
        item = (
            await c.post(
                items,
                json={
                    "kind": "goal",
                    "request_id": uuid4().hex,
                    "payload": {"lens": "verification", "note": "私记哨兵"},
                },
            )
        ).json()
        ctx = {"mode": "practice", "goal_id": item["id"], "version": 1}
        for attempt in range(5 if not group else 1):
            state = (await begin(c, mid, rev, context=ctx)).json()
            opening = state["agenda"]["plan"]["stages"][0]["opening"]
            prompts.append(opening)
            rev = state["revision"]
            if group == 0 and attempt != 0:
                result = await answer(c, mid, state["session_id"], rev, "本次核对" + str(attempt))
                assert result.status_code == 200, result.text
                assert "私记哨兵" not in requests[-1] and item["id"] not in requests[-1]
                for prior in range(1, attempt):
                    assert "本次核对" + str(prior) not in requests[-1]
                rev = result.json()["session_revision"]
            rev = (await c.post(endpoint, json={"operation": "finish", "expected_revision": rev})).json()["revision"]
    assert prompts[0] == prompts[1] == prompts[4] == prompts[5]
    assert len(set(prompts[1:4])) == 3
    assert "对照" in requests[1] and "边界" in requests[2]
