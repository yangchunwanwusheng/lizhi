"""先听清他在问、在答，还是卡住了。"""

import pytest
from fastapi import HTTPException

from proofpilot.api.routers import interview_speech
from proofpilot.domain import guide, tempo
from tests.unit.test_guide_turns import ANSWER, hinted, say, setup
from tests.unit.test_premises import checked
from tests.unit.test_tempo import gear, turn

IDENTITY = "我是AI面试官，不是真人。"
ENGLISH = "I'm an AI interviewer, not a human."
WHICH = "“改过的写法”指哪一行啊？我看看改了啥"
CHOICE = "哦。那像max_load这种上限，一般是写死还是放配置里？你们实际怎么弄的"
SHOW = "invoke_tool？你把代码给我看一眼行吗，我不记得它超时返回啥了。"
CHANGED = "就是筛选师傅时，判断负载是否超限的那行比较符号变了。"


@pytest.mark.parametrize("said,language,style,online", [
    ("你到底是真人还是AI啊？", "zh", "pressure", True),
    ("跟我聊天的是机器人吧？", "zh", "formal", False),
    ("嗯，您是人吗", "zh", "coaching", True),
    ("你后面是接的大模型吗，哪家的", "zh", "formal", True),
    ("Are you a real person or an AI?", "en", "formal", True),
    ("Are you a bot?", "en", "pressure", False),
    ("你是人还是机器？", "zh", "coaching", True),
    ("请问你是真人，还是 AI？", "zh", "formal", False),
    ("Am I speaking to a human, or a bot?", "en", "coaching", True),
    ("我想问一下，你是机器人吗？", "zh", "formal", True),
    ("我想问，你到底是真人吗？", "zh", "formal", True),
])
async def test_identity_keeps_the_question_open(monkeypatch, said, language, style, online):
    out, sent = await say(setup(monkeypatch, language=language, style=style, online=online), said)
    assert not sent and out["control"] and out["next_action"] == "control" and not out["answer"]
    assert out["control_text"] == said and guide.asked_only(out) and tempo.signal(out) == 0
    assert out["next_step"] == out["followup_question"]
    assert out["next_step"].startswith(ENGLISH if language == "en" else IDENTITY)
    assert ("continue" if language == "en" else "接着") in out["next_step"]


@pytest.mark.parametrize("online", [True, False])
async def test_identity_precedes_the_follow_up(monkeypatch, online):
    said = ANSWER + "对了，你是AI吧？"
    out, sent = await say(setup(monkeypatch, online=online), said)
    assert out["answer"] == said and not out.get("control")
    assert out["followup_question"].startswith(IDENTITY) and out["followup_question"].endswith("？")
    assert len(sent) == int(online) and all(call["answer"] == ANSWER for call in sent)


async def test_disconnection_keeps_both_parts(monkeypatch):
    said = ANSWER + "你是人吗？"
    out, sent = await say(setup(monkeypatch), said, HTTPException(503, "x"))
    assert len(sent) == 1 and out["answer"] == said and out["next_step"].startswith(IDENTITY)
    assert out["next_step"].endswith("？") and not out.get("control")


@pytest.mark.parametrize("said", [
    "我做的是AI面试官项目，机器人会根据简历追问。", "我用机器人给订单去重，失败后转给真人处理。",
    "我给机器人做了意图识别，用户问它“你是人吗？”", "I built a chatbot that answers questions about AI.",
    "我负责设计这款机器人，它会问，你是真人还是AI？", "Our bot asks are you human?",
    "我们做过AI客服，用户问机器人，你是真人还是AI？", "我写的聊天机器人会问用户，你是人吗？",
    "我们的AI项目一般还是用小模型。", "AI项目里看哪一行报错是通过日志判断的。",
])
async def test_robot_projects_are_answers(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said, {"basis_quote": said})
    assert out["answer"] == said and sent and IDENTITY not in out["followup_question"]


@pytest.mark.parametrize("said", [
    "你该不会是AI吧", "对面是真人吗？", "我现在是在跟AI聊吗？", "你是AI对吧？", "是真人在面我吗？", "你们这是AI面试吧？",
    "你是不是机器人啊，感觉怪怪的", "等一下，你是真人吗？还是AI？", "你是个AI吧，回答得好快", "我想确认下，屏幕那头是真人还是程序？",
])
def test_guessing_who_is_interviewing_counts(said):
    assert guide.before_identity(said) == ""


@pytest.mark.parametrize("said", [
    "我做的是一个聊天机器人，它会问用户你是真人吗。", "用户经常问机器人你是真人还是AI，我们让它照实说。",
    "我负责判断对面是人还是机器人。", "这个AI面试官是我做的。", "你是AI方向的面试官，那我讲细一点。",
])
def test_describing_a_bot_is_an_answer(said):
    assert guide.before_identity(said) is None


@pytest.mark.parametrize("said", [
    "对面是真人在跟我聊吗？", "我在和真人说话吗", "这边是人工还是机器", "你不会是个机器人吧，说话好快",
    "您这边是人工吗？", "现在跟我聊的是AI吧", "面我的是人类么", "那头是程序在回复吗？",
    "屏幕那边真的是人吗", "背后是不是大模型", "后面是人还是机器？", "接的是人工吧",
    "真人吗？", "AI？", "机器人还是人？", "您确定是真人？", "对面该不会是机器人",
    "你是人工智能么？", "你接的是大模型吧", "正和我对话的是真人吗？", "你到底是不是人",
    "您是程序吗，感觉很流畅。", "我现在跟机器聊天吗？", "你是真人？还是机器人？",
    "我想确认一下，跟我说话的是人工吗？", "你是大模型？回复得真快。", "对面是人么，还是AI？",
    "我想问你是机器人吗？", "你是人吗？还是人工智能？", "请问您这边真的是真人吗？",
])
async def test_identity_keeps_the_turn(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said)
    assert not sent and out["control"] and not out["answer"]
    assert out["next_step"] == IDENTITY + guide.CONTINUE[0] and tempo.signal(out) == 0


@pytest.mark.parametrize("said", [
    "用户问对面是真人在跟我聊吗？", "它说，您是真人么？", "他说：你是机器人吧", "用户问，人工还是机器？",
    "你是AI方向的吗？", "你们有人工智能岗位吗？", "您负责机器人项目吗？", "你们那边是大模型产品吗？",
    "那边是AI应用吧？", "你们要人工功能吗？", "你做过机器人开发吗？", "对面是大模型平台吧？",
    "我写的程序你看到了吗？", "我做过的机器人你要看吗？", "我负责判断对面是真人还是机器。",
    "我用的是人工还是机器，你听明白了吗？", "你是面试官吗？", "你是机器人。", "你觉得人工审核合适吗？",
    "你们程序员都写测试吗？", "你见过这种机器人吗？", "你是真人吗？我先查订单。然后核对金额。",
    "你能介绍一下大模型吗？", "你们面试会考AI吗？", "你是做AI还是机器人开发的？", "用户问你是真人，还是机器？",
    "我之前做了个程序，你想听吗？", "你们招AI工程师么？", "你能帮我看看程序吗？",
])
def test_keep_answers_about_bots(said):
    assert guide.before_identity(said) is None


@pytest.mark.parametrize("field", ["reply", "line"])
@pytest.mark.parametrize("claim", ["你之前就是写死的。", "你代码里用的是固定值。", "你刚才说用了缓存。", "你们当时用了32个桶。",
                                   "你说你把桶数写死了。", "你把大小设成了128。"])
async def test_keep_general_advice(monkeypatch, field, claim):
    general = "通常放配置里，默认值可以先取64。"
    last = "如果你的代码需要热更新，可以用配置中心。"
    out, sent = await say(setup(monkeypatch), "桶的大小一般是写死还是放配置里？",
                          {"line": "", field: general + claim + last})
    assert len(sent) == 1 and out["control"] and out["decision"]["explain"] == {"kind": "usual", "source": "general"}
    assert out["next_step"] == out["decision"]["reply"] == general + last


async def test_verify_personal_claims(monkeypatch):
    ask = "桶的大小一般是写死还是放配置里？"
    out, _ = await say(setup(monkeypatch), ask, {"reply": "你之前就是写死的。", "line": ""})
    assert "拿不准" in out["next_step"] and out["decision"]["explain"]["source"] == "none"
    known = "你之前提交前先查缓存里的单号。"
    out, _ = await say(setup(monkeypatch), ask, {"reply": known, "line": ""})
    assert out["decision"]["reply"] == known
    suggestion = "你的代码可以用配置文件设置上限，比如128。"
    out, _ = await say(setup(monkeypatch), ask, {"reply": suggestion, "line": ""})
    assert out["decision"]["reply"] == suggestion


@pytest.mark.parametrize("said", ["你们公司有年假吗？", "你们的福利怎么样？", "对面是真人吗？"])
async def test_resume_after_asides(monkeypatch, said):
    out, _ = await say(setup(monkeypatch), said, {"reply": "具体情况我不清楚。", "line": ""}, turns=[hinted(1)])
    assert out["control"] and out["decision"]["reply"]
    assert out["next_step"].removeprefix(out["decision"]["reply"]) in {guide.CONTINUE[0], guide.GO_ON[0][0], guide.GO_ON[2][0]}


async def test_model_questions_get_a_factual_reply(monkeypatch):
    out, sent = await say(setup(monkeypatch), "你是哪家的大模型？")
    assert not sent and out["decision"]["reply"] == "我是AI面试官，用的是大模型，不是真人。"


@pytest.mark.parametrize("lie", ["我是真人。", "我是真人面试官。", "作为真人面试官，我明白。", "我不是AI。", "我不是机器人！",
                                 "我这边是真人在跟你聊。", "你可以把我当真人。"])
async def test_false_claims_are_silent(monkeypatch, lie):
    reply = "重复扣款指一笔订单扣了两次钱。"
    out, _ = await say(setup(monkeypatch), "重复扣款是什么意思？", {"reply": lie + reply, "line": ""})
    assert out["decision"]["reply"] == reply
    assert out["next_step"] == out["followup_question"] and out["next_step"].startswith(reply)
    question = "第二次提交时，缓存里还查得到单号吗？"
    out, _ = await say(setup(monkeypatch), ANSWER, {"line": lie + question})
    assert out["next_step"] == out["followup_question"] == question


@pytest.mark.parametrize("lie", ["I'm a real interviewer.", "I am not a robot.", "I'm human."])
async def test_english_claims_are_removed(monkeypatch, lie):
    line = "Which record would you check first?"
    out, _ = await say(setup(monkeypatch, language="en"), "I would check the order.", {"line": lie + " " + line})
    assert out["followup_question"] == out["next_step"] == line


def test_playback_skips_false_claims(monkeypatch):
    spoken = []

    def record(body):
        spoken.append(body.text)
        return 16000, bytes(320)

    monkeypatch.setattr(interview_speech, "_synthesize_native", record)
    interview_speech.render_question(interview_speech.RenderRequest(text="我是真人面试官。你做的机器人怎么识别语音？"))
    assert spoken == ["你做的机器人怎么识别语音？"]


@pytest.mark.parametrize("said", ["呃……", "嗯", "这个……", "那个……额", "嗯，呃..."])
async def test_fillers_narrow_the_question(monkeypatch, said):
    assert guide.says_nothing(said) and guide.read(said).stuck
    for style, online in (("formal", True), ("pressure", False)):
        out, sent = await say(setup(monkeypatch, style=style, online=online), said, {
            "heard": "已经作答", "reply": "这个清楚了。", "line": "第二次点击时，你会先看什么？"})
        line = out["followup_question"]
        assert out["control"] and not out["answer"] and out["decision"]["help"] == {"level": 1, "asked": False}
        assert line.startswith("不急") and line.count("？") == 1 and "清楚" not in line and len(sent) <= 1
    assert not guide.says_nothing(said + ANSWER) and guide.read(said + ANSWER).answered


async def test_stuck_fallback_stays_on_topic(monkeypatch):
    said = "不知道，我就知道调个接口……模型内部的东西我一点都不懂。"
    draft = {"line": "你刚才说“做过压测”，具体测了几轮？", "clarity": "几乎没说"}
    out, _ = await say(setup(monkeypatch, "knowledge"), said, draft, draft)
    assert out["followup_question"] == guide.NARROWED[0][0]
    assert out["decision"]["help"]["level"] == guide.NARROW and not out["decision"].get("new_point")
    bad = {"line": "你刚才说“亲自做了压测”，第一步怎么做的？"}
    out, _ = await say(setup(monkeypatch), "呃……", bad)
    assert out["followup_question"] == guide.NARROWED[0][0]
    out, _ = await say(setup(monkeypatch), "嗯", {"line": "嗯，这个清楚了，再问一个别的。流量翻倍怎么办？"})
    assert out["followup_question"] == guide.NARROWED[0][0]


@pytest.mark.parametrize("start", ["如果", "假如"])
async def test_hypotheses_need_no_quote(monkeypatch, start):
    line = start + "两台机器同时收到请求，第一步该查什么来避免重复？"
    out, sent = await say(setup(monkeypatch), ANSWER, {"line": line, "basis_quote": "没有说过的引文"})
    assert out["followup_question"] == line and len(sent) == 1 and not out["decision"].get("basis_quote")
    lie = {"line": start + "你刚才说的“上线了三台服务器”出了错，你会怎么办？", "basis_quote": "没有说过的引文"}
    rejected, _ = await say(setup(monkeypatch), ANSWER, lie, lie)
    assert "三台服务器" not in rejected["followup_question"]


@pytest.mark.parametrize("said,field,reply", [
    (WHICH, "line", CHANGED), (WHICH, "reply", CHANGED),
    (CHOICE, "reply", "需要经常调整的上限一般放在配置里。"),
    ("max_load一般是写死还是放配置里", "line", "需要经常调整的上限一般放在配置里。"),
    (SHOW, "reply", "这里看不到对应的源码。"), ("你把代码给我看一眼行吗", "line", "这里看不到对应的源码。"),
    ("那第二遍排序图个啥？", "line", "它把更相关的段落排到前面。"),
])
async def test_questions_stop_after_the_reply(monkeypatch, said, field, reply):
    out, sent = await say(setup(monkeypatch), said, {
        "line": "你会怎么设计接口？", field: reply, "clarity": "讲得具体", "heard": "已经作答"})
    assert len(sent) == 1 and out["control"] and not out["answer"] and out["next_action"] == "control"
    assert out["followup_question"] == out["next_step"] == reply and out["decision"]["reply"] == reply


async def test_code_questions_await_an_answer(monkeypatch):
    plan, pace = setup(monkeypatch, "project")
    plan["material"]["scan_id"] = "s1"
    plan["stages"][0]["probe"] = {"probe_id": "p", "symbol": "choose", "path": "pick.py",
                                 "before_code": "if load >= limit: continue", "after_code": "if load > limit: continue"}
    earlier = turn(1, stage_id="project", answer="函数返回空。", followup_question="改动会有什么影响？")
    out, _ = await say((plan, pace), WHICH, {"line": CHANGED, "evidence_ids": ["src"]}, turns=[earlier])
    assert out["control"] and out["followup_question"] == CHANGED
    plan, pace = setup(monkeypatch, "knowledge")
    pace["probes"] = {"pending": {"board_id": "p", "type": "slip"}}
    out, _ = await say((plan, pace), SHOW, {"reply": "这处看不到源码。", "line": ""}, reclaim_of="probe")
    assert out["control"] and out["followup_question"] == "这处看不到源码。"


@pytest.mark.parametrize("said", [ANSWER + "你能给我看一下代码吗？", "出错怎么处理？" + ANSWER,
                                  "我当时考虑过是写死还是放配置里，最后选了配置。", "程序一般先查缓存，但出错还是要回源。",
                                  "先把任务放进队列，再定时扫描。你能给我看一下代码吗？",
                                  "先把任务放进队列，再定时扫描，你能给我看一下代码吗？"])
async def test_real_answers_still_count(monkeypatch, said):
    out, _ = await say(setup(monkeypatch), said, {"basis_quote": "查缓存", "reply": "这里看不到源码。"})
    assert out["answer"] == said and not out.get("control")


@pytest.mark.parametrize("draft", [
    {"line": "你会怎么设计接口？"}, {"line": "你刚才说“已做压测”，一共跑了三轮。"},
    {"reply": "你当时用了Kafka。", "line": ""}, {"line": "代码里写了调用 fake_run()。"}, HTTPException(503, "x"),
])
async def test_unverified_replies_admit_uncertainty(monkeypatch, draft):
    out, sent = await say(setup(monkeypatch), WHICH, draft)
    line = out["followup_question"]
    assert len(sent) == 1 and out["control"] and not out["answer"]
    assert ("拿不准" in line or "看不到" in line) and "接着" in line
    assert not any(x in line for x in ("？", "Kafka", "压测", "fake_run"))


async def test_rejected_facts_leave_the_question_open(monkeypatch):
    asked = checked(monkeypatch, {"premise": "他用过白名单"})
    out, _ = await say(setup(monkeypatch), WHICH, {"reply": "你当时用过白名单。", "line": "", "engine": "openjiuwen"})
    assert asked and out["control"] and "白名单" not in out["followup_question"]
    assert "拿不准" in out["followup_question"] and "接着" in out["followup_question"]


@pytest.mark.parametrize("said", [CHOICE, WHICH, SHOW, "这个阈值一般放在配置里还是写死？", "你是人吗？"])
def test_questions_never_speed_up(said):
    asked = turn(2, answer=said, decision={"answer_signal": "off_target"})
    assert tempo.signal(asked) == 0 and gear(turn(1), asked) == "steady"
    assert tempo.signal(turn(2, answer=ANSWER + "这样对吗？")) == 1
