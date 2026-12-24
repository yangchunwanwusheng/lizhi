"""照着又一场真实模型试用面试写的回归：问原理要先答，问够了也要先答，换方向那句没说好就再说一句，模型没答成格式也能接着面。模型是替身。"""

import pytest
from fastapi import HTTPException

from proofpilot.domain import guide, interview_probes, turn_rules
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain import live_dialogue as live
from tests.unit.test_guide_turns import ANSWER, ASKED, say, setup

RERANK = "重排就是把问题和每段原文拼在一起，再打一次分，按分数重新排。"


def told(n, answer="提交前先查缓存里的单号，查到就返回上次的结果。", **decision):
    return {"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": ASKED if n == 1 else f"第{n}问，缓存里的单号什么时候清？",
            "question_id": "opening:resume" if n == 1 else f"q{n}", "answer": answer, "followup_question": f"第{n + 1}问，缓存里的单号什么时候清？",
            "next_action": "clarify", "decision": {"intent": "ask", "clarity": "clear", **decision}}


@pytest.mark.parametrize("text", [
    "重排模型是怎么个原理？这块我是直接调的接口。", "重排是什么原理？我只会调接口。", "重排模型是怎么工作的？", "交叉编码器跟向量检索有啥区别？",
    "这块我是直接调接口的，它里面是怎么算分的？", "为什么要重排？", "乐观锁和悲观锁有什么不一样？", "How does reranking work?"])
def test_asking_how_something_works_is_a_question(text):
    assert guide.read(text, ASKED).asks == "term"


@pytest.mark.parametrize("text", [
    "乐观锁和悲观锁有什么区别呢，乐观锁是先不加锁，更新时比版本号。", "为什么要重排？因为向量召回的前几段常常不准。", "我先看了重排是怎么工作的，再决定取前5段。",
    "重点是两次结果有什么不一样。", "我们的服务是怎么实现的我讲一下，先收消息再入库。", "幂等是怎么做到的，靠唯一键。", "支付超时以后，怎么保证不重复扣款"])
def test_a_question_he_answers_himself_is_still_his_answer(text):
    heard = guide.read(text, ASKED)
    assert not heard.asks and heard.said


async def test_he_gets_the_explanation_even_when_the_point_is_used_up(monkeypatch):
    """问够了要换考点的那一轮，他问的话也得先答，不能一句不回就进下一段。"""
    said = "重排模型是怎么个原理？这块我是直接调的接口。"
    out, sent = await say(setup(monkeypatch), said, {"reply": RERANK, "line": "换个话题，报表调度失败了怎么补？"},
                          turns=[told(1), told(2), told(3)], question="第4问，缓存里的单号什么时候清？")
    assert sent[0]["aside"] == "重排模型是怎么个原理"
    assert out["followup_question"].startswith(RERANK) and out["answer"] == said and out["decision"]["explain"]["kind"] == "term"


@pytest.mark.parametrize("clarity", ["几乎没说", "只说了大概"])
async def test_a_question_the_rules_cannot_read_is_left_to_the_interviewer(monkeypatch, clarity):
    """整段只有一句问话，听成哪一类由面试官定。回了他，不算一次作答。"""
    out, sent = await say(setup(monkeypatch), "那第二遍排序图个啥？", {"reply": RERANK, "line": "放到你这儿，先排哪几段？", "clarity": clarity},
                          turns=[told(1), told(2), told(3)], question="第4问，缓存里的单号什么时候清？")
    assert sent[0]["listen"] and sent[0]["awaiting"] == ["做法"]
    assert out["followup_question"].startswith(RERANK) and out["control"] and not out["answer"]


@pytest.mark.parametrize("said", ["那个排第二遍的东西到底干嘛用的？", "重排是用来做什么的呀？"])
async def test_asking_what_something_is_for_is_answered_first(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said, {"reply": RERANK, "line": ""}, turns=[told(1)], question="第2问，缓存里的单号什么时候清？")
    assert sent[0]["awaiting"] == ["词义"] and out["followup_question"].startswith(RERANK)
    assert out["control"] and not out["answer"] and out["decision"]["explain"]["kind"] == "term"


# ---------------------------------------------------------------- 他说往下走


@pytest.mark.parametrize("text", ["这部分差不多了，我们进入下一部分吧。", "进入下一部分吧。", "这块差不多了，下一个环节吧。", "可以进入下一个环节了吗？", "我们往下走吧。",
                                  "这题我答完了，进下一部分。", "先到这儿吧，进入下一段。", "这块差不多了，往下聊吧。", "那我们往下聊吧", "咱们继续下一个阶段吧", "我想进入下一环节。", "Let's move on to the next part."])
async def test_he_says_move_on_and_the_interviewer_does(monkeypatch, text):
    """明说要往下走，不能只换一道题，也不能把这句记成作答。"""
    out, sent = await say(setup(monkeypatch), text)
    assert not sent and out["move_to"] == "questions" and out["control"] and not out["answer"]
    assert out["followup_question"].endswith("你有什么想问我的？")


@pytest.mark.parametrize("text", ["然后进入下一部分处理，把结果写库。", "数据处理完就进入下一阶段的审核。", "下一步我会先查日志。", "往下走，次数变成2，再判断一次。",
                                  "往下聊得久了，模型会忘掉前面说的。"])
def test_a_program_moving_on_is_not_a_request(text):
    assert not turn_rules.wants_next_stage(text) and not turn_rules.trailing_next_stage(text)


async def test_an_answer_that_ends_with_move_on_is_kept(monkeypatch):
    said = ANSWER + "这块差不多了，我们进入下一部分吧。"
    out, _ = await say(setup(monkeypatch), said, {"line": "缓存过期了怎么办？"})
    assert out["answer"] == said and out["move_to"] == "questions" and not out.get("control")


async def test_a_hands_on_part_is_still_offered_first(monkeypatch):
    ctx = setup(monkeypatch)
    ctx[0]["stages"][1].update(id="code", title="编程", task_summary="补全一个函数")
    out, _ = await say(ctx, "进入下一部分吧。", {"action": "suggest_next", "line": ""})
    assert not out.get("move_to") or out["next_action"] == "challenge"


# ---------------------------------------------------------------- 提示后再答出来的


@pytest.mark.parametrize("text", ["这个我没想清楚，能给点提示吗？", "没想明白，给个提示吧。", "这块还没理清，能不能提示一下？", "我没太想好，给点思路。"])
async def test_not_having_thought_it_through_is_not_an_answer(monkeypatch, text):
    out, _ = await say(setup(monkeypatch), text, {"heard": "作答后又问", "reply": "", "line": "先看第二次点击那一下，后端收到了什么？"})
    assert out["control"] and not out["answer"] and out["decision"]["help"]["level"] == 1


def test_an_answer_after_a_hint_counts_as_helped_even_when_the_hint_came_with_half_an_answer():
    """答了半截开口要提示，那一轮留作回答、题号往下走。后面顺着提示答出来的，照样是提示后答出。"""
    half = told(1, "先查单号，查到就返回。后面怎么办没想好，给点提示。", clarity="half", help={"level": 1, "asked": True})
    half["next_question_id"] = "t1"
    standing = guide.standing([half], "s", "resume")
    assert standing.origin["question_id"] == "opening:resume"
    assert guide.given([half], "s", standing.asked_id) == 1 and guide.given([half], "s", "t1") == 1
    assert guide.given([half], "s", "another") == 0


# ---------------------------------------------------------------- 他问自己面得怎么样

GOOD = "先把每个工具写清楚能干什么、要什么参数、什么时候别用，再按类别只给它两三个选。"
FULL = "先在切块的时候把总段数写进每段的元数据里，查的时候拿命中的段数去对，少了就说明没拿全。"
UNFAIR = "讲得清楚的是“先把每个工具写清楚能干什么”，这一步说透了。要补的是“把总段数写进每段的元数据里”，这里只说了存，没提拿命中的段数去对账。"


async def performance(monkeypatch, weak, reply, verdict=None):
    monkeypatch.setattr(dialogue, "get_settings", lambda: type("S", (), {"jiuwen_configured": True})())
    sent = []

    async def judge(rules, facts, answer, *, short=False):
        assert short and answer == weak["answer"]
        return verdict and {"verdict": verdict, "quote": answer[:8]}

    async def generate(purpose, mission, instruction, evidence, **kwargs):
        sent.append({"instruction": instruction, "ids": [e["id"] for e in evidence]})
        return {"action": "explain", "reply": reply, "line": "", "evidence_ids": ["h1"], "engine": "openjiuwen", "workflow_trace": [], "usage": {}}

    monkeypatch.setattr(interview_probes, "judge", judge)
    good = {"turn_id": "g", "session_id": "s", "stage_id": "design", "question": "它怎么知道该调用哪个工具？", "answer": GOOD, "decision": {"clarity": "clear"}}
    body = type("B", (), {"answer": "我今天表现怎么样，哪里最该补？", "interaction_mode": "text"})()
    out = await dialogue._own_performance(generate, "m", {"session_id": "s"}, [good, weak], "还有什么想问的？", body, False)
    return out["next_step"], sent


def weakest(answer, clarity, **extra):
    return {"turn_id": "w", "session_id": "s", "stage_id": "design", "question": "你拿什么判断它是不完整的？", "answer": answer, "decision": {"clarity": clarity}, **extra}


async def test_an_answer_given_after_a_hint_is_not_said_to_be_missing_something(monkeypatch):
    """他明明说了“拿命中的段数去对”，面试官却说他没提。听了提示才说出来的，照实说这一点就够了。"""
    line, sent = await performance(monkeypatch, weakest(FULL, "clear", assisted={"level": 3}), UNFAIR)
    assert sent[0]["ids"] == ["reply", "h1"] and "要补的" not in sent[0]["instruction"], "不再请模型给说全了的话挑毛病"
    assert "没提" not in line and "只说了" not in line and "提示以后你才说出来的" in line and "先把每个工具写清楚能干什么" in line


@pytest.mark.parametrize(("verdict", "kept"), [("short", True), ("wrong", True), ("right", False), ("unclear", False), (None, False)])
async def test_what_is_missing_needs_a_second_look(monkeypatch, verdict, kept):
    line, _ = await performance(monkeypatch, weakest(FULL, "half"), UNFAIR, verdict)
    assert ("没提拿命中的段数去对账" in line) is kept
    assert line.endswith("完整的在复盘里。还有别的想问吗？") and "讲得清楚的是" in line


async def test_a_question_he_could_not_answer_is_named(monkeypatch):
    line, _ = await performance(monkeypatch, weakest("这个我真不知道。", "stuck"), UNFAIR)
    assert "你拿什么判断它是不完整的？" in line and "没说上来" in line and "没提" not in line


async def test_a_change_of_direction_that_cannot_be_said_is_tried_once_more(monkeypatch):
    """它想换个方向，那句话却没有根据。先请它就着他刚讲的再问一句，不直接拿一道不相干的提纲题顶上。"""
    ctx = setup(monkeypatch, "knowledge")
    out, sent = await say(ctx, ANSWER, {"action": "pivot", "line": "你们用Kafka做削峰的时候，积压了怎么处理？", "basis_quote": "用Kafka做削峰"},
                          {"line": "缓存里的单号过期以后，同一单又来了会怎样？", "basis_quote": "先查缓存里的单号"})
    assert len(sent) == 2 and out["followup_question"].endswith("缓存里的单号过期以后，同一单又来了会怎样？")
    assert out["decision"]["wording"] == "generated" and out["decision"]["held_back"][0]["line"].startswith("你们用Kafka")


@pytest.mark.parametrize(("failures", "wording"), [(1, "generated"), (2, "stage_prompt")])
async def test_a_reply_in_the_wrong_shape_does_not_stop_the_interview(monkeypatch, failures, wording):
    """先请它就着这段话再问一句，还是不行才用准备好的问法。话都留着，不用他重发。"""
    broken = [HTTPException(502, "工作流未完成，请稍后重试。")] * failures
    out, sent = await say(setup(monkeypatch), ANSWER, *broken)
    assert len(sent) == 2 and out["answer"] == ANSWER and out["next_action"] == "clarify" and out["followup_question"].endswith("？")
    assert out["decision"]["wording"] == wording


@pytest.mark.parametrize("status", [429, 503, 504])
async def test_a_service_that_is_down_is_said_plainly(monkeypatch, status):
    with pytest.raises(HTTPException) as failure:
        await say(setup(monkeypatch), ANSWER, HTTPException(status, "面试服务繁忙，请稍后重试。"))
    assert failure.value.status_code == status


async def test_asking_whether_he_is_right_survives_a_reply_in_the_wrong_shape(monkeypatch):
    """第二次判断还在路上时主回复失败了，不能连带把整轮弄丢。"""
    out, _ = await say(setup(monkeypatch), "更新时带上版本号就行，影响行数是0就重试。这样说对吗？", HTTPException(502, "回复未通过证据核对，请稍后重试。"))
    assert out["answer"].startswith("更新时带上版本号") and out["followup_question"].startswith(guide.UNSURE["check"][False])


def test_a_newly_named_project_opens_with_one_thing(monkeypatch):
    plan, _ = setup(monkeypatch)
    entry = live.interview_catalog.catalog_for(plan, (), "s").projects[0]
    long = entry.__class__(**{**{k: getattr(entry, k) for k in entry.__dataclass_fields__},
                              "contribution": "我负责检索和引用：合同按条款切块，关键词加向量混合检索，重排后取前5段。"}) if hasattr(entry, "__dataclass_fields__") \
        else entry.model_copy(update={"contribution": "我负责检索和引用：合同按条款切块，关键词加向量混合检索，重排后取前5段。"})
    line = turn_rules.project_opening(long, "能不能聊聊检索那块")
    assert line.count("，") <= 2 and "这件事当时是怎么做的？" in line and "合同按条款切块，关键词" not in line
