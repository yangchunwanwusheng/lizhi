"""他早先说过的话、岗位要求和刚说的是同一件事时，面试官拿不拿得出来用。模型是替身，看发给它的要求和后端放行的话。"""

import pytest

from proofpilot.domain import casefile, turn_rules
from tests.unit.test_guide_turns import setup, say

ASK = "单号会不会重复？"
SAID = "撞过一次，后来改过一次单号规则，加上了渠道编号。"
OLD = casefile.Item("past:t9", "past", "单号重复过吗？", "", at="2026-12-20T08:00:00Z",
                    say="问：单号重复过吗？ 他答：没有重复过，单号规则是商户简称加日期，不会撞。")
POSTING = casefile.Item("job:jd", "job", "招聘信息", "负责订单系统的稳定性。要求能说清单号规则和渠道编号怎么设计，做过压测的优先。")
FAR = casefile.Item("past:t8", "past", "怎么和同事配合？", "", at="2026-12-20T08:00:00Z", say="问：怎么和同事配合？ 他答：每天早上碰十分钟，谁卡住就先帮谁。")
LINE = "你之前说过规则是商户简称加日期、不会撞，这回说撞过，哪一处让你改了看法？"


def with_case(monkeypatch, *items, **options):
    plan, pace = setup(monkeypatch, **options)
    pace["case"] = casefile.Case(items=items, plan=plan)
    return plan, pace


def given(*ids, group="case"):
    return {"casefile": {"rows": list(ids), "given": ["job", "cv", "reply", group]}}


async def test_what_he_said_before_is_put_next_to_what_he_says_now(monkeypatch):
    out, sent = await say(with_case(monkeypatch, OLD, FAR), SAID, {"line": LINE, "basis_quote": "撞过一次", "evidence_ids": ["reply"], **given("past:t9", "past:t8")}, question=ASK)
    told = sent[0]["instruction"]
    assert "2026-12-20那场往期说过" in told and "商户简称加日期" in told and "不说成已经证实" in told and "每天早上碰十分钟" not in told
    assert out["followup_question"] == LINE and out["decision"]["recall"] == {"id": "past:t9", "used": True}
    assert "past:t9" in [r["id"] for r in out["decision"]["case_refs"]]


async def test_nothing_is_dragged_in_when_it_is_a_different_matter(monkeypatch):
    out, sent = await say(with_case(monkeypatch, FAR), SAID, {"line": "加上渠道编号以后，老单号怎么办？", "basis_quote": "渠道编号", **given("past:t8")}, question=ASK)
    assert "每天早上碰十分钟" not in sent[0]["instruction"] and "recall" not in out["decision"]


async def test_not_using_it_is_recorded_as_not_used(monkeypatch):
    out, _ = await say(with_case(monkeypatch, OLD), SAID, {"line": "加上渠道编号以后，老单号怎么办？", "basis_quote": "渠道编号", **given("past:t9")}, question=ASK)
    assert out["decision"]["recall"] == {"id": "past:t9", "used": False}


async def test_the_same_old_words_are_brought_up_only_once(monkeypatch):
    def row(n, recall):
        return {"turn_id": f"r{n}", "session_id": "s", "stage_id": "resume", "question": f"第{n}问？", "answer": f"第{n}段回答，讲的是超时重试。",
                "followup_question": "接着呢？", "next_action": "clarify", "decision": {"intent": "ask", **({"recall": recall} if recall else {})}}

    used = {"id": "past:t9", "used": True}
    for turns in ([row(1, used)], [row(1, used), row(2, None)]):
        _, sent = await say(with_case(monkeypatch, OLD), SAID, given("past:t9"), turns=turns, question=ASK)
        assert "商户简称加日期" not in sent[0]["instruction"]


async def test_the_posting_steers_the_question_but_is_not_his_experience(monkeypatch):
    ctx = with_case(monkeypatch, POSTING)
    good = "岗位要求能说清单号规则怎么设计，你当时为什么选渠道编号？"
    out, sent = await say(ctx, SAID, {"line": good, "basis_quote": "渠道编号", **given("job:jd#1", group="job")}, question=ASK)
    assert "岗位材料里写着" in sent[0]["instruction"] and out["followup_question"] == good
    out, _ = await say(with_case(monkeypatch, POSTING), SAID, {"line": "岗位看重单号规则，你压测的时候怎么测的？", "basis_quote": "渠道编号", **given("job:jd#1", group="job")}, question=ASK)
    assert "压测" not in out["followup_question"]


@pytest.mark.parametrize("word", ["算出", "挑出", "找出", "看出", "写出"])
def test_doing_words_are_not_the_name_of_a_project(monkeypatch, word):
    """“误停一次浪费六米布，这六米是怎么算出来的”用的是他早先的话，原来被当成在说别的项目。"""
    from proofpilot.domain import interview_catalog

    plan, _ = setup(monkeypatch)
    plan["material"]["dossier"]["projects"] = [{"name": "验布", "contribution": "我负责判断疵点。", "stack": "", "result": "", "quote": ""},
                                                {"name": "读表", "contribution": f"我负责从照片里{word}指针读数。", "stack": "", "result": "", "quote": ""}]
    own = turn_rules.project_terms(interview_catalog.catalog_for(plan, (), "s"))
    assert not any(word in words for words in own.values()) and any("指针" in words for words in own.values())
