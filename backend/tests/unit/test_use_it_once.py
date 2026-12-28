"""讲完还在原题上试一次。"""

import pytest

from proofpilot.domain import guide, tempo, turn_rules
from proofpilot.domain import live_dialogue as live
from tests.unit.test_guide_turns import ANSWER, hinted, say, setup
from tests.unit.test_handing_it_back import worn
from tests.unit.test_tempo import turn

BOOK = "还书机怎么避免同一本书登记两次？"
STEP = "这次借阅已经结束，书又放了进去，你会怎么处理？"
REPLY = "我问的是这次借阅的记录。"
LINE = "假如书又借出去了，新的借阅还开着，这次怎么登记？"


def helped(level=3, **extra):
    return hinted(level, STEP, question=BOOK, **extra)


@pytest.mark.parametrize("options", [{}, {"last": True}, {"show": True}])
def test_a_full_hint_changes_one_condition_and_asks_him_to_apply_it(options):
    brief = guide.hint_brief(guide.EXAMPLE, **options)
    assert "只改一个" in brief and "条件" in brief and "给全" in brief and "不加新条件" not in brief
    assert "复述" in brief and "只改一个" in guide.HALF_HOW[guide.EXAMPLE]
    for zh, _ in (*guide.NUDGE[guide.EXAMPLE], *guide.YOUR_WORDS):
        assert not any(word in zh for word in ("先做", "第一步", "说一遍", "为什么"))


def test_a_concrete_first_step_keeps_the_situation_in_the_question():
    line = "同一本书又放进来，屏幕显示已归还，你先展示什么？"
    assert turn_rules.as_tried(line) == line


@pytest.mark.parametrize(("said", "kind"), [
    ("借阅记录是什么意思？", "term"),
    ("您问的是借阅的记录，还是读者的借书证？", "which"),
    ("一般怎么做？", "usual"),
])
async def test_an_explanation_after_a_hint_hands_the_same_problem_back(monkeypatch, said, kind):
    out, sent = await say(setup(monkeypatch), said, {"reply": REPLY, "line": LINE}, turns=[helped()], question=STEP)
    assert len(sent) == 1 and out["control"] and out["decision"]["explain"]["kind"] == kind
    assert out["followup_question"] == REPLY + LINE


@pytest.mark.parametrize("line", [
    "这个月你最想读哪本书？", "借阅的记录要查哪个字段？", "先看这次借阅。", BOOK, STEP,
    "借阅的记录在BookTable里怎么查？", "你们当时用了BookTable保存借阅记录，后来怎么改的？",
    "借阅结束了吗？接下来怎么登记？",
])
async def test_an_unusable_follow_up_after_a_hint_falls_back_to_the_same_step(monkeypatch, line):
    out, sent = await say(setup(monkeypatch), "借阅记录是什么意思？", {"reply": REPLY, "line": line}, turns=[helped()], question=STEP)
    assert len(sent) == 1 and out["followup_question"] in {REPLY + zh for zh, _ in guide.THAT_STEP}


@pytest.mark.parametrize("kind", ["which", "usual", "term"])
async def test_an_answer_with_a_question_keeps_both_the_answer_and_the_hint_chain(monkeypatch, kind):
    said = "我会把刚才的借书证拿来核对。" + {"which": "您问的是借阅的记录还是借书证？", "usual": "通常怎么做？", "term": "借阅记录是什么意思？"}[kind]
    draft = {"reply": REPLY, "line": LINE, "basis_quote": "借书证"}
    out, sent = await say(setup(monkeypatch), said, draft, turns=[helped()], question=STEP)
    assert len(sent) == 1 and out["answer"] == said and out["followup_question"] == REPLY + LINE
    assert out["decision"]["explain"]["back"] and not out["decision"].get("new_point")
    saved = dict(out, session_id="s", turn_id="a", question_id="opening:resume", next_question_id="a")
    chain = guide.standing([helped(), saved], "s", "resume")
    assert guide.given([helped(), saved], "s", chain.ids) == 3
    assert live._waiting_for([saved], "s", out["followup_question"]) == out["followup_question"]
    bad, sent = await say(setup(monkeypatch), said, {**draft, "line": "借阅的记录要查哪个字段？"}, turns=[helped()], question=STEP)
    assert len(sent) == 1 and "字段" not in bad["followup_question"]


@pytest.mark.parametrize("more", ["为什么要先查它？", "那一般怎么做？"])
async def test_a_second_question_after_a_hint_gets_answered_before_he_tries_again(monkeypatch, more):
    said = "您说的记录，是指这次借阅的记录吗？" + more
    reply = REPLY + "先查它有没有结束，才不会把同一本书再登记一次。"
    draft = {"reply": reply, "line": LINE}
    out, sent = await say(setup(monkeypatch), said, draft, turns=[helped(1)], question=STEP)
    assert len(sent) == 1 and more in sent[0]["instruction"] and "两问" in sent[0]["instruction"]
    assert out["followup_question"] == reply + LINE and out["control"]
    plain, _ = await say(setup(monkeypatch), "您说的记录，是指这次借阅的记录吗？", draft, question=BOOK)
    assert plain["followup_question"] == REPLY + guide.GO_ON[0][0]


def result(n, text, **extra):
    return {**turn(n, "half", decision={"new_point": True}, stage_id="resume", question_id="opening:resume", next_question_id=f"a{n}", answer=text), **extra}


@pytest.mark.parametrize(("rows", "knobs", "level"), [
    ([helped(1), result(1, "还是不会。")], {}, 2),
    ([helped(1), hinted(2), result(2, "能再给点提示吗？")], {}, 3),
    ([helped(1), hinted(2), result(2, ANSWER)], {}, 2),
    ([helped(1), result(1, ANSWER), hinted(1, turn_id="b"), result(2, "想不出来。")], {}, 1),
    ([helped(1), result(1, "还是不会。")], {"hint": "narrow"}, 1),
    ([helped(1), hinted(2), result(2, "这个不会。")], {"hint": "clue"}, 2),
    ([helped(1, session_id="old"), result(1, "还是不会。", session_id="old")], {}, 1),
    ([helped(1), result(1, "还是不会。", retracted=True), result(2, ANSWER)], {}, 1),
    ([helped(1), result(1, "还是不会。", question_id="other")], {}, 1),
])
async def test_the_first_hint_skips_only_levels_that_never_helped_in_this_session(monkeypatch, rows, knobs, level):
    out, sent = await say(setup(monkeypatch, knobs=knobs), "想不出来。", turns=rows)
    assert len(sent) == 1 and out["decision"]["help"]["level"] == level


async def test_a_personal_question_still_starts_with_the_smallest_hint(monkeypatch):
    rows = [helped(1), hinted(2), result(2, "还是不会。")]
    out, _ = await say(setup(monkeypatch, "match"), "这个我不会。", turns=rows)
    assert out["decision"]["help"]["level"] == 1


@pytest.mark.parametrize("said", [
    "这块我没测过，我猜应该先查借阅记录。",
    "这个我没做过。我想也许得把书号和这次借阅对一下。",
    "这个我没专门去压测过。当时主要精力都花在把还书的流程跑通上，感觉机器识别一直挺快的，但具体从放进去到显示结果要多久，我手头没有监控数据。",
    "这个我没专门处理过。要是读不到书号，我也不知道该怎么弄，是不是该请读者再放一次？",
])
async def test_a_tentative_answer_about_untried_work_invites_one_step_on_the_same_problem(monkeypatch, said):
    line = "假如现在补测，手上有每次还书的起止时间，你先看什么？"
    out, sent = await say(setup(monkeypatch), said, {"line": line, "basis_quote": said[:7]}, question=BOOK, turns=worn())
    assert len(sent) == 1 and not {"pivot", "next"} & set(sent[0]["actions"])
    assert guide.MAKE_UP in sent[0]["instruction"] and "给全" in guide.MAKE_UP
    assert out["answer"] == said and out["followup_question"].endswith(line) and not out["decision"].get("new_point")


@pytest.mark.parametrize("said", ["我没做过，一般怎么做？", "我没测过，该怎么弄？"])
async def test_asking_how_to_do_untried_work_keeps_the_original_question_open(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said, {"reply": REPLY, "line": LINE}, question=BOOK, turns=worn())
    assert len(sent) == 1 and "现在补" in sent[0]["instruction"] and not {"pivot", "next"} & set(sent[0]["actions"])
    assert out["followup_question"] == REPLY + LINE and not out["decision"].get("new_point")


async def test_four_guesses_move_on(monkeypatch):
    ctx, rows, question = setup(monkeypatch), [], BOOK
    for n, line in enumerate((STEP, LINE, "如果借书证号不一样，你会怎么处理？", "这条记录还会补哪些信息？")):
        said = "我没做过，我猜应该先查借阅记录，再核对借书证上的号码。"
        out, sent = await say(ctx, said, {"line": line, "clarity": "讲得具体", "basis_quote": "先查借阅记录"}, question=question, turns=rows)
        assert len(sent) == 1
        assert ("pivot" in sent[0]["actions"]) == (n == 3)
        assert bool(out["decision"].get("new_point")) == (n == 3)
        rows.append(dict(out, session_id="s", stage_id="resume", turn_id=f"t{n}", question_id=f"q{n}", next_question_id=f"q{n + 1}"))
        question = out["followup_question"]


@pytest.mark.parametrize("said", ["我没做过，我猜得先查记录。", "我没做过，我猜先查凭证。我一般该怎么做？", "我没做过，一般怎么做？"])
@pytest.mark.parametrize("rows", [worn(explain={"kind": "usual"}), [*worn(), dict(worn()[-1], turn_id="t4")]])
async def test_the_extra_try_is_only_given_once(monkeypatch, said, rows):
    out, sent = await say(setup(monkeypatch), said, {"reply": REPLY, "line": LINE}, question=BOOK, turns=rows)
    assert len(sent) == 1 and "observe" not in sent[0]["actions"] and out["decision"]["new_point"]
    if "一般" in said:
        assert out["followup_question"].startswith(REPLY)
    if "我猜" in said:
        assert out["answer"] == said


async def test_he_gets_an_answer_before_he_tries(monkeypatch):
    said = "我没做过，我猜先查凭证。我一般该怎么做？"
    out, sent = await say(setup(monkeypatch), said, {"reply": REPLY, "line": LINE}, question=BOOK, turns=worn())
    assert len(sent) == 1 and "答清他确认的这一句，再问他有了这一步接着怎么做" in sent[0]["candidates"][0]["detail"]
    assert out["answer"] == said and out["followup_question"] == REPLY + LINE


@pytest.mark.parametrize("said", [
    "这个我没做过。", "这个我没测过，可能得查记录，但我不想聊。", "我没做过，我猜要看书号，换一题吧。",
    "我没做过，这块由队友负责，我猜会查借阅记录。", "更正一下，借阅登记不是我负责的，我猜会先看书号。",
    "我没用纸质登记。我是直接用机器扫描书号。",
])
async def test_a_plain_denial_or_a_change_of_direction_does_not_prompt_a_retry(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said, question=BOOK)
    assert not out["decision"].get("help") and all(guide.MAKE_UP not in call["instruction"] for call in sent)


def test_a_deep_interview_eases_after_three_questions_about_usual_practice_or_one_stall():
    rows = [turn(n, decision={"explain": {"kind": "usual"}}) for n in range(3)]
    assert [tempo.state(rows[:n], "s", 3).gear for n in (1, 2, 3)] == ["deep", "deep", "steady"]
    assert tempo.state([turn(1, "stuck")], "s", 3).gear == "steady"


def test_a_clear_answer_after_a_hint_does_not_count_as_another_stall():
    hint = turn(1, "half", answer="能给个提示吗？", decision={"help": {"level": 1, "asked": True}})
    how = turn(2, answer="记录还开着才登记归还，通常怎么做？", decision={"explain": {"kind": "usual"}})
    assert tempo.state([hint, how], "s").gear == "steady"
    how["decision"]["clarity"] = "half"
    assert tempo.state([hint, how], "s").gear == "slow"


@pytest.mark.parametrize("why", ["逻辑成立且直接回答了提问", "表述清晰，回答完整", "符合题意，逻辑严密"])
def test_a_generic_verdict_uses_his_quote_in_place_of_empty_praise(why):
    second = {"verdict": "right", "because": why, "quote": "先查借阅记录"}
    assert not guide.because(second)
    spoken = guide.depends(second)
    assert "说得通" in spoken and second["quote"] in spoken and why not in spoken
    assert guide.depends({**second, "quote": ""}) == "这样说得通。"
    assert not guide.depends({**second, "verdict": "wrong"})
    for fact in ("记录完整才能查到借阅人", "登记逻辑保证只还一次"):
        assert fact in guide.depends({**second, "because": fact})


@pytest.mark.parametrize("said", ["除了提示重试，还有别的常见做法吗？", "还有没有更好的办法？"])
def test_asking_for_an_alternative_is_a_question_about_common_practice(said):
    assert guide.read(said).asks == "usual" and not guide.guess(said)
    assert guide.read("我会先请读者把书拿出来。" + said).asks == "usual"


async def test_repeated_clarifications_vary_the_invitation_to_continue(monkeypatch):
    rows, lines = [], []
    for n in range(5):
        out, _ = await say(setup(monkeypatch), "您问的是借阅的记录还是借书证？", {"reply": REPLY, "line": ""}, turns=rows, question=BOOK)
        rows.append(dict(out, session_id="s", turn_id=f"q{n}", question_id="opening:resume", next_question_id="opening:resume"))
        lines.append(out["followup_question"].removeprefix(REPLY))
    assert lines.count("刚才那题，你接着说。") == 1 and all(a != b for a, b in zip(lines, lines[1:], strict=False))
