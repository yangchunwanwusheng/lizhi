"""外部输入和证据范围的独立负例，不以字段存在代替结果可信。"""

import json
from types import SimpleNamespace

import pytest

from proofpilot.domain.contracts import validate_command, validate_result
from proofpilot.domain.model_context import build_context
from proofpilot.core.errors import InvalidInputError


@pytest.mark.parametrize(
    "action,payload",
    [
        ("submit", {"task_id": [], "source": "select 1"}),
        ("hint", {"task_id": {}}),
        ("answer", {"question_id": "q", "text": {"text": "伪文本"}}),
        ("confirm_material", {"record_id": "m", "text": ["伪材料"]}),
        ("repository", {"url": "https://github.com/a/b", "claim_ids": [True]}),
        ("repository", {"url": "https://github.com/a/b", "claim_ids": ["c"], "source_kind": "reviewed"}),
        ("pause", {"unexpected": "ignored"}),
    ],
)
def test_invalid_commands_are_domain_errors(action, payload):
    with pytest.raises(InvalidInputError):
        validate_command(action, payload)


@pytest.mark.parametrize(
    "kind,value",
    [
        ("attempt", {"passed": "false"}),
        ("question", {"question": "   ", "evidence_ids": []}),
        ("assessment", {"verdict": "excellent", "summary": "结论", "evidence_ids": []}),
        ("question", {"question": "解释实现", "evidence_ids": [1]}),
        ("unknown", {}),
    ],
)
def test_invalid_results_cannot_publish(kind, value):
    with pytest.raises(ValueError):
        validate_result(kind, value)


def test_citations_must_belong_to_supplied_snapshot():
    with pytest.raises(ValueError):
        validate_result("question", {"question": "解释实现", "evidence_ids": ["other"]}, allowed_ids={"mine"})


@pytest.mark.parametrize("kind,text_field", [("question", "question"), ("assessment", "summary")])
def test_empty_citations_cannot_publish(kind, text_field):
    """无引用结果即使通过模型网关也不能成为业务事实。"""
    value = {
        text_field: "没有证据的结论",
        "verdict": "supported",
        "evidence_ids": [],
        "strengths": [],
        "gaps": [],
        "next_step": "补充引用后核对",
        "uncertainty": "本次没有项目证据",
    }
    with pytest.raises(ValueError, match="引用格式"):
        validate_result(kind, value, allowed_ids={"mine"})


def row(identity, kind, **data):
    return SimpleNamespace(id=identity, kind=kind, data=data)


def test_interview_targets_one_project_and_rotates_after_answer():
    records = [
        row("a", "claim", text="项目 A"),
        row("b", "claim", text="项目 B"),
        row("ea", "evidence", claim_ids=["a"], path="a.py", excerpt="A"),
        row("eb", "evidence", claim_ids=["b"], path="b.py", excerpt="B"),
    ]
    first = build_context(records, action="interview")
    assert first["claim_ids"] == ["a"]
    assert first["claim"] == "项目 A"
    assert [item["id"] for item in first["evidence"]] == ["ea"]
    records += [
        row("q", "question", question="项目 A 的问题", claim_ids=["a"], evidence_ids=["ea"]),
        row("answer", "answer", question_id="q", text="项目 A 的回答"),
    ]
    second = build_context(records, action="interview")
    assert second["claim_ids"] == ["b"]
    assert second["claim"] == "项目 B"
    assert [item["id"] for item in second["evidence"]] == ["eb"]
    assert second["history"] == []
    assert {"a", "ea", "q", "answer"}.isdisjoint(second["context_ids"])


def test_answer_assessment_prefers_saved_question_target_to_cross_project_citation():
    records = [
        row("a", "claim", text="项目 A"),
        row("b", "claim", text="项目 B"),
        row("ea", "evidence", claim_ids=["a"], path="a.py", excerpt="A"),
        row("eb", "evidence", claim_ids=["b"], path="b.py", excerpt="B"),
        row("q", "question", question="项目 B 的问题", claim_ids=["b"], evidence_ids=["a", "eb"]),
        row("answer", "answer", question_id="q", text="项目 B 的回答"),
    ]
    context = build_context(records, action="assess", target_id="answer")
    assert context["claim"] == "项目 B"
    assert [item["id"] for item in context["evidence"]] == ["eb"]
    assert {"a", "ea"}.isdisjoint(context["context_ids"])


@pytest.mark.parametrize("extra_claims", [[], [row("c", "claim", text="项目 C")]], ids=["history", "coverage"])
def test_ambiguous_legacy_question_is_not_a_turn_of_either_claim(extra_claims):
    """旧题同时引用两个主张，不能进入单主张追问或增加其覆盖次数。"""
    records = [
        row("a", "claim", text="项目 A"),
        row("b", "claim", text="项目 B"),
        *extra_claims,
        row("ea", "evidence", claim_ids=["a"], path="a.py", excerpt="A"),
        row("eb", "evidence", claim_ids=["b"], path="b.py", excerpt="B"),
        row("old", "question", question="历史混合问题", evidence_ids=["ea", "eb"]),
        row("reply", "answer", question_id="old", text="只谈项目 B 的回答"),
    ]
    context = build_context(records, action="interview")
    assert context["claim_ids"] == ["a"]
    assert context["history"] == []
    assert set(context["context_ids"]) == {"a", "ea"}


def test_claim_assessment_does_not_use_first_projects_evidence():
    records = [row("a", "claim", text="项目 A"), row("b", "claim", text="项目 B")]
    records += [row(f"a{i}", "evidence", claim_ids=["a"], path="a.py", excerpt="A") for i in range(10)]
    records += [row("b1", "evidence", claim_ids=["b"], path="b.py", excerpt="B")]
    context = build_context(records, action="assess", target_id="b")
    assert [item["id"] for item in context["evidence"]] == ["b1"]
    assert context["claim"] == "项目 B"
    assert "a" not in context["context_ids"]


def test_answer_assessment_keeps_its_question_after_later_conversation():
    records = [
        row("c", "claim", text="原项目"),
        row("q", "question", question="原问题", context_ids=["c"]),
        row("a", "answer", question_id="q", text="原回答"),
    ]
    records += [row(f"q{i}", "question", question="无关问题", context_ids=[]) for i in range(20)]
    context = build_context(records, action="assess", target_id="a")
    assert context["question"] == "原问题"
    assert context["answer"] == "原回答"
    assert context["history"] == []
    assert set(context["context_ids"]) == {"c", "q", "a"}


@pytest.mark.parametrize("citation", ["project-a", "evidence-a"])
def test_answer_assessment_only_uses_projects_cited_by_question(citation):
    records = [
        row("project-a", "claim", text="项目 A"),
        row("project-b", "claim", text="项目 B"),
        row("evidence-a", "evidence", claim_ids=["project-a"], path="a.py", excerpt="A"),
        row("evidence-b", "evidence", claim_ids=["project-b"], path="b.py", excerpt="B"),
        row(
            "q",
            "question",
            question="项目 A 如何实现？",
            evidence_ids=[citation],
            context_ids=["project-a", "project-b", "evidence-a", "evidence-b"],
        ),
        row("a", "answer", question_id="q", text="项目 A 的实现"),
    ]
    context = build_context(records, action="assess", target_id="a")

    assert context["claim"] == "项目 A"
    assert [item["id"] for item in context["evidence"]] == ["evidence-a"]
    assert set(context["context_ids"]) == {"project-a", "evidence-a", "q", "a"}


def test_foundational_answer_assessment_does_not_inherit_project_context():
    records = [
        row("project", "claim", text="无关项目"),
        row("q", "question", question="基础题", evidence_ids=[], context_ids=["project"], track="foundational"),
        row("a", "answer", question_id="q", text="基础题回答"),
    ]
    context = build_context(records, action="assess", target_id="a")

    assert context["claim"] == ""
    assert context["evidence"] == []
    assert set(context["context_ids"]) == {"q", "a"}


def test_foundational_answer_assessment_uses_vetted_question_reference():
    from proofpilot.domain.agent_content import FOUNDATIONAL_QUESTIONS

    item = FOUNDATIONAL_QUESTIONS[0]
    records = [
        row("project", "claim", text="无关项目"),
        row(
            "q",
            "question",
            question=item["prompt"],
            question_bank_id=item["id"],
            evidence_ids=[],
            context_ids=["project"],
            track="foundational",
        ),
        row("a", "answer", question_id="q", text="应用核对参数后执行，并回传调用结果。"),
    ]
    context = build_context(records, action="assess", target_id="a")

    assert context["claim"] == ""
    assert set(context["context_ids"]) == {"q", "a"}
    [evidence] = context["evidence"]
    assert (evidence["id"], evidence["source_type"], evidence["admissible"]) == ("q", "question_rubric", False)
    assert all(point in evidence["excerpt"] for point in item["rubric"])


def test_legacy_comparison_uses_only_original_excerpts_and_requires_review_for_verdict():
    records = [
        row("project", "claim", text="项目"),
        row("personal", "evidence", claim_ids=["project"], path="personal.py", excerpt="个人实现"),
        row("reference", "evidence", claim_ids=["project"], path="reference.py", excerpt="参考实现"),
    ]
    records += [row(f"new-{index}", "evidence", claim_ids=["project"], path="new.py", excerpt="其他片段") for index in range(9)]
    records += [
        row("q", "question", question="对照个人与参考实现", evidence_ids=["personal", "reference"], track="reference_compare"),
        row("a", "answer", question_id="q", text="对照回答"),
    ]
    context = build_context(records, action="assess", target_id="a")

    assert [item["id"] for item in context["evidence"]] == ["personal", "reference"]
    assert not context["comparison_reviewed"]


@pytest.mark.parametrize("mode", ["training", "practice"])
def test_followup_history_keeps_complete_turns_and_only_visible_feedback(mode):
    records = [row("c", "claim", text="项目"), row("old", "question", question="最旧问题")]
    records += [row(f"q{i}", "question", question=f"历史问题{i}") for i in range(3)]
    records += [
        row("skip-q", "question", question="跳题原文", mode="training"),
        row("s", "skip", question_id="skip-q"),
        row("practice-q", "question", question="实战原题", mode="practice"),
        row("practice-a", "answer", question_id="practice-q", text="实战作答"),
        row("hidden", "assessment", target_id="practice-a", mode="training", gaps=["实战评价"]),
        row("train-q", "question", question="训练原题", mode="training"),
        row("a1", "answer", question_id="train-q", text="首答"),
        row("f1", "assessment", target_id="a1", mode="training", gaps=["已被重答替换的评价"]),
        row("a2", "answer", question_id="train-q", text="重答"),
        row("f2", "assessment", target_id="a2", mode="training", gaps=["核对运行结果"]),
    ]
    context = build_context(records, action="interview", mode=mode)
    turns = [json.loads(turn) for turn in context["history"]]
    assert len(turns) == 6
    assert turns[-3] == {"问题": "跳题原文", "状态": "已跳过"}
    assert turns[-2] == {"问题": "实战原题", "状态": "已回答", "回答": "实战作答"}
    expected = {"问题": "训练原题", "状态": "已回答", "回答": "重答"}
    if mode == "training":
        expected["模型指出的待核对点"] = ["核对运行结果"]
    assert turns[-1] == expected
    assert {"s", "a2"} <= set(context["context_ids"])
    assert {"old", "a1", "f1", "hidden"}.isdisjoint(context["context_ids"])
    assert ("f2" in context["context_ids"]) == (mode == "training")


def test_unrelated_code_does_not_hide_self_declaration():
    records = [
        row("a", "claim", text="项目 A"),
        row("b", "claim", text="项目 B"),
        row("e", "evidence", claim_ids=["a"], path="a.py", excerpt="A"),
    ]
    context = build_context(records, action="assess", target_id="b")
    assert context["evidence"][0]["id"] == "b"
    assert context["evidence"][0]["source_type"] == "self_declared"


def test_disputed_question_does_not_reuse_earlier_feedback_in_followup():
    records = [
        row("c", "claim", text="设计遥测采集系统"),
        row("q", "question", question="丢包后为何可以恢复不存在的观测值？", mode="training"),
        row("a1", "answer", question_id="q", text="丢失的观测无法直接恢复。"),
        row("f1", "assessment", target_id="a1", mode="training", gaps=["未解释恢复原始数据"]),
        row("a2", "answer", question_id="q", text="题设不成立，只能标记数据缺失。", question_disputed=True),
        row("a3", "answer", question_id="q", text="区分插值与原始观测。"),
        row("f3", "assessment", target_id="a3", mode="training", gaps=["旧评估不应使用"]),
    ]
    context = build_context(records, action="interview", mode="training")
    assert json.loads(context["history"][-1]) == {
        "问题": "丢包后为何可以恢复不存在的观测值？",
        "状态": "已回答",
        "回答": "区分插值与原始观测。",
        "用户质疑题目（尚未核实）": "题设不成立，只能标记数据缺失。",
    }
    assert {"f1", "f3"}.isdisjoint(context["context_ids"])


def test_dispute_flag_requires_boolean():
    validate_command("answer", {"question_id": "q", "text": "题目前提存疑", "question_disputed": True})
    with pytest.raises(InvalidInputError):
        validate_command("answer", {"question_id": "q", "text": "题目前提存疑", "question_disputed": "true"})


def test_comparison_turn_does_not_affect_personal_followup_selection_or_history():
    records = [
        row("first", "claim", text="第一个项目"),
        row("second", "claim", text="第二个项目"),
        row("compare", "question", question="对照两侧", track="reference_compare", claim_ids=["first"], mode="training"),
        row("answer", "answer", question_id="compare", text="对照回答"),
        row("feedback", "assessment", target_id="answer", mode="training", gaps=["旧单侧反馈"]),
    ]
    context = build_context(records, action="interview", mode="training")
    assert context["claim"] == "第一个项目"
    assert context["history"] == []
    assert {"compare", "answer", "feedback"}.isdisjoint(context["context_ids"])
