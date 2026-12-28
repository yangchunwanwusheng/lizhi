"""面试官开口之前核一遍默认的前提：找不到他说过做过，就换成先问有没有，或者请他设想。模型是替身，例子是编的。"""

import pytest

from proofpilot.domain import premises
from tests.unit.test_guide_turns import ANSWER, ASKED, say, setup

MATERIAL = "订单台：我负责订单提交和超时重试，提交前先查缓存里的单号。"


# ---------------------------------------------------------------- 哪些话要核

@pytest.mark.parametrize("line", [
    "你当时是怎么确认旧单号清干净了的？",
    "你说过重试有上限，那次是怎么发现超了的？",
    "如果中途断电，你当时靠什么记录来判断要不要重发？",
    "有没有遇到因为缓存过期，把好订单拦掉的情况？",
    "直接说你当时配的上限是多少，系统有没有扛住。",
    "日志里能看到这一单最后是成了还是没成。",
])
def test_what_takes_something_for_granted_is_checked(line):
    assert premises.doubtful("先不急。" + line) == [line]


@pytest.mark.parametrize("line", [
    "如果重试以后对方成功了、本地没更新，你会怎么发现？",
    "当时有没有想过换一种做法？",
    "这个上限你压测过吗？",
    "看到两份账对不上，你第一步先查什么？",
    "好，订单重试这块，我清楚了。",
    "一般先看失败能不能恢复，能恢复才重试。",
])
def test_plain_questions_and_explanations_are_not(line):
    assert premises.doubtful(line) == []


# ---------------------------------------------------------------- 原文算不算数

IF = "如果对方一直没响应，你会怎么处理？"
DID = "你们的重试是怎么做的？"


@pytest.mark.parametrize(("quote", "question", "answer", "stands"), [
    ("超过三次就转人工", DID, "超过三次就转人工，当时定的是三次。", True),
    ("我会先查一遍单号", IF, "我会先查一遍单号，查不到再重发。", False),
    ("我会先查一遍单号", DID, "重发之前我会先查一遍单号，查到就停。", True),
    ("把中间结果存一份", IF, "可以把中间结果存一份，断了再接着来。", False),
    ("之前碰上过一回", IF, "这个之前碰上过一回，后来是手工补的。", True),
    ("加一个对账任务", "通常会加一个对账任务，每晚跑一遍。你觉得放哪儿合适？", "加一个对账任务，放在凌晨吧。", False),
    ("每晚都会对一次账", DID, "超过三次就转人工。", False),
    ("", DID, "超过三次就转人工。", False),
])
def test_a_plan_or_an_echo_is_not_something_he_did(quote, question, answer, stands):
    assert premises.proves(quote, [(question, answer)], MATERIAL) is stands


def test_material_counts_and_so_does_a_quote_with_a_gap():
    assert premises.proves("提交前先查缓存里的单号", [], MATERIAL)
    assert premises.proves("超过三次……转人工", [(DID, "超过三次还不行的，就转人工。")], "")
    assert not premises.proves("超过五次……转人工", [(DID, "超过三次还不行的，就转人工。")], "")


def test_what_he_only_planned_can_still_be_asked_about_as_his_words():
    said = [(IF, "我打算先把请求放进队列。")]
    assert premises.proves("我打算先把请求放进队列", said, "", "你刚才说打算放进队列，放多久算太久？")
    assert not premises.proves("我打算先把请求放进队列", said, "", "你当时放进队列以后是怎么限长的？")


def test_the_model_is_told_which_questions_were_supposed():
    text = premises.transcript([(IF, "我会先查单号。"), (DID, "超过三次转人工。")])
    assert text.index("问（假设）") < text.index("问：") and "我会先查单号" in text
    assert "第0答" not in premises.transcript([(DID, f"第{n}答" + "长" * 700) for n in range(12)])


# ---------------------------------------------------------------- 换成什么

LINE = "你当时是怎么确认旧单号清干净了的？"


@pytest.mark.parametrize(("ask", "kept"), [
    ("旧单号有没有清过？清过的话，怎么确认清干净了？", True),
    ("如果要确认旧单号清干净了，你会怎么查？", True),
    ("你当时是怎么确认旧单号清干净了的？", False),  # 原样写回来
    ("当时怎么确认旧单号都清了？", False),  # 换了几个字，还是认定他做过
    ("如果要清旧单号，你是怎么确认清干净的？", False),
    ("清旧单号。", False),
    ("", False),
])
def test_the_new_wording_must_not_assume_it_again(ask, kept):
    better = premises.rephrased(LINE, ask, "他确认过旧单号清干净了", MATERIAL)
    assert better == (ask if kept else "你有没有确认过旧单号清干净了？")


@pytest.mark.parametrize(("premise", "asked"), [
    ("他人工复核了账目", "你有没有人工复核过账目？"),
    ("他和其他人商量过上限", "你有没有和其他人商量过上限？"),
    ("对方接受了这个上限。", "对方接受了这个上限吗？"),
])
def test_it_is_said_to_him_not_about_him(premise, asked):
    assert premises.rephrased(LINE, "", premise) == asked


# ---------------------------------------------------------------- 一轮里怎么用

def checked(monkeypatch, *found):
    asked = []

    async def check(material, said, speech, lines):
        asked.append({"material": material, "said": said, "speech": speech, "lines": lines})
        return [{"line": lines[0], "quote": "", "ask": "", **f} for f in found] if found != (None,) else None

    monkeypatch.setattr(premises, "check", check)
    return asked


BLAMED = "缓存里的单号过期以后，你当时是怎么补回来的？"
HEARD = {"line": BLAMED, "basis_quote": "先查缓存里的单号", "engine": "openjiuwen"}


async def test_a_question_built_on_nothing_is_asked_another_way(monkeypatch):
    asked = checked(monkeypatch, {"premise": "他补回过过期的单号", "ask": "单号过期这种情况，你当时遇到过吗？"})
    out, _ = await say(setup(monkeypatch), ANSWER, HEARD)
    assert out["followup_question"] == out["next_step"] == "单号过期这种情况，你当时遇到过吗？"
    assert out["decision"]["held_back"][-1] == {"line": BLAMED, "reason": "unproven_premise", "premise": "他补回过过期的单号"}
    assert asked[0]["said"][-1] == (ASKED, ANSWER) and "我负责订单提交" in asked[0]["material"]


@pytest.mark.parametrize("found", [{"premise": "他查过缓存", "quote": "先查缓存里的单号"}, {"premise": ""}, None,
    {"premise": "他想把单号补回来"}])
async def test_what_he_said_or_an_unfinished_check_leaves_it_alone(monkeypatch, found):
    checked(monkeypatch, found)
    out, _ = await say(setup(monkeypatch), ANSWER, HEARD)
    assert out["followup_question"] == BLAMED and "held_back" not in out["decision"]


async def test_order_does_not_imply_experience(monkeypatch):
    checked(monkeypatch, None)
    line = "你刚才讲到入库之前会先去核对一遍单号，那如果单号不同，你会怎么处理？"
    for answer, kept in (("我入库前先核对单号。", True), ("我没核对过单号。", False), ("我只负责展示。", False)):
        out = {"followup_question": line, "decision": {}}
        await premises.settle(out, [(ASKED, answer)], "")
        assert (out["followup_question"] == line) is kept


async def test_an_echo_is_not_evidence(monkeypatch):
    checked(monkeypatch, {"premise": "他补过单号", "ask": BLAMED})
    out, _ = await say(setup(monkeypatch), ANSWER, HEARD)
    assert out["followup_question"] == "你有没有补过单号？"
    assert out["decision"]["held_back"][-1]["line"] == BLAMED


async def test_what_he_was_only_thinking_aloud_does_not_count_as_material(monkeypatch):
    """这一轮的回答也会随材料一起交给面试官，不能因此就当成材料里写着的。"""
    said = "查单号这一步能挡住一部分。剩下的，可能得先用脚本清一遍旧单号？"
    asked = checked(monkeypatch, {"premise": "他用脚本清过旧单号", "quote": "先用脚本清一遍旧单号", "ask": ""})
    out, sent = await say(setup(monkeypatch), said, {"line": "你当时清旧单号的那个脚本，最先处理掉的是哪一类？", "basis_quote": "先用脚本清一遍旧单号", "engine": "openjiuwen"})
    assert any(said in e["excerpt"] for e in sent[0]["evidence"]) and said not in asked[0]["material"]
    assert out["followup_question"] == "你有没有用脚本清过旧单号？"


async def test_nothing_is_checked_when_nothing_is_assumed(monkeypatch):
    asked = checked(monkeypatch)
    out, _ = await say(setup(monkeypatch), ANSWER, {**HEARD, "line": "如果缓存整个挂了，你会怎么兜底？"})
    assert not asked and "缓存整个挂了" in out["followup_question"]
    await say(setup(monkeypatch, language="en"), "I check the cache first.", {**HEARD, "line": "How did you do that back then?"})
    assert not asked


def test_a_passing_remark_is_simply_dropped():
    out = {"followup_question": "日志里能看到这一单成没成。要是没成，你会先做什么？", "next_step": "", "decision": {"reply": "日志里能看到这一单成没成。"}}
    premises._swap(out, "日志里能看到这一单成没成。", "")
    assert out["followup_question"] == "要是没成，你会先做什么？" and out["decision"]["reply"] == ""


async def test_without_the_service_nothing_is_asked():
    assert await premises.check(MATERIAL, [(DID, ANSWER)], BLAMED, [BLAMED]) is None
