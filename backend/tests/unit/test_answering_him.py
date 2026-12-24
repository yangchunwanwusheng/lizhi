"""他话里带着问题时，先答他，再往下问。例子取自模拟候选人的对话。模型是替身，只看听出了什么、放行了什么。"""

import pytest

from proofpilot.domain import approach_rules, guide, interview_topics, turn_rules
from proofpilot.domain import live_dialogue as live
from tests.unit.test_guide_turns import ANSWER, ASKED, late, say, setup

CONTENT = "现在的脚本只输出整体的命中率，单条查询要去翻结果文件。"


# ---------------------------------------------------------------- 听出他在问什么


@pytest.mark.parametrize("said", [
    "您说的“高价值客户的关键查询”，是指业务上有硬要求，还是说在数据集里权重更高？",
    "我想先确认一下，这里的“任务”具体是指什么？是用户发来的消息，还是调用工具的请求？",
    "这个问题您是想听评测指标怎么设计，还是工程上怎么自动回归？因为我现在主要做离线评估。",
    "您说的‘分发’是指什么呀？是我推给他们，还是他们来我这里拉？",
    "我不太确定您指的“反馈”是什么形式。是格式不整齐，还是内容有错？",
])
def test_asking_which_one_you_mean_is_heard(said):
    heard = guide.read(said, ASKED)
    assert heard.asks == "which" and heard.pure and "还是" in heard.question


@pytest.mark.parametrize(("said", "asks"), [
    (CONTENT + "这块做得比较粗糙，您觉得这种场景下，一般是怎么设计报表的？", "usual"),
    (CONTENT + "这块是不是有什么通用的计算方法呀？", "usual"),
    (CONTENT + "还是说您想听那种更偏技术的方案选择？", "which"),
    (CONTENT + "我这样理解对吗？", "check"),
])
def test_what_he_said_is_kept_and_his_question_is_heard(said, asks):
    heard = guide.read(said, ASKED)
    assert heard.asks == asks and heard.answered and heard.aside and "命中率" in heard.said


@pytest.mark.parametrize("said", [
    ANSWER, "用户问我为什么扣了两次，我就去查单号。", "为什么会重复？因为超时以后又发了一次，我就在提交前先查单号。",
    "我得先搞清楚是缓存的问题还是数据库的问题，所以先看日志。", "同事问我用哪种锁更好，我说先用唯一索引挡住。",
])
def test_telling_a_story_is_not_asking_you(said):
    heard = guide.read(said, ASKED)
    assert not (heard.asks or heard.nod or heard.loose)


def test_waiting_for_a_nod_is_told_apart_from_a_question():
    nod = guide.read("分母变大以后差距就被压缩了。所以是把靠前那一路的优势削弱了？", ASKED)
    assert nod.nod and not nod.asks and nod.answered
    unclear = guide.read("固定值实现简单，动态的话要看负载。但具体怎么算，可能要结合历史数据来定？", ASKED)
    assert unclear.loose and not unclear.nod and not unclear.asks


# ---------------------------------------------------------------- 当场回他


async def test_he_is_told_which_one_and_the_question_stays(monkeypatch):
    said = "您说的重复扣款，是指用户点了两次，还是说后端重试了两次？"
    out, sent = await say(setup(monkeypatch), said, {"heard": "只在提问", "reply": "我问的是后端重试那种，用户没有再点。", "line": "后端重试时你怎么认出是同一单？"})
    assert sent[0]["actions"] == ["explain"] and guide.ask_brief("which")[:14] in sent[0]["instruction"]
    assert out["control"] and out["decision"]["explain"] == {"kind": "which", "source": "general"}
    assert out["followup_question"].startswith("我问的是后端重试那种") and "认出是同一单" not in out["followup_question"]


@pytest.mark.parametrize(("said", "answered"), [
    ("我就是外面包一层try，报错了弹个提示。但具体怎么分辨是超时还是别的错，我不太确定，能给点提示吗？", True),
    ("这块我真没接触过，能给点提示吗？", False),
])
async def test_at_the_last_minute_he_is_told_the_key_step(monkeypatch, said, answered):
    """时间到了还开口要提示：把关键一步告诉他再往下走。讲了一半的照常算回答，只要提示的不算。"""
    out, sent = await say(late(monkeypatch, 560), said, {"action": "hint", "heard": "作答后又问", "reply": "超时会抛出单独的异常类型，按类型分别接住，就分得清是哪一种。", "line": "你会先接哪一种？"})
    assert out["move_to"] and "超时会抛出单独的异常类型" in out["lead_in"] and "你会先接哪一种" not in out["followup_question"]
    assert out["decision"]["help"] == {"level": 0, "asked": True, "told": True}
    assert bool(out.get("control")) is not answered and out["answer"] == (said if answered else "")
    assert len(sent) == 1 and "没法再带他一步步想" in sent[0]["instruction"]


async def test_when_he_asks_which_he_gets_to_finish_the_question(monkeypatch):
    """说清了想听哪一种，就请他接着说。后面那句不能用，也不另起一题。"""
    said = "我主要看语义对不对得上，对不上就删了。您是想听匹配的规则，还是想听拿不准的时候怎么办？"
    reply = "我问的是拿不准的时候怎么办。这种情况通常先标出来，再找人复核。"
    out, _ = await say(setup(monkeypatch), said, {"reply": reply, "line": "", "basis_quote": "对不上就删了"})
    assert out["followup_question"].startswith("我问的是拿不准的时候怎么办。") and "复核" not in out["followup_question"]
    assert out["answer"] == said and not out["decision"].get("topic") and out["decision"]["explain"]["kind"] == "which"


@pytest.mark.parametrize(("reply", "kept"), [
    ("我问的是后一种。没句号时优先找分号或顿号做边界。", "我问的是后一种。"),
    ("两种都可以。你先说调接口那一段。", "两种都可以。你先说调接口那一段。"),
    ("算的，这正是我想听的取舍。", "算的，这正是我想听的取舍。"),
])
def test_saying_which_one_gives_nothing_away(reply, kept):
    assert guide.only_which(reply) == kept


def test_out_of_time_he_is_not_invited_to_go_on():
    assert guide.without_invite("我问的是工程里的通用原则，你可以直接按这个方向讲。") == "我问的是工程里的通用原则。"
    assert guide.without_invite("你先说调接口那一段。") == "你先说调接口那一段。"


def test_a_hint_does_not_assume_he_did_it():
    assert turn_rules.as_tried("你当时把这个数字设成了多少？") == "你会把这个数字设成多少？"
    assert turn_rules.as_tried("你当时把它包在哪几行外面？") == "你当时把它包在哪几行外面？"


async def test_when_the_model_says_nothing_he_still_gets_a_plain_reply(monkeypatch):
    out, _ = await say(setup(monkeypatch), "您说的重复扣款，是指用户点了两次，还是说后端重试了两次？", {"reply": ""})
    assert out["followup_question"].startswith(guide.UNSURE["which"][0]) and out["decision"]["explain"]["source"] == "none"


@pytest.mark.parametrize(("reply", "verdict", "spoken"), [
    ("嗯，靠前那一路的优势确实被削弱了。", "right", "靠前那一路"), ("这个我拿不准。", "right", guide.STANDS[0]), ("", "right", guide.STANDS[0]),
    ("嗯，靠前那一路的优势确实被削弱了。", "unclear", ""), ("嗯，靠前那一路的优势确实被削弱了。", "wrong", ""),
    ("这里说反了，靠前那一路受影响更小。", "wrong", "说反了"), ("这里说反了，靠前那一路受影响更小。", "right", ""),
])
async def test_a_nod_is_given_only_when_two_looks_agree(monkeypatch, reply, verdict, spoken):
    async def second(*_):
        return {"verdict": verdict}

    monkeypatch.setattr(live, "_second_look", second)
    out, sent = await say(setup(monkeypatch), "分母变大以后差距就被压缩了。所以是把靠前那一路的优势削弱了？", {"reply": reply, "basis_quote": "差距就被压缩了"})
    assert out["answer"] and "等你点个头" in sent[0]["instruction"]
    assert ("explain" in out["decision"]) is bool(spoken) and spoken in out["followup_question"] and "拿不准" not in out["followup_question"]


async def test_after_hearing_how_it_is_usually_done_the_answer_is_not_independent(monkeypatch):
    out, _ = await say(setup(monkeypatch), CONTENT + "这种场景一般是怎么设计报表的？", {
        "reply": "一般把重点查询单独列一张表，掉出前十就报警。", "line": "放到你这儿，先列哪几条？", "basis_quote": "整体的命中率"})
    assert out["answer"] and out["decision"]["explain"]["kind"] == "usual"
    row = {**out, "turn_id": "t1", "session_id": "s", "stage_id": "resume", "question_id": "q1", "next_question_id": "t1"}
    assert guide.told([row], "s", {"t1"}, "usual") and not guide.told([row], "s", {"t1"}, "method")
    assert not guide.told([{**row, "move_to": "questions"}], "s", {"t1"}, "usual")


def test_hints_add_up_while_he_works_through_the_same_question():
    half = {"session_id": "s", "stage_id": "resume", "question": ASKED, "answer": ANSWER}
    first = {**half, "turn_id": "a", "question_id": "q1", "next_question_id": "a", "decision": {"intent": "ask", "clarity": "half", "help": {"level": 1}}}
    second = {**half, "turn_id": "b", "question_id": "a", "next_question_id": "b", "decision": {"intent": "ask", "clarity": "half", "help": {"level": 2}}}
    chain = guide.standing([first, second], "s", "resume").ids
    assert set(chain) == {"q1", "a", "b"} and guide.given([first, second], "s", chain) == 2


@pytest.mark.parametrize(("said", "first", "later"), [
    ("这块我没接触过，是跟数据量有关吗？", guide.CLUE, guide.EXAMPLE), ("我想不起来具体的数了。", guide.NARROW, guide.CLUE)])
def test_someone_new_to_it_starts_from_a_clue(said, first, later):
    new = guide.blank(said)
    assert guide.next_level(0, "knowledge", new_to_him=new) == first
    assert guide.next_level(first, "knowledge", new_to_him=new) == later


# ---------------------------------------------------------------- 讲完又说没把握


@pytest.mark.parametrize("said", [
    "我按文档建议设了每秒五到十个请求。这块我当时没深究，就是直接配了一个固定值。",
    "主要是看重复，意思一样的只留一条。至于答案对不对，这块我其实没太深入搞。",
    "直接算总分再取平均。具体这个系数定多少，我不太确定。",
])
def test_a_fluent_answer_that_ends_unsure_is_not_solid(said):
    assert guide.wavers(said)


@pytest.mark.parametrize("said", [ANSWER, "如果查不到就说明第一次没成功，直接重新提交。", "前端不知道后端成没成功，我就让它先查单号。"])
def test_describing_the_program_is_not_wavering(said):
    assert not guide.wavers(said)


# ---------------------------------------------------------------- 没发生过的事不能当成发生过


def test_a_supposed_case_is_asked_as_one():
    line = "如果五家里有一家返回的哈希对不上，你当时是怎么处理的？"
    assert turn_rules.as_supposed(line, "我发之前都校验过。") == "如果五家里有一家返回的哈希对不上，你会怎么处理？"
    assert turn_rules.as_supposed(line, "有一次五家里有一家返回的哈希对不上，我就重发了。") == line


@pytest.mark.parametrize(("line", "said", "reason"), [
    ("最初的打分规则里，哪一条后来被你删掉了？", "让裁判模型直接给一到五分。", "unsupported_premise"),
    ("最初的打分规则里，哪一条后来被你删掉了？", "我后来删掉了一条打分规则。", ""),
    ("哪次反馈让你决定只调参数而不改数据？", "同学看回答的格式整不整齐。", "unsupported_premise"),
    ("哪次协作让你觉得最费劲？", "同学看回答的格式整不整齐。", ""), ("哪次数据让你有这个判断？", "同学看回答的格式整不整齐。", ""),
])
def test_asking_which_time_needs_it_to_have_happened(line, said, reason):
    assert turn_rules.unfounded(line, said, said=said) == reason


# ---------------------------------------------------------------- 换环节的接话、换方向的先后


@pytest.mark.parametrize(("bridge", "spoken"), [
    ("三次重试加抖动控制在3.5秒内，这个节奏我听懂了。", "好，三次重试加抖动控制在3.5秒内，我听明白了。"),
    ("好，去标题留问答对，这个思路。", "好，去标题留问答对，我听明白了。"),
])
def test_the_line_between_parts_is_a_whole_sentence(bridge, spoken):
    assert live._picked_up(bridge, "三次重试加抖动控制在3.5秒内，去标题留问答对", set(), ANSWER, 2, False, ASKED) == spoken


def test_what_he_has_not_done_is_not_read_back_to_him():
    said = "我发请求前先查单号，不过二选一的标准我没经验。"
    assert "没经验" not in live._picked_up("行，二选一的标准确实没经验，我记下了。", said, set(), said, 3, False, ASKED)


def test_new_directions_follow_the_posting():
    def first(jd):
        return interview_topics.ranked("knowledge", {"jd": jd})[0][0]

    assert first("负责大模型评测，设计指标，分析标注样本") == "sample"
    assert first("负责高并发交易系统，处理事务和互斥") == "concurrency"
    assert interview_topics.ranked("knowledge", {})[0][0] != "concurrency"


# ---------------------------------------------------------------- 教练提的调整


@pytest.mark.parametrize(("knob", "value", "known"), [
    ("level", "1：技术题从具体例子问起，答稳了再加深", 1), ("level", "2", 2), ("hint", "narrow（把问题缩小）", "narrow"),
    ("focus", "并发下的行为差异", "concurrency"), ("level", 3, 3),
])
def test_a_value_written_with_its_meaning_is_understood(knob, value, known):
    assert approach_rules.value_of(knob, value) == known and approach_rules.known(knob, known)


@pytest.mark.parametrize(("knob", "value"), [("level", "难一点"), ("level", "9"), ("tone", "凶一点"), ("level", True)])
def test_a_value_that_is_not_on_the_list_is_still_refused(knob, value):
    assert not approach_rules.known(knob, approach_rules.value_of(knob, value))


def test_pauses_in_his_own_words_are_not_cuts():
    said = "嗯……这个让我想一下啊。我先查缓存……查不到再去翻数据库。"
    assert approach_rules._verbatim("我先查缓存……查不到再去翻数据库", said)
    assert not approach_rules._verbatim("这个让我想一下啊……再去翻数据库", said)


@pytest.mark.parametrize("said, stuck", [
    ("最后还是看分数。差距不大的话，我也会尊重大家的看法，不过两边都得兼顾。我不太确定哈，大概就是这种平衡吧。", False),
    ("我会先把两次的结果导出来比一比，看高分的是不是都在前面。不过说实话没有人工复核，不太确定哈。", False),
    ("再给推理题加个权重，比如乘一点五。不过具体定多少合适，我不太确定，可能得看业务那边能接受多大误差。", False),
    ("请求超时就弹个提示，让用户再点一次。不过具体怎么捕获那个异常，我不太清楚。", True),
    ("先查有没有这个单号，有就直接返回。但是再往后，我不知道了。", True),
])
def test_a_modest_ending_is_not_being_stuck(said, stuck):
    assert guide.read(said, "同一笔退款来了两次，你怎么处理？").stuck is stuck


def test_a_long_answer_that_ends_with_no_idea_is_not_proof_he_can_go_deeper():
    said = "我把题目分成事实、推理和格式三类，再让裁判模型按一到五分来打，最后取平均。不过这个场景我没怎么接触过，能不能给点提示？"
    signs = approach_rules.signs_of({"turn_id": "t", "answer": said, "question": ASKED})
    assert "solid" not in signs
    assert "stuck" in approach_rules.signs_of({"turn_id": "t", "answer": "这个场景我好像没怎么接触过。" + said, "question": ASKED})
