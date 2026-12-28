"""停用、撤回、更正以后，复盘、错位、经历、代码条目和已经生成的文字照不照办。合成数据，走真实接口，只替换模型。"""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from proofpilot.core.db import db_manager
from proofpilot.domain import approach, approach_study, casefile, echo, gaps, interview_probes, live_check, withheld
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.reporting import grounds, interview_notes
from tests.integration.test_casefile import (  # noqa: F401
    JD,
    NEW,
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
from tests.integration.test_casefile_everywhere import (  # noqa: F401
    FIX,
    RETURNS,
    WRONG,
    A,
    B,
    C,
    D,
    begin,
    grade,
    interview,
    no_study,
    pieces,
    records,
    report,
    sent,
    two_projects,
)
from tests.integration.test_prep import room as desk_room  # noqa: F401

OLD_WORDS = "你改过那一答，这是按旧说法来的"


async def owner_of(db, mid):
    return (await db.get(Mission, mid)).user_id


async def story(web, target, turn, text=A):  # noqa: F811
    return await web.post(f"studio/coach/{target.mid}/items", json={
        "request_id": uuid4().hex, "kind": "story", "payload": {"title": "缓存", "note": text}, "source_refs": [turn]})


def text_of(value):
    return json.dumps(value, ensure_ascii=False)


# ---- 复盘 ----


async def test_past_choices_reach_that_sessions_review_except_mute(web):  # noqa: F811
    """散场以后只剩往期那一条。更正和撤回对那场复盘同样生效；停用只管带不带给下一场，往期默认就是停用，不能因此不评。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await finish(web, session)
    await grade(target.mid, session.sid, list(zip(session.turns, (A, B, C), strict=True)))
    await start(web, target, use_history=True)
    for turn, action, text in zip(session.turns, ("mute", "correct", "forget"), ("", FIX, ""), strict=True):
        await choose(web, target.mid, f"past:{turn}", action, text)
    got = await report(web, target.mid)
    turns = {t["turn_id"]: t for t in got["turns"]}
    first, second, third = (turns[t] for t in session.turns)
    assert first["answer"] == A and not first.get("muted")
    assert (second["answer"], second["first_said"]) == (FIX, B)
    assert third["answer"] == "" and third["muted"] and third["withdrawn"]
    assert [r["turn_id"] for r in got["session_feedback"][0]["turns"]] == [session.turns[0]]
    assert "查一遍缓存" in got["session_markdown"][session.sid] and FIX in got["session_markdown"][session.sid]


async def test_withdrawn_words_leave_every_part_of_the_report(web):  # noqa: F811
    """撤回：复盘接口、时间线、精读、单场和整份导出都拿掉正文，只留标记。库里的原始记录不动。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await choose(web, target.mid, f"live:{session.turns[0]}", "forget")
    await finish(web, session)
    got = await report(web, target.mid)
    assert [k for k, v in got.items() if "查一遍缓存" in text_of(v)] == []
    event = next(e for s in got["interview_timelines"] for e in s["events"] if e.get("turn_id") == session.turns[0])
    assert event["withdrawn"] and event["answer"] == "" and "撤回" in got["session_markdown"][session.sid] and "撤回" in got["markdown"]
    assert "查一遍缓存" not in (await web.get(f"studio/state/{target.mid}")).text
    assert next(r.data["answer"] for r in await records(target.mid) if r.id == session.turns[0]) == A


async def test_a_muted_answer_is_still_readable_by_him(web):  # noqa: F811
    """停用的那一答，本人在复盘里还看得到原话，也分得清是停用不是撤回。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await choose(web, target.mid, f"live:{session.turns[0]}", "mute")
    await finish(web, session)
    got = await report(web, target.mid)
    turn = next(t for t in got["turns"] if t["turn_id"] == session.turns[0])
    event = next(e for s in got["interview_timelines"] for e in s["events"] if e.get("turn_id") == session.turns[0])
    assert (turn["answer"], turn["muted"], turn.get("withdrawn")) == (A, True, None)
    assert event["answer"] == A and event["muted"] and "withdrawn" not in event and A in got["session_markdown"][session.sid]


async def test_a_question_that_quoted_him_is_covered(web, sent):  # noqa: F811
    """面试官上一问引了他独有的一段话。撤回以后，送给模型的前文和“已经问过的”里换成占位，复盘里也盖住。"""
    target = await delivery(web)
    session = await interview(web, target, "上线以前先压到七千并发，再放量。")
    web.words = {"evidence_ids": ["reply"], "basis_quote": "先压到七千并发", "line": "你说先压到七千并发，这个数是怎么定的？"}
    await say(web, session, "上线以前先压到七千并发，再慢慢放量。")
    web.words = {}
    for turn in session.turns:
        await choose(web, target.mid, f"live:{turn}", "forget")
    sent.clear()
    await say(web, session, "是按去年的峰值估的。")
    await say(web, session, "放量分成三批，每批看十分钟。")
    assert sent and not any("七千并发" in s for s in sent) and any("略去" in s for s in sent)
    await finish(web, session)
    assert "七千并发" not in text_of(await report(web, target.mid))


@pytest.mark.parametrize("kind", ["answer", "control"])
async def test_replay_receipt(web, kind):  # noqa: F811
    target = await delivery(web)
    session = await start(web, target)
    url = f"studio/interview-session/{target.mid}"
    web.words = {"evidence_ids": ["reply"], "basis_quote": "先压到七千并发", "line": "你说先压到七千并发，这个数是怎么定的？"}
    body = {"session_id": session.sid, "expected_revision": session.revision, "client_submission_id": uuid4().hex,
            "answer": "上线以前先压到七千并发，再慢慢放量。"}
    first = (await web.post(url + "/answer", json=body)).json()
    prior = first
    if kind == "control":
        body = {"session_id": session.sid, "expected_revision": first["session_revision"], "client_submission_id": uuid4().hex, "action": "repeat"}
        prior = (await web.post(url + "/control", json=body)).json()
    assert "七千并发" in prior["followup_question"]
    await choose(web, target.mid, f"live:{first['turn_id']}", "forget")
    again = await web.post(f"{url}/{kind}", json=body)
    assert again.is_success and "七千并发" not in again.text
    assert again.json()["turn_id"] == prior["turn_id"] and again.json()["session_revision"] == prior["session_revision"]
    assert [r.id for r in await records(target.mid) if r.kind == "counterfactual_turn"] == list(dict.fromkeys([first["turn_id"], prior["turn_id"]]))


async def test_the_reviewer_does_not_get_a_question_quoting_a_muted_answer(web, monkeypatch):  # noqa: F811
    """停用的话本人还看得到，但送去讲评的题面里不带。"""
    target = await delivery(web)
    session = await interview(web, target, "上线以前先压到七千并发，再放量。")
    web.words = {"evidence_ids": ["reply"], "basis_quote": "先压到七千并发", "line": "你说先压到七千并发，这个数是怎么定的？"}
    await say(web, session, "上线以前先压到七千并发，再慢慢放量。")
    web.words = {}
    await say(web, session, "放量分成三批，每批看十分钟，有报错就停。")
    for turn in session.turns[:2]:
        await choose(web, target.mid, f"live:{turn}", "mute")
    await finish(web, session)
    seen = []

    async def stop(*args, **extra):
        seen.append(json.dumps([args, extra], ensure_ascii=False, default=str))
        raise HTTPException(503, "截下就够了")
    monkeypatch.setattr(dialogue, "_generate", stop)
    for path in ("feedback", "notes"):
        await web.post(f"studio/report/{target.mid}/sessions/{session.sid}/{path}", json={})
    assert seen and "每批看十分钟" in "".join(seen) and "七千并发" not in "".join(seen)
    assert "七千并发" in text_of((await report(web, target.mid))["turns"])


@pytest.mark.parametrize("state", ["withdrawn", "muted", "corrected"])
async def test_a_grade_that_counted_a_taken_back_answer_is_void(state):
    """同一道题答了两次、合起来评的。其中一次停用、撤回或更正，这条讲评作废，列进可以补评的那一类。"""
    base = {"session_id": "s", "stage_id": "resume", "decision": {}, "next_action": "clarify"}
    turns = [{**base, "turn_id": "t1", "question_id": "q1", "question": "重试怎么避免重复写入？", "answer": "这个我当时主要是加了个编号，别的没细想。"},
             {**base, "turn_id": "t2", "question_id": "q2", "question": "没关系，先看编号存在哪里？", "answer": "编号存在库里做唯一约束，第二次写入会冲突，直接返回第一次的结果。",
              "origin": {"question_id": "q1", "text": "重试怎么避免重复写入？"}}]
    made = casefile.utc_now()
    row = SimpleNamespace(id="r", kind="session_feedback", created_at=made, data={
        "session_id": "s", "version": interview_notes.FEEDBACK_VERSION, "failures": [], "owed": [], "points": [], "turns": [
            {"turn_id": "t1", "turn_ids": ["t1", "t2"], "quote": turns[0]["answer"], "offset": 0, "grade": "clear", "skill": "", "note": "你说清了编号存在库里做唯一约束。"}]})
    whole = interview_notes.saved_feedback([row], interview_notes.review_turns(turns))["s"]
    assert [r["grade"] for r in whole["turns"]] == ["clear"] and not whole["failures"]
    choice = SimpleNamespace(state="on" if state == "corrected" else state, text="编号放在缓存里。" if state == "corrected" else "", since={}, updated_at=casefile.utc_now())
    left = interview_notes.saved_feedback([row], interview_notes.review_turns(casefile.spoken(turns, {"live:t2": choice})))["s"]
    assert left["turns"] == [] and left["conclusion"]["counts"]["clear"] == 0
    assert [f["turns"] for f in left["failures"]] == [["t1", "t2"] if state == "corrected" else ["t1"]]


@pytest.mark.parametrize("state", ["withdrawn", "muted", "corrected"])
async def test_the_interviewer_repeating_a_taken_back_answer_goes_with_it(state):
    """“好，靠退款单号去重，我清楚了。”是照那一答说的。那一答不算数了，前后两处都只留题目。"""
    line, asked = "好，靠退款单号去重并复用结果，我清楚了。支付那边超时了，你怎么知道退没退成？", "支付那边超时了，你怎么知道退没退成？"
    turns = [{"turn_id": "t1", "session_id": "s", "question": "重复点击怎么拦？", "answer": "退款单号是一样的，查到处理过就返回上次的结果。", "followup_question": line},
             {"turn_id": "t2", "session_id": "s", "question": line, "origin": {"question_id": "t1", "text": line}, "answer": "先查状态。", "followup_question": "还有呢？"}]
    choice = SimpleNamespace(state="on" if state == "corrected" else state, text="靠唯一索引挡住。" if state == "corrected" else "", since={}, updated_at=casefile.utc_now())
    first, second = casefile.spoken(turns, {"live:t1": choice})
    assert first["followup_question"] == second["question"] == second["origin"]["text"] == asked
    assert casefile.spoken([first, second], {"live:t1": choice})[1]["question"] == asked, "叠两次和叠一次一样"
    assert [t["question"] for t in casefile.spoken(turns, {})] == [t["question"] for t in turns]


async def test_opening_it_again_brings_the_review_back(web):  # noqa: F811
    """停用期间没评过的那一答，再打开就列进可以补评的一类。评过以后又停用、重评、再打开，用回评得全的那一份。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await choose(web, target.mid, f"live:{session.turns[0]}", "mute")
    await finish(web, session)
    await grade(target.mid, session.sid, [(session.turns[1], B)])
    await start(web, target)

    async def shown():
        got = (await report(web, target.mid))["session_feedback"][0]
        return {t["turn_id"] for t in got["turns"]}, [f["turns"] for f in got["failures"]]
    first, second = session.turns
    assert await shown() == ({second}, [])
    await choose(web, target.mid, f"past:{first}", "use")
    assert await shown() == ({second}, [[first]])
    await grade(target.mid, session.sid, [(first, A), (second, B)])
    assert await shown() == ({first, second}, [])
    await choose(web, target.mid, f"past:{first}", "mute")
    await grade(target.mid, session.sid, [(second, B)])
    assert await shown() == ({second}, [])
    await choose(web, target.mid, f"past:{first}", "use")
    assert await shown() == ({first, second}, [])


async def test_a_correction_keeps_the_rest_of_the_review(web):  # noqa: F811
    """更正以后才写的讲评留得住，别的几条不受影响。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await choose(web, target.mid, f"live:{session.turns[1]}", "correct", FIX)
    await finish(web, session)
    await grade(target.mid, session.sid, [(session.turns[0], A), (session.turns[1], FIX), (session.turns[2], C)])
    assert {r["turn_id"] for r in (await report(web, target.mid))["session_feedback"][0]["turns"]} == set(session.turns)


@pytest.mark.parametrize(("action", "text"), [("forget", ""), ("correct", NEW)])
async def test_a_project_changed_in_the_casefile_reaches_the_reading(web, action, text):  # noqa: F811
    """分工在案卷里撤回或更正，本场精读、简历核对和单场导出不再写旧分工。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await choose(web, target.mid, "project:p-p1", action, text)
    await say(web, session, C)
    await finish(web, session)
    got = await report(web, target.mid)
    assert OLD not in text_of(got["session_readings"][session.sid]) and OLD not in got["session_markdown"][session.sid]


async def test_a_drill_answer_taken_back_is_not_listed(web):  # noqa: F811
    """“用这题加练”里答的那句撤回了，原场次的复盘不把它当一次重答。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await finish(web, session)
    began, drill = await begin(web, target, review_from=session.turns[1])
    assert began.is_success, began.text
    await say(web, drill, D)
    await choose(web, target.mid, f"live:{drill.turns[0]}", "forget")
    await finish(web, drill)
    got = await report(web, target.mid)
    assert not any(t["answers"] for t in got["interview_review"]["turns"]) and "没把握的是压测" not in text_of(got)


async def test_a_new_drill_cannot_start_from_a_taken_back_answer(web):  # noqa: F811
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await choose(web, target.mid, f"live:{session.turns[0]}", "forget")
    await finish(web, session)
    url = f"studio/report/{target.mid}/turns/%s/practice"
    assert (await web.post(url % session.turns[0], json={"answer": "先查缓存，再查库。"})).status_code == 409
    assert (await web.post(url % session.turns[1], json={"answer": "只重试一次。"})).status_code == 201


@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", FIX)])
async def test_the_next_plan_leaves_it_out(web, action, text):  # noqa: F811
    """安排下一场时，上一场没说清的地方不从停用、撤回或改过口的那一答里取；停用、撤回的也不能拿来加练。"""
    target = await delivery(web)
    session = await interview(web, target, A)
    await finish(web, session)
    async with db_manager.get_async_session_context() as db:
        row = await db.get(Record, session.turns[0])
        row.data = {**row.data, "gaps": ["没说缓存什么时候过期"]}
        await db.commit()
    wanted = {"profile": {"role": "后端开发", "company": "星海科技（示例）", "jd": JD, "use_history": True}, "dossier_id": target.dossier, "minutes": 15,
              "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"}}
    plan = f"studio/interview-plan/{target.mid}"
    assert "什么时候过期" in (await web.post(plan, json=wanted)).text
    if action == "mute":  # 往期默认就是关着的，先打开再停用，才算本人选过
        await choose(web, target.mid, f"past:{session.turns[0]}", "use")
    await choose(web, target.mid, f"past:{session.turns[0]}", action, text)
    again = await web.post(plan, json=wanted)
    assert again.is_success and "什么时候过期" not in again.text
    assert (await begin(web, target, review_from=session.turns[0]))[0].status_code == (200 if action == "correct" else 409)


async def test_an_answer_the_interviewer_took_for_a_change_of_topic(web):  # noqa: F811
    """当场被当成换题略过、复盘照样评的那段话，案卷里也有条目，能停用能撤回。"""
    target = await delivery(web)
    session = await interview(web, target, A)
    said = "压测这块我当时只跑了二十分钟，数据量也不够大，所以结论其实不太可靠，我们换个话题吧。"
    async with db_manager.get_async_session_context() as db:
        old = await db.get(Record, session.turns[0])
        row = Record(mission_id=target.mid, kind="counterfactual_turn", request_id=uuid4().hex, data={
            **old.data, "control": True, "answer": "", "control_text": said, "engine": "openjiuwen", "decision": {**(old.data.get("decision") or {}), "intent": "pivot"}})
        db.add(row)
        await db.commit()
        tid = row.id
    live = (await items(web, target.mid))[f"live:{tid}"]
    assert "二十分钟" in live["text"] and set(live["actions"]) == {"mute", "forget"}
    await finish(web, session)
    await start(web, target, use_history=True)
    assert f"past:{tid}" in await items(web, target.mid)
    await choose(web, target.mid, f"past:{tid}", "forget")
    got = await report(web, target.mid)
    assert "二十分钟" not in text_of(got) and tid not in {t["turn_id"] for t in interview_notes.select_answers(got["turns"], session.sid)}


# ---- 当场核对、错位和自我介绍 ----


@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", "这个我还得再看看代码。")])
async def test_the_reason_goes_with_the_answer_that_gave_it(room, action, text):  # noqa: F811
    """核对说出口以后他解释了原因。那一答停用、撤回或更正，不再引那句，也不写成他自己找到了原因。"""
    room.served["words"] = RETURNS
    await room.open(check=True)
    await room.answer(WRONG, says(ZERO, "那就直接抛异常了"))
    await room.answer("下单之前会先查一遍缓存。")
    room.served["verdict"] = {"verdict": "right", "quote": "小于等于0就先返回了"}
    why = await room.answer("哦，最前面有个判断，小于等于0就先返回了。")
    await choose(room.http, room.mid, f"live:{why['turn_id']}", action, text)
    checks = await room.finish()
    assert checks and not any("小于等于0就先返回了" in c["said"] or c["verdict"] == "right" for c in checks)


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_what_he_stressed_in_the_introduction(desk_room, action):  # noqa: F811
    """自我介绍里说“我最想聊的是……”，停用或撤回以后不再照着它开下一环节。"""
    await desk_room.open(stages=[("intro", 3), ("resume", 8), ("design", 8), ("questions", 3)])
    first = await desk_room.answer("我叫林夏，我最想聊的是社团的排班小程序，三十多个人在用。")
    await desk_room.change(f"live:{first['turn_id']}", action)
    await desk_room.answer("平时大家在群里报名，我每周统计一次。")
    assert "最想聊的是社团的排班小程序" not in desk_room.told[-1]


async def revisited(web, target, turn):  # noqa: F811
    """把一处错位登记成“由这一答得来”，并且这一场回头问过。"""
    async with db_manager.get_async_session_context() as db:
        owner = await owner_of(db, target.mid)
        gap = await gaps.record(db, user_id=owner, kind="retell", thought="先查一遍缓存再读库", actual="没有传到", key="k", mission_id=target.mid,
                                source={"id": "e", "kind": "session", "title": "刚做完的面试", "refs": [turn]})
        await db.commit()
        return owner, gap.id


async def test_a_revisited_gap_does_not_quote_it(web):  # noqa: F811
    target = await delivery(web)
    session = await interview(web, target, A)
    owner, gap = await revisited(web, target, "0" * 32)
    async with db_manager.get_async_session_context() as db:
        db.add(interview_probes.Probes(session_id=session.sid, user_id=owner, mission_id=target.mid, data={"revisit": [
            {"gap_id": gap, "question": "这里会怎样？", "question_id": "q", "answer_turn": session.turns[0], "verdict": "right", "quote": "没有就读库"}]}))
        await db.commit()
    await choose(web, target.mid, f"live:{session.turns[0]}", "mute")
    await finish(web, session)
    row = (await report(web, target.mid))["probes"][session.sid]["revisits"][0]
    assert (row["said"], row["verdict"]) == ("", "unclear")


@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", FIX)])
async def test_a_gap_kept_from_that_answer(web, action, text):  # noqa: F811
    """由那一答得来的错位不再交给面试官。撤回的在清单里也不列，停用和改过口的列着并写明。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await finish(web, session)
    _, gap = await revisited(web, target, session.turns[0])
    later = await start(web, target, use_history=True)
    await choose(web, target.mid, f"past:{session.turns[0]}", action, text)
    await say(web, later, "先说一下怎么读写。")
    assert "查一遍缓存" not in web.heard.text
    listed = [g for g in (await web.get(f"gaps?mission_id={target.mid}")).json()["items"] if g["id"] == gap]
    assert [g["basis"] for g in listed] == {"mute": ["muted"], "forget": [], "correct": ["corrected"]}[action]
    assert action != "correct" or OLD_WORDS in listed[0]["basis_note"]


# ---- 经历和写给面试官的话 ----


@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", FIX)])
async def test_a_story_from_that_answer(web, action, text):  # noqa: F811
    """“保存为经历”引用的那一答停用、撤回、更正以后，经历不再交给面试官。更正的写明是按旧说法来的。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await finish(web, session)
    made = await story(web, target, session.turns[0])
    assert made.status_code == 201, made.text
    later = await start(web, target, use_history=True)
    key = f"coach:{made.json()['id']}"
    await choose(web, target.mid, key, "use")
    await choose(web, target.mid, f"past:{session.turns[0]}", action, text)
    await say(web, later, "先说一下缓存怎么做。")
    assert "查一遍缓存" not in web.heard.text
    kept = (await items(web, target.mid)).get(key)
    assert kept is None if action == "forget" else kept["state"] == {"mute": "muted", "correct": "corrected"}[action]
    assert action != "correct" or OLD_WORDS in kept["note"]


async def test_opening_it_again_brings_the_story_back(web):  # noqa: F811
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await finish(web, session)
    key = f"coach:{(await story(web, target, session.turns[0])).json()['id']}"
    await start(web, target, use_history=True)
    await choose(web, target.mid, key, "use")
    await choose(web, target.mid, f"past:{session.turns[0]}", "mute")
    assert (await items(web, target.mid))[key]["state"] == "muted"
    await choose(web, target.mid, f"past:{session.turns[0]}", "use")
    assert (await items(web, target.mid))[key]["state"] == "on"


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_a_story_cannot_be_made_from_it(web, action):  # noqa: F811
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await choose(web, target.mid, f"live:{session.turns[0]}", action)
    await finish(web, session)
    assert (await story(web, target, session.turns[0])).status_code == 409


@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", FIX)])
async def test_a_wish_recorded_from_that_answer(web, action, text):  # noqa: F811
    """他说过的要求记成“写给面试官的话”。那一答不算数了，它也不再带到下一场。"""
    wish = "我希望你先问思路，再问细节"
    target = await delivery(web)
    session = await interview(web, target, f"超时以后隔两秒再试一次。{wish}。")
    async with db_manager.get_async_session_context() as db:
        await approach_study._note(db, SimpleNamespace(user_id=await owner_of(db, target.mid), mission_id=target.mid, session_id=session.sid), wish, session.turns[0])
        await db.commit()
    await choose(web, target.mid, f"live:{session.turns[0]}", action, text)
    await finish(web, session)
    later = await start(web, target)
    await say(web, later, "先说一下重试怎么做。")
    assert wish not in web.heard.text
    note = next(i for k, i in (await items(web, target.mid)).items() if k.startswith("note:"))
    assert note["state"] == {"mute": "muted", "forget": "withdrawn", "correct": "corrected"}[action]
    assert action != "correct" or OLD_WORDS in note["note"]


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_going_on_from_an_answer_he_took_back(web, action):  # noqa: F811
    """刚说完就停用或撤回，再“接着说”会把旧话并进新的一条。并进去就换了编号，所以不让并，单独说照常。"""
    target = await delivery(web)
    session = await interview(web, target, A)
    await choose(web, target.mid, f"live:{session.turns[0]}", action)
    body = {"session_id": session.sid, "expected_revision": session.revision, "interaction_mode": "voice"}
    url = f"studio/interview-session/{target.mid}/answer"
    joined = await web.post(url, json={**body, "answer": A + B, "continues": session.turns[0], "client_submission_id": uuid4().hex})
    assert joined.status_code == 409 and "案卷" in joined.text
    assert (await web.post(url, json={**body, "answer": B, "client_submission_id": uuid4().hex})).is_success


# ---- 已经生成的文字 ----


async def test_a_learned_habit_drops_the_quote(web):  # noqa: F811
    """学到的问法里引着他的原话。撤回以后不显示那句；一句依据都不剩，整条不显示，下一场也不用。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await finish(web, session)
    async with db_manager.get_async_session_context() as db:
        owner = await owner_of(db, target.mid)
        for line, turns in (("问得简单一点", (0, 1)), ("一次只问一件事", (0,))):
            db.add(approach.Approach(user_id=owner, mission_id=target.mid, session_id=session.sid, knob="level" if len(turns) > 1 else "length", value=1, line=line, say=line,
                                     evidence=[{"turn_id": session.turns[n], "quote": ("先查一遍缓存", "我会重试三次")[n]} for n in turns], state="on"))
        await db.commit()
    await start(web, target)
    await choose(web, target.mid, f"past:{session.turns[0]}", "forget")
    got = (await web.get("approaches")).json()["items"]
    assert [(a["line"], a["quotes"]) for a in got] == [("问得简单一点", ["我会重试三次"])]
    async with db_manager.get_async_session_context() as db:
        plan = {}
        await approach.bind(db, owner, plan)
    assert [a["line"] for a in plan["approaches"]] == ["问得简单一点"]


async def test_a_saved_retelling_drops_the_words(web):  # noqa: F811
    """“你走之后”已经听过一份。来源那一答撤回以后，打开它看不到原话，别人的转述里引的也盖住；再放一遍也不带。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    await finish(web, session)
    async with db_manager.get_async_session_context() as db:
        lines, refs = echo._spoken(await records(target.mid), session.sid, {})
        run = echo.EchoRun(user_id=await owner_of(db, target.mid), mission_id=target.mid, request_id=uuid4().hex, state="failed",
                           source={"kind": "session", "title": "刚做完的面试", "session_id": session.sid, "refs": sorted(refs)},
                           lines=[{"id": n, **x} for n, x in enumerate(lines)], points=[],
                           log={"notes": {"lead": {"lines": [{"say": "TA说下单前先查一遍缓存。", "quote": "先查一遍缓存"}, {"say": "TA会重试。", "quote": "我会重试三次"}], "puzzled": ""}},
                                "memory": {"remember": "下单前先查一遍缓存", "ask": ""}})
        db.add(run)
        await db.commit()
        rid = run.id
    await start(web, target)
    await choose(web, target.mid, f"past:{session.turns[0]}", "forget")
    got = await web.get(f"echo/{rid}")
    assert "查一遍缓存" not in got.text and "重试三次" in got.text and "TA会重试" in got.text
    assert "查一遍缓存" not in (await web.get(f"echo?mission_id={target.mid}")).text
    async with db_manager.get_async_session_context() as db:
        row = await db.get(echo.EchoRun, rid)
        again = await echo._again(db, SimpleNamespace(previous_id=rid, edits=[]), row.user_id)
    assert "查一遍缓存" not in text_of(again["lines"]) and "重试三次" in text_of(again["lines"])


# ---- 代码条目 ----


async def read(web, target, line, *texts, commit):  # noqa: F811
    async with db_manager.get_async_session_context() as db:
        scan = Record(mission_id=target.mid, kind="studio_scan", data={
            "evidence_origin": "repository", "commit": commit * 40, "repository": "someone/orders", "repo_url": "https://github.com/someone/orders",
            "audits": [{"claim": "重试", "evidence": [{"path": "jobs/retry.py", "line_start": line + 9 * n, "excerpt": t, "commit": commit * 40} for n, t in enumerate(texts)]}]})
        db.add(scan)
        await db.commit()
        sid = scan.id
    await save(web, target.mid, [{"id": "p1", "name": "订单台", "contribution": OLD, "stack": "Python", "repository_url": "https://github.com/someone/orders",
                                  "repository_scan": sid}], links=["https://github.com/someone/orders"])
    return [i for k, i in (await items(web, target.mid)).items() if k.startswith("code:")]


async def test_the_same_code_stays_off_after_the_repository_is_read_again(web):  # noqa: F811
    """代码条目按项目、文件和内容定号。重读、换版本、挪行号都还是停用；内容改了是新的一条；两段一模一样的只列一次。"""
    target, code = await delivery(web), "def retry_after(attempt):\n    return 2 ** attempt"
    one, = await read(web, target, 12, code, commit="c")
    await choose(web, target.mid, one["id"], "mute")
    for line, text, commit in ((12, code, "c"), (12, code, "d"), (15, code, "e"), (12, code + " ", "f")):
        assert [i["state"] for i in await read(web, target, line, text, commit=commit)] == ["muted"], (line, commit)
    changed, = await read(web, target, 12, code.replace("2 **", "3 **"), commit="a")
    assert changed["state"] == "on" and changed["id"] != one["id"]
    assert len(await read(web, target, 12, code, code, commit="b")) == 1


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_mind_does_not_offer_code_he_turned_off(room, action):  # noqa: F811
    """脑内代码挑函数的清单不列停用、撤回的代码，拿旧编号直接开也拒绝。"""
    await two_projects(room)
    listed = {f["entry"]: f for f in (await room.call("GET", f"mind/project/{room.mid}"))["items"]}
    assert "create_order" in listed
    for key in await pieces(room.http, room.mid, "create_order"):
        await choose(room.http, room.mid, key, action)
    assert "create_order" not in {f["entry"] for f in (await room.call("GET", f"mind/project/{room.mid}"))["items"]}
    from proofpilot.core.errors import ResourceNotFoundError
    from proofpilot.domain import mind

    found = listed["create_order"]
    async with db_manager.get_async_session_context() as db:
        body = SimpleNamespace(kind="project", mission_id=room.mid, scan_id=found.get("scan_id"), path=found.get("path"), entry="create_order", line=found.get("line"), code=None, sample=None)
        with pytest.raises(ResourceNotFoundError):
            await mind.resolve_source(db, body, await owner_of(db, room.mid))


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_the_review_does_not_list_code_he_turned_off(web, action):  # noqa: F811
    """复盘和导出里的“源码核对”也照办：停用、撤回的那一段不再列出，写明有几段。"""
    target = await delivery(web)
    async with db_manager.get_async_session_context() as db:
        scan = Record(mission_id=target.mid, kind="studio_scan", data={
            "evidence_origin": "repository", "commit": "c" * 40, "repository": "someone/orders", "repo_url": "https://github.com/someone/orders",
            "audits": [{"claim": OLD, "risk_type": "source_candidate", "headline": "已找到候选源码", "severity": "low", "findings": [], "evidence": [
                {"path": "jobs/retry.py", "line_start": n, "line_end": n + 1, "kind": "function", "symbol": name, "commit": "c" * 40, "url": f"https://github.com/someone/orders#L{n}", "excerpt": f"def {name}(attempt):\n    return 2 ** attempt"}
                for n, name in ((12, "retry_after"), (30, "give_up"))]}]})
        db.add(scan)
        await db.commit()
        sid = scan.id
    target.dossier = (await save(web, target.mid, scan_id=sid, links=["https://github.com/someone/orders"]))["id"]
    await start(web, target, scan_id=sid)
    code = {i["text"]: k for k, i in (await items(web, target.mid)).items() if k.startswith("code:")}
    shown = (await web.get(f"studio/report/{target.mid}")).json()
    assert all("def retry_after" in text for text in (json.dumps(shown["source_review"]), shown["markdown"]))
    await choose(web, target.mid, next(k for text, k in code.items() if "retry_after" in text), action)
    shown = (await web.get(f"studio/report/{target.mid}")).json()
    for text in (json.dumps(shown["source_review"]), shown["markdown"]):
        assert "def retry_after" not in text and "def give_up" in text
    assert shown["source_review"]["claims"][0]["held_back"] == 1 and "有1段摘录你停用或撤回了，不再列出。" in shown["markdown"]


async def test_probe_withdrawal(web, monkeypatch):  # noqa: F811
    source, claim = "def retry(x):\n    return x >= 3", "assert retry(3) == True"
    projects = [{"id": "p1", "name": "订单台", "contribution": claim}]
    target = await delivery(web, projects)
    scan = (await web.post("studio/quickscan", json={"mission_id": target.mid, "resume_text": claim,
                                                    "source_file": {"name": "retry.py", "text": source}})).json()
    assert scan["counterfactual_probes"][0]["before_code"] == source
    saved = await save(web, target.mid, projects, scan_id=scan["scan_id"])
    url = f"studio/interview-session/{target.mid}"
    began = await web.post(url, json={"operation": "start", "duration_minutes": 15, "expected_revision": 0, "plan": {
        "profile": {"role": "后端开发", "company": "星海科技（示例）", "jd": JD}, "dossier_id": saved["id"], "scan_id": scan["scan_id"], "minutes": 15,
        "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"},
        "stages": [{"id": "project", "minutes": 8}, {"id": "questions", "minutes": 7}]}})
    assert began.is_success, began.text
    session = SimpleNamespace(mid=target.mid, sid=began.json()["session_id"], revision=began.json()["revision"], turns=[])
    answered = await web.post(url + "/answer", json={"session_id": session.sid, "expected_revision": session.revision,
                                                      "answer": "我判断样例能通过，因为三也包含在内。", "client_submission_id": uuid4().hex})
    assert answered.is_success, answered.text
    session.revision = answered.json()["session_revision"]
    code, = [i for i in (await items(web, target.mid)).values() if i["id"].startswith("code:") and "def retry" in i["text"]]
    assert "return x >= 3" in text_of(await report(web, target.mid))
    await choose(web, target.mid, code["id"], "forget")
    done = await web.post(url, json={"operation": "finish", "expected_revision": session.revision})
    assert done.is_success, done.text
    seen = []

    async def inspect(mid, plan, selected, **extra):
        seen.append(grounds.evidence(plan, selected, extra["ran"]))
        raise HTTPException(503, "已核对讲评依据")

    monkeypatch.setattr(dialogue, "feedback", inspect)
    reply = await web.post(f"studio/report/{target.mid}/sessions/{session.sid}/feedback?renew=true", json={})
    assert reply.status_code == 503 and seen == [[]]
    shown = await report(web, target.mid)
    assert "return x >= 3" not in text_of(shown) and "def retry(" not in text_of(shown)
    assert shown["turns"][0].get("probe_index") is None and shown["interview_review"]["turns"][0]["sources"] == []
    assert "撤回" in shown["turns"][0]["question"] and "撤回" in shown["session_markdown"][session.sid]
    assert shown["turns"][0]["answer"] == answered.json()["answer"]
    assert "return x >= 3" not in done.text
    state = await web.get(f"studio/state/{target.mid}")
    assert state.is_success and "return x >= 3" not in state.text


def test_probe_scope():
    path, source = "retry.py", "def retry(x):\n    return x >= 3"
    piece = {"path": path, "line": 1, "excerpt": source}
    probe = {"path": path, "line_start": 1, "line_end": 2, "before_code": source}
    material = {"scan_id": "s1", "dossier": {"projects": [{"id": "p1", "name": "订单台", "contribution": OLD}]},
                "project_sources": {"p-p1": {"scan_id": "s1", "version": "v1", "pieces": [piece]}},
                "code_audits": [{"claim": "核对重试", "evidence": [piece]}], "code_evidence": [piece]}
    plan = {"profile": {}, "material": material, "stages": [{"id": "project", "probe": probe}]}
    key = casefile.code_id("p-p1", SimpleNamespace(**piece))
    choices = {key: SimpleNamespace(state="withdrawn")}
    shown, _ = casefile._overlay(plan, (), choices, shown=True)
    assert "return x >= 3" not in text_of(shown)
    for change in ({"scan_id": "s2"}, {"path": "other.py"}, {"line_start": 8, "line_end": 9}):
        other = {**plan, "stages": [{"id": "project", "probe": {**probe, **change}}]}
        shown, _ = casefile._overlay(other, (), choices, shown=True)
        assert shown["stages"][0]["probe"]["before_code"] == source


async def test_cross_material_quote(web):  # noqa: F811
    school = "白桦学院金融信息专业"
    mid = (await web.post("proofpilot/missions", json={"title": "订单台", "role": "后端开发"})).json()["id"]
    files = {"学历.txt": school, "项目.txt": OLD}
    refs = []
    for name, text in files.items():
        raw = await web.post(f"proofpilot/missions/{mid}/materials", files={"file": (name, text.encode(), "text/plain")})
        refs.append(next(r["id"] for r in raw.json()["records"] if r["kind"] == "material" and r["id"] not in refs))
    projects = [{"id": "p1", "name": "订单台", "contribution": OLD, "material_ids": [refs[1]]}]
    saved = await save(web, mid, projects, sources=list(files), material_ids=refs, education=school)
    session = await start(web, SimpleNamespace(mid=mid, dossier=saved["id"]))
    web.record = {"gate": "on", "whole": True, "tokens": 500, "given": ["job", "cv", "reply", "case"], "turns": [],
                  "rows": ["resume:education"], "recalled": [], "shortened": [], "left": []}
    web.words = {"evidence_ids": ["case"], "basis_quote": school, "line": f"在{school}学到的哪些东西用到了这个项目里？"}
    first = await say(web, session, "订单提交先查缓存。")
    assert "resume:education" in {i["id"] for i in first["decision"]["case_refs"]}
    web.record, web.words = None, {}
    second = await say(web, session, "用事务保证数据一致。")
    assert school in second["question"]
    await finish(web, session)
    done = await web.post(f"proofpilot/missions/{mid}/commands", json={
        "request_id": uuid4().hex, "action": "delete_record", "payload": {"record_id": refs[0]}})
    assert done.is_success, done.text
    kept = [r.data for r in await records(mid) if r.kind == "counterfactual_turn"]
    assert [t["answer"] for t in kept] == [first["answer"], second["answer"]]
    assert school not in text_of(kept) and "resume:education" not in text_of(kept)
    assert [ref["id"] for ref in kept[0]["decision"]["case_refs"]] == ["project:p-p1"]
    assert school not in text_of(await report(web, mid)) and school not in text_of(await items(web, mid))


# ---- 正在核对的那一行 ----


async def test_the_line_being_checked_goes_with_the_answer(room):  # noqa: F811
    """面试间“正在核对”那一行引着他的原话。那一答停用以后不再列。"""
    room.served["words"] = RETURNS
    await room.open(check=True)
    first = await room.answer(WRONG, says(ZERO, "那就直接抛异常了"))
    async with db_manager.get_async_session_context() as db:
        owner = await owner_of(db, room.mid)
        assert (await live_check.view(db, owner, room.mid, room.sid))["items"]
    await choose(room.http, room.mid, f"live:{first['turn_id']}", "mute")
    async with db_manager.get_async_session_context() as db:
        assert not (await live_check.view(db, owner, room.mid, room.sid))["items"]


@pytest.mark.parametrize("action", ["mute", "forget", "correct"])
async def test_the_older_interview_without_a_live_desk(web, monkeypatch, action):  # noqa: F811
    """旧版非实时面试也带前文。停用、撤回的那一答不再送去，更正过的用新说法。"""
    target = await delivery(web)
    monkeypatch.setenv("JIUWEN_URL", "")
    clock = (await web.get(f"studio/state/{target.mid}")).json()["interview_session"]
    began = await web.post(f"studio/interview-session/{target.mid}", json={
        "operation": "start", "duration_minutes": 10, "expected_revision": clock["revision"] if clock else 0, "plan": {
            "profile": {"role": "后端开发", "company": "星海科技（示例）", "jd": JD}, "dossier_id": target.dossier, "minutes": 10, "stages": [{"id": "resume", "minutes": 5}, {"id": "design", "minutes": 5}]}})
    assert began.is_success, began.text
    sid, revision, turns, url = began.json()["session_id"], began.json()["revision"], [], f"studio/interview-session/{target.mid}/answer"
    for text in (A, C):
        said = await web.post(url, json={"session_id": sid, "expected_revision": revision, "answer": text})
        assert said.is_success, said.text
        revision += 1
        turns.append(said.json()["turn_id"])
    await choose(web, target.mid, f"live:{turns[0]}", action, FIX if action == "correct" else "")
    seen = []

    async def stop(*args, **extra):
        seen.append(json.dumps([args, extra], ensure_ascii=False, default=str))
        raise HTTPException(503, "截下就够了")
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setattr(dialogue, "_generate", stop)
    await web.post(url, json={"session_id": sid, "expected_revision": revision, "answer": "两边对不上就以流水为准。"})
    assert seen and "请求编号去重" in seen[0] and "查一遍缓存" not in seen[0]
    assert (FIX in seen[0]) == (action == "correct")


def test_only_the_part_that_is_his_alone_is_covered():
    """六个字以上、别处没有的才盖；材料、别的有效回答和在它之前的题面里有的不盖；他又说了一遍就不算。"""
    veil = withheld.veil([("上线以前先压到七千并发再放量", "压到多少并发？")], ["负责订单提交和超时重试"])
    asked = "你说先压到七千并发，这个数怎么定的？平时谁来看报错？"
    assert veil(asked) == withheld.COVER + "平时谁来看报错？"
    assert veil("七千并发怎么来的？") == "七千并发怎么来的？"
    assert veil.without("我刚才说先压到七千并发再放量")(asked) == asked
    assert withheld.veil([("上线以前先压到七千并发再放量", "")], ["简历写着：上线以前先压到七千并发再放量"])(asked) == asked
    english = withheld.veil([("We capped traffic at seven thousand", "")], [])
    assert "seven" not in english("You capped traffic at seven thousand, why?") and english("Why cap traffic?") == "Why cap traffic?"
