"""备课：开场后在后台写好各环节的第一问，核对过才用，进环节时定下来就不再变。合成身份、临时SQLite、本机ASGI；只替换模型。"""

import asyncio
import json
import re

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain import interview_policy, prep, relay

SOURCE = '''def retry_call(func, tries, delay):
    """失败后按间隔重试"""
    left = tries
    while left:
        try:
            return func()
        except Exception:
            left -= 1
            if not left:
                raise
            sleep(delay)
'''
RETRY = "我写了一个重试组件，把散在脚本里的重试收成一个装饰器。"
LIBRARY = "我负责检索和引用校验，把模型引用的句子拿回原文逐字找，找不到就拒答。"
JD = "负责把大模型接进业务系统。要求熟悉检索增强，能处理资料更新后答案过期的问题。重视和业务同事的沟通。"
PROJECTS = [
    {"name": "通用重试组件", "contribution": RETRY, "stack": "Python", "result": "", "quote": ""},
    {"name": "教务知识库问答", "contribution": LIBRARY, "stack": "Python、FastAPI", "result": "错误引用率从18%降到5%", "quote": ""},
]
STAGES = [("intro", 3), ("project", 8), ("resume", 8), ("design", 8), ("match", 5), ("questions", 3)]
MEASURED = "错误引用率从18%降到5%，这个数你是怎么量出来的？"
SCENE = "假设资料每天都在改，学生同时在提问，你怎么保证他看到的答案没过期？"
PEOPLE = "和业务同事意见不一样的时候，你一般怎么沟通？"
SAID = "当时抽了100道题逐条看，引用对不上原文的就算错。"


def written(body, **changed):
    """备课员交上来的稿子。编号按这次发来的材料现查。"""
    find = {m["title"]: m["id"] for m in body["materials"]}
    notes = {
        "project": {"source": None, "quote": "把散在脚本里的重试收成一个装饰器", "question": "", "reason": "看你对自己写的循环有没有把握", "aims": ["次数用完时异常怎么走", "间隔在哪一步生效"]},
        "resume": {"source": find.get("你的项目「教务知识库问答」"), "quote": "错误引用率从18%降到5%", "question": MEASURED, "reason": "想看这个数站不站得住", "aims": ["题目是谁出的", "剩下的5%错在哪"]},
        "design": {"source": find.get("招聘信息"), "quote": "能处理资料更新后答案过期的问题", "question": SCENE, "reason": "岗位每天都会碰到", "aims": ["更新和检索谁先谁后", "旧答案怎么失效"]},
        "match": {"source": find.get("招聘信息"), "quote": "重视和业务同事的沟通", "question": PEOPLE, "reason": "想了解你怎么和人共事", "aims": ["他会不会先听对方的理由"]},
    }
    notes["project"]["source"] = find["你的项目「通用重试组件」"]
    for key, change in changed.items():
        notes[key].update(change)
    return [{"stage": s["id"], **notes[s["id"]]} for s in body["stages"] if s["id"] in notes]


class Room:
    def __init__(self, http):
        self.http, self.revision, self.count = http, 1, 0
        self.asked, self.told, self.sent, self.reads, self.gate, self.draft = [], [], [], [], asyncio.Event(), written
        self.line = "这一步你当时是怎么想的？"
        self.gate.set()

    async def staff(self, request):
        self.asked.append(body := json.loads(request.content))
        await self.gate.wait()
        return httpx.Response(200, json={"notes": self.draft(body)})

    async def generate(self, purpose, mission, instruction, evidence, **extra):
        self.told.append(instruction)
        self.sent.append(json.dumps([instruction, evidence, extra], ensure_ascii=False, default=str))
        if self.reads:
            return self.reads.pop(0)
        actions = [c["action"] for c in extra.get("candidates", ()) if c.get("eligible")]
        action = next((a for a in ("next", "observe", "ask") if a in actions), actions[0] if actions else "answer")
        return {"action": action, "line": self.line, "evidence_ids": ["reply"], "engine": "openjiuwen", "sdk_version": "stub",
                "workflow_trace": [], "usage": {"elapsed_ms": 1}}

    async def call(self, method, path, body=None):
        reply = await self.http.request(method, path, json=body)
        assert reply.is_success, reply.text[:600]
        return reply.json()

    async def open(self, *, wait=True, picks=None, stages=STAGES, jd=JD):
        self.mid = (await self.call("POST", "proofpilot/missions", {"title": "备课", "role": "AI应用开发工程师"}))["id"]
        scan = await self.call("POST", "studio/quickscan", {"mission_id": self.mid, "resume_text": RETRY, "source_file": {"name": "retry.py", "text": SOURCE}})
        saved = await self.call("PUT", f"studio/dossiers/{self.mid}", {
            "role": "AI应用开发工程师", "company": "远山科技（示例）", "jd": jd, "projects": PROJECTS, "scan_id": scan["scan_id"]})
        minutes = sum(m for _, m in stages)
        plan = {"profile": {"role": "AI应用开发工程师", "company": "远山科技（示例）", "jd": jd}, "dossier_id": saved["id"], "scan_id": scan["scan_id"],
                "minutes": minutes, "live": {"kind": "full", "practice": "oral"},
                "stages": [{"id": key, "minutes": m, **({"project_index": picks[key]} if key in (picks or {}) else {})} for key, m in stages]}
        self.view = await self.call("POST", f"studio/interview-session/{self.mid}", {
            "operation": "start", "duration_minutes": minutes, "expected_revision": 0, "plan": plan})
        self.sid = self.view["session_id"]
        if wait:
            await self.settled()

    async def settled(self):
        await asyncio.gather(*prep._tasks.values())

    async def note(self):
        async with db_manager.get_async_session_context() as db:
            return await db.get(prep.PrepNote, self.sid)

    async def answer(self, text, **extra):
        self.count += 1
        turn = await self.call("POST", f"studio/interview-session/{self.mid}/answer", {
            "session_id": self.sid, "expected_revision": self.revision, "answer": text, "client_submission_id": f"{self.count:032x}", **extra})
        self.revision = turn["session_revision"] + bool(turn.get("move_to"))
        return turn

    async def go(self, operation="next"):
        self.view = await self.call("POST", f"studio/interview-session/{self.mid}", {"operation": operation, "expected_revision": self.revision})
        self.revision = self.view["revision"]
        return self.stage(self.view)

    @staticmethod
    def stage(view):
        return view["agenda"]["plan"]["stages"][view["agenda"]["index"]]

    async def now(self):
        return self.stage((await self.call("GET", f"studio/state/{self.mid}"))["interview_session"])

    async def card(self):
        return await self.call("GET", f"studio/interview-session/{self.mid}/basis?session_id={self.sid}&expected_revision={self.revision}")

    async def change(self, item, action, text=""):
        return await self.call("POST", f"casefile/{self.mid}/choice", {"item_id": item, "action": action, **({"text": text} if text else {})})

    async def item(self, title):
        shown = await self.call("GET", f"casefile/{self.mid}?session_id={self.sid}")
        return next(i["id"] for g in shown["groups"] for i in g["items"] if i["title"] == title)


@pytest_asyncio.fixture
async def room(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://staff")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "stub-token")
    for key in ("DASHSCOPE_API_KEY", "LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    real = httpx.AsyncClient
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'prep.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with real(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/", timeout=60) as http:
            http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]
            it = Room(http)
            monkeypatch.setattr(relay, "_client", lambda: real(transport=httpx.MockTransport(it.staff)))
            monkeypatch.setattr(dialogue, "_generate", it.generate)
            yield it
    finally:
        await prep.release()
        await db_manager.close()


@pytest.mark.asyncio
async def test_each_stage_opens_with_the_question_written_for_this_person(room):
    await room.open()
    sent = {s["id"]: s for s in room.asked[0]["stages"]}
    titles = {m["id"]: m["title"] for m in room.asked[0]["materials"]}
    assert set(sent) == {"project", "resume", "design", "match"} and sent["project"]["fixed"]
    # 源码环节已经在聊重试组件，项目经历只给另一个项目的材料。
    assert [titles[i] for i in sent["resume"]["use"]] == ["你的项目「教务知识库问答」"]
    source = await room.go()
    assert "retry_call" in source["opening"] and "剩下" not in json.dumps(room.view, ensure_ascii=False)
    resume = await room.go()
    assert resume["opening"].endswith(MEASURED) and resume["project_name"] == "教务知识库问答"
    assert (await room.go())["opening"].endswith(SCENE)
    assert (await room.go())["opening"].endswith(PEOPLE)


@pytest.mark.asyncio
async def test_the_question_stays_the_same_after_refresh_pause_and_a_late_rewrite(room):
    await room.open()
    await room.go()
    line = (await room.go())["opening"]
    async with db_manager.get_async_session_context() as db:
        row = await db.get(prep.PrepNote, room.sid)
        row.notes = [{**n, "question": "换过的一句？"} for n in row.notes]
        await db.commit()
    assert (await room.now())["opening"] == line
    await room.go("pause")
    assert (await room.go("resume"))["opening"] == line
    turn = await room.answer(SAID)
    assert turn["question"] == line


@pytest.mark.asyncio
async def test_moving_on_by_talking_uses_the_same_question_and_only_the_interviewer_sees_the_aims(room):
    await room.open(stages=[("intro", 3), ("resume", 8), ("design", 8), ("questions", 3)])
    room.line = "平时你怎么安排时间？"
    first = await room.answer("我叫林夏，做过一个重试组件和一个知识库问答，平时写Python。")
    second = await room.answer("主要是离线脚本在用，次数和间隔都能配。") if not first.get("move_to") else first
    assert second["move_to"] == "resume" and second["followup_question"].endswith(MEASURED)
    assert "剩下的5%错在哪" not in json.dumps([first, second, await room.now()], ensure_ascii=False)
    # 看得见就会提前问掉。案卷全给以后也一样，要求、材料和清单里都不能有。
    assert len(room.sent) > 1 and not any(MEASURED in sent or "剩下的5%错在哪" in sent for sent in room.sent)
    heard = len(room.told)
    await room.answer(SAID)
    assert "剩下的5%错在哪" in room.told[heard]


@pytest.mark.asyncio
@pytest.mark.parametrize("button", [False, True], ids=["开口要", "点按钮"])
async def test_a_hint_on_the_prepared_question_still_knows_what_was_asked(room, button):
    await room.open()
    await room.go()
    line = (await room.go())["opening"]
    assert line.endswith(MEASURED)
    if button:
        turn = await room.call("POST", f"studio/interview-session/{room.mid}/control", {
            "session_id": room.sid, "expected_revision": room.revision, "action": "hint", "question_id": "opening:resume",
            "client_submission_id": "a" * 32})
        room.revision = turn["session_revision"]
    else:
        turn = await room.answer("这个我有点说不上来，能给点提示吗？")
    assert turn["decision"]["help"]["level"] == 1
    after = await room.answer("我记得是拿了一批题去试，然后看引用。")
    assert after["origin"] == {"question_id": "opening:resume", "text": line}
    assert "原题是：“" in room.told[-1] and MEASURED in room.told[-1]


@pytest.mark.asyncio
async def test_saying_more_after_the_move_comes_back_to_the_same_question(room):
    await room.open(stages=[("intro", 3), ("resume", 8), ("design", 8), ("questions", 3)])
    await room.answer("我叫林夏，做过一个重试组件和一个知识库问答，平时写Python。")
    said = "主要是离线脚本在用，次数和间隔都能配。"
    moved = await room.answer(said)
    assert moved["move_to"] == "resume"
    room.line = "换成别的一句行不行？"
    again = await room.answer(said + "默认会一直重试。", continues=moved["turn_id"])
    assert again["move_to"] == "resume" and again["followup_question"].endswith(MEASURED)


@pytest.mark.asyncio
async def test_a_question_already_asked_along_the_way_is_not_asked_again(room):
    await room.open(stages=[("intro", 3), ("resume", 8), ("design", 8), ("questions", 3)])
    room.line = "从18%降到5%，这个数你是怎么量出来的？"
    turn = await room.answer("我叫林夏，做过一个重试组件和一个知识库问答，错误引用率从18%降到5%。")
    assert "怎么量出来的" in turn["followup_question"] and not turn.get("move_to")
    assert MEASURED not in (await room.go())["opening"]


@pytest.mark.asyncio
@pytest.mark.parametrize("asked,kept", [("错误引用率你是拿什么量的？", False), ("这个知识库现在给多少人用？", True)])
async def test_what_was_asked_and_answered_in_other_words_is_not_asked_again(room, asked, kept):
    """换了说法也算问过：他刚讲清楚的，进下一环节不再从头问一遍。"""
    await room.open(stages=[("intro", 3), ("resume", 8), ("design", 8), ("questions", 3)])
    room.line = asked
    turn = await room.answer("我叫林夏，做过一个重试组件和一个知识库问答。")
    assert turn["followup_question"].endswith(asked) and not turn.get("move_to")
    turn = await room.answer(SAID)
    assert turn["move_to"] == "resume" and (MEASURED in turn["followup_question"]) is kept
    assert turn["followup_question"].endswith(("？", "?"))


@pytest.mark.asyncio
async def test_the_old_question_is_used_when_the_notes_are_late(room):
    room.gate.clear()
    await room.open(wait=False)
    await room.go()
    line = (await room.go())["opening"]
    assert MEASURED not in line
    room.gate.set()
    await room.settled()
    assert (await room.now())["opening"] == line
    assert (await room.go())["opening"].endswith(SCENE)


@pytest.mark.asyncio
@pytest.mark.parametrize(("bad", "why"), [
    ({"quote": "错误引用率从18%降到3%"}, "逐字找不到"),
    ({"question": "错误引用率降到5%，你做的灰度发布起了多大作用？"}, "没写过"),
    ({"question": "你用Redis缓存引用的时候，过期时间怎么定的？"}, "材料里没有"),
    ({"question": "这个数怎么量的，为什么选18%当起点？"}, "两件事"),
    ({"question": "你先人工标了一批坏例子，后来效果怎么样？"}, "对不上"),
    ({"question": "错误引用率从18%降到5%。"}, "问号"),
    ({"source": "m1"}, "可用的材料"),
    ({"question": "这个问题你是怎么跟人说清楚的？"}, "没说清指什么"),
], ids=["原话对不上", "没做过的事", "没出处的名词", "问了两件事", "编出来的经过", "不是在问", "用错材料", "没头没尾"])
async def test_a_question_without_ground_falls_back_alone(room, bad, why):
    room.draft = lambda body: written(body, resume=bad) if any(s["id"] == "resume" for s in body["stages"]) else []
    await room.open()
    assert len(room.asked) == 2  # 只重写一次，而且只重写没过的那条
    assert [s["id"] for s in room.asked[1]["stages"]] == ["resume"] and why in room.asked[1]["again"][0]["why"]
    assert why in (await room.note()).dropped[0]["why"]
    await room.go()
    assert re.search(r"取舍|范围里", (await room.go())["opening"])
    assert (await room.go())["opening"].endswith(SCENE)


@pytest.mark.asyncio
@pytest.mark.parametrize(("line", "kept"), [
    ("几家医院要各自独立部署，怎么保证数据互不可见？", True),
    ("你做过多家医院的独立部署，数据怎么隔离？", False),
    ("资料通常是半夜更新，怎么让第二天的答案都是新的？", True),
    ("你们上线后资料丢了一批，怎么补回来？", False),
], ids=["设想的场景", "说成他做过", "一般情形", "编出来的事故"])
async def test_a_scene_may_be_new_but_his_history_may_not(room, line, kept):
    room.draft = lambda body: written(body, design={"question": line})
    await room.open()
    assert ("design" in {n["stage"] for n in (await room.note()).notes}) is kept


@pytest.mark.asyncio
async def test_a_second_draft_can_repair_the_first(room):
    room.draft = lambda body: written(body, **({} if body["again"] else {"resume": {"question": "你怎么压测的？"}}))
    await room.open()
    assert {n["stage"] for n in (await room.note()).notes} == {"project", "resume", "design", "match"} and not (await room.note()).dropped


@pytest.mark.asyncio
@pytest.mark.parametrize(("action", "text"), [("mute", ""), ("forget", ""), ("correct", "我只做了前端页面。")])
async def test_a_question_goes_away_with_the_material_it_came_from(room, action, text):
    await room.open()
    await room.go()
    await room.change(await room.item("教务知识库问答"), action, text)
    assert MEASURED not in (await room.go())["opening"]
    assert (await room.go())["opening"].endswith(SCENE)


@pytest.mark.asyncio
async def test_what_he_stresses_himself_comes_before_the_notes(room):
    await room.open(stages=[("intro", 3), ("resume", 8), ("design", 8), ("questions", 3)])
    await room.answer("我叫林夏，我最想聊的是社团的排班小程序，三十多个人在用。")
    room.line = "社团的排班小程序，大家最常抱怨哪一点？"
    moved = await room.answer("平时大家在群里报名，我每周统计一次。")
    assert "最想聊的是社团的排班小程序" in room.told[-1]
    assert moved["move_to"] == "resume" and moved["followup_question"].endswith(room.line)


@pytest.mark.asyncio
async def test_people_questions_and_the_reason_shown_to_him(room):
    room.draft = lambda body: written(body, match={"question": "如果业务方坚持要做一个你觉得做不到的效果，你怎么跟他聊？", "reason": "考察你的沟通能力"})
    await room.open()
    note = next(n for n in (await room.note()).notes if n["stage"] == "match")
    assert note["question"].startswith("如果业务方") and note["reason"] == ""  # 打分口气的理由不给他看，问题照用


@pytest.mark.asyncio
@pytest.mark.parametrize(("line", "kept"), [
    ("学生看到答案过期来投诉，你会怎么沟通？", False),
    ("业务同事觉得旧答案也能用，你怎么跟他商量？", True),
], ids=["同一处再问一遍", "换了侧面"])
async def test_two_stages_may_share_a_line_but_not_a_question(room, line, kept):
    room.draft = lambda body: written(body, design={"question": "假设学校每天改资料，学生看到答案过期，系统该怎么设计？"},
                                      match={"quote": "能处理资料更新后答案过期的问题", "question": line})
    await room.open()
    row = await room.note()
    assert ("match" in {n["stage"] for n in row.notes}) is kept, row.dropped


@pytest.mark.asyncio
async def test_colleagues_he_never_mentioned_are_not_made_up(room):
    room.draft = lambda body: written(body, match={"source": body["stages"][1]["use"][0], "quote": "找不到就拒答", "question": "拒答的事，你是怎么和产品经理对齐的？"}) \
        if len(body["stages"]) == 4 else []
    await room.open()
    assert "没写过他和产品经理" in room.asked[1]["again"][0]["why"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("line", "why"), [
    ("你做的检索和引用校验，跟这个岗位要做的事很像，你为什么想来做这一行？", ""),
    ("和业务同事意见不一样的时候，你一般怎么沟通？", ""),
    ("如果业务同事不认可你的判断，你当时怎么说服他的？", "二选一"),
    ("如果客户对答案有异议，你会怎么沟通？", "没写过他和客户"),
    ("业务同事提了需求以后，检索的先后顺序怎么定？", "没问到他这个人"),
], ids=["问他为什么想来", "材料里写了的同事", "前半句设想后半句当真", "材料里没有的人", "问成了技术"])
async def test_the_first_people_question_is_about_him(room, line, why):
    room.draft = lambda body: written(body, match={"question": line})
    await room.open()
    row = await room.note()
    assert ("match" in {n["stage"] for n in row.notes}) is not bool(why), row.dropped
    assert not why or why in row.dropped[0]["why"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("line", "why"), [
    ("资料每天半夜更新，学生早上就来问，你会怎么设计？", ""),
    ("如果要设计一个资料每天更新的问答，你会怎么设计？", "说了两遍"),
    ("资料每天都在改，你的系统怎么设计才不过期？", "旧系统"),
    ("资料每天都在改，答案过期算哪一种问题？", "考概念"),
], ids=["先说情形再请他设计", "设计说了两遍", "像在问旧系统", "像在考概念"])
async def test_the_first_design_question_sets_a_new_scene(room, line, why):
    room.draft = lambda body: written(body, design={"question": line})
    await room.open()
    row = await room.note()
    assert ("design" in {n["stage"] for n in row.notes}) is not bool(why), row.dropped
    assert not why or why in row.dropped[0]["why"]


def test_asking_about_another_project_still_counts_as_the_planned_question():
    plan = {"session_id": "s", "stages": [
        {"id": "resume", "title": "项目经历", "project_id": "retry", "minutes": 8, "objective_ref": {"label": "失败恢复", "quote": "重试"}},
        {"id": "design", "title": "系统设计", "project_id": "retry", "minutes": 8}]}
    turn = {"session_id": "s", "turn_id": "t1", "stage_id": "resume", "stage_title": "项目经历", "question": MEASURED, "answer": SAID,
            "decision": {"project_id": "library"}}
    goals = interview_policy.goal_states(plan, [turn])
    assert [(g["stage"], g["project_id"], g["state"], g["label"]) for g in goals][:2] == [
        ("resume", "library", "answered", "项目经历"), ("design", "retry", "unasked", "系统设计")]


@pytest.mark.asyncio
async def test_the_picked_project_is_kept(room):
    await room.open(picks={"resume": 0})
    titles = {m["id"]: m["title"] for m in room.asked[0]["materials"]}
    use = next(s["use"] for s in room.asked[0]["stages"] if s["id"] == "resume")
    assert [titles[i] for i in use] == ["你的项目「通用重试组件」"]


@pytest.mark.asyncio
async def test_the_card_says_which_line_it_came_from(room):
    await room.open()
    await room.go()
    await room.go()
    card = await room.card()
    assert card["because"] == {"title": "你的项目「教务知识库问答」", "quote": "错误引用率从18%降到5%", "reason": "想看这个数站不站得住"}
    assert "错误引用率从18%降到5%" in card["reason"] and card["project"]["name"] == "教务知识库问答"


@pytest.mark.asyncio
@pytest.mark.parametrize("prepared", [True, False], ids=["用了备好的", "用原题面"])
async def test_the_old_objective_leaves_with_the_old_question(room, prepared):
    room.draft = written if prepared else lambda body: []
    await room.open(jd=JD + "必须保证工具调用可靠。")
    await room.go()
    await room.go()
    kinds = {s["kind"] for s in (await room.card())["sources"]}
    assert ("objective" in kinds) is not prepared


@pytest.mark.asyncio
async def test_notes_disappear_with_the_session_record(room):
    await room.open()
    row = await room.note()
    async with db_manager.get_async_session_context() as db:
        assert await prep.forget(db, mission_id=room.mid, refs={"别的记录"}) == 0
        assert await prep.forget(db, mission_id=room.mid, refs={row.refs[0]}) == 1
        await db.commit()
    assert await room.note() is None
    await room.go()
    assert MEASURED not in (await room.go())["opening"]
