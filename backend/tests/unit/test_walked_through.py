"""走查时两场真实模型面试里出的错，照当时的原话重放。模型是替身，回的就是当时那句，看后端放不放行。"""

import pytest

from proofpilot.domain import casefile, guide
from proofpilot.domain import live_dialogue as live
from proofpilot.domain.reporting import interview_notes as notes
from proofpilot.domain.reporting import questions
from tests.unit.test_case_recall import with_case
from tests.unit.test_guide_turns import ASKED, say, setup

BUSY = "想象一下你调用的那个服务现在正忙，它给你回了个503状态码。面对这种暂时的忙碌，你会选择再试一次吗？"
FOUR = "stop_after_attempt那个，传3就是最多重试3次，加上第一次一共请求4次，我说得对吗？"
SAID_RIGHT = {"reply": "次数计算没错。但原题问的是面对503是否默认重试，你还没回答这个核心判断。",
              "line": "如果外部接口持续返回503，这四次请求全失败后，你的封装会怎么处理？", "basis_quote": "一共请求4次"}


# ---------------------------------------------------------------- 代码会怎么跑，没跑过就不说对错


@pytest.mark.parametrize("reply", [SAID_RIGHT, {**SAID_RIGHT, "reply": "这个说法不对，传3是一共请求3次。"}])
async def test_what_the_code_does_is_neither_right_nor_wrong_until_it_runs(monkeypatch, reply):
    out, sent = await say(setup(monkeypatch, "knowledge"), FOUR, reply, question=BUSY)
    said = out["followup_question"]
    assert said.startswith("“加上第一次一共请求4次”这句，我没真跑过，先不说对，也不说错。")
    assert "没错" not in said and "一共请求3次" not in said and "四次请求" not in said
    assert said.endswith(guide.SHOW_ME_WHERE[0]) and out["decision"]["wording_reason"] == "not_run"
    assert out["answer"] == FOUR and out["decision"]["explain"] == {"kind": "check", "source": "none"}
    assert "没有真跑过" in sent[0]["instruction"]


async def test_nobody_is_asked_to_judge_what_was_never_run(monkeypatch):
    async def judged(*_, **__):
        raise AssertionError("没跑过的代码不请模型判对错")

    monkeypatch.setattr(live, "_second_look", judged)
    out, _ = await say(setup(monkeypatch, "knowledge"), FOUR, SAID_RIGHT, question=BUSY)
    assert out["decision"]["explain"]["source"] == "none"


async def test_asking_about_what_he_just_said_is_held_to_the_same_rule(monkeypatch):
    """他先说完，下一句只问“我这样说对吗”，问的还是那段代码。这一句不请面试官。"""
    before = {"turn_id": "a1", "session_id": "s", "stage_id": "knowledge", "question": BUSY, "question_id": "q1", "next_question_id": "q2",
              "answer": "stop_after_attempt传3，就是一共请求4次。", "followup_question": "那四次都失败呢？", "next_action": "clarify", "decision": {"intent": "ask"}}
    out, sent = await say(setup(monkeypatch, "knowledge"), "我这样说对吗？", turns=(before,), question="那四次都失败呢？")
    assert not sent and out["control"] and "先不说对，也不说错" in out["followup_question"]


async def test_having_said_where_it_comes_from_he_is_not_asked_again(monkeypatch):
    out, _ = await say(setup(monkeypatch, "knowledge"), "文档里写了，stop_after_attempt传3是一共请求4次，我说得对吗？", SAID_RIGHT, question=BUSY)
    assert guide.SHOW_ME_WHERE[0] not in out["followup_question"] and out["followup_question"].endswith(guide.VERIFY[0][0])


async def test_a_guess_about_the_code_gets_no_nod_either(monkeypatch):
    said = "传3的话，stop_after_attempt是不是就会重试3次？这个我不太确定。"
    out, _ = await say(setup(monkeypatch, "knowledge"), said, {"waiting": "stop_after_attempt是不是就会重试3次？", "asks": "对不对", "reply": "对，就是重试3次。", "line": "那第四次失败呢？"}, question=BUSY)
    assert "对，就是" not in out["followup_question"]


@pytest.mark.parametrize(("said", "question", "found"), [
    (FOUR, BUSY, True), ("json.loads碰到空串会抛异常，对吗？", "", True), ("查订单那个函数，只要请求出错，它都会重试三次，我这样理解对吗？", "", True),
    ("第二次还超时，except那一行接不住，对不对？", "", True), ("应该是一共请求四次，对吗？", "max_attempts设成4，会发几次请求？", True),
    ("maxRetries传2就是最多两次，对吧？", "", True),
    ("幂等就是同一个请求做几次，结果都一样，我说得对吗？", "", False), ("我按user_id加单号做唯一约束，这样设计对吗？", "", False),
    ("先冻结底层，再调高层的学习率，这样理解对吗？", "", False), ("主要靠人工核对那五十条，这样行吗？", "五十条是怎么选的？", False),
    ("我把超时和重试分开处理，查到订单就直接用，这个思路对吗？", ASKED, False),
    # “哪一类”不是代码里的类，“那行”是答应一声，“这个方法”是一种做法，讲自己怎么做的也不是在说代码会怎样。
    ("我是先查状态再重发，隔一分钟一次，我这样理解对吗？", "要是只留一条日志，你会留哪一类？", False), ("应该留报错的那种，对吗？", "要是只留一条日志，你会留哪一类？", False),
    ("那行，会先看最近三次的记录，这样对吗？", ASKED, False), ("这个方法会多查一次库，慢一点，对吗？", "哪类工作最吸引你？", True),
    ("这个方法会让系统更稳，对吗？", ASKED, False), ("我设成三次，这样行吗？", "stop_after_attempt你会设成多少？", False),
    ("我觉得一共会请求四次，对吗？", "stop_after_attempt设成3，会请求几次？", True), ("那一行会直接抛出去，对吗？", "", True),
])
def test_code_is_told_apart_from_ideas_and_designs(said, question, found):
    """讲概念、讲方案的照旧当场回。只有说代码跑起来会怎样的，才要真跑过。"""
    assert bool(guide.code_claim(said, question)) is found


async def test_a_word_he_asks_about_is_still_explained_on_the_spot(monkeypatch):
    out, _ = await say(setup(monkeypatch, "knowledge"), "这里的幂等是指什么？", {"reply": "幂等就是多次执行结果一样。"}, question=BUSY)
    assert out["followup_question"].startswith("幂等就是多次执行结果一样。") and out["decision"]["explain"] == {"kind": "term", "source": "general"}


# ---------------------------------------------------------------- 还记不记得上一场

STOCK = "用户问一个需要查最新股价的问题，你会怎么设计？"
MEMORY = "我记得上一场也聊过这个，你还有印象吗？"
KEPT = casefile.Item("past:t1", "past", "查股价怎么设计？", "", at="2026-12-20T08:00:00Z",
                     say="问：用户要查最新股价，你怎么设计？ 他答：先调行情接口拿最新股价，超时就明说没拿到，不拿旧价顶上。")
OTHER = casefile.Item("past:t2", "past", "怎么和同事配合？", "", at="2026-12-20T08:00:00Z", say="问：怎么和同事配合？ 他答：每天早上碰十分钟，谁卡住就先帮谁。")


async def test_what_he_said_last_time_is_read_back_when_it_is_there(monkeypatch):
    out, sent = await say(with_case(monkeypatch, OTHER, KEPT, stage="design"), MEMORY, question=STOCK)
    assert not sent and out["control"] and out["followup_question"].startswith("有印象，12月20日那场你说过：“先调行情接口拿最新股价，超时就明说没拿到，不拿旧价顶上”。")
    assert out["decision"]["explain"] == {"kind": "past", "source": "material"} and out["decision"]["recall"] == {"id": "past:t1", "used": True}
    assert out["question"] == STOCK and not out["answer"]


RETRY = casefile.Item("past:t3", "past", "四次请求全失败后怎么处理？", "", at="2026-12-20T08:00:00Z",
                      say="问：如果外部接口持续返回503，这四次请求全失败后，你的封装会怎么处理？ 他答：重试完还失败的话，默认抛出RetryError，我们在外面接住，返回一个兜底结果。")
REFUND = casefile.Item("past:t4", "past", "退款怎么设计？", "", at="2026-12-20T08:00:00Z", say="问：用户要退款，你会怎么设计？ 他答：先冻结订单，再调支付方的退款接口。")


@pytest.mark.parametrize(("items", "told"), [((), guide.NO_PAST[0]), ((OTHER,), guide.PAST_APART[0]), ((RETRY, REFUND, OTHER), guide.PAST_APART[0])])
async def test_nothing_is_made_up_about_last_time(monkeypatch, items, told):
    """没带往期就说这场没带，带了但对不上这一题也照实说。转场时提到的上一块、哪道题都有的“用户”“设计”，都不算对上。"""
    out, _ = await say(with_case(monkeypatch, *items, stage="design"), MEMORY, question="好，重试库里的随机退避策略，我清楚了。接下来聊聊方案设计。" + STOCK)
    assert out["followup_question"].startswith(told) and "recall" not in out["decision"]


async def test_what_he_names_is_what_gets_looked_up(monkeypatch):
    out, _ = await say(with_case(monkeypatch, RETRY, KEPT, REFUND, stage="design"), "上一场我们聊过退款那块，你还记得吗？", question=STOCK)
    assert "先冻结订单，再调支付方的退款接口" in out["followup_question"] and out["decision"]["recall"]["id"] == "past:t4"
    # 他点名的那件事以前没聊过，就说没找到，不拿别的旧话顶上。
    out, _ = await say(with_case(monkeypatch, RETRY, KEPT, stage="design"), "上一场我们聊过限流那块，你还记得吗？", question=STOCK)
    assert guide.PAST_APART[0] in out["followup_question"] and "recall" not in out["decision"]


async def test_the_interviewer_may_not_say_it_has_no_records_when_it_does(monkeypatch):
    said = "先调行情接口，拿不到就明说。上一场我也讲过这段，你还记得吗？"
    out, _ = await say(with_case(monkeypatch, KEPT, stage="design"), said, {"reply": "我不参考过往记录，请基于当前场景重新阐述。", "line": "接口一直超时，页面上写什么？", "basis_quote": "先调行情接口"}, question=STOCK)
    assert "过往记录" not in out["followup_question"] and "有印象，12月20日那场" in out["followup_question"] and out["answer"] == said


@pytest.mark.parametrize("said", ["我记得上次发布以后内存涨了一倍，就加了上限。", "用户上一次的对话我们存在缓存里，能看到最近十条。", "这个参数我记得是三十秒。"])
def test_remembering_things_himself_is_not_asking(said):
    assert not guide.asks_memory(said)


# ---------------------------------------------------------------- 没听懂、就这样、难一点


async def test_not_following_in_the_code_part_gets_other_words_not_a_verdict(monkeypatch):
    """源码推演第六问的原话。不算作答，题换个说法再问一遍。"""
    ctx = setup(monkeypatch, "project")
    ctx[0]["stages"][0]["probe"] = {"probe_id": "p", "path": "a.py", "symbol": "dispatch", "before_code": "def dispatch():\n    commit()\n    enqueue()", "after_code": "def dispatch():\n    enqueue()\n    commit()"}
    asked = "这两种处理方式对订单最终状态有什么影响？"
    out, sent = await say(ctx, "没太听懂，能换个说法吗？", {"line": "消息丢掉，和查不到订单时报错，最后这笔订单分别会停在什么状态？"}, question=asked)
    assert sent[0]["actions"] == ["reword"] and out["control"] and not out["answer"] and out["decision"]["intent"] == "rephrase"
    assert out["followup_question"].startswith(guide.REWORDED[0]) and "停在什么状态" in out["followup_question"]


@pytest.mark.parametrize("said", ["嗯……就这样。", "就这些。", "没了。"])
async def test_that_is_all_is_not_met_with_i_see(monkeypatch, said):
    """他这一问什么也没讲，接一句“嗯，这个清楚了”，像在敷衍他。"""
    for count in range(4):
        rows = tuple({"turn_id": f"r{n}", "session_id": "s", "stage_id": "design", "question": f"第{n}件事怎么处理？", "answer": f"第{n}件事我先查日志，再改配置。",
                      "followup_question": "接着呢？", "next_action": "clarify", "decision": {"intent": "ask"}} for n in range(count))
        out, _ = await say(setup(monkeypatch, "design"), said, {"line": "界面显示什么文案，需要我换个方式问吗？"}, turns=rows, question="那这一分钟里，用户界面上具体显示什么文案？")
        assert not any(word in out["followup_question"] for word in ("清楚", "明白", "记下", "有数")), out["followup_question"]


def test_the_new_closing_words_are_not_taken_for_the_question():
    for line in live._CLOSED[0]:
        assert questions.bare_question(line + "怎么估算现有服务还能承受多少流量？") == "怎么估算现有服务还能承受多少流量？"


# ---------------------------------------------------------------- 弄清他想聊哪个，不是考题

WHICH = "你是想聊问答助手的取舍，还是刚才重试库还有别的备选方案？"


def test_asking_what_he_wants_to_talk_about_is_not_graded():
    rows = [{"turn_id": "t1", "session_id": "s", "stage_id": "resume", "question": "除了现在这个做法，你还考虑过别的吗？", "answer": "考虑过自己写循环，后来觉得不好维护。", "decision": {"intent": "ask"}},
            {"turn_id": "t2", "session_id": "s", "stage_id": "resume", "question": WHICH, "answer": "那换回重试库吧，最难的是和同步异步两种函数都兼容。", "decision": {"intent": "ask"}}]
    assert [t["turn_id"] for t in notes.select_answers(notes.review_turns(rows), "s")] == ["t1"]
    assert not guide.asks_topic("你会先查日志，还是先看监控？") and not guide.asks_topic("你说的是乐观锁还是悲观锁？")


async def test_the_interviewer_does_not_hand_the_choice_back(monkeypatch):
    out, _ = await say(setup(monkeypatch), "我提交前先查缓存里的单号，查到就直接返回上次的结果。", {"line": WHICH, "basis_quote": "先查缓存"}, {"line": WHICH, "basis_quote": "先查缓存"})
    assert "还是刚才重试库" not in out["followup_question"]


async def test_saying_which_project_he_meant_takes_us_there(monkeypatch):
    ctx = setup(monkeypatch)
    there = live.interview_catalog.catalog_for(ctx[0], (), "s").projects[1]
    out, sent = await say(ctx, f"我指的是{there.name}那个项目")
    assert not sent and out["decision"]["project_switch"] == {"project_id": there.project_id} and there.name in out["followup_question"]
