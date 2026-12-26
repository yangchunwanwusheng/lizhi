"""算数口径的测试，不调模型。uv --directory backend run --locked --extra dev pytest -q ../benchmarks/interview_sim"""

import copy
import json

import pytest
from common import RECORDS, load, slim
from evolve_fit import ARMS, chances, compare, learned, one_person, who
from evolve_fit import Judge as FitJudge
from score import (
    Judge,
    Missing,
    aided_answers,
    answer_items,
    judge_metrics,
    measure,
    people,
    program_metrics,
    promises,
    sessions,
    stuck_items,
    table,
    tempo_at_fourth,
    verdict_items,
    verdict_metrics,
)

RUN, BACK = "这句我不凭印象说，真跑一遍再告诉你。那失败以后呢？", "你刚才问“默认重试三次”对不对。我真跑了一下，不是。你看看是哪一步？"


def say(text="继续。", **more):
    return {"followup_question": text, "answer": "做法是先查状态。", "next_action": "clarify", **more}


def turn(n, act, text="继续。", stage="knowledge", **more):
    return {"n": n, "stage_id": stage, "question": "？", "interviewer_said": f"第{n}问", "candidate": {"act": act, "say": f"第{n}答", "level": "会"}, "response": say(text, **more)}


def hint(level=1, **more):
    return say(control=True, answer="", decision={"help": {"level": level}}, **more)


def test_the_documented_numbers_come_out_of_the_records():
    r = measure("before")
    assert (r["program"]["turns"], r["program"]["latency_n"], r["program"]["latency_ms_median"], r["program"]["latency_ms_p90"]) == (197, 184, 2831, 4391)
    assert (r["judged"]["answered"]["all"]["yes"], r["judged"]["answered"]["all"]["agreed"]) == (9, 40)
    assert (r["judged"]["stuck"]["recovered"]["yes"], r["judged"]["stuck"]["recovered"]["agreed"]) == (6, 22)
    assert {a: c for a, _, c in table(r)}["答复用时中位数"].startswith("2.83秒")
    r = measure("after")
    assert (r["program"]["turns"], r["program"]["latency_n"], r["program"]["turns_over_10s"], r["program"]["request_failures"]) == (182, 174, 0, 0)
    assert {a: c for a, _, c in table(r)} == {
        "反问术语、题意、对不对，当场答到": "35/40", "面试官的回应里有事实错误": "0/40", "说不上来之后，两轮内说出实质内容": "7/17", "说不上来之后，面试官给了台阶": "15/17",
        "提示后的回答带标记": "31/31", "复盘里提示后答出的没标出来": "0处，看了1场", "第4次作答时快慢和真实水平一致": "3/6", "总时长和约定差多少": "7.1%",
        "凭空认定他做过、说过什么": "8/142", "重复问已经答过的": "0/142", "请求失败": "0/182", "答复用时中位数": "3.50秒（174轮，九成在4.54秒内）",
        "说对的人被说成错": "0次", "说错的人被说成对": "0次", "答应真跑却没回话": "没有样本"}


def test_a_changed_record_never_borrows_an_old_judgment():
    folder, rows = sessions("before")
    rows = copy.deepcopy(rows)
    next(t for t in rows[0]["turns"] if t["candidate"]["act"] == "ask_term")["response"]["followup_question"] += "改"
    with pytest.raises(Missing):
        judge_metrics(Judge(folder), people(), rows)


@pytest.mark.parametrize("name", ["before", "after"])
def test_every_cached_judgment_is_used(name):
    folder, rows = sessions(name)
    judge = Judge(folder)
    judge_metrics(judge, people(), rows)
    if name == "after":  # 改动前那一批没有判过“说他对不对”
        verdict_metrics(judge, rows)
    assert judge.touched == set(judge.cache)


def test_a_promise_counts_as_kept_only_when_someone_comes_back():
    p = promises([say(RUN), say(BACK), say(), say(RUN), say()])
    assert (p["promised"], p["replied"], p["unreplied_at"], p["turns_until_reply"]) == (2, 1, [3], [1])
    p = promises([say(RUN), say("你刚才问对不对的那句，我这边没跑出结论，先不算对，也不算错。那之后呢？")])
    assert (p["replied"], p["no_conclusion"]) == (1, 1)
    assert promises([say("刚才你说“三次”，我跑了一下，确实是这样。")])["promised"] == 0  # 没答应过，主动说的不算


@pytest.mark.parametrize(("turns", "want"), [
    ([hint(), say()], (1, 0)),
    ([hint(), say(control=True, answer=""), say(assisted={"level": 1})], (1, 1)),  # 中间问了一句词义
    ([hint(0), say()], (0, 0)),  # 放下这题不是给提示
    ([hint(), say(control=True, answer="", decision={"intent": "pivot"}), say()], (0, 0)),  # 换了题
])
def test_help_is_followed_to_the_next_real_answer(turns, want):
    assert aided_answers(turns) == want


def test_a_question_containing_a_fault_word_is_not_a_verdict():
    turns = [turn(1, "ask_check", "那然后呢？"), turn(2, "answer", "不对，-2取反还是真。哪一行会停？"), turn(3, "answer", "有没有出现过顺序不对的情况？"), turn(4, "answer", "好，明白了。下一步呢？")]
    assert [i["id"] for i in verdict_items([{"person": "D9", "turns": turns}])] == ["D9-1", "D9-2"]


def test_being_stuck_twice_on_one_question_is_one_event():
    turns = [turn(1, "stuck"), turn(2, "ask_hint"), turn(3, "answer"), turn(4, "stuck"), turn(5, "answer"), turn(6, "stuck", stage="questions")]
    assert [i["id"] for i in stuck_items([{"person": "D9", "turns": turns}])] == ["D9-1", "D9-4"]


def test_a_turn_that_failed_is_not_counted_as_an_unanswered_question():
    broken = {**turn(1, "ask_term"), "response": None}
    assert [i["id"] for i in answer_items([{"person": "D9", "turns": [broken, turn(2, "ask_how")]}])] == ["D9-2"]


def test_tempo_is_read_at_the_fourth_real_answer():
    turns = [turn(1, "think"), *(turn(n, "answer", decision={"tempo": {"gear": g}}) for n, g in enumerate(("steady", "steady", "steady", "slow", "deep"), 2))]
    assert tempo_at_fourth({"overall": "弱", "turns": turns}) == {"hidden": "弱", "gear": "slow", "match": True}
    assert tempo_at_fourth({"overall": "强", "turns": turns[:3]})["gear"] is None


def test_rule_only_replies_stay_out_of_the_latency():
    row = load(RECORDS / "before/D1.json")
    before = program_metrics([row])
    row["turns"].append({**copy.deepcopy(row["turns"][-1]), "n": 99, "latency_ms": 1, "response": {**say(), "engine": "rule"}})
    assert program_metrics([row])["latency_n"] == before["latency_n"]


def test_slimming_twice_changes_nothing():
    row = load(RECORDS / "before/D3.json")
    assert json.dumps(slim(row), sort_keys=True) == json.dumps(row, sort_keys=True)


PREFS = {"level": 1, "hint": "clue", "offer": "ask", "patience": "long", "form": "short", "tone": "easy"}


def test_rejected_and_stopped_habits_are_counted_apart():
    items = [{"knob": "hint", "value": "clue", "state": "on"}, {"knob": "form", "value": "plain", "state": "trying"}, {"knob": "tone", "value": "easy", "state": "off"},
             {"knob": "level", "value": 1, "state": "rejected"}, {"knob": "focus", "value": "x", "state": "on"}]
    got = learned({"learning": {"items": items}}, PREFS)
    assert [(i["knob"], i["right"]) for i in got["kept"]] == [("hint", True), ("form", False), ("focus", None)] and [i["knob"] for i in got["dropped"]] == ["tone", "level"]


def test_a_preference_counts_only_when_there_was_a_chance_to_meet_it():
    """没给提示就谈不上给对没有；开口要了再给，不算主动给。"""
    generated = {"wording": "generated"}
    turns = [turn(1, "answer", "先查哪儿？", decision=generated), turn(2, "stuck", "先看这一列。", decision={"help": {"level": 2}}), turn(3, "ask_hint", "先看那一列。", decision={"help": {"level": 1}}),
             turn(4, "think", "不急。", next_action="wait"), turn(5, "answer", "写好的转场，下一题呢？"), turn(6, "answer", "你说呢？", stage="questions", decision=generated)]
    got = chances({"turns": turns}, PREFS, {("none", 1): {"depth": "基础", "jargon": False, "scene": False, "warm": None}}, "none")
    assert got == {"level": [(1, True)], "hint": [(2, True), (3, False)], "offer": [(2, False)], "patience": [(4, True)], "form": [(1, True)], "tone": []}
    assert compare(got, got) == {"knobs": ["hint"], "before": 0.5, "after": 0.5}


def test_the_three_way_comparison_comes_out_of_the_records():
    folder = RECORDS / "evolve"
    judge = FitJudge(folder, False)  # 缺一条判定就会报错，不会去问模型
    rows = [one_person(judge, folder, p) for p in people().values()]
    met = {a: [sum(r["fit"][a][k][i] for r in rows for k in PREFS) for i in (0, 1)] for a in ARMS}
    assert met == {"none": [113, 255], "gated": [112, 263], "ungated": [137, 295]}
    gaps = {a: [(r["gain"][a]["after"] - r["gain"][a]["before"]) * 100 for r in rows] for a in ARMS[1:]}
    assert {a: (round(sum(g) / 6, 1), sum(x > 0 for x in g), sum(x < 0 for x in g)) for a, g in gaps.items()} == {"gated": (-3.2, 3, 3), "ungated": (-0.1, 3, 3)}
    assert {a: (sum(bool(i["right"]) for r in rows for i in r["learned"][a]["kept"]), sum(len(r["learned"][a]["kept"]) for r in rows)) for a in ARMS[1:]} == {"gated": (3, 8), "ungated": (5, 12)}
    assert sum(sum(v) for p in people().values() for v in who(judge, folder, p)["right"].values()) == 34
