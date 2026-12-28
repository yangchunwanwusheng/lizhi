"""停用、撤回、更正过的内容，后面每一处都照办。合成数据，走真实接口，只替换模型。"""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from proofpilot.core.db import db_manager
from proofpilot.domain import approach_study, live_check, mind_sources, practice_comparison
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain.models import Record
from proofpilot.domain.reporting import interview_notes
from tests.integration.test_casefile import (  # noqa: F401
    JD,
    OLD,
    ZERO,
    choose,
    delivery,
    finish,
    items,
    room,
    rows,
    save,
    say,
    says,
    start,
    web,
)
from tests.integration.test_live_check import BREAKER, SOURCE

A = "下单前先查一遍缓存，没有就读库，读到以后再写回去。"
B = "接口超时以后我会重试三次，每次多等一倍的时间。"
C = "消费端靠请求编号去重，同一个编号只处理一次。"
D = "我自己最没把握的是压测，那次的数据量其实不够大。"
FIX = "接口超时以后只重试一次，隔两秒再发。"
WRONG = "金额要是0，那就直接抛异常了，后面的都走不到。"
RETURNS = {"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None。"}
STILL = "刚才你说"  # 面试官回头说核对结果时的开头


async def records(mid):
    async with db_manager.get_async_session_context() as db:
        return list(await db.scalars(select(Record).where(Record.mission_id == mid).order_by(Record.created_at, Record.id)))


@pytest.fixture(autouse=True)
def no_study(monkeypatch):
    monkeypatch.setattr(approach_study, "later", lambda *_, **__: None)


@pytest.fixture
def sent(web, monkeypatch):  # noqa: F811
    """交给面试官模型的全部内容，不只是材料和前文。"""
    seen, real = [], dialogue._generate

    async def generate(*args, **extra):
        seen.append(json.dumps([args, extra], ensure_ascii=False, default=str))
        return await real(*args, **extra)
    monkeypatch.setattr(dialogue, "_generate", generate)
    return seen


async def interview(web, target, *texts, **profile):  # noqa: F811
    session = await start(web, target, **profile)
    for text in texts:
        await say(web, session, text)
    return session


async def begin(web, target, minutes=3, **plan):  # noqa: F811
    """带着往期的内容开一场短的。"""
    clock = (await web.get(f"studio/state/{target.mid}")).json()["interview_session"]
    began = await web.post(f"studio/interview-session/{target.mid}", json={
        "operation": "start", "duration_minutes": minutes, "expected_revision": clock["revision"], "plan": {
            "profile": {"role": "后端开发", "company": "星海科技（示例）", "jd": JD}, "dossier_id": target.dossier, "minutes": minutes,
            "live": {"kind": "challenge", "practice": "oral"}, "stages": [{"id": "resume", "minutes": minutes}], **plan}})
    return began, SimpleNamespace(**({"sid": began.json()["session_id"], "revision": began.json()["revision"]} if began.is_success else {}), turns=[], mid=target.mid)


async def report(web, mid):  # noqa: F811
    got = await web.get(f"studio/report/{mid}")
    assert got.is_success, got.text
    return got.json()


async def grade(mid, sid, turns, skill="permissions-recovery"):
    """存一份当前版本的逐问讲评，等于模型已经评过。"""
    async with db_manager.get_async_session_context() as db:
        db.add(Record(mission_id=mid, kind="session_feedback", request_id=uuid4().hex, data={
            "session_id": sid, "version": interview_notes.FEEDBACK_VERSION, "failures": [], "owed": [], "points": [],
            "turns": [{"turn_id": t, "quote": text, "offset": 0, "grade": "clear", "skill": skill, "note": "你把这一步讲清了。"} for t, text in turns]}))
        await db.commit()


async def two_projects(room, path_two="web/pages.py", other=None):  # noqa: F811
    """两个项目各有一份能真跑的代码，开着当场核对。返回冻结的材料和两次扫描的编号。"""
    mid = room.mid = (await room.call("POST", "proofpilot/missions", {"title": "两个项目", "role": "后端开发"}))["id"]
    code, bound = [("jobs/orders.py", SOURCE + "\n\n" + BREAKER), (path_two, other or BREAKER.replace("guarded", "load_page"))], []
    async with db_manager.get_async_session_context() as db:
        for n, (path, source) in enumerate(code, 1):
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
    return next(r.data["material"] for r in await records(mid) if r.kind == "interview_plan"), [b["repository_scan"] for b in bound]


async def pieces(http, mid, text):
    """案卷里含这段字的代码条目。"""
    return [key for key, i in (await items(http, mid)).items() if key.startswith("code:") and text in i["text"]]


@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", "金额是0的时候什么都不返回。")])
async def test_a_result_not_told_yet_is_dropped_with_the_answer(room, action, text):  # noqa: F811
    """当场核对跑完了、还没说出口，他停用、撤回或更正了那一答：不再说，也不占一问。"""
    room.served["words"] = RETURNS
    await room.open(check=True)
    first = await room.answer(WRONG, says(ZERO, "那就直接抛异常了"))
    assert len(await rows(live_check.LiveCheck)) == 1
    await choose(room.http, room.mid, f"live:{first['turn_id']}", action, text)
    told = await room.answer("下单之前会先查一遍缓存。")
    assert STILL not in told["followup_question"] and "抛出异常" not in told["followup_question"]
    assert not (await rows(live_check.LiveCheck))[0].told_turn


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_a_result_not_told_yet_is_dropped_with_the_code(room, action):  # noqa: F811
    """跑的那段代码停用、撤回了，结果也不说。停用的再打开，照常说。"""
    room.served["words"] = RETURNS
    await two_projects(room)
    await room.answer("create_order里" + WRONG, says(ZERO, "那就直接抛异常了"))
    (piece,) = await pieces(room.http, room.mid, "create_order")
    await choose(room.http, room.mid, piece, action)
    told = await room.answer("下单之前会先查一遍缓存。")
    assert len(await rows(live_check.LiveCheck)) == 1 and STILL not in told["followup_question"]
    if action == "mute":
        await choose(room.http, room.mid, piece, "use")
        assert STILL in (await room.answer("查不到再去读库。"))["followup_question"]


async def test_muted_code_loses_its_check(room):  # noqa: F811
    await two_projects(room)
    await room.answer("create_order里" + WRONG, says(ZERO, "那就直接抛异常了"))
    assert "live_check" in await room.answer("下单之前会先查一遍缓存。")
    (piece,) = await pieces(room.http, room.mid, "create_order")
    await choose(room.http, room.mid, piece, "mute")
    assert await room.finish() == []
    assert not any(key.startswith("check:") for key in await items(room.http, room.mid))


@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", "金额是0的时候什么都不返回。")])
async def test_a_check_still_in_line_is_not_run_for_an_answer_taken_back(room, action, text):  # noqa: F811
    """前一句还在跑、这一句在排队，他把这一答停用、撤回或改了口：轮到它时不再跑。只是停用的，再打开以后面完补上。"""
    await room.open(check=True)
    room.served["gate"].clear()
    first = await room.answer(WRONG, says(ZERO, "那就直接抛异常了"), wait=False)
    await room.reaching(1)
    second = await room.answer("金额是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"), wait=False)
    await choose(room.http, room.mid, f"live:{second['turn_id']}", action, text)
    room.served["gate"].set()
    await room.settle()
    assert [r.turn_id for r in await rows(live_check.LiveCheck)] == [first["turn_id"]] and len(room.served["asked"]) == 1
    if action == "mute":
        await choose(room.http, room.mid, f"live:{second['turn_id']}", "use")
        await live_check.catch_up(room.sid, {second["turn_id"]})
        assert second["turn_id"] in {r.turn_id for r in await rows(live_check.LiveCheck)}


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_continuing_from_here_leaves_it_out(web, sent, action):  # noqa: F811
    """“从这里再面”：停用、撤回的那一答不跟着前文进新的一场。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await choose(web, target.mid, f"live:{session.turns[0]}", action)
    await finish(web, session)
    began, later = await begin(web, target, review_from=session.turns[2], context={"mode": "branch"})
    assert began.is_success, began.text
    sent.clear()
    await say(web, later, "同一个编号来两次，第二次直接丢掉。")
    everything = "\n".join(sent)
    assert "重试三次" in everything and "查一遍缓存" not in everything


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_it_cannot_be_handed_over_to_the_next_interview(web, action):  # noqa: F811
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await choose(web, target.mid, f"live:{session.turns[0]}", action)
    await finish(web, session)
    refused, _ = await begin(web, target, context={"mode": "continuation", "source_session": session.sid, "turns": [session.turns[0]]})
    assert refused.status_code == 409, refused.text
    began, _ = await begin(web, target, context={"mode": "continuation", "source_session": session.sid, "turns": [session.turns[1]]})
    assert began.is_success, began.text


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_two_answers_are_not_compared_once_one_is_taken_back(web, action):  # noqa: F811
    target = await delivery(web)
    first = await interview(web, target, A, B)
    await finish(web, first)
    goal = (await web.post(f"studio/coach/{target.mid}/items", json={
        "request_id": uuid4().hex, "kind": "goal", "payload": {"lens": "tradeoff"}, "source_refs": [first.turns[0]]})).json()
    began, second = await begin(web, target, context={"mode": "practice", "goal_id": goal["id"], "version": 1})
    assert began.is_success, began.text
    await say(web, second, "当时在缓存和直接读库之间选，最后选了缓存。")
    await finish(web, second)
    pick = practice_comparison.Selection(version=1, before=first.turns[0], after=second.turns[0])

    async def compared():
        async with db_manager.get_async_session_context() as db:
            return json.dumps((await practice_comparison.resolve(db, target.mid, goal["id"], pick))[1], ensure_ascii=False)
    assert "查一遍缓存" in await compared()
    await start(web, target)
    # 往期默认就是关着的，先打开再停用，才算本人选过
    await choose(web, target.mid, "past", "use")
    await choose(web, target.mid, f"past:{first.turns[0]}", action)
    with pytest.raises(Exception, match="原答已失效"):
        await compared()
    if action == "mute":
        await choose(web, target.mid, f"past:{first.turns[0]}", "use")
        assert "查一遍缓存" in await compared()


@pytest.mark.parametrize("then", ["use", "mute"])
async def test_a_choice_made_on_a_past_answer_keeps_the_correction(web, then):  # noqa: F811
    """面试里更正过，下一场在往期里再点“可用”或“停用”，留着的是新说法，不变回旧话。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await choose(web, target.mid, f"live:{session.turns[1]}", "correct", FIX)
    await finish(web, session)
    later, key = await start(web, target), f"past:{session.turns[1]}"
    before = (await items(web, target.mid))[key]
    assert (before["state"], before["text"]) == ("muted", FIX)
    if then == "mute":
        await choose(web, target.mid, key, "use")
        await choose(web, target.mid, key, "mute")
    await choose(web, target.mid, key, "use")
    assert (await items(web, target.mid))[key]["text"] == FIX
    await say(web, later, "接口超时怎么重试，我再讲一遍。")
    assert "只重试一次" in web.heard.text and "重试三次" not in web.heard.text


@pytest.mark.parametrize("when", ["live-mute", "live-forget", "past-forget"])
async def test_it_does_not_count_as_an_answer(web, when):  # noqa: F811
    """有效作答的次数和“本场精读”都不含停用、撤回的那一答。那一轮发生过，总轮数和后面几问的编号不变。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    kind, action = when.split("-")
    if kind == "live":
        await choose(web, target.mid, f"live:{session.turns[0]}", action)
    await finish(web, session)
    if kind == "past":
        await start(web, target)
        await choose(web, target.mid, f"past:{session.turns[0]}", action)
    got = await report(web, target.mid)
    reading = got["session_readings"][session.sid]
    assert (got["summary"]["counterfactual_rounds"], reading["sessions_answered"], reading["events"]) == (2, 2, 3)
    assert "- **面试作答**　2轮" in got["markdown"]
    assert not any("查一遍缓存" in (c.get("quote") or "") for c in reading["cards"])
    assert [t["answer_position"] for t in got["turns"] if t["session_id"] == session.sid] == [1, 2, 3]
    assert {c["position"] for c in reading["cards"]} <= {2, 3}


@pytest.mark.parametrize("action", ["mute", "forget", "correct"])
async def test_the_growth_track_does_not_count_it(web, action):  # noqa: F811
    """讲评已经存好以后才停用、撤回或更正，成长轨也不算那一条。停用的再打开就算回来。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    key = f"live:{session.turns[0]}"
    await choose(web, target.mid, key, action, FIX if action == "correct" else "")
    await finish(web, session)

    async def track():
        return (await report(web, target.mid))["bora"]["skill_tracks"]["permissions-recovery"]
    none = await track()
    await grade(target.mid, session.sid, [(session.turns[0], A)])
    assert await track() == none == (await web.get(f"studio/bora/{target.mid}")).json()["skill_tracks"]["permissions-recovery"]
    if action == "mute":
        await start(web, target)
        await choose(web, target.mid, f"past:{session.turns[0]}", "use")
        assert await track() != none


async def test_a_verdict_on_the_old_wording_leaves_the_growth_track(web):  # noqa: F811
    """对错当场就判过的源码题，那一答停用、撤回或改口以后，当时的判定不再算。"""
    from proofpilot.api.routers import studio

    row = SimpleNamespace(id="t1", kind="counterfactual_turn", request_id="r", created_at=None, data={
        "session_id": "s", "verdict": "supported", "skill_domain": "tools-mcp", "probe_id": "p", "question": "会怎样？", "answer": A})
    assert len(studio._extract_observations_from_records([row])[0]) == 1
    for state, text in (("muted", ""), ("withdrawn", ""), ("on", FIX)):
        assert studio._extract_observations_from_records([row], {"live:t1": SimpleNamespace(state=state, text=text)}) == ([], set())


@pytest.mark.parametrize("button", ["rephrase", "easier", "harder", "hint"])
async def test_a_button_answered_with_material_he_had_just_withdrawn(web, button):  # noqa: F811
    """点了按钮，模型还没回话他就撤回了项目：照旧材料写的那句不落库，和开口作答一样退回重来。"""
    target = await delivery(web)
    session = await interview(web, target, A)

    async def change():
        await choose(web, target.mid, "project:p-p1", "forget")

    async def press():
        return await web.post(f"studio/interview-session/{target.mid}/control", json={
            "session_id": session.sid, "expected_revision": session.revision, "action": button, "client_submission_id": uuid4().hex})
    web.during, web.words = change, {"line": "你负责的订单提交和超时重试里，页面没收到结果时，用户会看到什么？"}
    reply = await press()
    assert web.during is None and reply.status_code == 409 and "案卷" in reply.json()["detail"]
    assert len([r for r in await records(target.mid) if r.kind == "counterfactual_turn"]) == 1
    web.words = {"line": "换个问法，页面一直等不到结果，用户眼前是什么样？"}
    assert (await press()).is_success, "再点一次就按新的来"
