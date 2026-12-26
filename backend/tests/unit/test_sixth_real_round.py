"""照着六位模拟候选人这一轮说过的原话写的回归：提示没接住先回他再带一步，列了两种得说是哪一种，没提过的事不当成发生过。模型是替身。"""

import pytest

from proofpilot.domain import guide, interview_control, turn_rules
from proofpilot.domain import live_dialogue as live
from tests.unit.test_guide_turns import ANSWER, ASKED, hinted, late, say, setup

PENDING = "请求一直转圈，你主要看哪一列来判断是网络不通还是服务端慢？"
WHICH_COLUMN = "呃……耗时？是指那个Time列吗？还是说……您指的“看耗时”是看具体哪个数字呀？我平时主要扫一眼有没有红色的报错，不太确定具体要盯着哪一列的数值看……"
NARROWED = "Status也没出来，说明请求还没结束。这时候得看耗时。这时候你盯着哪一列看？"


def asked_with_hint(level, line=NARROWED, **extra):
    """答了半截要提示，提示已经给到第几级。"""
    return {**hinted(level, line, question=PENDING), "control": False, "answer": "是看Time吗？能不能给点提示？", "turn_id": f"h{level}",
            "next_question_id": f"q{level}", "decision": {"intent": "ask", "clarity": "half", "help": {"level": level, "asked": True}}, **extra}


# ---------------------------------------------------------------- 提示给了，他还没接上


async def test_he_is_answered_and_led_one_step_further_before_any_new_question(monkeypatch):
    """刚说完看耗时，他问是不是Time那一列，自己也没底。先告诉他是，再往前带一步，不能转头问别的。"""
    out, sent = await say(setup(monkeypatch), WHICH_COLUMN, {
        "reply": "对，就是Time那一列。它的数字一直在涨，说明请求发出去了，还没等到回应。", "line": "那这时候更像是网络不通，还是服务端慢？"},
        turns=[asked_with_hint(1)], question=NARROWED, )
    assert sent[0]["actions"] == ["hint"] and "是指那个Time列吗？还是说" in sent[0]["instruction"] and "不换题" in sent[0]["instruction"]
    assert out["followup_question"].startswith("对，就是Time那一列。") and out["decision"]["help"]["level"] == 2


@pytest.mark.parametrize(("said", "kept"), [
    ("嗯……盯着CPU数值变化。是指看它是不是降到了零，还是说看它有没有在某个高水位一直波动？我不太确定哈，具体是关注哪个特征来判断它是不是假死？", False),
    ("呃，那个……您说的“答对”，具体是指什么？因为之前微调的是问答，生成的句子很难跟标准答案完全一个字不差。是看语义相似度，还是说只要关键词对了就算？这个判定标准我没太搞明白。", True),
])
async def test_only_what_he_really_said_is_kept_as_an_answer(monkeypatch, said, kept):
    asked = "心跳检测是机制，不是直接看到的指标。这时候你会盯着CPU的哪个数值变化？"
    out, _ = await say(setup(monkeypatch), said, {"reply": "两种都可能：降到零多半是在等，一直很高多半是在空转。", "line": "先看到哪一种，你会怀疑它卡住了？"},
                       turns=[asked_with_hint(1, asked)], question=asked)
    assert bool(out["answer"]) is kept and bool(out.get("control")) is not kept and out["decision"]["help"]["level"] == 2


async def test_making_sure_of_the_question_without_being_lost_is_only_answered(monkeypatch):
    """他只是确认问的是哪一种，没说自己不会：说清楚就行，不多给提示。"""
    said = "您问的重复扣款，是指用户点了两次，还是说我们自己重试了一次？"
    out, _ = await say(setup(monkeypatch), said, {"reply": "我问的是我们自己重试的那一次。", "line": ""}, turns=[hinted(1)], question=ASKED)
    assert out["decision"]["explain"]["kind"] == "which" and "help" not in out["decision"]


@pytest.mark.parametrize(("action", "looks"), [("explain", 0), ("hint", 1)])
async def test_a_second_opinion_is_asked_only_where_he_guessed(monkeypatch, action, looks):
    """只是答疑的，没有对错可判，不多花一次判断。"""
    seen = []

    async def look(*args):
        seen.append(args)
        return {"verdict": "right", "quote": "", "because": ""}

    monkeypatch.setattr(live, "_second_look", look)
    said = {"explain": "您问的是指Time那一列，还是说Size那一列？这个我不太确定。", "hint": "是看Time吗？这个我不太确定，能不能给点提示？"}[action]
    out, sent = await say(setup(monkeypatch), said, {"reply": "我问的是Time那一列。", "line": "它一直在涨，你会怎么想？"}, question=PENDING)
    assert sent[0]["actions"] == [action] and len(seen) == looks


@pytest.mark.parametrize(("line", "spoken"), [
    ("这时候最先要核对的是什么？", "这时候你第一步会做什么？"), ("拿到一页内容时，最先要确认什么？", "拿到一页内容时，你第一步会做什么？"),
    ("面对提问和查询两种请求，你先保哪一个？", "面对提问和查询两种请求，你先保哪一个？"), ("你靠什么数据来判断它变慢了？", "你靠什么数据来判断它变慢了？"),
])
def test_after_a_hint_he_is_asked_what_he_would_do_not_to_guess_a_word(line, spoken):
    assert turn_rules.as_tried(line) == spoken and not guide.wants_a_name(spoken)


@pytest.mark.parametrize("line", ["这时候你盯着哪一列看？", "这时候你会去查哪个具体指标？", "除了看日志，你还会去查什么记录来定位？", "你会重点对比哪两部分的时间？"])
async def test_a_hint_never_ends_on_a_name_he_has_to_recall(monkeypatch, line):
    clue = "Time是对的，它一直在涨，说明还没等到回应。"
    out, _ = await say(setup(monkeypatch), "是看Time吗？这个我不太确定，能不能给点提示？", {"reply": clue, "line": line}, question=PENDING)
    assert out["followup_question"] == clue + guide.NUDGE[guide.NARROW][0][0]
    # 同一场再用到，换一句说。
    again, _ = await say(setup(monkeypatch), "还是不太确定，再给点提示吧。", {"reply": "它要是到了三十秒还在涨，多半是服务端没处理完。", "line": line},
                         turns=[{**asked_with_hint(1, out["followup_question"])}], question=out["followup_question"])
    assert again["followup_question"].endswith(guide.NUDGE[guide.EXAMPLE][0][0]) and guide.nudge(guide.NARROW, [out["followup_question"]]) != guide.NUDGE[guide.NARROW][0][0]


@pytest.mark.parametrize(("text", "lost"), [
    ("所以这一步我就有点卡住了，不知道接下来该咋弄。", True), ("如果它卡住了没报错，可能log里也没什么新内容？这个我不太确定哈，感觉光看log可能看不出具体卡在代码的哪一行……", True),
    ("一致性大概是八成左右，除了这个位置偏差，其他的……我不太确定哈，当时没做更复杂的统计检验。", False), ("后端就返回一个错误的状态码，让用户自己再点一次生成。", False),
])
def test_ending_on_not_knowing_what_to_do_next(text, lost):
    assert bool(guide.ends_lost(text)) is lost


STRANDED = "如果只有等级，那好像就没办法直接对应到具体的缺陷类型了。我可能得去看看那个手写的批注，因为表格里信息不全嘛。是不是得有个对照表之类的？但我手头没这个信息，所以这一步我就有点卡住了，不知道接下来该咋弄。"
TABLE = "先请质检员列一张等级和缺陷的对照表，照着表查。"


async def test_time_is_up_but_the_step_he_is_stuck_on_is_told(monkeypatch):
    out, sent = await say(late(monkeypatch, elapsed=560), STRANDED, {"action": "next", "reply": TABLE, "asks": "做法", "line": ""})
    assert "这个环节的时间也到了" in sent[0]["instruction"] and "最关键的一步直接告诉他" in sent[0]["instruction"]
    assert out["move_to"] and out["followup_question"].startswith(TABLE) and "记下了" not in out["followup_question"]


async def test_with_time_left_he_gets_one_more_round_on_it(monkeypatch):
    out, sent = await say(late(monkeypatch), STRANDED, {"reply": TABLE, "line": "放到你这儿，你先请谁来填这张表？"})
    assert sent[0]["actions"] == ["hint"] and "move_to" not in out and out["followup_question"].startswith(TABLE)
    assert out["answer"] == STRANDED and out["decision"]["help"] == {"level": 3, "asked": False, "last": True}


async def test_time_is_up_and_he_still_asks_which_one(monkeypatch):
    """要提示的同时还在问是不是这个意思：换环节之前，先说准是哪一个，再把关键的一步告诉他。"""
    said = "我当时就是直接看说明书里的步骤列表。你是说要把答案跟原文的步骤顺序去对照吗？还是说有什么别的参照物？这块我确实没想过太深，能再给点提示吗？"
    out, sent = await say(late(monkeypatch, elapsed=560), said, {"reply": "对，就是跟原文的步骤顺序对。顺序对不上，多半是抽取时串了行。", "line": ""})
    assert "你是说要把答案跟原文的步骤顺序去对照吗？" in sent[0]["instruction"]
    assert out["move_to"] and out["followup_question"].startswith("对，就是跟原文的步骤顺序对。")


async def test_with_no_time_left_he_hears_the_point_itself(monkeypatch):
    """说完“我问的是验证那一半”就换环节，他问了等于没问。"""
    said = "先按单号减掉重复的。您是想听怎么减，还是更关注减完以后怎么验证？"
    out, sent = await say(late(monkeypatch, elapsed=560), said, {"action": "next", "asks": "题意", "reply": "减完再抽二十单，和原始流水对一遍金额。", "line": ""})
    assert "没时间再听他讲" in sent[0]["instruction"]
    assert out["move_to"] and out["followup_question"].startswith("减完再抽二十单，和原始流水对一遍金额。")


# ---------------------------------------------------------------- 他列了两种，问是哪一种


@pytest.mark.parametrize(("reply", "asking", "open_"), [
    ("我问的是具体写法。", "您更看重哪方面的写法？是那种强硬的格式限定，还是说在指令里给个JSON示例会更有效？", True),
    ("看临界点，就是开始排队、还没挂掉的那个状态。", "您是想听怎么划定这个时间窗口呢？还是说更关注怎么判断需要限流的那个临界点呀？", False),
    ("都可以，挑你最想说的讲就行。", "是像评测集设计这种，还是更偏向于说整体的职业发展匹配度呀？", False),
    ("我问的是跟原文对照。", "你是说要把答案跟原文的步骤顺序去对照吗？还是说有什么别的参照物？", False),
])
def test_naming_none_of_his_options_is_not_an_answer(reply, asking, open_):
    assert guide.left_open(reply, asking) is open_


async def test_when_neither_is_picked_he_is_told_both_will_do(monkeypatch):
    said = "这个方向我大概知道是要约束输出。您这边一般更看重哪方面的写法？是强硬的格式限定，还是在指令里给个JSON示例？"
    out, _ = await say(setup(monkeypatch), said, {"asks": "题意", "reply": "我问的是具体写法。", "line": "你先说你会怎么写这个提示词？", "clarity": "只说了大概"})
    assert out["followup_question"].startswith(guide.UNSURE["which"][0])


async def test_a_bare_yes_does_not_answer_this_or_that(monkeypatch):
    async def second(*_):
        return {"verdict": "right"}

    monkeypatch.setattr(live, "_second_look", second)
    said = "把耗时的活挪到后台去做。具体怎么挪，是用多线程吗？还是说有个专门的进程去跑？"
    out, _ = await say(setup(monkeypatch), said, {"asks": "对不对", "reply": "对。", "line": "用户怎么知道它跑完了？", "basis_quote": "挪到后台去做"})
    assert out["followup_question"].startswith(guide.BOTH_WORK[0])


@pytest.mark.parametrize(("said", "waiting"), [
    ("更新时带上版本号就行。不过具体到数据库，是不是还得加个行锁什么的，防止……我有点不确定这样够不够严谨。", True), ("就是加个索引，不知道对不对。", True),
    ("我不太确定这样是不是标准做法。", True), ("其他的我不太确定哈，当时没做更复杂的检验。", False), ("就是不知道这样会不会太啰嗦。", False),
])
def test_doubting_his_own_answer_is_waiting_for_a_word(said, waiting):
    assert bool(guide.awaits(said)) is waiting


# ---------------------------------------------------------------- 猜了、问了、说自己没底


@pytest.mark.parametrize(("said", "asked", "guessed"), [
    ("断了一半？", "模型接口只返回了一半文案就断了，你会怎么设计接口？", ""), ("输出乱码？", "模型输出乱码，你最先检查哪部分数据？", ""),
    ("是看Time那一列吗？", PENDING, "是看Time那一列吗？"), ("用时间戳？", "怎么保证顺序？", "用时间戳？"),
])
def test_repeating_the_question_is_not_a_guess(said, asked, guessed):
    assert guide.guess(said, asked) == guessed


async def test_logic_can_be_checked_even_when_the_part_is_about_him(monkeypatch):
    """招聘经理问他怎么想到的，他讲的是验证逻辑、问对不对：照技术题判，不说没有标准答案。"""
    async def second(*_):
        return {"verdict": "right"}

    monkeypatch.setattr(live, "_second_look", second)
    said = "我想看模型是不是对位置敏感，就交换甲乙的顺序，看分数会不会跟着变。我这样理解这个验证逻辑对吗？"
    out, _ = await say(setup(monkeypatch, "match"), said, {"reply": "验证逻辑没有标准对错。", "line": "换了顺序分数没变，你会怎么想？", "basis_quote": "交换甲乙的顺序"},
                       question="你当时是怎么想到要专门去调换顺序的？")
    assert out["followup_question"].startswith(guide.STANDS[0]) and "标准" not in out["followup_question"]


@pytest.mark.parametrize(("text", "unsure"), [
    ("我也拿不准该不该留，凭感觉删的。", True), ("这个判定标准我没太搞明白。", True), ("加上唯一键，就不会重复建单。", False), ("队友说这样会不会变慢。", False),
    ("我不太确定您说的动作具体指哪一块。", False), ("我有点不太确定该往哪个方向答。", False), ("后端卡住了，前端就一直转圈。", False),
])
def test_being_unsure_is_about_himself_not_the_program_or_the_question(text, unsure):
    assert guide.wavers(text) is unsure


# ---------------------------------------------------------------- 没提过的事，不当成发生过


@pytest.mark.parametrize(("line", "said", "spoken"), [
    ("在说明书项目中，你和同学分工时发生过什么分歧？", "我主要负责整理数据。", "在说明书项目中，你和同学分工时有没有过分歧？"),
    ("在网关项目里，你和队友发生过一次印象最深的分歧是什么？", "流式返回就是先把开头吐出来。", "在网关项目里，你和队友有没有过分歧，印象最深的是哪次？"),
    ("当时你人工抽检那批数据，具体是怎么比对答案的？", "评估是同学做的，我只负责跑通代码。", "换成你来人工抽检那批数据，你会怎么比对答案？"),
    ("当时你人工抽检那批数据，具体是怎么比对答案的？", "后来我人工抽检了那批数据。", "当时你人工抽检那批数据，具体是怎么比对答案的？"),
])
def test_what_he_never_mentioned_is_asked_not_assumed(line, said, spoken):
    assert turn_rules.as_supposed(line, said) == spoken


def test_what_made_him_decide_needs_him_to_have_said_so():
    said = "高峰期就是请求量特别大的那段时间。"
    assert turn_rules.unfounded("当时监控里哪个指标先变红，让你决定必须开限流？", said, set(), said) == "unsupported_premise"


def test_a_disagreement_already_discussed_is_not_raised_again():
    stage = {"id": "match", "opening": ""}
    topic, prompt = live._next_topic(stage, [], ["在说明书项目中，你和同学分工时有没有过分歧？"])
    assert topic != "conflict" and "意见" not in prompt


# ---------------------------------------------------------------- “换个问法”说的是谁


@pytest.mark.parametrize(("text", "asks"), [
    ("数据太单一的话，微调出来可能不够灵活，换个问法它就懵了。", False), ("当时没有真的去测“换个问法”的情况。", False), ("用户换种说法，检索就找不到了。", False),
    ("没听懂，换个问法吧。", True), ("能换个说法吗？", True), ("这题能不能换个问法再问我一遍？", True),
])
def test_rewording_is_a_request_only_when_he_asks_for_it(text, asks):
    assert ("rephrase" in turn_rules.exchanges(text)) is asks
    assert asks or not interview_control.requests_topic_change(text)


async def test_a_reworded_follow_up_to_an_answer_is_still_checked(monkeypatch):
    """他在答题，模型却说这是换个说法：照追问核对，没发生过的事一样不许问。"""
    said = "我最担心的就是模型死记硬背，换个问法它就懵了，所以把重复的删掉。"
    out, sent = await say(setup(monkeypatch), said, {"action": "rephrase", "interaction": "answer", "line": "当时监控里哪个指标先变红，让你决定要去重？", "basis_quote": "重复的删掉"},
                          {"line": "删掉重复的以后，你怎么确认效果变好了？", "basis_quote": "把重复的删掉"})
    assert out["answer"] == said and "变红" not in out["followup_question"]


# ---------------------------------------------------------------- 换环节那句


@pytest.mark.parametrize(("bridge", "answer", "spoken"), [
    ("嗯，你负责出题和打分规则的设计工作。", "如果是查程序自己的log，我会去看最后输出的那一行。", "好，刚才这段我记下了。"), ("好，用乐观锁处理并发冲突。", "我用乐观锁处理并发冲突，更新时带版本号。", "好，用乐观锁处理并发冲突，"),
])
def test_the_line_between_parts_is_about_what_he_just_said(bridge, answer, spoken):
    line = live._picked_up(bridge, f"我负责出题和打分规则的设计工作。{answer}", set(), answer, 2, False, ASKED)
    assert line.startswith(spoken) and "出题" not in line


def test_he_is_not_told_it_was_clear_when_he_said_he_was_lost():
    answer = "我可能得去看手写的批注，但这一步我就有点卡住了，不知道接下来该咋弄。"
    line = live._picked_up("你去看手写的批注来补信息。", answer, set(), answer, 2, False, ASKED)
    assert line == "好，你去看手写的批注来补信息，这块先聊到这儿。"


def test_a_solid_answer_is_untouched():
    assert not guide.wavers(ANSWER) and not guide.awaits(ANSWER) and not guide.ends_lost(ANSWER)
