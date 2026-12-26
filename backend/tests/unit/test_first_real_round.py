"""照着第一场试用面试的记录写的回归。模型是替身，看发给它的要求、后端放行的话和留下的记录。"""

import pytest

from proofpilot.domain import guide, tempo, turn_rules
from tests.unit.test_guide_turns import ANSWER, ASKED, say, setup

FLIPPED = "如果把判断 not _tries 反过来，你能举一个结果会不一样的情况吗？"
NARROWED = "先别管逻辑反转，只看循环刚开始。tries 传什么值时，一次都不执行？"
FULL = "嗯，那应该是函数一直报错的时候吧，原来会重试到次数用完才抛，反过来以后第一次失败就直接抛出去了。"


def row(n, question, said="", *, control=False, asked="q1", then=None, **decision):
    out = {"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": question, "question_id": asked,
           "next_question_id": then or (asked if control else f"t{n}"), "answer": "" if control else said, "next_action": "clarify",
           "followup_question": decision.pop("line", "接着说？"), "decision": {"intent": "ask", **decision}}
    return {**out, "control": True, "control_text": said} if control else out


HINT = row(1, FLIPPED, "给点提示", control=True, line=NARROWED, help={"level": 1, "asked": True})


# 1. 提示以后，仍然听得出他答的是原题


def test_the_original_question_is_remembered_through_several_detours():
    origin = {"question_id": "q1", "text": FLIPPED}
    slower = row(2, NARROWED, "慢一点", control=True, pace="slower")
    half = row(3, NARROWED, "传0的话一次都不进。", clarity="half")
    again = row(4, "那传1呢？", "再提示一下", control=True, asked="t3", help={"level": 2, "asked": True})
    for turns in ([HINT], [HINT, slower], [HINT, slower, half], [HINT, slower, half, again]):
        now = guide.standing(turns, "s", "resume")
        assert now.origin == origin and now.asked_id == "q1"
    assert guide.given([HINT, {**again, "origin": origin}], "s", "q1") == 2


@pytest.mark.parametrize("last", [
    row(2, NARROWED, FULL, clarity="clear"), row(2, NARROWED, "换个方向", control=True, then="t2", intent="pivot"),
    row(2, NARROWED, "难一点", control=True, then="t2", intent="pivot", pace="harder"), row(2, NARROWED, FULL, clarity="half", new_point=True),
])
def test_it_ends_once_he_got_there_or_the_question_changed(last):
    assert guide.standing([HINT, last], "s", "resume").origin is None


def test_taking_back_or_correcting_gives_the_same_origin():
    clear = row(2, NARROWED, FULL, clarity="clear")
    assert guide.standing([HINT, {**clear, "retracted": True}], "s", "resume").origin["question_id"] == "q1"
    assert guide.standing([HINT, clear, {**clear, "turn_id": "t3", "correction_of": "t2", "decision": {"intent": "ask", "clarity": "half"}}],
                          "s", "resume").origin["question_id"] == "q1"
    assert guide.standing([{**HINT, "retracted": True}], "s", "resume").origin is None
    old = {"turn_id": "o", "session_id": "s", "stage_id": "resume", "question": ASKED, "answer": ANSWER, "decision": {"intent": "ask"}}
    assert guide.standing([old], "s", "resume") == guide.Standing()


async def test_the_interviewer_is_told_both_questions(monkeypatch):
    _, sent = await say(setup(monkeypatch), FULL, {"line": "反过来以后，第一次失败会走到哪一行？"}, turns=[HINT], question=NARROWED)
    assert "你能举一个结果会不一样的情况吗" in sent[0]["instruction"] and "只要答到了原题" in sent[0]["instruction"]
    _, plain = await say(setup(monkeypatch), FULL)
    assert "只要答到了原题" not in plain[0]["instruction"]


# 3. 提问不算作答，主动要一次提示只算半个


async def test_asking_about_a_word_is_not_an_answer(monkeypatch):
    text = "你说的随机抖动是指什么？我想先确认一下我们说的是一回事。"
    out, _ = await say(setup(monkeypatch), text, {"reply": "就是在等待时间上再加一点随机秒数。", "line": "回到刚才，哪种输入会不一样？"})
    guide.stamp(data := {**out, "session_id": "s"}, [])
    assert out["control"] and not out["answer"] and data["asked_only"]
    assert not {"clarity", "answer_signal"} & out["decision"].keys() and tempo.signal(data) == 0


async def test_leftover_words_do_not_turn_a_question_into_an_answer(monkeypatch):
    out, _ = await say(setup(monkeypatch), "代码里那个倍率参数，幂等是什么意思？", {"clarity": "几乎没说", "reply": "就是做两次和做一次结果一样。", "line": "支付超时后靠什么认出来？"})
    assert out["control"] and "clarity" not in out["decision"]
    kept, _ = await say(setup(monkeypatch), ANSWER + "幂等是什么意思？", {"clarity": "几乎没说", "reply": "就是做两次和做一次结果一样。", "line": "缓存没了怎么办？"})
    assert kept["answer"] and "asked_only" not in kept


def test_one_requested_hint_is_not_two_stumbles():
    hint = {**HINT, "stage_id": "resume"}
    asking = row(2, FLIPPED, "抖动是什么？", control=True, explain={"kind": "term"})
    stuck = row(3, FLIPPED, "不会。", clarity="stuck")
    again = {**hint, "turn_id": "h2"}
    assert tempo.state([asking, hint], "s").gear == tempo.state([hint], "s").gear == "steady"
    # 要过提示还是说不上来，或者提示听完还得再要一次，就是真的吃力了。
    assert tempo.state([hint, stuck], "s").gear == tempo.state([hint, again], "s").gear == "slow"


# 4. 说他几乎没说，词面上要站得住


@pytest.mark.parametrize(("said", "expected"), [
    ("两种都有。我抽了那几条看，三分之二是口语化导致召回的段落不对，模型就硬凑。", "half"),
    ("我会给每份资料一个版本号，缓存的key里带上版本号，旧缓存自然就不会命中。", "half"),
    ("这个不太会。", "stuck"), ("嗯，那个。", "stuck"), ("全角半角这块我当时没处理，说实话不太会。", "stuck"),
])
def test_barely_said_anything_needs_the_words_to_back_it(said, expected):
    assert guide.heard_as("stuck", said) == expected
    if expected == "half":
        assert guide.heard_as("clear", said) == "clear"


# 5. 他要往下走，就带到下一个具体的问题


@pytest.mark.parametrize("said", ["可以，我们聊下一个吧。", "换下一题吧。", "能不能换个话题？", "这题先这样，下一个吧。", "可以，下一题。"])
async def test_asking_to_move_on_gets_a_concrete_question(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said)
    assert out["control"] and not sent and out["followup_question"].endswith("？") and "你愿意聊" not in out["followup_question"]


async def test_after_the_last_topic_he_is_taken_to_the_next_part(monkeypatch):
    ctx = setup(monkeypatch)
    ctx[0]["material"]["scan_id"] = "scan"
    ctx[0]["stages"][0]["probe"] = {"probe_id": "p", "path": "a.py", "question": ASKED, "before_code": "", "after_code": ""}
    said = "计数存在缓存里，用时间窗口做键，过期自动清掉。这块就这些，换下一题吧。"
    out, _ = await say(ctx, said, {"line": "过期以后怎么办？"})
    assert out["answer"] == said and out["move_to"] == "questions" and "补充哪次" not in out["followup_question"]
    bare, _ = await say(ctx, "可以，我们聊下一个吧。")
    assert bare["move_to"] == "questions" and "你愿意聊" not in bare["followup_question"]


# 6. 当时没处理，说实话不太会


async def test_left_out_and_unsure_together_mean_stuck(monkeypatch):
    out, sent = await say(setup(monkeypatch), "全角半角这块我当时没处理，说实话不太会。", {"reply": "先只看一个全角逗号。", "line": "它和半角逗号哪里不一样？"})
    assert sent[0]["actions"] == ["hint"] and out["decision"]["help"] == {"level": 1, "asked": False}
    done, _ = await say(setup(monkeypatch), "全角半角这块我当时没处理，只去掉了标点和空格。")
    assert done["answer"] and "help" not in done["decision"]


# 7. 问够了换考点，用面试官自己的话接过去


async def test_the_next_point_is_asked_in_his_own_words(monkeypatch):
    rows = [row(n, f"第{n}问怎么处理？", ANSWER, clarity="half") for n in range(3)]
    out, sent = await say(setup(monkeypatch), ANSWER, {"action": "pivot", "line": "单号这步清楚了。做订单台的时候，你否掉过哪种方案？"}, turns=rows)
    assert "有没有想过别的做法" in sent[0]["instruction"]
    assert out["followup_question"].startswith("单号这步清楚了。做订单台的时候，你有没有考虑过别的方案") and out["decision"]["topic"] and out["decision"]["new_point"]
    same, _ = await say(setup(monkeypatch), ANSWER, {"action": "pivot", "line": "缓存里的单号多久过期？"}, turns=rows)
    assert same["decision"]["wording_reason"] == "closed_point"


# 9、10. 学到的面法在重说时也要用；他说了想怎么被问，这一场就照做


async def test_a_second_try_keeps_the_learned_manner(monkeypatch):
    ctx = setup(monkeypatch, knobs={"form": "plain"})
    _, sent = await say(ctx, ANSWER, {"line": "你想先聊哪个？"}, {"line": "单号过期了怎么办？"})
    assert len(sent) == 2 and "大白话" in sent[1]["instruction"]


def test_words_of_the_project_he_has_been_on_all_along_are_not_carried_over():
    own, said = {"原文", "比对", "引用", "逐字"}, "用unicodedata.normalize转成NFKC，全角字母数字就变半角了。"
    line = "归一化以后，你是直接在原文里做子串匹配，还是先分词再比对？"
    assert not turn_rules.carried(line, own, said, "我把它引用的那句话拿回原文里逐字找。")
    assert turn_rules.carried(line, own, said, "") and turn_rules.carried(line, own, said, "我在社团排班，和两个同学分工。")


@pytest.mark.parametrize(("line", "spoken"), [
    ("假设两个回调同时到达且都读到未支付。你会加什么机制保证只扣一次库存。", "假设两个回调同时到达且都读到未支付。你会加什么机制保证只扣一次库存？"),
    ("刚才问的是把换行换成空格，会不会让两句话粘在一起。结合你做的比对，说说怎么避免。", "把换行换成空格，会不会让两句话粘在一起。结合你做的比对，说说怎么避免？"),
    ("原题问的是把判断反过来，你刚才描述的是改版。传入两次机会，结果有什么不同？", "传入两次机会，结果有什么不同？"),
    ("这块清楚了。", "这块清楚了。"), ("你先查哪张表？", "你先查哪张表？"),
])
def test_a_question_written_with_a_full_stop_is_still_a_question(line, spoken):
    assert turn_rules.to_the_point(line) == spoken


async def test_he_asked_for_whole_questions(monkeypatch):
    said = "用唯一单号就能认出来，第二次直接返回上次的结果。另外你问得有点碎，我更喜欢你把问题一次问完整，我一次讲清楚。"
    out, sent = await say(setup(monkeypatch), said, {"line": "单号是在哪一步生成的？"}, concise_questions=True)
    assert out["followup_question"].startswith("好，往后我一次把问题问完整。") and out["decision"]["style"] == "whole"
    assert guide._FORM["whole"] in sent[0]["manner"] and "优先简明" not in sent[0]["instruction"]
    _, later = await say(setup(monkeypatch), ANSWER, turns=[row(1, ASKED, said, style="whole")])
    assert guide._FORM["whole"] in later[0]["manner"]
    only, none = await say(setup(monkeypatch), "你问得有点碎。")
    assert only["control"] and only["followup_question"].endswith(ASKED) and not none
