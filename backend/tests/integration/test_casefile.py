"""案卷：一处看全，改了就生效。合成身份，走真实接口，只替换模型。"""

import json
import shutil
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import (
    approach_study,
    casefile,
    echo,
    gaps,
    interview_slip,
    live_check,
    mind_sources,
    revocations,
)
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain.casefile import BUDGET, CaseChoice
from proofpilot.domain.models import Mission, Record
from tests.integration.test_live_check import BREAKER, SOURCE, ZERO, room, rows, says  # noqa: F401

JD = "负责对账服务的开发和维护，能说清每个数字的来源。" * 4
OLD, NEW = "我负责订单提交和超时重试。", "我只写了超时重试，提交是同事做的。"


def sqlite(path):
    return f"sqlite+aiosqlite:///{path.as_posix()}"


async def open_store(url):
    await db_manager.close()
    db_manager.initialize(url)
    await db_manager.create_tables()


async def sign_in(http):
    http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]


@pytest_asyncio.fixture
async def web(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "synthetic")
    monkeypatch.delenv(revocations.ENV, raising=False)
    for name in ("DASHSCOPE_API_KEY", "BASE_URL", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "")
    await open_store(sqlite(tmp_path / "case.db"))
    asked = []

    async def generate(purpose, mission, instruction, evidence, **extra):
        # 模型能看到的全部内容
        shelf = [f"{r['label']}：{r['text']}" for r in (extra.get("casefile") or {}).get("shelf", ())]
        asked.append(SimpleNamespace(text="\n".join([*(e["excerpt"] for e in evidence), *extra["history"], *shelf]), evidence=evidence, **extra))
        if web_.during:
            step, web_.during = web_.during, None
            await step()
        actions = [c["action"] for c in extra["candidates"] if c.get("eligible")]
        return {"action": "observe" if "observe" in actions else actions[0], "line": "页面没收到结果时，用户会看到什么提示？",
                "evidence_ids": ["reply"], "engine": "openjiuwen", "sdk_version": "stub", "workflow_trace": [], "usage": {"elapsed_ms": 1},
                **({"casefile": web_.record} if web_.record else {}), **web_.words}

    monkeypatch.setattr(dialogue, "_generate", generate)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/") as web_:
            await sign_in(web_)
            web_.asked, web_.during, web_.record, web_.words = asked, None, None, {}
            yield web_
    finally:
        await db_manager.close()


async def delivery(web, projects=None, **more):
    mid = (await web.post("proofpilot/missions", json={"title": "案卷", "role_id": "agent-app-dev", "daily_minutes": 30})).json()["id"]
    saved = await save(web, mid, projects, **more)
    return SimpleNamespace(mid=mid, dossier=saved["id"])


async def save(web, mid, projects=None, **more):
    async with db_manager.get_async_session_context() as db:
        base = await db.scalar(select(Record.id).where(Record.mission_id == mid, Record.kind == "dossier").order_by(Record.created_at.desc()).limit(1))
    saved = await web.put(f"studio/dossiers/{mid}", json={
        "base_id": base, "role": "后端开发", "company": "星海科技（示例）", "jd": JD, "education": "计算机专业，毕业设计做的是分片去重。",
        "projects": projects or [{"id": "p1", "name": "订单台", "contribution": OLD, "stack": "Python"}], **more})
    assert saved.is_success, saved.text
    return saved.json()


async def start(web, target, *, scan_id=None, **profile):
    clock = (await web.get(f"studio/state/{target.mid}")).json()["interview_session"]
    began = await web.post(f"studio/interview-session/{target.mid}", json={
        "operation": "start", "duration_minutes": 15, "expected_revision": clock["revision"] if clock else 0, "plan": {
            "profile": {"role": "后端开发", "company": "星海科技（示例）", "jd": JD, **profile}, "dossier_id": target.dossier, "scan_id": scan_id, "minutes": 15,
            "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"},
            "stages": [{"id": "resume", "minutes": 8}, {"id": "questions", "minutes": 7}]}})
    assert began.is_success, began.text
    return SimpleNamespace(sid=began.json()["session_id"], revision=began.json()["revision"], turns=[], mid=target.mid)


async def say(web, session, text, *, expect=200):
    before = len(web.asked)
    said = await web.post(f"studio/interview-session/{session.mid}/answer", json={
        "session_id": session.sid, "expected_revision": session.revision, "answer": text, "client_submission_id": uuid4().hex})
    assert said.status_code == expect, said.text
    web.heard = web.asked[before]  # 问法和上一问重复时还会再请模型改一次，看的是第一次
    if expect == 200:
        session.revision = said.json()["session_revision"]
        session.turns.append(said.json()["turn_id"])
    return said.json()


async def finish(web, session):
    done = await web.post(f"studio/interview-session/{session.mid}", json={"operation": "finish", "expected_revision": session.revision})
    assert done.is_success, done.text


async def items(web, mid, **params):
    shown = await web.get(f"casefile/{mid}", params=params)
    assert shown.is_success, shown.text
    return {i["id"]: i for g in shown.json()["groups"] for i in g["items"]}


async def choose(web, mid, item_id, action, text="", expect=200):
    done = await web.post(f"casefile/{mid}/choice", json={"item_id": item_id, "action": action, "text": text})
    assert done.status_code == expect, done.text
    return done.json()


async def test_everything_is_listed_in_one_place_before_the_first_interview(web):
    target = await delivery(web, company_context="给中小商户做经营助手。", web_sources={"jd": {"url": "https://jobs.example.com/1"}})
    shown = (await web.get(f"casefile/{target.mid}")).json()
    assert [g["kind"] for g in shown["groups"]] == ["job", "resume", "project"] and shown["budget"]["used"] == 0
    rows = await items(web, target.mid)
    assert rows["job:jd"]["source"]["url"] == "https://jobs.example.com/1" and rows["job:jd"]["at"]
    assert rows["job:company"]["source"] == {"label": "你填的"} and rows["job:context"]["text"] == "给中小商户做经营助手。"
    assert rows["project:p-p1"]["state"] == "on" and OLD in rows["project:p-p1"]["text"]

    # 文字没改，网址和日期沿用；改成自己写的，就不再说是网页来的。
    await save(web, target.mid)
    assert (await items(web, target.mid))["job:jd"]["source"]["url"] == "https://jobs.example.com/1"
    private = await web.put(f"studio/dossiers/{target.mid}", json={"role": "后端开发", "web_sources": {"jd": {"url": "http://127.0.0.1/x"}}})
    assert private.status_code == 422
    await save(web, target.mid, jd="自己写的招聘要求。" * 6)
    assert "url" not in (await items(web, target.mid))["job:jd"]["source"]


async def test_code_read_from_a_link_shows_up_with_its_repository(web):
    target = await delivery(web)
    scan = Record(mission_id=target.mid, kind="studio_scan", data={
        "evidence_origin": "repository", "commit": "c" * 40, "repository": "someone/orders", "repo_url": "https://github.com/someone/orders",
        "audits": [{"claim": "重试", "evidence": [{"path": "jobs/retry.py", "line_start": 12, "excerpt": "def retry_after(attempt):\n    return 2 ** attempt", "commit": "c" * 40}]}]})
    async with db_manager.get_async_session_context() as db:
        db.add(scan)
        await db.commit()
        scan_id = scan.id
    target.dossier = (await save(web, target.mid, [{
        "id": "p1", "name": "订单台", "contribution": OLD, "stack": "Python", "repository_url": "https://github.com/someone/orders", "repository_scan": scan_id}],
        links=["https://github.com/someone/orders"]))["id"]
    code = next(i for i in (await items(web, target.mid)).values() if i["id"].startswith("code:"))
    assert code["title"] == "jobs/retry.py:12" and "retry_after" in code["text"] and code["source"]["url"].endswith("someone/orders")

    session = await start(web, target)
    await say(web, session, "超时重试是我写的，间隔会翻倍。")
    assert "retry_after" in web.heard.text
    await choose(web, target.mid, code["id"], "forget")
    await say(web, session, "超时重试的间隔就是每次乘二。")
    assert "retry_after" not in web.heard.text
    kept = (await items(web, target.mid))[code["id"]]
    assert kept["state"] == "withdrawn" and kept["text"] == "" and kept["actions"] == []


async def test_code_read_again_after_a_correction_is_asked_about_under_the_new_duty(web):
    """更正分工以后旧代码不再问。把仓库再读一次，档案里哪怕还是旧说法，也照新的分工接着问。"""
    target = await delivery(web)

    async def read():
        scan = Record(mission_id=target.mid, kind="studio_scan", data={
            "evidence_origin": "repository", "commit": "c" * 40, "repository": "someone/orders", "repo_url": "https://github.com/someone/orders",
            "audits": [{"claim": "重试", "evidence": [{"path": "jobs/retry.py", "line_start": 12, "excerpt": "def retry_after(attempt):\n    return 2 ** attempt", "commit": "c" * 40}]}]})
        async with db_manager.get_async_session_context() as db:
            db.add(scan)
            await db.commit()
            found = scan.id
        target.dossier = (await save(web, target.mid, [{
            "id": "p1", "name": "订单台", "contribution": OLD, "repository_url": "https://github.com/someone/orders", "repository_scan": found}],
            links=["https://github.com/someone/orders"]))["id"]

    await read()
    code = next(key for key in await items(web, target.mid) if key.startswith("code:"))
    await choose(web, target.mid, "project:p-p1", "correct", NEW)
    before = (await items(web, target.mid))[code]
    assert before["state"] == "corrected" and "再读一次" in before["note"]
    session = await start(web, target)
    await say(web, session, "超时重试是我写的，间隔会翻倍。")
    assert NEW in web.heard.text and "retry_after" not in web.heard.text
    await finish(web, session)

    await read()
    assert (await items(web, target.mid))[code]["state"] == "on"
    await say(web, await start(web, target), "超时重试是我写的，间隔会翻倍。")
    assert NEW in web.heard.text and "retry_after" in web.heard.text and OLD not in web.heard.text


async def test_what_is_changed_here_takes_effect_on_the_next_question(web):
    target = await delivery(web)
    session = await start(web, target)
    await say(web, session, "订单提交先查缓存，三十秒过期。")
    await say(web, session, "超时以后隔两秒再试一次。")
    assert "三十秒过期" in web.heard.text and OLD in web.heard.text

    await choose(web, target.mid, "project:p-p1", "correct", NEW)
    await choose(web, target.mid, f"live:{session.turns[0]}", "mute")
    await say(web, session, "最多试三次。")
    assert NEW in web.heard.text and OLD not in web.heard.text and "三十秒过期" not in web.heard.text
    assert session.turns[0] in web.heard.casefile["blocked"]

    await choose(web, target.mid, f"live:{session.turns[0]}", "use")
    await choose(web, target.mid, f"live:{session.turns[0]}", "correct", "先查缓存，五分钟过期。")
    await choose(web, target.mid, "job:company", "mute")
    await say(web, session, "三次都不行就记下来。")
    assert "五分钟过期" in web.heard.text and "三十秒过期" not in web.heard.text and "星海科技" not in web.heard.text

    # 改的是面试官看到的，本人当时的原话还在记录里。
    async with db_manager.get_async_session_context() as db:
        assert (await db.get(Record, session.turns[0])).data["answer"] == "订单提交先查缓存，三十秒过期。"
    await choose(web, target.mid, "project:p-p1", "correct", " ", expect=422)
    await choose(web, target.mid, "job:nothing", "mute", expect=404)


async def test_each_question_can_be_traced_back(web):
    target = await delivery(web)
    session = await start(web, target)
    first = await say(web, session, "订单提交先查缓存。")
    await choose(web, target.mid, f"live:{first['turn_id']}", "forget")
    second = await say(web, session, "超时以后隔两秒再试一次。")
    # 智能体服务回来的记录：岗位说明压短了，上一问只列了题目。
    web.record = {"gate": "on", "tokens": 321, "given": ["job", "cv", "reply"], "turns": [], "recalled": [], "shortened": ["job"],
                  "left": [{"id": second["turn_id"], "why": "只列了题目"}]}
    await say(web, session, "最多试三次，三次都不行就记下来。")
    async with db_manager.get_async_session_context() as db:
        decision = (await db.get(Record, session.turns[-1])).data["decision"]
    case = decision["context_summary"]["case"]
    assert decision["case_refs"] == [{"id": "project:p-p1", "kind": "project", "title": "订单台"}]
    assert "project:p-p1" in {i["id"] for i in case["given"]} and case["limit"] and case["left_count"] >= 1
    assert case["left"][0]["id"] == f"live:{first['turn_id']}" and case["left"][0]["why"] == "已撤回"
    assert (f"live:{second['turn_id']}", "只列了题目") in {(i["id"], i["why"]) for i in case["left"]}
    assert case["short"][0]["id"].startswith("job:") and case["tokens"] == 321
    assert (await web.get(f"casefile/{target.mid}")).json()["budget"] == {"limit": BUDGET, "used": 321}


async def test_everything_allowed_is_handed_over_and_a_citation_points_to_the_exact_line(web):
    target = await delivery(web)
    earlier = await start(web, target)
    await say(web, earlier, "超时重试的上限我当时定的是七次。")
    await say(web, earlier, "报表导出是分页做的，每页五百行。")
    await finish(web, earlier)
    session = await start(web, target, use_history=True)
    await say(web, session, "超时以后隔两秒再试一次。")
    file = web.heard.casefile
    # 岗位说明按句交过去，加起来还是全文，标明是招聘信息；同一段不在应聘方向里再写一遍。
    assert "".join(r["text"] for r in file["shelf"] if r["group"] == "job") == JD
    assert "JD" not in json.loads(next(m["body"] for m in file["marks"] if m["id"] == "job"))
    past = [f"past:{t}" for t in earlier.turns]
    assert {*past, "resume:education"} <= {r["id"] for r in file["shelf"]} and file["budget"] == BUDGET

    web.record = {"gate": "on", "whole": True, "tokens": 500, "given": ["job", "cv", "reply", "case"], "turns": [], "rows": ["resume:education", *past], "recalled": [], "shortened": [], "left": []}
    web.words = {"evidence_ids": ["case"], "basis_quote": "上限我当时定的是七次", "line": "上限定成七次，当时是怎么算出来的？"}
    await say(web, session, "每次间隔会翻倍。")
    async with db_manager.get_async_session_context() as db:
        decision = (await db.get(Record, session.turns[-1])).data["decision"]
    assert [i["id"] for i in decision["case_refs"]] == ["project:p-p1", past[0]]
    given = decision["context_summary"]["case"]
    assert given["whole"] and {*past} <= {i["id"] for i in given["given"]}


async def test_what_was_checked_on_the_spot_is_kept_until_he_takes_the_answer_back(room):  # noqa: F811
    room.served["words"] = {"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None。"}
    await room.open(check=True)
    first = await room.answer("金额要是0，那就直接抛异常了，后面的都走不到。", says(ZERO, "那就直接抛异常了"))

    async def checked():
        return [i for i in (await items(room.http, room.mid)).values() if i["id"].startswith("check:")]
    assert await checked() == [], "还没当面说过的不收"
    await room.answer("下单之前会先查一遍缓存。")
    (one,) = await checked()
    assert one["state"] == "on" and one["text"] == "当场跑过：他说“金额是0时会抛出异常”，实际不是这样：传进来的金额是0的时候，什么都不做，直接返回None。"
    await choose(room.http, room.mid, f"live:{first['turn_id']}", "mute")
    assert (await checked())[0]["state"] == "muted"
    await choose(room.http, room.mid, f"live:{first['turn_id']}", "correct", "金额是0会直接返回。")
    assert (await checked())[0]["state"] == "muted", "更正只改说法，停用的还停着"
    await choose(room.http, room.mid, f"live:{first['turn_id']}", "use")
    assert (await checked())[0]["state"] == "corrected"
    await choose(room.http, room.mid, f"live:{first['turn_id']}", "forget")
    assert [(i["state"], i["text"]) for i in await checked()] == [("withdrawn", "")]


async def test_what_was_run_is_carried_into_the_next_interview(room):  # noqa: F811
    """没来得及当面说的，散场以后也收进来；下一场打开往期就带给面试官，那一答撤回时一起消失。"""
    await room.open(check=True)
    said = await room.answer("金额要是0，那就直接抛异常了，后面的都走不到。", says(ZERO, "那就直接抛异常了"))

    async def checked():
        return {i["id"]: i for i in (await items(room.http, room.mid)).values() if i["id"].startswith("check:")}
    assert await checked() == {}, "面试里还没说，不提前揭晓"
    await room.finish()

    seen, real = [], dialogue._generate

    async def generate(*args, **extra):
        seen.append([r["text"] for r in (extra.get("casefile") or {}).get("shelf", ())])
        return await real(*args, **extra)
    dialogue._generate = generate
    try:
        room.revision = (await room.call("GET", f"studio/state/{room.mid}"))["interview_session"]["revision"]
        plan = {"profile": {"role": "后端开发", "contribution": "我负责下单和超时重试。"}, "scan_id": room.scan["scan_id"], "minutes": 15,
                "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"}}
        began = await room.call("POST", f"studio/interview-session/{room.mid}", {
            "operation": "start", "duration_minutes": 15, "expected_revision": room.revision,
            "plan": {**plan, "stages": [{"id": "project", "minutes": 8}, {"id": "questions", "minutes": 7}]}})
        room.sid, room.revision = began["session_id"], began["revision"]
        (one,) = (await checked()).values()
        assert one["state"] == "muted" and one["text"].startswith("当场跑过：他说“金额是0时会抛出异常”，实际不是这样："), "往期没打开就不带"
        await choose(room.http, room.mid, "past", "use")
        await room.answer("下单之前会先查一遍缓存。")
        assert one["text"] in seen[-1]
        await choose(room.http, room.mid, f"past:{said['turn_id']}", "forget")
        assert [(i["state"], i["text"]) for i in (await checked()).values()] == [("withdrawn", "")]
        await room.answer("缓存三十秒过期。")
        assert not any("当场跑过" in text for text in seen[-1])
    finally:
        dialogue._generate = real
    assert (await room.http.delete(f"studio/report/{room.mid}/sessions/{(await rows(live_check.LiveCheck))[0].session_id}")).status_code == 204
    assert await checked() == {} and not await rows(live_check.LiveCheck)


async def test_a_change_made_while_the_question_is_being_written_wins(web):
    target = await delivery(web)
    session = await start(web, target)

    async def change():
        await choose(web, target.mid, "project:p-p1", "correct", NEW)

    web.during = change
    await say(web, session, "超时以后隔两秒再试一次。", expect=409)
    await say(web, session, "超时以后隔两秒再试一次。")
    assert NEW in web.heard.text and OLD not in web.heard.text


async def test_a_note_to_the_interviewer_starts_with_the_next_interview(web):
    target = await delivery(web)
    before = (await web.post(f"casefile/{target.mid}/notes", json={"text": "我想多练系统设计。"})).json()
    assert before["state"] == "on"
    session = await start(web, target)
    late = (await web.post(f"casefile/{target.mid}/notes", json={"text": "请多追问重试。"})).json()
    assert late["state"] == "next" and late["note"]
    await say(web, session, "超时以后隔两秒再试一次。")
    assert "我想多练系统设计。" in web.heard.text and "请多追问重试。" not in web.heard.text
    await finish(web, session)

    await choose(web, target.mid, before["id"], "forget")
    await say(web, await start(web, target), "超时以后隔两秒再试一次。")
    assert "请多追问重试。" in web.heard.text and "我想多练系统设计。" not in web.heard.text
    async with db_manager.get_async_session_context() as db:
        assert "我想多练" not in str([r.text for r in await db.scalars(select(CaseChoice))])


async def test_what_he_asked_for_during_the_interview_is_noted_and_leaves_with_that_turn(web):
    """面试里说的要求，没有哪一项能照办，就把原话记进案卷：下一场面试官看得到，删掉那一场时一起没了。"""
    wish = "我希望你先问思路，再问细节"
    target = await delivery(web)
    session = await start(web, target)
    await say(web, session, f"超时以后隔两秒再试一次。{wish}。")
    async with db_manager.get_async_session_context() as db:
        talk = SimpleNamespace(user_id=await db.scalar(select(Mission.user_id).where(Mission.id == target.mid)), mission_id=target.mid, session_id=session.sid)
        noted = await approach_study._note(db, talk, wish, session.turns[0])
        assert noted and await approach_study._note(db, talk, wish, session.turns[0]) == "", "说过两遍只记一次"
        await db.commit()
    shown = (await items(web, target.mid))[noted]
    assert (shown["text"], shown["state"]) == (wish, "next")
    await finish(web, session)

    later = await start(web, target)
    await say(web, later, "重试最多三次。")
    assert wish in web.heard.text
    await finish(web, later)
    gone = await web.delete(f"studio/report/{target.mid}/sessions/{session.sid}")
    assert gone.status_code == 204, gone.text
    assert noted not in await items(web, target.mid)
    async with db_manager.get_async_session_context() as db:
        assert wish not in str([r.text for r in await db.scalars(select(CaseChoice))])


async def test_past_interviews_stay_out_until_switched_on_and_stale_ones_never_come_back(web):
    projects = [{"id": "p1", "name": "订单台", "contribution": OLD, "stack": "Python"}, {"id": "p2", "name": "订单台", "contribution": "我负责报表导出。", "stack": "Java"}]
    target = await delivery(web, projects)
    earlier = await start(web, target)
    await say(web, earlier, "超时重试的上限我当时定的是七次。")
    await finish(web, earlier)
    async with db_manager.get_async_session_context() as db:
        user = await db.scalar(select(Mission.user_id).where(Mission.id == target.mid))
        await gaps.record(db, user_id=user, kind="claim", mission_id=target.mid, key="k", thought="超时重试一定安全", actual="要先去重才安全", source={"refs": []})
        await db.commit()

    session = await start(web, target)
    await say(web, session, "超时重试有上限。")
    assert "七次" not in web.heard.text and "一定安全" not in web.heard.text
    rows = await items(web, target.mid)
    old = f"past:{earlier.turns[0]}"
    assert rows["past"]["state"] == rows[old]["state"] == "muted"

    await choose(web, target.mid, "past", "use")
    await say(web, session, "超时重试的上限我再说一下。")
    # 往期的原答和以前想错的可以给面试官，正确答案不给。
    assert "七次" in web.heard.text and "要先去重才安全" not in web.heard.text

    await choose(web, target.mid, "project:p-p1", "correct", NEW)
    await say(web, session, "超时重试的上限不是我一个人定的。")
    assert "七次" not in web.heard.text
    assert (await items(web, target.mid))[old]["state"] == "corrected"


async def test_a_project_with_the_same_name_is_not_mixed_in(web):
    target = await delivery(web, [{"id": "p1", "name": "订单台", "contribution": OLD, "stack": "Python"},
                                  {"id": "p2", "name": "订单台", "contribution": "我负责报表导出，用分页游标。", "stack": "Java"}])
    session = await start(web, target)
    await choose(web, target.mid, "project:p-p2", "mute")
    await say(web, session, "超时以后隔两秒再试一次。")
    assert "分页游标" not in web.heard.text and OLD in web.heard.text
    await choose(web, target.mid, "project:p-p2", "forget")
    await say(web, session, "最多试三次。")
    assert "p-p2" not in web.heard.text


async def test_nobody_else_can_read_or_change_it(web):
    target = await delivery(web)
    mine = web.headers["Authorization"]
    await sign_in(web)
    other = await delivery(web)
    assert (await web.get(f"casefile/{target.mid}")).status_code == 404
    await choose(web, target.mid, "job:company", "mute", expect=404)
    assert (await web.post(f"casefile/{target.mid}/notes", json={"text": "别人写的"})).status_code == 404
    web.headers["Authorization"] = mine
    assert (await web.get(f"casefile/{target.mid}", params={"session_id": "s" + other.mid})).status_code == 404
    assert (await items(web, target.mid))["job:company"]["state"] == "on"


async def test_deleting_a_session_takes_the_choices_made_on_it(web):
    target = await delivery(web)
    session = await start(web, target)
    await say(web, session, "订单提交先查缓存，三十秒过期。")
    await choose(web, target.mid, f"live:{session.turns[0]}", "correct", "先查缓存，五分钟过期。")
    await choose(web, target.mid, "job:company", "mute")
    await finish(web, session)
    assert (await web.delete(f"studio/report/{target.mid}/sessions/{session.sid}")).status_code == 204
    async with db_manager.get_async_session_context() as db:
        assert [r.item_id for r in await db.scalars(select(CaseChoice))] == ["job:company"]


async def test_a_restored_backup_does_not_bring_a_withdrawn_item_back(web, tmp_path, monkeypatch):
    journal, live, backup = (tmp_path / name for name in ("withdrawn.db", "live.db", "backup.db"))
    revocations.initialize(journal)
    monkeypatch.setenv(revocations.ENV, str(journal))
    await open_store(sqlite(live))
    await sign_in(web)
    target = await delivery(web)
    note = (await web.post(f"casefile/{target.mid}/notes", json={"text": "请多追问重试。"})).json()["id"]
    await db_manager.close()
    shutil.copy(live, backup)
    await open_store(sqlite(live))
    for item_id in (note, "project:p-p1"):
        await choose(web, target.mid, item_id, "forget")
    await open_store(sqlite(backup))
    assert (await items(web, target.mid))[note]["text"] == "请多追问重试。"
    for _ in range(2):
        assert await revocations.reconcile() == 2
        rows = await items(web, target.mid)
        assert [(rows[i]["state"], rows[i]["text"]) for i in (note, "project:p-p1")] == [("withdrawn", "")] * 2


async def test_an_answer_set_aside_stays_out_of_the_review_and_of_everything_after_it(web, monkeypatch):
    """停用和撤回的回答不送去复盘，更正过的按新说法评；后面几处要用原话的地方也一样。"""
    monkeypatch.setattr(approach_study, "later", lambda *_, **__: None)
    target = await delivery(web)
    session = await start(web, target)
    for text in ("下单前先查一遍缓存，没有就读库，读到以后再写回去。", "接口超时以后我会重试三次，每次多等一倍的时间。",
                 "消费端靠请求编号去重，同一个编号只处理一次。", "我自己最没把握的是压测，那次的数据量其实不够大。"):
        await say(web, session, text)
    muted, fixed, kept, dropped = session.turns
    await choose(web, target.mid, f"live:{muted}", "mute")
    await choose(web, target.mid, f"live:{fixed}", "correct", "接口超时以后只重试一次，隔两秒再发。")
    await choose(web, target.mid, f"live:{dropped}", "forget")
    await finish(web, session)

    def follows(text):
        return "请求编号去重" in text and "只重试一次" in text and not any(old in text for old in ("先查一遍缓存", "重试三次", "没把握的是压测"))
    sent = []

    async def graded(mission_id, plan, selected, *_, **__):
        sent.append("\n".join(t["answer"] for t in selected))
        raise HTTPException(503, "到这里就够了")
    monkeypatch.setattr(dialogue, "feedback", graded)
    assert (await web.post(f"studio/report/{target.mid}/sessions/{session.sid}/feedback", json={})).status_code == 503
    assert follows(sent[0])

    async with db_manager.get_async_session_context() as db:
        records = list(await db.scalars(select(Record).where(Record.mission_id == target.mid).order_by(Record.created_at, Record.id)))
        lines, refs = echo._spoken(records, session.sid, await casefile.choices_for(db, target.mid))
        assert follows(json.dumps(lines, ensure_ascii=False)) and refs == {fixed, kept}, "拿面试原话试听时也不用"
        owner = (await db.get(Mission, target.mid)).user_id
        handed = {r.id: r.data for r in await casefile.kept(db, target.mid, records) if r.id in session.turns}
        assert handed.keys() == {fixed, kept} and handed[fixed]["answer"].startswith("接口超时以后只重试一次"), "交接到下一场时，停用和撤回的那两句选不到"
    key, talk = await approach_study._open(owner, target.mid, session.sid)
    assert key and follows(json.dumps([t["answer"] for t in talk.turns], ensure_ascii=False)), "学新问法也不拿它当例子"
    assert await approach_study._moment(talk, muted) is None

    # 散场以后它们成了往期。打开往期，撤回的不会回来，停用的要他自己再点开。
    later = await start(web, target)
    await choose(web, target.mid, "past", "use")
    past = {key: i for key, i in (await items(web, target.mid)).items() if key.startswith("past:")}
    assert {k.removeprefix("past:"): i["state"] for k, i in past.items()} == {muted: "muted", fixed: "on", kept: "on", dropped: "withdrawn"}
    assert past[f"past:{dropped}"]["text"] == "" and past[f"past:{fixed}"]["text"].startswith("接口超时以后只重试一次")
    assert past[f"past:{fixed}"]["at"] == past[f"past:{kept}"]["at"], "改过口的还算在那一场里"
    await say(web, later, "接口超时、请求编号去重、压测和缓存，我都再讲一遍。")
    assert "重试三次" not in web.heard.text and "没把握的是压测" not in web.heard.text and "先查一遍缓存" not in web.heard.text
    await choose(web, target.mid, f"past:{muted}", "use")
    await say(web, later, "先说缓存，下单前先看缓存里有没有。")
    assert "先查一遍缓存" in web.heard.text


async def test_a_check_is_dropped_from_the_review_with_the_answer_it_came_from(room):  # noqa: F811
    await room.open(check=True)
    first = await room.answer("金额要是0，那就直接抛异常了，后面的都走不到。", says(ZERO, "那就直接抛异常了"))
    second = await room.answer("金额是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    await choose(room.http, room.mid, f"live:{first['turn_id']}", "mute")
    await choose(room.http, room.mid, f"live:{second['turn_id']}", "correct", "金额是0的时候什么都不返回。")
    left, = await room.finish()  # 停用的那一答跑出来的不再列。改过口的留给他自己看，写明是按旧说法跑的
    assert left["turn_id"] == second["turn_id"] and left["basis_note"] == "你改过那一答，这是按旧说法来的。"
    shown = {t["turn_id"]: t for t in (await room.call("GET", f"studio/report/{room.mid}"))["turns"]}
    assert shown[first["turn_id"]]["muted"] and "first_said" not in shown[first["turn_id"]]
    assert (shown[second["turn_id"]]["answer"], shown[second["turn_id"]]["first_said"]) == ("金额是0的时候什么都不返回。", "金额是0，那就直接抛异常了。")


async def test_code_he_turned_off_is_neither_run_nor_misquoted(room):  # noqa: F811
    """停用的片段和项目，不拿去核对他的话，面试官也不拿它故意说错。没停用的照常。"""
    mid = room.mid = (await room.call("POST", "proofpilot/missions", {"title": "两个项目", "role": "后端开发"}))["id"]
    code, bound = {"jobs/orders.py": SOURCE + "\n\n" + BREAKER, "web/pages.py": BREAKER.replace("guarded", "load_page")}, []
    async with db_manager.get_async_session_context() as db:
        for n, (path, source) in enumerate(code.items(), 1):
            found = mind_sources.pick({path: source})
            scan = Record(mission_id=mid, kind="studio_scan", data={
                "evidence_origin": "repository", "commit": "c" * 40, "repository": f"someone/r{n}", "repo_url": f"https://github.com/someone/r{n}", "functions": found,
                "audits": [{"claim": "重试", "evidence": [{"path": path, "line_start": f["line"], "excerpt": f["source"], "commit": "c" * 40} for f in found]}]})
            db.add(scan)
            await db.flush()
            bound.append({"id": f"p{n}", "name": f"项目{n}", "contribution": OLD, "repository_url": f"https://github.com/someone/r{n}", "repository_scan": scan.id})
        await db.commit()
    saved = await save(room.http, mid, bound, links=[b["repository_url"] for b in bound])
    began = await room.call("POST", f"studio/interview-session/{mid}", {
        "operation": "start", "duration_minutes": 15, "expected_revision": 0, "plan": {
            "profile": {"role": "后端开发", "company": "星海科技（示例）", "jd": JD}, "dossier_id": saved["id"], "minutes": 15, "check": True,
            "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"},
            "stages": [{"id": "resume", "minutes": 8}, {"id": "questions", "minutes": 7}]}})
    room.sid, room.revision = began["session_id"], began["revision"]

    async def left():
        async with db_manager.get_async_session_context() as db:
            owner = (await db.get(Mission, mid)).user_id
            material = (await db.scalar(select(Record).where(Record.mission_id == mid, Record.kind == "interview_plan"))).data["material"]
            run, slip = await live_check._functions(db, mid, material), await interview_slip._functions(db, owner, mid, material)
            assert {f["entry"] for f in run} == {f["entry"] for f in slip}
            return {f["entry"] for f in run}
    assert await left() == {"create_order", "guarded", "load_page"}
    piece = next(key for key, i in (await items(room.http, mid)).items() if key.startswith("code:") and "create_order" in i["text"])
    await choose(room.http, mid, piece, "mute")
    assert await left() == {"guarded", "load_page"}
    await room.answer("create_order里金额要是0，那就直接抛异常了，后面的都走不到。", says(ZERO, "那就直接抛异常了"))
    assert not await rows(live_check.LiveCheck), "这一场里也马上生效"
    await choose(room.http, mid, "project:p-p1", "mute")
    assert await left() == {"load_page"}
    await choose(room.http, mid, "project:p-p1", "use")
    await choose(room.http, mid, piece, "use")
    assert await left() == {"create_order", "guarded", "load_page"}
    await room.answer("create_order里金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    assert [r.quote for r in await rows(live_check.LiveCheck)] == ["那就直接抛异常了"]
