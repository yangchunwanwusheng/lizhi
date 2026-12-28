"""试用：隔一问用一次，面完数两边。每一条规矩都拿一个会出错的例子对一遍。"""

from types import SimpleNamespace

import pytest

from proofpilot.domain import approach, tryout

SID = "s1"
PLAN = {"session_id": SID, "tryout": {"id": "a1", "knob": "form", "value": "scene", "line": "换成具体场景来问", "say": "先摆情形", "order": [True, False] * 12, "notice": ""}}


def turn(answer="我先查缓存。", asked="问题", then="下一问", used=None, **more):
    decision = {"intent": "ask", "wording": "generated", "clarity": "clear", **more.pop("decision", {})}
    if used is not None:
        decision["tryout"] = {"id": "a1", "used": used, "n": 1}
    return {"session_id": SID, "stage_id": "project", "question": asked, "answer": answer, "followup_question": then, "next_action": "clarify", "decision": decision, **more}


def test_use_and_not_use_take_turns_and_can_be_worked_out_again():
    plan = {**PLAN, "approaches": [{"id": "b1", "knob": "form", "value": "short", "line": "", "say": "短一点"}, {"id": "b2", "knob": "tone", "value": "direct", "line": "", "say": "直接"}]}
    turns, seen = [], []
    for _ in range(4):
        known = approach.at(plan, turns)
        assert known == approach.at(plan, list(turns))
        # 轮到不用的那一问，还是他现在的面法；别的项一直不动。
        assert (known.value("form"), known.value("tone")) == ("scene" if known.tryout["used"] else "short", "direct")
        data = turn()
        tryout.mark(data, known, turns)
        seen.append((data["decision"]["tryout"]["used"], data["decision"]["tryout"]["n"]))
        turns += [data, turn(decision={"wording": "stage_prompt"})]  # 中间夹一句写好的转场，不占位置
    assert seen == [(True, 1), (False, 2), (True, 3), (False, 4)]
    assert approach.at({**plan, "tryout": None}, turns).tryout is None and approach.at({**PLAN, "session_id": "s2"}, turns).tryout["n"] == 1


@pytest.mark.parametrize("more", [
    {"decision": {"wording": "stage_prompt"}}, {"decision": {"wording": "agenda"}}, {"move_to": "design"}, {"next_action": "wait"}, {"next_action": "finish"},
    {"decision": {"intent": "invite"}}, {"stage_id": "questions"}, {"control": True}, {"decision": {"style": "brief"}}])
def test_a_line_the_interviewer_did_not_think_up_does_not_count(more):
    data = turn(**more)
    tryout.mark(data, approach.at(PLAN, []), [])
    assert "tryout" not in data["decision"]


def test_help_only_counts_when_he_is_stuck():
    known = approach.at({**PLAN, "tryout": {**PLAN["tryout"], "knob": "hint", "value": "example"}}, [])
    smooth, stuck = turn(), turn(answer="这个我说不上来。")
    tryout.mark(smooth, known, [])
    tryout.mark(stuck, known, [])
    assert "tryout" not in smooth["decision"] and stuck["decision"]["tryout"] == {"id": "a1", "used": True, "n": 1}


@pytest.mark.parametrize(("follow", "went"), [
    ([turn(asked="下一问")], "clear"), ([turn(asked="下一问", decision={"clarity": "half"})], "half"), ([turn("这个我说不上来。", asked="下一问")], "stuck"),
    ([turn("没听懂，换个说法。", asked="下一问", control=True, decision={"intent": "rephrase", "interaction": "rephrase"})], "unclear"),
    ([turn("我想一下。", asked="下一问", next_action="wait"), turn(asked="下一问", decision={"clarity": "half"})], "half"),  # 要时间想不算没接住，看他想完说的
    ([turn(asked="换了一道题")], "none"), ([], "none"), ([turn(asked="下一问", decision={"clarity": None})], "none"),
    ([turn(asked="下一问", retracted=True), turn(asked="下一问", decision={"clarity": "half"})], "half")])
def test_what_happened_to_a_question_is_read_from_his_next_words(follow, went):
    [row] = tryout.pairs(PLAN, [turn(used=True), *follow])
    assert (row["went"], row["used"], row["question"]) == (went, True, "下一问")


def test_only_the_question_is_shown_without_what_was_said_before_it():
    reply = "这句我不凭印象说，真跑一遍再告诉你。"
    [row] = tryout.pairs(PLAN, [turn(used=True, then=reply + "当时你怎么判断参数不一致的？", decision={"reply": reply}), turn(asked=reply + "当时你怎么判断参数不一致的？")])
    assert (row["question"], row["went"]) == ("当时你怎么判断参数不一致的？", "clear")


def test_success_needs_a_live_unaided_answer():
    for flags in ({"withdrawn": True}, {"muted": True}, {"assisted": {"level": 2}}):
        rows = tryout.pairs(PLAN, [turn(used=True), turn(asked="下一问", **flags)])
        assert tryout.count(rows)["used"]["clear"] == 0
    rows = tryout.pairs(PLAN, [turn(used=True, decision={"help": {"level": 2}}), turn(asked="下一问")])
    assert rows[0]["went"] == "helped" and tryout.count(rows)["used"]["clear"] == 0


def test_what_cannot_be_told_is_not_in_the_count():
    rows = [{"used": True, "went": "clear", "said": ""}, {"used": True, "went": "none", "said": ""}, {"used": False, "went": "unclear", "said": ""}]
    assert tryout.count(rows) == {"used": {"asked": 1, "clear": 1, "half": 0, "stuck": 0, "unclear": 0}, "plain": {"asked": 1, "clear": 0, "half": 0, "stuck": 0, "unclear": 1}}


@pytest.mark.parametrize(("said", "went", "hit"), [
    ("没听懂，你换个说法。", "unclear", True), ("你这个问题太长了，我先说第一个。", "half", True), ("问得有点绕，你是问缓存吗？", "clear", True), ("太长了。", "unclear", True),
    ("我们当时的链路太长了，所以加了缓存。", "clear", False), ("用户说页面没看懂。", "clear", False), ("换个说法吧。", "unclear", False)])
def test_only_a_complaint_about_the_question_stops_it(said, went, hit):
    """说自己项目里的链路太长，不是在嫌问题长。"""
    assert bool(tryout.complaint([{"used": True, "went": went, "said": said}])) is hit
    assert not tryout.complaint([{"used": False, "went": went, "said": said}])  # 对着原来问法说的，不算新问法的


def tried(used, plain, *, counts=True):
    side = lambda v: dict(zip(("asked", "clear", "half", "stuck", "unclear"), (sum(v), *v), strict=True))  # noqa: E731
    return {"session_id": "x", "used": side(used), "plain": side(plain), "counts": counts}


@pytest.mark.parametrize(("tries", "state", "ask", "words"), [
    ([tried((3, 0, 0, 0), (3, 0, 0, 0))], "trying", False, "下一场再试一次"),  # 只有一场，好也好、差不多也好，都再试一场
    ([tried((3, 0, 0, 0), (0, 0, 3, 0))], "trying", False, "下一场再试一次"),
    ([tried((1, 0, 1, 1), (3, 0, 0, 0))], "off", False, "用了的3问里有2问没接住，没用的3问里有0问"),
    ([tried((2, 0, 1, 0), (3, 0, 0, 0))], "trying", False, "下一场再试一次"),  # 只差一问，说不准
    ([tried((3, 0, 0, 0), (3, 0, 0, 0))] * 2, "off", False, "看不出差别"),
    ([tried((3, 0, 0, 0), (1, 1, 1, 0))] * 2, "trying", True, "留不留等你定"),
    ([tried((3, 0, 1, 0), (0, 4, 0, 0))] * 2, "off", False, "看不出差别"),  # 讲清的多了，没接住的也多了，不算好
    ([tried((1, 0, 0, 0), (1, 0, 0, 0), counts=False)], "trying", False, "不算数"),
    ([tried((1, 0, 0, 0), (1, 0, 0, 0), counts=False)] * 4, "off", False, "试了4场，能比的问题都太少"),
    ([tried((0, 0, 1, 0), (1, 0, 0, 0), counts=False), tried((3, 0, 0, 0), (3, 0, 0, 0))], "trying", False, "下一场再试一次"),
])
def test_what_happens_when_he_does_not_choose(tries, state, ask, words):
    got = tryout.rule(tries)
    assert got[:2] == (state, ask) and words in got[2]
    assert tryout.rule(tries, "没听懂")[0] == "off"


def test_a_whole_session_trial_is_put_beside_the_session_it_was_learned_from():
    """难度这类整场都用，没有另一半。原来只写“没有另一半可比”，他点留还是不留全凭印象。"""
    stuck, wait = turn("这个我说不上来。"), turn("我想一下。", next_action="wait")
    now = tryout.tally([turn(), stuck, wait, turn("这个我没接触过，能给点提示吗？"), turn("说完了。", stage_id="questions"), turn("")])
    assert now == {"spoke": 4, "lost": 2, "rushed": 1}  # 反问环节不算，没开口的不算
    before = {"spoke": 20, "lost": 9, "rushed": 6}
    assert "那场你开口20次，有9次说不上来，或者要提示；这场4次里有2次" in tryout.beside("level", before, now)
    assert "有6次要时间想，或者没说完就被接走；这场4次里有1次" in tryout.beside("patience", before, now) and "只当参考" in tryout.beside("patience", before, now)
    # 少聊什么、环节几分钟，数这些说明不了什么；没记过那一场的也不硬比。
    for knob, base in (("minutes", before), ("avoid", before), ("level", None), ("level", {"answers": 9})):
        assert tryout.beside(knob, base, now) == "这一条整场都用了，没有另一半可比。"


def row(**more):
    return SimpleNamespace(**{"knob": "form", "line": "换成具体场景来问", "evidence": [], "trial": {"reason": "这一场你有2次请面试官换个说法。"}, **more})


def test_he_is_told_what_will_be_tried_and_why():
    quotes = [{"quote": "能举个例子吗", "turn_id": "1"}, {"quote": "简单一点", "turn_id": "2", "did": True}]
    assert approach.notice(row(evidence=quotes), last=True) == (
        "这一场会试一个新问法：换成具体场景来问。因为上一场你有2次请面试官换个说法，比如“能举个例子吗”、按了“简单一点”。大约一半的问题会这样问，面完你来定留不留。")
    assert "因为前面有一场你有2次" in approach.notice(row(evidence=quotes[:1]), last=False)
    # 他说了长长一段，只念说明问题的那一句。
    long = [{"quote": "当时代码逻辑就是先生成订单号，再查缓存。这个我说不上来。并发时生成的号会不会撞车，具体实现细节我没深究", "turn_id": "3"}]
    assert "比如“这个我说不上来”。" in approach.notice(row(evidence=long), last=True)
    assert "你卡住的时候，大约一半会这样帮你" in approach.notice(row(knob="hint"))
    # 等他多久这类没法隔一问比，话就不能说成一半。
    assert "一半" not in approach.notice(row(knob="patience", line="你停顿时多等一会儿")) and "这一场都会这样" in approach.notice(row(knob="patience"))


def test_the_question_says_what_was_seen_and_never_what_he_likes():
    """答得展开是事实，“你喜欢难一点的”是猜的。问他的那句话只报数。"""
    seen = {"solid": ["1", "2", "3"], "harder": ["4"]}
    one = {"state": "trying", "effect": {"ask": True}, "latest": True}
    deep = approach._question(row(knob="level", value=3, trial={"counted": seen}, **one))
    plain = approach._question(row(value="plain", trial={"counted": {"term": ["1"]}, "again": True}, **{**one, "latest": False}))
    assert deep == {"when": "上一场", "saw": "你有3问讲得很展开，1次要了难一点的", "rank": 1}
    assert plain == {"when": "前面有一场", "saw": "你有1次追问题里的词是什么意思，更早的场次里也有过", "rank": 0}
    assert not any(word in found["saw"] for found in (deep, plain) for word in ("喜欢", "偏好", "习惯", "想要"))
    # 别的几类、试过两场等他定的，还是原来的说法，不变成问句。
    assert approach._question(row(value="scene", trial={"counted": seen}, **one)) is None and approach._question(row(value="plain", trial={"counted": seen}, state="off", effect={"ask": True})) is None
