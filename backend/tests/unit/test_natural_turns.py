"""听着像真人：换环节先接住上一段，追问不背原话，连着反问不给同一句。"""

import asyncio
import re
from types import SimpleNamespace

import pytest

from proofpilot.domain import interview_modules
from proofpilot.domain import live_dialogue as live
from proofpilot.domain.interview_dialogue import _SUBJECTS, _employer_answer, _wrap_questions

HAN = re.compile(r"[一-鿿]")
QUOTES = re.compile("[“”「」『』]")
SAID = "超时的单子我会先按单号查一遍，查到成功就不再重试，漏掉的靠每晚对账补回来。"
PROJECTS = [{"name": "订单助手", "contribution": "我负责订单去重与超时重试。", "stack": "Python", "result": "", "quote": ""}]
OPENINGS = {
    "intro": "请先做个自我介绍吧。", "resume": "在「订单助手」里，你具体负责什么？", "knowledge": "超时以后怎么知道该不该重试？",
    "project": "先看原版，再看改版。消息先发出去了，数据库提交却失败，会怎样？", "design": "流量翻倍，哪里先扛不住？",
    "match": "最近一次和同事意见不一样，是因为什么？", "questions": "我这边先问到这里。你有什么想问我的？",
}
HOSTS = {"intro": "技术面试官", "knowledge": "技术面试官", "project": "技术面试官", "resume": "技术负责人", "design": "技术负责人",
         "match": "招聘经理", "questions": "招聘经理"}


def room(monkeypatch, *stage_ids, language="zh", online=True, spent=9_999, elapsed=None):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=online))
    stages = [{"id": key, "title": interview_modules.TITLES[key], "minutes": 5, "host": HOSTS[key],
               "opening": OPENINGS[key], "project_id": ""} for key in stage_ids]
    plan = {"session_id": "s", "stages": stages, "live": {"kind": "full"}, "interaction_policy": "host-v4",
            "profile": {"role": "后端开发", "company": "", "jd": "负责订单系统", "goal": "", "language": language},
            "material": {"claim": "", "dossier": {"projects": PROJECTS, "jd": "", "company": "", "skills": [], "education": ""}}}
    project = live.interview_catalog.catalog_for(plan, (), "s").projects[0].project_id
    for stage in stages:
        if stage["id"] in {"resume", "design"}:
            stage["project_id"] = project
    return plan, dict(index=0, elapsed=elapsed or min(spent, 290), budget_seconds=300, spent_seconds=spent)


async def answer(setup, said, *replies, rows=(), question="超时以后怎么处理？"):
    """replies依次是模型每次给的话。返回这一轮的结果和每次请求。"""
    plan, pace = setup
    requests, queue = [], list(replies)

    async def generate(purpose, mission, instruction, evidence, **kwargs):
        requests.append({**kwargs, "instruction": instruction, "evidence": evidence})
        reply = queue.pop(0) if queue else {}
        if isinstance(reply, float):
            await asyncio.sleep(reply)
            reply = {}
        offered = [c["action"] for c in kwargs["candidates"]]
        wanted = [reply.get("action"), "observe", "pivot", "ask"]
        action = next((a for a in wanted if a in offered), offered[0])
        return {"line": "漏掉的单子对账时怎么找出来？", "basis_quote": "每晚对账", "evidence_ids": ["reply"], "engine": "test",
                "usage": {"model_calls": 1, "input_tokens": 100, "complete": True}, **reply, "action": action}

    body = SimpleNamespace(answer=said, oral_only=False, correction_of=None, interaction_mode="text")
    out = await live.respond("m", plan, plan["stages"][0], list(rows), question, body, pace, rows[-1] if rows else None, generate)
    return out, requests


def earlier(stage="resume", count=1, **extra):
    return [dict(turn_id=str(i), session_id="s", stage_id=stage, question=f"第{i}问怎么处理？", answer="我按单号去重。",
                 next_action="clarify", decision={"intent": "ask", "wording": "generated"}, **extra) for i in range(count)]


# ---------------------------------------------------------------- 换环节


@pytest.mark.parametrize(("stages", "lead_in"), [
    (("knowledge", "project"), "接下来看一段代码，边看边聊。"),
    (("knowledge", "design"), "我是技术负责人，接下来聊聊方案设计。"),
    (("design", "match"), "我是招聘经理，接下来不聊技术了，想多了解一下你这个人。"),
    (("match", "questions"), ""),
])
async def test_moving_on_picks_up_what_was_said_then_says_what_comes_next(monkeypatch, stages, lead_in):
    bridge = "好，漏掉的单子靠每晚对账补回来，我清楚了。"
    out, _ = await answer(room(monkeypatch, *stages), SAID, {"action": "next", "bridge": bridge, "line": "换到新话题，你和同事会先看哪一块？"})
    assert out["move_to"] == stages[1] and out["lead_in"] == bridge + lead_in
    assert out["followup_question"] == out["next_step"] and out["followup_question"].startswith(out["lead_in"])
    assert "bridge" not in out
    if stages[1] in {"project", "questions"}:
        # 源码原题和反问邀请一字不改，只在前面接话。
        assert out["followup_question"] == out["lead_in"] + OPENINGS[stages[1]]
    else:
        assert out["followup_question"].endswith("换到新话题，你和同事会先看哪一块？")


@pytest.mark.parametrize("bridge", [
    "",
    "你的思路很清晰，对账这块讲得很好。",
    "你用Kafka兜住了重复消息，我清楚了。",
    "你压测过每秒3000单，我清楚了。",
    "对账补单是怎么触发的？",
    "你刚才说“漏掉的靠每晚对账补回来”，我清楚了。",
    "接下来由招聘经理和你聊聊。",
])
async def test_a_pickup_that_praises_invents_or_asks_is_not_spoken(monkeypatch, bridge):
    out, _ = await answer(room(monkeypatch, "knowledge", "questions"), SAID,
                          {"action": "next", "bridge": bridge, "line": "你有什么想问的？"})
    assert out["lead_in"] in live._HEARD[False]


async def test_pickup_keeps_the_part_before_the_announcement(monkeypatch):
    out, _ = await answer(room(monkeypatch, "design", "match"), SAID, {
        "action": "next", "bridge": "好，漏掉的单子靠每晚对账补回来，我清楚了。接下来换个话题。",
        "line": "你好，我是招聘经理。最近一次和同事意见不一样，是因为什么？"})
    # 问好和换题只说一遍。
    assert out["followup_question"] == ("好，漏掉的单子靠每晚对账补回来，我清楚了。我是招聘经理，接下来不聊技术了，想多了解一下你这个人。"
                                        "最近一次和同事意见不一样，是因为什么？")


@pytest.mark.parametrize(("said", "language", "line"), [
    ("这块我不太了解。", "zh", "没关系，这块先放一放。"), ("I'm not sure about that one.", "en", "No problem, we can leave that there."),
])
async def test_not_knowing_is_not_met_with_i_understand(monkeypatch, said, language, line):
    out, _ = await answer(room(monkeypatch, "knowledge", "questions", language=language, elapsed=560), said, {"action": "next", "bridge": ""})
    assert out["lead_in"].strip() == line


async def test_describing_a_system_that_does_not_know_is_not_being_stuck(monkeypatch):
    out, _ = await answer(room(monkeypatch, "knowledge", "questions"), "前端不知道后端成没成功，我就先查单号。", {"action": "next", "bridge": ""})
    assert out["lead_in"] in live._HEARD[False]


async def test_each_move_in_a_session_sounds_different(monkeypatch):
    heard = []
    for moved in range(4):
        out, _ = await answer(room(monkeypatch, "knowledge", "questions"), SAID, {"action": "next", "bridge": ""},
                              rows=earlier("knowledge", moved, move_to="x"))
        heard.append(out["lead_in"])
    assert len(set(heard)) == 4


@pytest.mark.parametrize("bridge", ["好，漏掉的单子靠每晚对账补回来，我清楚了。", "行，漏掉的单子靠每晚对账补回来这块我清楚了。"])
async def test_pickups_written_by_the_model_do_not_all_end_the_same_way(monkeypatch, bridge):
    heard = []
    for moved in range(4):
        out, _ = await answer(room(monkeypatch, "knowledge", "questions"), SAID,
                              {"action": "next", "bridge": bridge}, rows=earlier("knowledge", moved, move_to="x"))
        heard.append(out["lead_in"])
    assert len(set(heard)) == 4 and all("漏掉的单子靠每晚对账补回来" in line for line in heard)
    assert sum("清楚了" in line for line in heard) == 1


@pytest.mark.parametrize(("line", "language", "kept"), [
    ("如果24小时内又用同一个单号下单，你的去重逻辑会怎么处理？", "zh", False),
    ("你当时为什么选择按单号去重？", "zh", False),
    ("订单助手里，你和负责检索的同学有过分歧吗？", "zh", True),
    ("这份工作里，你最看重什么？", "zh", True),
    ("If the same order number comes in twice, how does your check behave?", "en", False),
    ("Tell me about a time you disagreed with a teammate?", "en", True),
])
async def test_after_leaving_the_technical_side_the_first_question_is_about_the_person(monkeypatch, line, language, kept):
    said = SAID if language == "zh" else "I check the order number first."
    out, _ = await answer(room(monkeypatch, "design", "match", language=language), said, {"action": "next", "bridge": "", "line": line})
    assert ("不聊技术了" if language == "zh" else "Let's set the technical side aside.") in out["lead_in"]
    assert out["followup_question"] == out["lead_in"] + (line if kept else OPENINGS["match"])


async def test_offline_move_also_has_a_bridge(monkeypatch):
    out, requests = await answer(room(monkeypatch, "design", "match", online=False), SAID, rows=earlier("design", 4))
    assert not requests and out["move_to"] == "match"
    assert out["followup_question"].startswith(out["lead_in"]) and "我是招聘经理，" in out["lead_in"]
    assert out["followup_question"].endswith(OPENINGS["match"])


async def test_english_move_has_no_chinese(monkeypatch):
    setup = room(monkeypatch, "design", "match", language="en")
    said = "I check the order number first, and whatever slips through is fixed by the nightly reconciliation job."
    out, _ = await answer(setup, said, {"action": "next", "bridge": "Okay, so the nightly job catches whatever slips through.",
                                        "line": "Tell me about a time you disagreed with a teammate?"})
    assert out["followup_question"] == (
        "Okay, so the nightly job catches whatever slips through. I'm the hiring manager. Let's set the technical side aside. "
        "I'd like to get to know you a bit. Tell me about a time you disagreed with a teammate?")
    # 接话写成了中文，或者提到他没说过的东西，都不用。
    for bridge in ("好，我清楚了。", "Okay, so Kafka holds whatever slips through."):
        out, _ = await answer(setup, said, {"action": "next", "bridge": bridge, "line": "What do you enjoy most at work?"})
        assert not HAN.search(out["followup_question"]) and out["lead_in"].split(" I'm ")[0] in live._HEARD[True]


async def test_new_stage_does_not_open_with_a_question_already_asked(monkeypatch):
    rows = earlier("knowledge", 1)
    rows[0]["question"] = "这个项目里你具体负责哪部分代码？"
    out, _ = await answer(room(monkeypatch, "knowledge", "design"), SAID, {"action": "next", "line": "项目里你具体负责哪部分代码？"},
                          rows=rows)
    assert out["followup_question"].endswith(OPENINGS["design"]) and out["decision"]["wording"] == "stage_prompt"


async def test_every_stage_says_what_comes_next():
    for key, opening in OPENINGS.items():
        for english in (False, True):
            stage, following = {"id": "x", "host": "技术面试官"}, {"id": key, "host": HOSTS[key], "opening": opening}
            lead_in, line = interview_modules.hand_over(stage, following, "", english=english)
            assert line == lead_in + opening
            assert bool(lead_in) is (key not in {"intro", "questions"}) and bool(HAN.search(lead_in)) is (bool(lead_in) and not english)


@pytest.mark.parametrize(("said", "reaction"), [("换一题", "好，换一个。"), ("这个我不想回答。", "没关系，这块先放一放。")])
async def test_switching_topics_is_acknowledged_first(monkeypatch, said, reaction):
    out, _ = await answer(room(monkeypatch, "resume", "questions", spent=60), said, {"interaction": "decline", "action": "observe"})
    assert out["control"] and out["followup_question"].startswith(reaction) and len(out["followup_question"]) > len(reaction) + 6


@pytest.mark.parametrize(("said", "language"), [
    ("我把刷题页做成答完自动进下一题。", "zh"), ("用户答错了就换一道题目给他练。", "zh"), ("学生答完一题，就进入下一题。", "zh"),
    ("换个角度看，延迟比吞吐更要紧。", "zh"), ("下一个问题才是延迟，我先解决的是重复扣款。", "zh"),
    ("We publish it to a different topic.", "en"), ("If it fails three times, we move the message to another topic.", "en"),
    ("The retry job reads the order first. If the payment went through, it stops. Otherwise the message goes to another topic. "
     "A nightly job picks those up.", "en"),
])
async def test_an_answer_that_mentions_the_next_one_is_not_thrown_away(monkeypatch, said, language):
    """讲的是产品里换一题、消息进另一个topic，不是要面试官换题。改前不问模型就把整段回答丢了。"""
    setup = room(monkeypatch, "knowledge", "design", "questions", language=language, spent=60)
    line = "那一步失败了，用户会看到什么？" if language == "zh" else "What would the user see if that step failed?"
    out, requests = await answer(setup, said, {"interaction": "answer", "line": line, "basis_quote": said[:8]})
    assert requests and out["answer"] == said and not out.get("control")
    assert not out["followup_question"].startswith((live._SWITCH[0], live._SWITCH[1]))


async def test_answering_first_and_then_asking_to_change_keeps_both(monkeypatch):
    said = "用唯一键去重，冲突了就返回第一次的结果，换一题吧。"
    out, requests = await answer(room(monkeypatch, "resume", "questions", spent=60), said,
                                 {"interaction": "answer", "line": "冲突时第一次的结果存在哪儿？", "basis_quote": "返回第一次的结果"})
    assert len(requests) == 1 and out["answer"] == said and not out.get("control")
    assert out["followup_question"].startswith(live._SWITCH[0])


@pytest.mark.parametrize(("line", "language", "kept"), [
    ("好，故障恢复这块聊得挺透。咱们换个话题，聊聊你另一个项目吧？", "zh", False),
    ("Got it. Shall we talk about your other project?", "en", False),
    ("好，今天先聊到这里。还有什么想补充的吗？", "zh", True),
    ("好，对账这块我清楚了，今天先聊到这里，谢谢你。", "zh", True),
])
async def test_the_last_line_does_not_open_a_new_topic(monkeypatch, line, language, kept):
    """时间到了，旁边已经是“结束并查看复盘”，不能又起一个头。"""
    out, _ = await answer(room(monkeypatch, "resume", language=language), SAID if language == "zh" else "I check the order number first.",
                          {"action": "finish", "line": line})
    assert out["next_action"] == "finish" and (out["followup_question"] == line) is kept
    assert kept or not re.search("[？?]", out["followup_question"]) and bool(HAN.search(out["followup_question"])) is (language == "zh")


# ---------------------------------------------------------------- 追问


async def test_a_rejected_follow_up_is_asked_again_before_the_outline(monkeypatch):
    natural = "要是对账那天晚上任务没跑成，你怎么发现？"
    out, requests = await answer(
        room(monkeypatch, "resume", "questions", spent=60), SAID,
        {"line": "Redis锁过期之后怎么续？"}, {"line": natural, "basis_quote": "每晚对账", "action": "ask"})
    assert out["followup_question"] == natural and out["decision"]["wording"] == "generated"
    assert out["decision"]["reworded"] == "unsupported_premise" and "wording_reason" not in out["decision"]
    first, second = requests
    assert "Redis锁过期之后怎么续" in second["instruction"] and "没说过" in second["instruction"]
    assert [c["action"] for c in second["candidates"]] == ["ask"] and second["answer"] == SAID
    # 多花的调用照实记账。
    assert out["usage"]["model_calls"] == 2 and out["usage"]["input_tokens"] == 200 and out["usage"]["complete"] is True


async def test_second_try_passes_the_same_checks_and_the_outline_does_not_recite(monkeypatch):
    out, requests = await answer(
        room(monkeypatch, "resume", "questions", spent=60), SAID,
        {"line": "Redis锁过期之后怎么续？"}, {"line": "Kafka那边的位点怎么提交？", "action": "ask"})
    assert len(requests) == 2 and out["decision"]["wording"] == "stage_prompt" and "reworded" not in out["decision"]
    asked, basis = out["followup_question"], out["decision"]["basis_quote"]
    assert not QUOTES.search(asked) and basis in SAID and basis not in asked
    assert not re.search("Redis|Kafka", asked)


async def test_a_question_from_an_earlier_stage_is_not_asked_again_with_one_word_changed(monkeypatch):
    rows = earlier("knowledge", 1)
    rows[0]["question"] = "漏掉的单子和失败的单子在代码里是怎么区分出来的？"
    better = "要是对账那天晚上任务没跑成，你怎么发现？"
    out, requests = await answer(room(monkeypatch, "resume", "questions", spent=60), SAID,
                                 {"line": "那漏掉的单子和失败的单子，在代码里怎么区分出来的？"}, {"line": better, "action": "ask"}, rows=rows)
    assert len(requests) == 2 and out["followup_question"] == better and out["decision"]["reworded"] == "repeated_question"


async def test_a_slow_second_try_does_not_keep_anyone_waiting(monkeypatch):
    monkeypatch.setattr(live, "_SECOND_TRY_SECONDS", 0.02)
    out, requests = await answer(room(monkeypatch, "resume", "questions", spent=60), SAID, {"line": "Redis锁过期之后怎么续？"}, 5.0)
    assert len(requests) == 2 and out["decision"]["wording"] == "stage_prompt"
    assert out["usage"]["complete"] is False, "没等到结果的那次用量未知，不能写成完整"


@pytest.mark.parametrize(("said", "reply"), [
    (SAID, {"action": "wait", "line": "你慢慢想。"}),
    (SAID, {"action": "suggest_next", "line": "要切到下一个环节吗？"}),
    ("超时以后稍等两秒再查，查到成功就返回原来的结果。", {"action": "wait", "interaction": "answer", "line": "你慢慢想。"}),
])
async def test_when_only_moving_on_is_open_a_misread_answer_does_not_buy_another_question(monkeypatch, said, reply):
    """时间已到，后端只开放了转场。把模型的误判改成追问，等于后端自己越过了这条线，还多花一次调用。"""
    out, requests = await answer(room(monkeypatch, "resume", "knowledge"), said, reply)
    assert "ask" not in {c["action"] for c in requests[0]["candidates"]}
    assert out["move_to"] == "knowledge" and out["answer"] == said and len(requests) == 1


async def test_a_good_follow_up_costs_one_call(monkeypatch):
    out, requests = await answer(room(monkeypatch, "resume", "questions", spent=60), SAID)
    assert len(requests) == 1 and out["decision"]["wording"] == "generated" and out["usage"]["model_calls"] == 1


async def test_opening_another_topic_needs_no_quote_from_the_last_answer(monkeypatch):
    """聊人的环节允许另起一题。拿“没接着上一句”去拦，模型的问法就全被换成现成的。"""
    line = "平时和同事看法不一样，你通常怎么判断该坚持还是让步？"
    setup = room(monkeypatch, "match", "questions", spent=60)
    out, requests = await answer(setup, SAID, {"action": "topic_a", "line": line, "basis_quote": ""})
    assert len(requests) == 1 and out["followup_question"] == line and out["decision"]["wording"] == "generated"
    assert out["decision"]["topic"] == "conflict" and "basis_quote" not in out["decision"]
    # 编出来的依据不能记成他说过的话。
    out, _ = await answer(setup, SAID, {"action": "topic_a", "line": line, "basis_quote": "我从来不让步"})
    assert out["followup_question"] == line and "basis_quote" not in out["decision"]
    # 这个方向问过了，下一轮可以接着他刚讲的往下追。
    row = {**out, "turn_id": "1", "session_id": "s", "stage_id": "match", "question": "哪类工作最吸引你？"}
    _, requests = await answer(setup, "上次我坚持先压测再上线，拿数据说服了同事。", rows=[row], question=line)
    assert "observe" in [c["action"] for c in requests[0]["candidates"]]


async def test_a_follow_up_filed_as_a_restatement_is_still_asked(monkeypatch):
    """选了“重说题意”，说出来的却是一句好好的追问。话没问题就照用，不为选错的动作多等一次。"""
    setup, line = room(monkeypatch, "resume", "questions", spent=60), "漏掉的单子对账时怎么找出来？"
    out, requests = await answer(setup, SAID, {"action": "rephrase", "line": line})
    assert len(requests) == 1 and out["followup_question"] == line and out["next_action"] == "clarify"
    # 真把题目重说了一遍，还是不能用。
    out, requests = await answer(setup, SAID, {"action": "rephrase", "line": "超时以后，你怎么处理？"}, {"line": line, "action": "ask"})
    assert len(requests) == 2 and out["followup_question"] == line


async def test_words_he_has_been_using_are_not_put_into_his_mouth(monkeypatch):
    """这一答没再提订单，前几轮一直在讲，接着问订单不算安给他。"""
    said = "其实不用额外确认，唯一索引冲突就说明数据早就在库里了。"
    reply = {"line": "那要是两笔订单撞了同一个号，这层兜底还能信吗？", "basis_quote": "唯一索引冲突就说明数据早就在库里了"}
    setup = room(monkeypatch, "resume", "questions", spent=60)
    rows = earlier(count=1)
    rows[0]["answer"] = "客户端每笔订单都带一个请求号。"
    out, requests = await answer(setup, said, reply, rows=rows)
    assert len(requests) == 1 and out["followup_question"] == reply["line"]
    # 他从没提过，还是不能问。
    rows[0]["answer"] = "我先看日志。"
    out, _ = await answer(setup, said, reply, rows=rows)
    assert "订单" not in out["followup_question"]


async def test_everyday_words_do_not_belong_to_another_project(monkeypatch):
    setup = room(monkeypatch, "resume", "questions", spent=60)
    setup[0]["material"]["dossier"]["projects"] = [*PROJECTS, {
        "name": "课程助手", "contribution": "我切了讲义，写了解析规则。", "stack": "Python", "result": "", "quote": ""}]
    line = "漏掉的单子是重新跑一遍，还是另外写了脚本来补？"
    out, requests = await answer(setup, SAID, {"line": line})
    assert len(requests) == 1 and out["followup_question"] == line
    out, _ = await answer(setup, SAID, {"line": "讲义漏掉的部分你怎么补？"}, {"line": "讲义那边怎么补？", "action": "ask"})
    assert "讲义" not in out["followup_question"]


async def test_quotation_marks_are_not_read_out(monkeypatch):
    out, _ = await answer(room(monkeypatch, "resume", "questions", spent=60), SAID, {"line": "Redis锁过期之后怎么续？"},
                          {"line": "“每晚对账”要是漏跑一次，你怎么发现？", "basis_quote": "每晚对账", "action": "ask"})
    assert out["followup_question"] == "每晚对账要是漏跑一次，你怎么发现？"


async def test_outline_after_a_closed_point_reacts_before_asking(monkeypatch):
    out, _ = await answer(room(monkeypatch, "resume", "questions", spent=60), SAID, rows=earlier(count=3))
    assert out["decision"]["wording_reason"] == "closed_point"
    assert out["followup_question"].startswith(live._ASIDE[False]), out["followup_question"]


@pytest.mark.parametrize("said", ["What do you mean?", "Could you rephrase that?", "Sorry, I didn't understand the question."])
async def test_asking_what_an_english_question_means_is_answered_in_english(monkeypatch, said):
    setup = room(monkeypatch, "resume", "knowledge", language="en", spent=40)
    asked = "In your main project, what was the hardest trade-off you had to make yourself?"
    clearer = "I mean a choice you made on your own. What did you give up when you picked it?"
    out, _ = await answer(setup, said, {"action": "rephrase", "interaction": "rephrase", "line": clearer}, question=asked)
    assert out["control"] and out["followup_question"].endswith(clearer)
    # 说成中文，或者搬出他没提过的东西，都换成一句稳妥的英文。
    for line in ("我换个说法，你当时放弃了什么？", "I mean the choice between Kafka and polling. What did you give up?"):
        out, _ = await answer(setup, said, {"action": "rephrase", "interaction": "rephrase", "line": line}, question=asked)
        assert out["control"] and out["followup_question"].endswith("?") and out["followup_question"] != line
        assert not HAN.search(out["followup_question"])


async def test_english_follow_up_is_retried_in_english(monkeypatch):
    setup = room(monkeypatch, "resume", "questions", language="en", spent=60)
    said = "I check the order number first, and whatever slips through is fixed by the nightly reconciliation job."
    question = "How do you handle timeouts?"
    better = "How would you notice if the nightly job never ran?"
    out, requests = await answer(setup, said, {"line": question}, {"line": better, "action": "ask"}, question=question)
    assert out["followup_question"] == better and "请用英语提问" in requests[1]["instruction"]
    out, _ = await answer(setup, said, {"line": question}, {"line": "好的，那你怎么发现？", "action": "ask"}, question=question)
    assert not HAN.search(out["followup_question"]) and out["followup_question"] != question


# ---------------------------------------------------------------- 反问


def employer(question, *, topic="other", quote="", reply="", english=False, past=(), jd="负责异步任务调度。", kind="fact"):
    result = {"next_action": "answer", "intent": "ask_employer", "employer_topic": topic, "employer_kind": kind,
              "employer_quote": quote, "employer_reply": reply, "evidence_ids": ["role"]}
    _employer_answer(result, jd, english, question, past=past)
    plan = {"stages": [{"id": "questions"}], "profile": {"language": "en" if english else "zh"}}
    _wrap_questions(result, plan, {"index": 0, "spent_seconds": 0, "budget_seconds": 600}, list(past))
    return result


@pytest.mark.parametrize("english", [False, True])
@pytest.mark.parametrize("topic", list(_SUBJECTS))
def test_asking_on_and_on_never_gets_the_same_line_back(topic, english):
    past = []
    for _ in range(4):
        result = employer("Anything else?" if english else "还有呢？", topic=topic, english=english, past=past)
        assert result["reply_source"] == "unknown" and bool(HAN.search(result["next_step"])) is not english
        past.append(result)
    replies = [r["next_step"] for r in past]
    assert len(set(replies)) == 4, replies
    # 不只是换个开头，给的问法也不一样。
    assert len({re.split(r"(?<=[。.])", r, maxsplit=1)[1] for r in replies}) == 4, replies


def test_two_engineering_questions_in_a_row_are_answered_separately():
    first = employer("你们上线前怎么做回归？", topic="technical_process")
    second = employer("那出了Bad Case，有没有归因流程？", topic="technical_process", past=[first])
    assert first["next_step"] != second["next_step"]
    assert "归因" not in first["next_step"] and all("不" in r["next_step"] or "没" in r["next_step"] for r in (first, second))


@pytest.mark.parametrize(("reply", "used"), [
    ("Bad Case怎么归因，材料里没提，我不清楚。见面时可以请他们挑最近一条答错的，讲讲最后查到了哪一步。", True),
    ("这个我不清楚。不过我们团队一般都有专门的归因流程。", False),
    ("团队每周会开两次归因会，你可以放心。", False),
    ("这个我不清楚，大概有30条规则，可以问问。", False),
    ("我不清楚。", False),
    ("这个我不清楚，可以问问他们用不用LangSmith做追踪。", False),
    # 让他把自己的问题再去问一遍别人，等于没答。
    ("这点我不清楚。建议面试时直接问技术负责人：出了Bad Case，有没有归因流程？", False),
])
def test_model_reply_is_spoken_only_when_it_admits_and_does_not_vouch(reply, used):
    result = employer("出了Bad Case，有没有归因流程？", topic="retrieval_quality", reply=reply)
    assert (result["next_step"] == reply) is used and result["reply_source"] == "unknown"
    assert "employer_reply" not in result
    # 同一句说过了就换。
    assert employer("那归因流程是谁负责？", topic="retrieval_quality", reply=reply, past=[result])["next_step"] != result["next_step"]


def test_english_reply_does_not_hand_the_question_back():
    ask = "How does the team balance delivery speed and system stability?"
    for reply, used in (("I don't know that one. You could ask the tech lead: how does the team balance delivery speed and system stability?", False),
                        ("I don't know that one. Ask them to walk you through the last release that was held back, and who made the call.", True)):
        assert (employer(ask, topic="service_quality", reply=reply, english=True)["next_step"] == reply) is used


@pytest.mark.parametrize(("english", "opener", "first_half", "second_half"), [
    (False, "这点我不清楚。", "真去面试时，可以请技术负责人讲讲最近一次线上故障，先做了什么。", "可以找一位去年入职的同事聊聊，头一个月都在忙什么。"),
    (True, "I don't know that one.", "Ask the tech lead to walk you through the last outage.", "Find someone who joined last year and ask what filled the first month."),
])
def test_two_replies_do_not_open_with_the_same_words(english, opener, first_half, second_half):
    gap = " " if english else ""
    first = employer("How do you handle outages?" if english else "线上出了问题怎么处理？", reply=opener + gap + first_half, english=english)
    second = employer("What do new people start with?" if english else "新人来了先做什么？", topic="onboarding",
                      reply=opener + gap + second_half, english=english, past=[first])
    assert first["next_step"] == opener + gap + first_half
    assert second["next_step"].endswith(second_half) and opener not in second["next_step"]
    # 问新人做什么，中文先拿招聘信息里的职责回答。
    assert second["reply_source"] == ("unknown" if english else "posting")


def test_english_reply_does_not_suggest_the_same_question_again():
    suggestion = "To get real answers, ask the engineering lead: 'In your last major release, what latency made you change the retrieval strategy?'"
    first = employer("How do you balance accuracy and latency?", topic="service_quality", reply="I don't have specific metrics on that. " + suggestion, english=True)
    second = employer("Which latency percentile matters most?", topic="service_quality", reply="I don't know which one they use. " + suggestion, english=True, past=[first])
    assert suggestion in first["next_step"] and suggestion not in second["next_step"] and second["reply_source"] == "unknown"


def test_the_same_line_of_the_posting_is_not_read_twice():
    jd = "负责异步任务调度，参与值班。"
    first = employer("这个岗位要值班吗？", topic="oncall", quote="参与值班", jd=jd)
    second = employer("值班频率高吗？", topic="oncall", quote="参与值班", jd=jd, past=[first])
    assert first["reply_source"] == "posting" and "参与值班" in first["next_step"]
    assert second["reply_source"] == "unknown" and "参与值班" not in second["next_step"] and "刚才那句" in second["next_step"]


def test_last_reverse_question_leads_into_the_next_stage():
    plan = {"stages": [{"id": "questions", "host": "招聘经理"},
                       {"id": "design", "host": "技术负责人", "opening": OPENINGS["design"]}]}
    result = {**employer("团队多大？", topic="team_size"), "next_action": "answer"}
    _wrap_questions(result, plan, {"index": 0, "spent_seconds": 179, "budget_seconds": 180}, [])
    assert result["move_to"] == "design" and result["next_step"] == result["lead_in"] + OPENINGS["design"]
    assert result["lead_in"].endswith("我是技术负责人，接下来聊聊方案设计。") and "人数" in result["lead_in"]


async def test_company_questions_mid_interview_do_not_get_the_same_line(monkeypatch):
    setup = room(monkeypatch, "resume", "questions", spent=60)
    ask = "想问一下，你们团队平时会做线上的检索效果评测吗？"
    first, _ = await answer(setup, ask, {"interaction": "ask_employer"})
    second, _ = await answer(setup, ask, {"interaction": "ask_employer"}, rows=[{**first, "session_id": "s", "turn_id": "1"}],
                             question=first["question"])
    assert first["control"] and second["control"] and first["followup_question"] != second["followup_question"]
    # 当场答，不再推到后面：材料里没有就直说不知道，再告诉他见面时怎么问，最后回到刚才那题。
    assert "先记着" not in first["followup_question"] and first["decision"]["explain"] == {"kind": "employer", "source": "none"}
    assert first["next_question_id"] == first["question_id"] if first.get("next_question_id") else first["next_action"] == "control"
