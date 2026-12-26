"""面法在开场时冻结进计划，面试官照着它说话；场次删掉，从它学来的面法也没了。合成身份，只替换模型。"""

from uuid import uuid4

import httpx
import pytest_asyncio
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain.approach import Approach
from proofpilot.domain.models import Mission, Record

JD = "负责智能体工具调用与异常恢复。" * 20
SHORT = {"knob": "form", "value": "short", "line": "一次只问一句短的", "say": "一次只问一句短的"}


@pytest_asyncio.fixture
async def web(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "synthetic")
    for name in ("DASHSCOPE_API_KEY", "BASE_URL", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'approach.db').as_posix()}")
    await db_manager.create_tables()
    asked = []

    async def generate(purpose, mission, instruction, evidence, **extra):
        asked.append(instruction)
        actions = [c["action"] for c in extra["candidates"] if c.get("eligible")]
        return {"action": "observe" if "observe" in actions else actions[0], "line": "页面没收到结果时，用户会看到什么提示？",
                "evidence_ids": ["reply"], "engine": "openjiuwen", "sdk_version": "stub", "workflow_trace": [], "usage": {"elapsed_ms": 1}}

    monkeypatch.setattr(dialogue, "_generate", generate)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/") as http:
            http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]
            http.asked = asked
            yield http
    finally:
        await db_manager.close()


async def delivery(web):
    mid = (await web.post("proofpilot/missions", json={"title": "面法", "role_id": "agent-app-dev", "daily_minutes": 30})).json()["id"]
    saved = await web.put(f"studio/dossiers/{mid}", json={
        "role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD,
        "projects": [{"name": "订单台", "contribution": "我负责订单提交和超时重试。", "stack": "Python", "result": "", "quote": ""}]})
    assert saved.is_success, saved.text
    return mid, saved.json()["id"]


async def interview(web, mid, dossier, *, revision=0):
    began = await web.post(f"studio/interview-session/{mid}", json={
        "operation": "start", "duration_minutes": 15, "expected_revision": revision, "plan": {
            "profile": {"role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD}, "dossier_id": dossier, "minutes": 15,
            "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"},
            "stages": [{"id": "resume", "minutes": 8}, {"id": "questions", "minutes": 7}]}})
    assert began.is_success, began.text
    session = began.json()
    said = await web.post(f"studio/interview-session/{mid}/answer", json={
        "session_id": session["session_id"], "expected_revision": session["revision"], "answer": "我负责超时重试，提交前先查缓存。",
        "client_submission_id": uuid4().hex})
    assert said.is_success, said.text
    done = await web.post(f"studio/interview-session/{mid}", json={
        "operation": "finish", "expected_revision": said.json()["session_revision"]})
    assert done.is_success, done.text
    return session["session_id"], said.json()["turn_id"], done.json()["revision"]


async def test_only_approaches_in_use_reach_the_interviewer(web):
    mid, dossier = await delivery(web)
    sid, turn, revision = await interview(web, mid, dossier)
    assert "面他时记得" not in web.asked[-1]
    async with db_manager.get_async_session_context() as db:
        owner = await db.scalar(select(Mission.user_id).where(Mission.id == mid))
        source = {"user_id": owner, "mission_id": mid, "session_id": sid, "evidence": [{"turn_id": turn, "quote": "提交前先查缓存"}]}
        db.add_all([Approach(**source, **SHORT, state="on"),
                    Approach(**source, knob="tone", value="direct", line="直接说结论", say="不要铺垫", state="off")])
        await db.commit()

    later, _, _ = await interview(web, mid, dossier, revision=revision)
    assert "一次只问一句短的" in web.asked[-1] and "不要铺垫" not in web.asked[-1]
    async with db_manager.get_async_session_context() as db:
        plans = [r.data for r in await db.scalars(select(Record).where(Record.mission_id == mid, Record.kind == "interview_plan"))]
    assert [[a["knob"] for a in p.get("approaches", ())] for p in plans if p["session_id"] in {sid, later}] == [[], ["form"]]
    shown = (await web.get("approaches", params={"mission_id": mid})).json()["items"]
    assert {(a["knob"], a["state"]) for a in shown} == {("form", "on"), ("tone", "off")} and shown[0]["quotes"] == ["提交前先查缓存"]

    # 学来的那一场删掉以后，不能再拿它的话去影响后面的面试。
    gone = await web.delete(f"studio/report/{mid}/sessions/{sid}")
    assert gone.is_success, gone.text
    assert (await web.get("approaches")).json()["items"] == []


async def test_a_learned_difficulty_is_felt_from_the_first_question(web):
    """上一场讲得稳，问过他、他点了“行”，下一场不用再从头热身：第一问之前就在深的那一档。没点头就照旧。"""
    mid, dossier = await delivery(web)
    sid, turn, revision = await interview(web, mid, dossier)
    assert "往深处走" not in web.asked[-1]
    async with db_manager.get_async_session_context() as db:
        owner = await db.scalar(select(Mission.user_id).where(Mission.id == mid))
        db.add(Approach(user_id=owner, mission_id=mid, session_id=sid, evidence=[{"turn_id": turn, "quote": "提交前先查缓存"}], knob="level", value=3, line="少问基础，直接往深里问", say="", state="trying", effect={"ask": True},
                        trial={"counted": {"solid": [turn]}}))
        await db.commit()
    _, _, revision = await interview(web, mid, dossier, revision=revision)
    assert "往深处走" not in web.asked[-1]
    [one] = (await web.get("approaches", params={"mission_id": mid})).json()["items"]
    assert (await web.post(f"approaches/{one['id']}", json={"action": "keep"})).json()["effect"]["by"] == "self"
    later, answered, _ = await interview(web, mid, dossier, revision=revision)
    assert "往深处走" in web.asked[-1] and "面他时记得" not in web.asked[-1]
    async with db_manager.get_async_session_context() as db:
        plan = next(r.data for r in await db.scalars(select(Record).where(Record.mission_id == mid, Record.kind == "interview_plan")) if r.data["session_id"] == later)
        tempo = (await db.get(Record, answered)).data["decision"]["tempo"]
    assert "tryout" not in plan and [a["knob"] for a in plan["approaches"]] == ["level"]
    assert tempo == {"gear": "deep", "why": "照前面场次学到的，从深一点的问起", "changed": False}


async def test_one_at_a_time_and_the_one_that_shows_on_every_question_first(web):
    """一场只试一条。等他卡住才用得上的往后放，等他定的不再自动试；没法隔一问比的整场用一次。"""
    mid, dossier = await delivery(web)
    sid, turn, revision = await interview(web, mid, dossier)
    async with db_manager.get_async_session_context() as db:
        owner = await db.scalar(select(Mission.user_id).where(Mission.id == mid))
        source = {"user_id": owner, "mission_id": mid, "session_id": sid, "evidence": [{"turn_id": turn, "quote": "提交前先查缓存"}], "state": "trying"}
        for row in ({"knob": "patience", "value": "long", "line": "你停顿时多等一会儿", "say": "多等"}, {"knob": "hint", "value": "example", "line": "卡住时先举例子", "say": "先举例子"},
                    {"knob": "tone", "value": "easy", "line": "语气放松一点", "say": "语气放松", "effect": {"ask": True}}, SHORT):
            db.add(Approach(**source, **row))
            await db.commit()

    async def tried(revision):
        later, _, revision = await interview(web, mid, dossier, revision=revision)
        async with db_manager.get_async_session_context() as db:
            return next(r.data for r in await db.scalars(select(Record).where(Record.mission_id == mid, Record.kind == "interview_plan")) if r.data["session_id"] == later), revision

    async def drop(plan):
        assert (await web.post(f"approaches/{plan['tryout']['id']}", json={"action": "drop"})).json()["state"] == "off"

    plan, revision = await tried(revision)
    assert plan["tryout"]["knob"] == "form" and "approaches" not in plan
    await drop(plan)
    plan, revision = await tried(revision)
    assert plan["tryout"]["knob"] == "hint"
    await drop(plan)
    plan, revision = await tried(revision)
    assert plan["tryout"]["knob"] == "patience" and plan["tryout"]["order"] == [] and [a["knob"] for a in plan["approaches"]] == ["patience"]
    assert "这一场都会这样" in plan["tryout"]["notice"]
    await drop(plan)
    plan, _ = await tried(revision)
    assert not {"tryout", "approaches"} & plan.keys()
