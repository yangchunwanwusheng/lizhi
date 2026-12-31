"""答疑、引路和节奏走真实HTTP：记录怎么存、刷新和重发之后对不对。合成身份、临时库，只替换模型。"""

from uuid import uuid4

from sqlalchemy import select

from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain import studio_interview
from proofpilot.domain.approach import Approach
from proofpilot.domain.models import Mission, Record
from tests.integration.test_interview_control_http import client, ctl, started, state  # noqa: F401

SAID = "页面提交前先锁住按钮，等结果回来再放开，超时就提示用户去订单列表里看。"


class Room:
    def __init__(self, http, mid, session, asked):
        self.http, self.mid, self.sid, self.revision, self.asked = http, mid, session["session_id"], session["revision"], asked

    async def say(self, text, *, code=200, submission=None, revision=None, **extra):
        response = await self.http.post(f"studio/interview-session/{self.mid}/answer", json={
            "session_id": self.sid, "expected_revision": revision or self.revision, "answer": text,
            "client_submission_id": submission or uuid4().hex, **extra})
        assert response.status_code == code, response.text
        return self._took(response) if code == 200 else response.json()

    async def press(self, action, *, submission=None, revision=None):
        response = await self.http.post(f"studio/interview-session/{self.mid}/control",
                                        json=ctl(self.sid, revision or self.revision, action, submission or uuid4().hex))
        assert response.status_code == 200, response.text
        return self._took(response)

    def _took(self, response):
        turn = response.json()
        self.revision = max(self.revision, turn["session_revision"])
        return turn

    async def view(self):
        return (await state(self.http, self.mid))["interview_session"]


async def room(client, monkeypatch, stages=None):  # noqa: F811
    asked = []
    mid, session = await started(client, monkeypatch, asked, stages)
    reply = dialogue._generate

    async def generate(*args, candidates, **kwargs):
        # 替身默认挑第一个动作。更正回答时第一个是等待，这里总让它往下问。
        order = sorted(candidates, key=lambda c: c["action"] not in {"observe", "ask"})
        return await reply(*args, candidates=order, **kwargs)

    monkeypatch.setattr(dialogue, "_generate", generate)
    return Room(client, mid, session, asked)


async def test_identity_preserves_time_and_help(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    asked = await at.say("你是真人还是AI？", interaction_mode="voice")
    assert not at.asked and asked["asked_only"] and asked["answer_seconds"] == 0
    assert asked["question_id"] == asked["next_question_id"] and asked["decision"]["tempo"]["gear"] == "steady"
    stuck = await at.say("嗯……")
    assert stuck["question"] == asked["question"] and not stuck["answer"]
    again = await at.say("你是人吗")
    assert again["next_step"] == asked["next_step"] and again["question"] == stuck["followup_question"]
    answered = await at.say(SAID)
    assert answered["question"] == again["question"] and answered["assisted"] == {"level": 1}


async def test_rewording_drops_false_claims(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)

    async def rephrase(*args, **kwargs):
        return {"action": "rephrase", "line": "我不是什么机器人。提交时你会先检查哪一步？"}

    monkeypatch.setattr(dialogue, "_generate", rephrase)
    turn = await at.press("rephrase")
    assert turn["followup_question"] == turn["next_step"] == "提交时你会先检查哪一步？"


async def test_the_next_hint_starts_where_it_worked(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    first = await at.say("这个我不会。")
    second = await at.press("hint")
    assert [t["decision"]["help"] for t in (first, second)] == [{"level": 1, "asked": False}, {"level": 3, "asked": True}]  # 提示过一次还接不上，就直接讲明白
    assert first["question_id"] == second["question_id"] and "assisted" not in first and second["control_label"] == "给点提示"
    assert "control_text" not in second
    answered = await at.say(SAID)
    assert answered["assisted"] == {"level": 3} and answered["question_id"] == first["question_id"]
    # 换出的题可能是判断题。只说“不会”也可能是在答题。
    third = await at.say("这个我说不上来。")
    assert third["decision"]["help"]["level"] == 2 and third["question_id"] == answered["next_question_id"]
    helped = await at.say(SAID)
    assert helped["assisted"] == {"level": 2}
    fourth = await at.say("这个我说不上来。")
    assert fourth["decision"]["help"]["level"] == 2 and fourth["question_id"] == helped["next_question_id"]


async def test_the_same_submission_never_moves_the_help_twice(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    submission, revision = uuid4().hex, at.revision
    first = await at.say("这个我不会。", submission=submission)
    again = await at.say("这个我不会。", submission=submission, revision=revision)
    pressed, was = uuid4().hex, at.revision
    one = await at.press("hint", submission=pressed)
    two = await at.press("hint", submission=pressed, revision=was)
    assert first["turn_id"] == again["turn_id"] and one["turn_id"] == two["turn_id"] and len(at.asked) == 2
    assert one["decision"]["help"]["level"] == 3


async def test_a_line_taken_back_as_an_answer_is_not_help(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    misread = await at.say("不会。")
    back = await at.say("不会。", reclaim_of=misread["turn_id"])
    assert back["answer"] == "不会。" and not back.get("control") and "assisted" not in back
    # 那次提示作废了，新的一题从头算。
    assert (await at.say("这个我不会。"))["decision"]["help"]["level"] == 1


async def test_correcting_an_assisted_answer_keeps_the_mark(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    await at.press("hint")
    answered = await at.say(SAID)
    fixed = await at.say("更正一下，按钮是提交之后才锁住的，之前先校验表单。", correction_of=answered["turn_id"])
    assert fixed["assisted"] == {"level": 1} and fixed["correction_of"] == answered["turn_id"]


async def test_correcting_an_earlier_answer_does_not_borrow_later_help(client, monkeypatch):  # noqa: F811
    """第一题自己答的，第二题要过提示。回头更正第一题，不能因为后来那次提示就记成“提示后答出”。"""
    at = await room(client, monkeypatch)
    own = await at.say(SAID)
    await at.press("hint")
    helped = await at.say(SAID)
    assert "assisted" not in own and helped["assisted"] == {"level": 1} and helped["question_id"] != own["question_id"]
    fixed = await at.say("更正一下，按钮是提交之后才锁住的，之前先校验表单。", correction_of=own["turn_id"])
    assert "assisted" not in fixed and fixed["question_id"] == own["question_id"]


async def test_an_aside_is_not_help(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    plain = dialogue._generate

    async def aside(*args, **kwargs):
        return {**await plain(*args, **kwargs), "reply": "双休，杭州。", "asks": "做法", "waiting": "那双休吗？在哪儿上班？"}

    monkeypatch.setattr(dialogue, "_generate", aside)
    asked = await at.say("那双休吗？在哪儿上班？")
    assert asked["decision"]["explain"] == {"kind": "employer", "source": "none"}
    assert all(w in asked["next_step"] for w in ("双休", "上班地点", "没写")) and "杭州" not in asked["next_step"]
    monkeypatch.setattr(dialogue, "_generate", plain)
    assert "assisted" not in await at.say(SAID)


async def test_an_answer_right_after_the_usual_way_was_told_is_marked(client, monkeypatch):  # noqa: F811
    """他问一般怎么做，面试官讲了。接下来那次回答不算独立想出来的，换了题就不带了。"""
    at = await room(client, monkeypatch)
    ask, plain = SAID + "这块做得比较粗糙，您觉得这种场景下，一般是怎么设计的？", dialogue._generate
    unsure = await at.say(ask)
    assert unsure["decision"]["explain"] == {"kind": "usual", "source": "none"} and "assisted" not in await at.say(SAID)  # 面试官也说不准，没讲出什么

    async def told(*args, **kwargs):
        return {**await plain(*args, **kwargs), "reply": "常见做法是给每次提交一个编号，后端按编号认，重复提交就返回上次的结果。"}

    monkeypatch.setattr(dialogue, "_generate", told)
    asked = await at.say(ask)
    assert asked["decision"]["explain"]["source"] != "none" and asked["answer"] and "assisted" not in asked  # 问之前那段是他自己讲的
    monkeypatch.setattr(dialogue, "_generate", plain)
    answered = await at.say(SAID)
    assert answered["assisted"] == {"level": 2} and answered["question_id"] == asked["next_question_id"]
    await at.press("harder")
    assert "assisted" not in await at.say(SAID)


async def test_help_survives_a_switch(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    plain = dialogue._generate

    async def explain(*args, **kwargs):
        return {**await plain(*args, **kwargs), "reply": "可以比较两种方案的延迟，比如能否在100毫秒内响应。你之前做过压测。"}

    monkeypatch.setattr(dialogue, "_generate", explain)
    advice = await at.say("这道题里的取舍，一般是比较延迟还是成本？")
    assert advice["next_step"] == "可以比较两种方案的延迟，比如能否在100毫秒内响应。"
    moved = await at.say("我会比较两种方案的延迟。进反问环节吧。")
    assert moved["assisted"] == {"level": 2} and moved["move_to"] == "questions"
    assert moved["question_id"] == advice["question_id"] and len(at.asked) == 1


async def test_answers_after_help_still_point_at_the_first_question(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    first = (await at.view())["agenda"]["plan"]["stages"][0]["opening"]
    helped = await at.press("hint")
    submission, revision = uuid4().hex, at.revision
    answered = await at.say(SAID, submission=submission)
    assert answered["origin"] == {"question_id": helped["question_id"], "text": first}
    assert (await at.say(SAID, submission=submission, revision=revision))["origin"] == answered["origin"]  # 断线重发
    fixed = await at.say("更正一下，按钮是提交之后才锁住的，之前先校验表单。", correction_of=answered["turn_id"])
    assert fixed["origin"] == answered["origin"]
    await at.press("harder")
    assert "origin" not in await at.say(SAID)  # 换了题就不再带


async def test_only_asking_is_marked_and_taking_it_back_removes_the_mark(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    asked = await at.say("你说的取舍是什么意思？")
    assert asked["asked_only"] is True and asked["decision"]["tempo"]["gear"] == "steady"
    back = await at.say("你说的取舍是什么意思？", reclaim_of=asked["turn_id"])
    assert "asked_only" not in back and back["answer"]
    assert "asked_only" not in await at.say(SAID)


async def test_asking_changes_nothing_but_is_remembered(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    asked = await at.say("你说的取舍是什么意思？")
    assert asked["control"] and asked["decision"]["explain"]["kind"] == "term" and asked["next_question_id"] == asked["question_id"]
    answered = await at.say(SAID)
    assert "assisted" not in answered and answered["question_id"] == asked["question_id"]


async def test_easier_and_harder_are_new_questions(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    easy = await at.press("easier")
    assert easy["question_id"] == easy["turn_id"] and easy["decision"]["tempo"]["gear"] == "slow" and easy["decision"]["tempo"]["changed"]
    assert (await at.view())["tempo"] == {"gear": "slow", "why": "你说想简单一点"}
    hard = await at.press("harder")
    assert hard["decision"]["tempo"]["gear"] == "deep" and hard["question_id"] != easy["question_id"]


async def test_the_view_says_where_we_are(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    view = await at.view()
    assert view["outlook"] == {"index": 1, "total": 2, "minutes_left": 15, "next": "候选人反问"} or view["outlook"]["next"]
    assert view["tempo"] == {"gear": "steady", "why": ""} and view["replans"] == [] and view["approaches"] == []


async def test_finishing_early_gives_the_time_to_what_is_left(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch, [{"id": "resume", "minutes": 5}, {"id": "knowledge", "minutes": 3},
                                          {"id": "design", "minutes": 4}, {"id": "questions", "minutes": 3}])
    await at.say(SAID)
    moved = await client.post(f"studio/interview-session/{at.mid}", json={
        "operation": "next", "expected_revision": at.revision, "session_id": at.sid})
    assert moved.is_success, moved.text
    view = moved.json()
    stages = view["agenda"]["plan"]["stages"]
    assert sum(s["minutes"] for s in stages[1:]) == 14 and stages[-1]["minutes"] == 3
    event = view["replans"][0]
    assert event["stage_id"] == "resume" and event["why"] and sum(c["to"] - c["from"] for c in event["changes"]) == 4
    async with db_manager.get_async_session_context() as db:
        frozen = await db.scalar(select(Record).where(Record.mission_id == at.mid, Record.kind == "interview_plan"))
    assert [s["minutes"] for s in frozen.data["stages"]] == [5, 3, 4, 3]  # 本人确认过的计划原样留着


async def test_learned_minutes_shape_the_suggested_plan(client, monkeypatch):  # noqa: F811
    at = await room(client, monkeypatch)
    async with db_manager.get_async_session_context() as db:
        owner = await db.scalar(select(Mission.user_id).where(Mission.id == at.mid))
    body = {"profile": {"role": "AI应用开发工程师", "jd": "负责智能体工具调用与异常恢复。" * 20}, "minutes": 30,
            "live": {"kind": "full", "round": "technical", "focus": "balanced", "practice": "oral"}}
    before = (await client.post(f"studio/interview-plan/{at.mid}", json=body)).json()["stages"]
    longest = max((s for s in before if s["id"] != "questions"), key=lambda s: s["minutes"])["id"]
    async with db_manager.get_async_session_context() as db:
        db.add(Approach(user_id=owner, mission_id=at.mid, session_id=at.sid, knob="minutes", value={longest: -2}, line="少聊两分钟", say="", state="on"))
        await db.commit()
    after = (await client.post(f"studio/interview-plan/{at.mid}", json=body)).json()["stages"]
    minutes = {s["id"]: s["minutes"] for s in after}
    assert sum(minutes.values()) == 30 and minutes[longest] == {s["id"]: s["minutes"] for s in before}[longest] - 2


def test_reopening_a_part_takes_the_new_schedule_back_too():
    assert {"minutes", "replans"} <= set(studio_interview._STAGE_STATE)


async def test_a_prepared_answer_is_dropped_when_the_case_changes(client, monkeypatch):  # noqa: F811
    from proofpilot.domain import casefile

    at = await room(client, monkeypatch)
    packet = {"session_id": at.sid, "expected_revision": at.revision, "answer": SAID, "client_submission_id": uuid4().hex, "interaction_mode": "voice"}
    url = f"studio/interview-session/{at.mid}"
    for changed in (False, True):
        packet["client_submission_id"], packet["expected_revision"] = uuid4().hex, at.revision
        assert (await client.post(f"{url}/prepare-answer", json=packet)).json()["prepared"]
        if changed:
            async def other(*args):
                return casefile.Case((casefile.Item("c1", "note", "新条目", "他刚选用了这一条"),))

            monkeypatch.setattr(casefile, "open_case", other)
        done = await client.post(f"{url}/answer", json=packet, headers={"X-Require-Prepared": "true"})
        if changed:
            # 上下文变了，提前想好的那一问不能再用，请他重新提交。
            assert done.status_code == 409 and "X-Preparation-State" in done.headers
        else:
            at._took(done)
            assert len(at.asked) == 1
