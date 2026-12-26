"""节奏全由轮次推出来：连续两次同向才换档，本人开口立即换。环节之间挪时间，总时长不变。"""

import pytest

from proofpilot.domain import guide, interview_plan, tempo
from proofpilot.domain.reporting import interview_notes as notes


def turn(n, clarity="clear", **extra):
    decision = {"clarity": clarity, **extra.pop("decision", {})} if clarity else extra.pop("decision", {})
    return {"turn_id": f"t{n}", "session_id": "s", "stage_id": "knowledge", "question": f"第{n}问？", "question_id": f"q{n}",
            "answer": "先查单号再落库。", "next_action": "clarify", "decision": decision, **extra}


def gear(*rows):
    return tempo.state(list(rows), "s").gear


def test_one_good_or_bad_answer_changes_nothing():
    assert gear(turn(1)) == gear(turn(1, "stuck")) == gear() == "steady"


@pytest.mark.parametrize(("rows", "expected"), [
    ((turn(1), turn(2)), "deep"), ((turn(1, "stuck"), turn(2, "stuck")), "slow"),
    ((turn(1), turn(2, "half"), turn(3)), "steady"), ((turn(1), turn(2, "stuck")), "steady"),
    ((turn(1), turn(2), turn(3, "stuck"), turn(4, "stuck")), "steady"),
    ((turn(1), turn(2), turn(3), turn(4)), "deep"),
])
def test_two_in_a_row_move_it_one_step(rows, expected):
    assert gear(*rows) == expected


def test_what_was_learned_only_sets_where_it_starts():
    """前面场次学到的难度只管从哪一档起步。答得和上次不一样，照样当场换档；他开口要的最大。"""
    def start(level, *rows):
        return tempo.state(list(rows), "s", level)

    assert [start(n).gear for n in (1, 2, 3)] == ["slow", "steady", "deep"]
    assert start(2).why == "" and start(3).why == "照前面场次学到的，从深一点的问起" and not start(3).changed
    stuck = [turn(n, "stuck") for n in range(1, 5)]
    assert [start(3, *stuck[:2]).gear, start(3, *stuck).gear, start(1, turn(1), turn(2)).gear] == ["steady", "slow", "steady"]
    assert start(1, turn(1, None, control=True, decision={"pace": "harder"})).gear == "deep"


def test_it_can_say_which_two_answers_it_went_by():
    now = tempo.state([turn(1, "half"), turn(2), turn(3)], "s")
    assert now.record() == {"gear": "deep", "why": "第2问和第3问都讲得很具体", "changed": True, "turns": ["t2", "t3"]}
    later = tempo.state([turn(1, "half"), turn(2), turn(3), turn(4, "half")], "s")
    assert later.view() == {"gear": "deep", "why": "第2问和第3问都讲得很具体"} and not later.changed


def test_asking_what_the_question_means_is_not_answering_it_well():
    """他还在弄清题目问什么，话说得再清楚也不是答得好。自己说了不会的，照样算吃力。"""
    asked = {"explain": {"kind": "which"}}
    assert gear(turn(1), turn(2, decision=asked)) == gear(turn(1), turn(2, decision={"explain": {"kind": "term"}})) == "steady"
    lost = "这块我不太会，也没接触过，不知道您问的是哪一种？"
    assert gear(turn(1, "stuck"), turn(2, "half", answer=lost, decision=asked)) == "slow"


def test_a_hint_that_did_not_land_counts_in_full():
    """要过一次提示还接不上，就是真吃力，当场放慢。隔着一次答上来的，各算半次。"""
    asked = {"answer": "我会先捕获异常，后面怎么区分是哪种错，能给点提示吗？", "decision": {"help": {"level": 1, "asked": True}}}
    again = {"answer": "", "control": True, "control_text": "我不太确定该看哪个，能再给点提示吗？", "decision": {"explain": {"kind": "method"}}}
    assert gear(turn(1, None, **asked)) == "steady" and gear(turn(1, None, **asked), turn(2, None, **again)) == "slow"
    assert gear(turn(1, None, **asked), turn(2), turn(3, None, **asked)) == "steady"


def test_one_stumble_on_a_hard_question_brings_it_back_to_normal():
    """往深里问，他一次没接上就先退回来，不等他连着卡两次。退回来以后仍要两次才再放慢。"""
    now = tempo.state([turn(1), turn(2), turn(3, "stuck")], "s")
    assert (now.gear, now.why, now.changed) == ("steady", "刚才那一问卡了一下", True)
    assert gear(turn(1), turn(2), turn(3, "half")) == "deep"
    assert gear(turn(1), turn(2), turn(3, "stuck"), turn(4, "stuck"), turn(5, "stuck")) == "slow"


def test_his_own_request_counts_at_once_and_clears_the_streak():
    asked = turn(3, None, answer="", control=True, decision={"pace": "easier"})
    assert gear(turn(1), turn(2), asked) == "slow" and gear(turn(1), turn(2), asked, turn(4)) == "slow"
    assert tempo.after("steady", "harder") == "deep" and tempo.after("slow", "") == "slow"


def test_help_counts_as_stuck_and_assisted_answers_do_not_speed_up():
    hint = turn(1, None, answer="", control=True, decision={"help": {"level": 1}})
    more = turn(2, None, answer="", control=True, decision={"help": {"level": 2}})
    assert gear(hint, more) == "slow"
    helped = [turn(n, assisted={"level": 1}) for n in (1, 2)]
    assert gear(*helped) == "steady"


@pytest.mark.parametrize(("said", "clarity", "mark"), [
    ("这个我当时没太注意。我照着原文抄的，前后不一样就直接保留了。", "clear", -0.5),
    ("还原完整逻辑？这个……我当时其实没太考虑这个问题。我就是把每一步拆开。", "clear", -0.5),
    ("我先查单号，查到就直接返回旧结果。", "clear", 1),
    ("同学做的评估，我当时没细问。单步还是整体，这块我不太清楚，也没接触过评估。", "half", -0.5),
    ("主要看返回码，再看一眼日志里的耗时。", "half", 0),
    ("我想了一下，可能只存了一半？数据到底进没进库，我不太确定。", "stuck", -0.5),
])
def test_admitting_he_never_looked_into_it_counts_for_half(said, clarity, mark):
    assert tempo.signal(turn(1, clarity, answer=said)) == mark


@pytest.mark.parametrize(("said", "mark"), [
    ("其实我没用定时任务那种方式。我是直接在提交的时候比对两边的单号，对不上就记一条。", 1),
    ("这个当时没搞特别复杂的压测。我们先是看了对方文档里写的上限，然后我就按那个数配进去了。", 1),
    ("这个我没用过。我是照着文档配的。", -0.5),
    ("这个我确实不太清楚。因为之前做的时候，主要是用现成的脚本直接跑。", -0.5),
    ("这块没做压测。我们应该是用默认的上限。", -0.5),
])
def test_naming_what_he_did_instead_is_not_struggling(said, mark):
    assert tempo.signal({"turn_id": "t", "session_id": "s", "stage_id": "resume", "answer": said, "decision": {"clarity": "clear"}}) == mark
    assert guide.opens_short(said)


def test_talking_easily_about_himself_does_not_make_the_questions_harder():
    chat = [turn(n, stage_id="match") for n in (1, 2, 3)]
    assert gear(*chat) == "steady" and gear(*chat, turn(4), turn(5)) == "deep"


def test_a_question_given_up_on_counts_as_stuck():
    gone = turn(2, None, answer="", control=True, decision={"help": {"level": 0, "let_go": True}})
    assert tempo.signal(gone) == -1


def test_questions_waits_and_withdrawn_answers_are_left_out():
    aside = turn(2, None, answer="", control=True, decision={"explain": {"kind": "term"}})
    waiting = turn(5, None, next_action="wait")
    assert gear(turn(1), aside, waiting, turn(3)) == "deep"
    assert gear(turn(1), turn(2, retracted=True)) == "steady"
    # 更正之后按新说法算。
    assert gear(turn(1), turn(2), turn(3, "stuck", correction_of="t2")) == "steady"


# ---------------------------------------------------------------- 重排

PLAN = {"live": {"kind": "full"}, "session_id": "s", "stages": [
    {"id": "resume", "title": "项目经历", "minutes": 8}, {"id": "knowledge", "title": "专业知识", "minutes": 6},
    {"id": "design", "title": "系统设计", "minutes": 10}, {"id": "questions", "title": "反问", "minutes": 6}]}
CLOCK = {"session_id": "s", "revision": 3, "duration_minutes": 30, "status": "running", "stage_index": 0, "stage_start": 0, "stage_history": []}


def test_saved_time_goes_to_the_next_heavy_part_and_questions_keep_theirs():
    after = interview_plan.move_stage(CLOCK, PLAN, 4 * 60, [])
    assert after["minutes"] == {"knowledge": 6, "design": 14}
    assert after["replans"] == [{"at": 240, "stage_id": "resume", "why": "刚才这块提前聊完了",
                                 "changes": [{"id": "design", "title": "系统设计", "from": 10, "to": 14}]}]


def test_running_over_takes_from_the_longest_but_never_below_the_floor():
    after = interview_plan.move_stage(CLOCK, PLAN, 13 * 60, [])
    assert sum(after["minutes"].values()) == 11 and all(m >= 2 for m in after["minutes"].values())
    late = interview_plan.move_stage(CLOCK, PLAN, 25 * 60, [])
    assert late["minutes"]["knowledge"] == 4 and late["minutes"]["design"] == 6


def test_nothing_is_announced_when_nothing_moved():
    after = interview_plan.move_stage(CLOCK, PLAN, 8 * 60 + 20, [])
    assert "replans" not in after and "minutes" not in after


def test_favourites_get_the_extra_and_unwanted_parts_do_not():
    plan = {**PLAN, "approaches": [{"id": "a", "knob": "focus", "value": ["knowledge"], "say": "", "line": ""}]}
    assert interview_plan.move_stage(CLOCK, plan, 4 * 60, [])["minutes"]["knowledge"] == 10
    less = {**PLAN, "approaches": [{"id": "a", "knob": "minutes", "value": {"design": -2}, "say": "", "line": ""}]}
    assert interview_plan.move_stage(CLOCK, less, 4 * 60, [])["minutes"] == {"knowledge": 10, "design": 10}


def test_a_steady_run_is_the_reason_given():
    def why(*rows):
        return interview_plan.move_stage(CLOCK, PLAN, 4 * 60, [{**r, "stage_id": "resume"} for r in rows])["replans"][0]["why"]

    assert why(turn(1), turn(2, move_to="knowledge")) == "这一块你讲得具体"
    # 他点过难一点，又自己要往下走：不是因为讲得具体。
    harder = turn(1, None, control=True, answer="", decision={"pace": "harder"})
    skipped = turn(3, None, control=True, answer="", move_to="knowledge", decision={"intent": "pivot"})
    assert why(harder, turn(2), skipped) == why(turn(1), turn(2)) == "你想往下聊，这块提前收了"
    assert why(harder, turn(2, "half", move_to="knowledge")) == "刚才这块提前聊完了"


# ---------------------------------------------------------------- 引路级别和复盘


def test_help_is_counted_per_question():
    rows = [turn(1, None, control=True, question_id="q1", next_question_id="q1", decision={"help": {"level": 2}}),
            turn(2, None, question_id="q1", next_question_id="t2", decision={"help": {"level": 1}})]
    assert [guide.given(rows, "s", q) for q in ("q1", "t2", "q3")] == [2, 1, 0]
    assert guide.given([*rows, turn(3, reclaim_of="t1")], "s", "q1") == 0


def test_levels_stop_at_three_and_shallow_parts_at_one():
    assert [guide.next_level(n, "design") for n in range(4)] == [1, 2, 3, 0]
    assert [guide.next_level(n, "match", tell=True) for n in range(2)] == [1, 0]
    assert guide.next_level(1, "design", tell=True) == 3


def test_answers_given_after_help_are_not_counted_as_independent():
    rows = [{"turn_id": f"t{n}", "grade": "clear", **({"assisted": {"level": 1}} if n < 3 else {})} for n in range(4)]
    alone = [{"turn_id": f"t{n}", "grade": "clear"} for n in range(4)]
    assert notes.conclusion("s", alone, [], [])["level"] == "ready"
    helped = notes.conclusion("s", rows, [], [])
    assert helped["level"] == "close" and "其中3问是提示后答出的，不算独立答对" in helped["basis"]
    skill = next(iter(notes.SKILL_LABELS))
    assert [o["hinted"] for o in notes.oral_observations({"turns": [{**r, "skill": skill} for r in rows]})] == [True, True, True, False]
    text = notes.feedback_text({"turn_id": "t0", "assisted": {"level": 1}}, {"turns": [{"turn_id": "t0", "grade": "clear", "note": "说到了。"}]}, online=True)
    assert text.startswith("提示后答出。")
