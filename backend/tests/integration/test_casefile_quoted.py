"""停用、撤回、更正过的内容，别处引到了也不能照样给出去；定题面、换公司、换材料和旧入口都照他的选择来。只替换模型，全是合成数据。"""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager
from proofpilot.domain import casefile, echo, withheld
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.reporting import interview_notes
from tests.integration.test_casefile import (  # noqa: F401
    JD,
    NEW,
    OLD,
    choose,
    delivery,
    finish,
    items,
    room,
    rows,
    save,
    say,
    start,
    web,
)
from tests.integration.test_casefile_afterwards import read
from tests.integration.test_casefile_everywhere import (  # noqa: F401
    A,
    B,
    C,
    D,
    begin,
    interview,
    no_study,
    pieces,
    records,
    report,
    sent,
    two_projects,
)

FIRST = "接口超时以后只重试一次，隔两秒换个节点再发。"
LATER = "接口超时以后不重试，直接把失败记进日志。"
ROLE = "指哪个项目，我负责的是页面状态和提示文案，提交超时后我会先查状态。"
DUTY = "页面状态和提示文案"
TWO = [{"id": "p1", "name": "订单台", "contribution": OLD, "stack": "Python"}, {"id": "p2", "name": "报表台", "contribution": "我负责报表导出和分页游标。", "stack": "Java"}]
PLAN = {"profile": {"role": "后端开发", "company": "星海科技（示例）", "jd": JD}, "minutes": 15,
        "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"}}


def dump(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def where(got, text):
    return [k for k, v in got.items() if text in dump(v)]


async def asked(web, session, line, answer):  # noqa: F811
    """面试官照着line问下一句。"""
    web.words = {"line": line}
    said = await say(web, session, answer)
    web.words = {}
    assert said["followup_question"].endswith(line), said["followup_question"]
    return said


async def plan_of(mid):
    return [r for r in await records(mid) if r.kind == "interview_plan"][-1].data


async def speak(web, session, text, **more):  # noqa: F811
    said = await web.post(f"studio/interview-session/{session.mid}/answer", json={
        "session_id": session.sid, "expected_revision": session.revision, "answer": text, "client_submission_id": uuid4().hex, **more})
    assert said.is_success, said.text
    session.revision = said.json()["session_revision"]
    return said.json()


# ---- 引到哪里都盖 ----


@pytest.mark.parametrize("then", ["forget", "mute", "correct"])
async def test_words_he_corrected_and_then_took_back_are_covered_too(web, sent, then):  # noqa: F811
    """更正过的说法又撤回、停用或再改，它也是不算数的话：引过它的题面不再送给模型，撤回的在复盘和试听里也没有。正文不留。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    key = f"live:{session.turns[1]}"
    await choose(web, target.mid, key, "correct", FIRST)
    await asked(web, session, "你说隔两秒换个节点再发，换节点是怎么选的？", C)
    async with db_manager.get_async_session_context() as db:
        owner = (await db.get(Mission, target.mid)).user_id
        lines, refs = echo._spoken(await records(target.mid), session.sid, await casefile.choices_for(db, target.mid))
        run = echo.EchoRun(user_id=owner, mission_id=target.mid, request_id=uuid4().hex, state="failed", lines=[{"id": n, **x} for n, x in enumerate(lines)], points=[],
                           source={"kind": "session", "title": "刚做完的面试", "session_id": session.sid, "refs": sorted(refs)}, log={})
        db.add(run)
        await db.commit()
        rid = run.id
    await choose(web, target.mid, key, then, LATER if then == "correct" else "")
    sent.clear()
    await say(web, session, D)
    assert sent and "换个节点再发" not in "\n".join(sent)
    async with db_manager.get_async_session_context() as db:
        row = (await casefile.choices_for(db, target.mid))[key]
        assert "换个节点" not in dump(row.since) and (row.text == "" if then == "forget" else True)
        again = await echo._again(db, SimpleNamespace(previous_id=rid, edits=[]), owner)
    assert "换个节点再发" not in dump(again["lines"])
    await finish(web, session)
    if then == "forget":
        assert where(await report(web, target.mid), "换个节点再发") == [] and "换个节点再发" not in (await web.get(f"echo/{rid}")).text


@pytest.mark.parametrize(("key", "line", "words", "fixed", "action"), [
    *(("project:p-p1", "你负责订单提交和超时重试，那页面没收到结果时怎么办？", "订单提交和超时重试", NEW, action) for action in ("mute", "correct", "forget")),
    *(("resume:education", "你毕业设计做的是分片去重，这里也用上了吗？", "毕业设计做的是分片去重", "计算机专业，没有做过去重。", action) for action in ("mute", "correct")),
])
async def test_material_quoted_in_a_question_goes_with_it(web, sent, key, line, words, fixed, action):  # noqa: F811
    """项目分工、教育经历被念进了题面，之后停用、更正、撤回：以后不再送给模型。撤回的项目，复盘、导出和试听的候选里也没有。"""
    target = await delivery(web)
    session = await interview(web, target, A)
    await asked(web, session, line, B)
    await choose(web, target.mid, key, action, fixed if action == "correct" else "")
    sent.clear()
    await say(web, session, C)
    assert sent and words not in "\n".join(sent)
    await finish(web, session)
    if action == "forget":
        shown = await report(web, target.mid)
        assert where(shown, words) == [] and words not in (await web.get(f"studio/state/{target.mid}")).text
        assert words not in (await web.get(f"echo/sources/{target.mid}")).text


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_code_quoted_in_a_question_goes_with_it(web, sent, action):  # noqa: F811
    """面试官把代码念进了题面，之后停用、撤回那一段。隔了几轮也认得出它自己起的函数名。"""
    target = await delivery(web)
    one, = await read(web, target, 12, "def retry_after(attempt):\n    return 2 ** attempt", commit="c")
    target.dossier = [r for r in await records(target.mid) if r.kind == "dossier"][-1].id
    session = await interview(web, target, A)
    await asked(web, session, "代码里def retry_after(attempt)直接return 2 ** attempt，为什么不设上限？", B)
    await say(web, session, C)
    await choose(web, target.mid, one["id"], action)
    sent.clear()
    await say(web, session, D)
    assert "retry_after" not in "\n".join(sent)
    await finish(web, session)
    assert action == "mute" or where(await report(web, target.mid), "retry_after") == []


@pytest.mark.parametrize(("answer", "line", "words"), [
    ("七千并发。", "你说压到七千并发，这个数怎么来的？", "七千并发"),
    ("上线以前先压到七千并发再放量。", "你说先压到了七千并发，这个数怎么来的？", "七千并发"),
    ("我们用Kafka做buffer，削掉峰值。", "你说用Kafka做buffer，为什么不直接落库？", "Kafka"),
    ("高峰期的峰值是12800。", "峰值12800是怎么量的？", "12800"),
])
async def test_the_question_right_after_an_answer_is_held_to_a_lower_bar(web, sent, answer, line, words):  # noqa: F811
    """紧跟着那一答问的，转述时少一个字、多一个字，或者原话本来就短，撤回以后也盖得住。"""
    target = await delivery(web)
    session = await interview(web, target, A)
    said = await asked(web, session, line, answer)
    await say(web, session, C)
    await choose(web, target.mid, f"live:{said['turn_id']}", "forget")
    sent.clear()
    await say(web, session, B)
    assert words not in "\n".join(sent)
    await finish(web, session)
    assert where(await report(web, target.mid), words) == []


async def test_the_same_words_in_two_interviews(web):  # noqa: F811
    """两场都说过同一句，两场的面试官都引过，只撤回一场的：那一场的复盘连题面也没有，另一场照旧。"""
    target, made = await delivery(web), []
    for _ in range(2):
        session = await start(web, target)
        await asked(web, session, "你说接口超时以后我会重试三次，第三次还失败怎么办？", B)
        await say(web, session, C)
        await finish(web, session)
        made.append(session)
    await start(web, target)
    await choose(web, target.mid, f"past:{made[0].turns[0]}", "forget")
    got = await report(web, target.mid)
    for part in ("session_markdown", "session_readings"):
        assert "重试三次" not in dump(got[part][made[0].sid]) and "重试三次" in dump(got[part][made[1].sid])


ASKED = [  # 紧跟着有效的一答，或者紧跟着停用的那一答但问的是别的
    (A, "缓存过期的那一刻，几个请求一起进来怎么办？"), (A, "你说先查一遍缓存，没有才读库，那写的时候先动哪一边？"), (B, "好，这块清楚了。换个话题，消息重复消费怎么防？"), (B, "你说说看，当时有没有别的办法？"),
    (B, "那页面没收到结果时，用户会看到什么？"), (C, "你提到请求编号去重，编号是谁生成的？"), (C, "同一个编号隔了一天又来，还算重复吗？"), (D, "你刚才讲的这个办法，后来有没有出过问题？"),
    (D, "这件事是你一个人定的，还是和同事商量过？"), (B, "What would you check first if the page stays blank?"),
]


@pytest.mark.parametrize("muted", [None, B])
def test_ordinary_follow_ups_are_left_alone(muted):
    """什么都没选，或者停用的是另一答，面试官平常的追问一句也不盖。"""
    turns = [{"turn_id": f"t{n}", "session_id": "s", "question": "先说说你做的这个项目。" if not n else ASKED[n - 1][1], "answer": said, "followup_question": line, "decision": {}}
             for n, (said, line) in enumerate(ASKED)]
    choices = {f"live:{t['turn_id']}": SimpleNamespace(state="muted", text="", since={}, item_id="") for t in turns if t["answer"] == muted}
    veil = casefile.veiled(turns, choices, [], shown=False)
    assert [line for _, line in ASKED if veil(line) != line] == []
    assert not muted or veil("你说接口超时以后会重试三次，为什么是三次？") == withheld.COVER, "对照：真引了的盖得住"


# ---- 定题面以前先看他的选择 ----


@pytest.mark.parametrize("action", ["mute", "forget"])
@pytest.mark.parametrize("projects", [None, TWO])
async def test_the_next_interview_does_not_open_on_a_project_he_turned_off(web, monkeypatch, projects, action):  # noqa: F811
    """停用、撤回的项目不点名：有别的项目问别的，没有就问不点名的题。预览、智能推荐送给模型的材料也一样。"""
    target, seen = await delivery(web, projects), []
    await choose(web, target.mid, "project:p-p1", action)

    async def stop(*args, **extra):
        seen.append(dump([args, extra]))
        raise studio.HTTPException(503, "截下就够了")
    preview = (await web.post(f"studio/interview-plan/{target.mid}", json={**PLAN, "dossier_id": target.dossier})).json()["options"]
    monkeypatch.setattr(dialogue, "_generate", stop)
    await web.post(f"studio/interview-plan/{target.mid}?personalize=true", json={**PLAN, "dossier_id": target.dossier})
    assert OLD.rstrip("。") not in seen[0]
    await start(web, target)
    stages = (await plan_of(target.mid))["stages"]
    assert not any("订单台" in s["opening"] for s in [*preview, *stages])
    if projects:
        assert "报表台" in stages[0]["opening"] and stages[0]["project_id"] == "p-p2"


async def test_moving_on_does_not_ask_about_a_project_just_turned_off(web):  # noqa: F811
    """同一场里先停用项目再转环节，下一环节的第一问不点它的名。"""
    target = await delivery(web, TWO)
    began = await web.post(f"studio/interview-session/{target.mid}", json={"operation": "start", "duration_minutes": 15, "expected_revision": 0, "plan": {
        **PLAN, "dossier_id": target.dossier, "stages": [{"id": "resume", "minutes": 7}, {"id": "design", "minutes": 8}]}})
    assert began.is_success, began.text
    session = SimpleNamespace(sid=began.json()["session_id"], revision=began.json()["revision"], turns=[], mid=target.mid)
    named = next(s for s in (await plan_of(target.mid))["stages"] if s["id"] == "design")
    await say(web, session, A)
    await choose(web, target.mid, f"project:{named['project_id']}", "mute")
    moved = await web.post(f"studio/interview-session/{target.mid}", json={"operation": "next", "expected_revision": session.revision})
    assert moved.is_success, moved.text
    line = [r.data["handoff"]["line"] for r in await records(target.mid) if r.kind == "event" and r.data.get("handoff")][-1]
    assert named["project_name"] in named["opening"] and named["project_name"] not in line


@pytest.mark.parametrize("way", ["again", "branch", "handoff"])
async def test_a_question_carried_over_does_not_quote_what_he_took_back(web, way):  # noqa: F811
    """原题加练、从这一问再面、交接到下一场：题面引了撤回的话就去掉，去掉以后仍是一道能答的题。"""
    target = await delivery(web)
    session = await start(web, target)
    await asked(web, session, "你说先查一遍缓存没有就读库，缓存过期怎么办？", A)
    await say(web, session, B)
    await choose(web, target.mid, f"live:{session.turns[0]}", "forget")
    await finish(web, session)
    extra = {"again": {"review_from": session.turns[1]}, "branch": {"review_from": session.turns[1], "context": {"mode": "branch"}},
             "handoff": {"context": {"mode": "continuation", "source_session": session.sid, "turns": [session.turns[1]]}}}[way]
    began, _ = await begin(web, target, **extra)
    assert began.is_success, began.text
    opening = (await plan_of(target.mid))["stages"][0]["opening"]
    assert "先查一遍缓存" not in opening and "略去" not in opening and opening.endswith("？")


async def test_a_recommendation_written_from_old_material_is_not_saved(web, monkeypatch):  # noqa: F811
    """智能推荐等模型时撤回了项目：不落库。什么都没改时照常能用。"""
    target, during = await delivery(web), []

    async def generate(purpose, mission, instruction, evidence, **extra):
        if during:
            await during.pop()()
        found = next(e for e in evidence if "订单提交和超时重试" in e["excerpt"])
        return {"focus": extra["candidates"][0]["action"], "lens": "failure", "anchor": "订单提交和超时重试", "evidence_ids": [found["id"]], "workflow_trace": [], "usage": {}, "model": "stub"}
    monkeypatch.setattr(dialogue, "_generate", generate)
    url, body = f"studio/interview-plan/{target.mid}?personalize=true", {**PLAN, "dossier_id": target.dossier}
    assert (await web.post(url, json=body)).status_code == 200
    during.append(lambda: choose(web, target.mid, "project:p-p1", "forget"))
    assert (await web.post(url, json=body)).status_code == 409
    assert sum(r.kind == "interview_proposal" for r in await records(target.mid)) == 1


# ---- 选择本身 ----


async def test_correcting_changes_the_words_and_nothing_else(web):  # noqa: F811
    """停用的更正以后仍停用。往期总开关关着，更正一条不会把它带给面试官；单独打开过的才带。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    key = f"live:{session.turns[1]}"
    await choose(web, target.mid, key, "mute")
    assert (await choose(web, target.mid, key, "correct", FIRST))["state"] == "muted"
    await choose(web, target.mid, key, "use")
    await finish(web, session)
    later, past = await start(web, target), f"past:{session.turns[0]}"
    assert (await choose(web, target.mid, past, "correct", "下单以前直接读库，不走缓存。"))["state"] == "muted"
    await say(web, later, "先说一下下单以前怎么读库。")
    assert "不走缓存" not in web.heard.text
    await choose(web, target.mid, past, "use")
    assert (await choose(web, target.mid, past, "correct", "下单以前一律读库，不走缓存。"))["state"] == "on"


@pytest.mark.parametrize("key", ["project:p-p1", "resume:education"])
async def test_the_later_of_a_correction_and_a_new_dossier_wins(web, key):  # noqa: F811
    """案卷里更正过，后来又在档案里改了同一栏：听档案的。只存了别的栏，更正照旧。再更正一次，又听更正的。"""
    target = await delivery(web)
    await choose(web, target.mid, key, "correct", "先更正成这一句。")
    await save(web, target.mid, priority="多练讲清楚取舍")
    assert (await items(web, target.mid))[key]["text"] == "先更正成这一句。"
    newer = "后来在档案里写的是这一句。"
    await save(web, target.mid, **({"education": newer} if key.startswith("resume") else {"projects": [{"id": "p1", "name": "订单台", "contribution": newer, "stack": "Python"}]}))
    shown = (await items(web, target.mid))[key]
    assert (shown["text"], shown["note"]) == (newer, "你后来在档案里改过，用的是档案里的。")
    await choose(web, target.mid, key, "correct", "最后又更正成这一句。")
    assert (await items(web, target.mid))[key]["text"] == "最后又更正成这一句。"


@pytest.mark.parametrize("action", ["mute", "forget", "correct"])
async def test_applying_to_another_company_keeps_what_he_decided(web, action):  # noqa: F811
    """换一家公司再投：项目的停用、撤回、更正和教育经历的更正跟着带过去，上一家的招聘信息那一条不带。"""
    target = await delivery(web, TWO)
    await choose(web, target.mid, "project:p-p1", action, NEW if action == "correct" else "")
    await choose(web, target.mid, "resume:education", "correct", "计算机专业，没有做过去重。")
    await choose(web, target.mid, "job:jd", "mute")
    copied = (await web.post(f"studio/dossiers/{target.mid}/copy", json={"request_id": uuid4().hex, "version": target.dossier})).json()["mission"]
    shown = await items(web, copied)
    assert shown["project:p-p1"]["state"] == {"mute": "muted", "forget": "withdrawn", "correct": "on"}[action]
    assert action == "mute" or OLD not in shown["project:p-p1"]["text"]
    assert shown["resume:education"]["text"] == "计算机专业，没有做过去重。" and shown["project:p-p2"]["state"] == "on"
    async with db_manager.get_async_session_context() as db:
        assert not any(key.startswith("job:") for key in await casefile.choices_for(db, copied))


async def test_code_he_took_back_stays_back_when_the_material_changes(web):  # noqa: F811
    """材料换了版本，旧版本上的选择清掉，停用、撤回的代码和项目一样留着。"""
    target = await delivery(web)
    one, = await read(web, target, 12, "def retry_after(attempt):\n    return 2 ** attempt", commit="c")
    await choose(web, target.mid, one["id"], "forget")
    async with db_manager.get_async_session_context() as db:
        refs = set((await casefile.choices_for(db, target.mid))[one["id"]].refs)
        await casefile.forget(db, mission_id=target.mid, refs=refs)
        await db.commit()
        assert (await casefile.choices_for(db, target.mid))[one["id"]].state == "withdrawn"


@pytest.mark.parametrize("action", ["mute", "forget"])
async def test_a_duty_mentioned_in_an_answer_goes_with_the_answer(web, sent, action):  # noqa: F811
    """一答里顺口改了分工。这一答停用或撤回，分工回到它之前，待写入清单也不再列。"""
    target = await delivery(web)
    session = await start(web, target)
    said = await speak(web, session, ROLE)
    assert DUTY in said["decision"]["project_switch"]["responsibility"]
    assert DUTY in (await web.get(f"studio/dossier-corrections/{target.mid}")).text
    await choose(web, target.mid, f"live:{said['turn_id']}", action)
    await say(web, session, B)
    sent.clear()
    await say(web, session, C)
    assert DUTY not in "\n".join(sent) and OLD.rstrip("。") in "\n".join(sent)
    assert OLD in (await items(web, target.mid))["project:p-p1"]["text"]
    assert DUTY not in (await web.get(f"studio/dossier-corrections/{target.mid}")).text


async def test_everything_the_review_quotes_can_be_taken_back(web):  # noqa: F811
    """当场口头更正过的旧答只给撤回。当成现场操作的话能停用、能撤回。撤回以后复盘里都没有。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    fixed = await speak(web, session, "说错了，超时以后只重试一次。", correction_of=session.turns[1])
    aside = await speak(web, session, "没太听懂，幻海银行那个对账项目我签过保密，能换个说法吗？")
    shown = await items(web, target.mid)
    assert shown[f"live:{session.turns[1]}"]["actions"] == ["forget"] and fixed["turn_id"]
    assert not aside.get("control") or shown[f"live:{aside['turn_id']}"]["actions"] == ["mute", "forget"]
    for key in (session.turns[1], *([aside["turn_id"]] if aside.get("control") else [])):
        await choose(web, target.mid, f"live:{key}", "forget")
    await finish(web, session)
    got = await report(web, target.mid)
    assert where(got, "我会重试三次") == [] and (not aside.get("control") or where(got, "幻海银行") == [])


async def test_a_line_that_was_no_answer_is_not_called_in_use_later(web):  # noqa: F811
    """当成换一题的那句话，到了往期面试官用不到：不算“在用”，没打开往期时也不算他单独打开的，只留撤回。"""
    target = await delivery(web)
    session = await interview(web, target, A, B)
    aside = await speak(web, session, "换一题")
    assert aside["control"] and aside["control_text"]
    await finish(web, session)
    await start(web, target)
    key = f"past:{aside['turn_id']}"
    for _ in range(2):  # 往期关着、开着都一样
        item = (await items(web, target.mid))[key]
        assert (item["state"], item["actions"], item["text"]) == ("out", ["forget"], "换一题")
        await choose(web, target.mid, "past", "use")
    await choose(web, target.mid, key, "forget")
    assert (await items(web, target.mid))[key]["state"] == "withdrawn"


# ---- 复盘和旧入口 ----


async def test_a_comment_leaning_on_old_words_is_void(web):  # noqa: F811
    """别的讲评拿他后来改掉的说法下结论：那条作废，列进可以补评的。没引到的照旧。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await finish(web, session)
    note = "去重讲清了，和你前面说的“我会重试三次，每次多等一倍的时间”也对得上。"
    async with db_manager.get_async_session_context() as db:
        db.add(Record(mission_id=target.mid, kind="session_feedback", request_id=uuid4().hex, data={
            "session_id": session.sid, "version": interview_notes.FEEDBACK_VERSION, "failures": [], "owed": [], "points": [], "turns": [
                {"turn_id": session.turns[0], "quote": A, "offset": 0, "grade": "clear", "skill": "tools-mcp", "note": "读写顺序讲清了。"},
                {"turn_id": session.turns[2], "quote": C, "offset": 0, "grade": "clear", "skill": "tools-mcp", "note": note}]}))
        await db.commit()
    await start(web, target)
    await choose(web, target.mid, f"past:{session.turns[1]}", "correct", "超时以后我们不重试，直接失败。")
    found, = (await report(web, target.mid))["session_feedback"]
    assert [t["turn_id"] for t in found["turns"]] == [session.turns[0]]
    assert {"turns": [session.turns[2]], "reason": "这条讲评引了你后来改掉的说法，不再作数。"} in found["failures"]


async def test_counts_by_stage_agree_with_the_total(web):  # noqa: F811
    """导出里每个环节写的几轮，和总数同一个口径，撤回的不算。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await choose(web, target.mid, f"live:{session.turns[0]}", "forget")
    await finish(web, session)
    lines = [x for x in (await report(web, target.mid))["markdown"].splitlines() if "轮，" in x and "秒" in x]
    assert any("2轮" in x for x in lines) and not any("3轮" in x for x in lines)


async def test_the_older_pages_follow_the_casefile(web):  # noqa: F811
    """旧版任务详情和报告直接列出面试记录，撤回的那一答也不在里面。"""
    target = await delivery(web)
    session = await interview(web, target, A, B, C)
    await choose(web, target.mid, f"live:{session.turns[1]}", "forget")
    await finish(web, session)
    for path in (f"proofpilot/missions/{target.mid}", f"proofpilot/missions/{target.mid}/report"):
        got = await web.get(path)
        assert got.is_success and "重试三次" not in got.text and "请求编号去重" in got.text


@pytest.mark.parametrize(("action", "word"), [("mute", "停用"), ("forget", "撤回")])
async def test_an_old_exercise_on_code_he_turned_off_can_be_read_but_not_restarted(room, action, word):  # noqa: F811
    """脑内代码再猜一次、对质新一轮：代码停用、撤回了回409，说明是哪一种。以前的记录还能打开。"""
    await two_projects(room)
    found = next(f for f in (await room.call("GET", f"mind/project/{room.mid}"))["items"] if f["entry"] == "create_order")
    body = {"mission_id": room.mid, "scan_id": found["scan_id"], "path": found["path"], "entry": "create_order"}
    one = await room.call("POST", "mind/sessions", {**body, "request_id": uuid4().hex, "lang": "zh", "mode": "open"})
    board = await room.call("POST", "duel/boards", body)
    for key in await pieces(room.http, room.mid, "create_order"):
        await choose(room.http, room.mid, key, action)
    again = await room.http.post(f"mind/sessions/{one['id']}/again", json={"request_id": uuid4().hex, "mode": "open"})
    fresh = await room.http.post(f"duel/boards/{board['id']}/rounds", json={})
    assert (again.status_code, fresh.status_code) == (409, 409) and word in again.text and word in fresh.text
    assert (await room.http.get(f"mind/sessions/{one['id']}")).is_success
