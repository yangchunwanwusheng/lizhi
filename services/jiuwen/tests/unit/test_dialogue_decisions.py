"""向原生工作流校验节点重放语义输入；不把流畅、时延或设备权限当作证据。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workflows.nodes import check_output_node


def decide(intent="answer", need="runnable", permitted=True, **kwargs):
    fields = {
        "purpose": "stage_dialogue",
        "authorized_ids": ["role", "prior"],
        "used_ids": ["role", "prior"],
        "allowed_actions": ["invite_practice"] if permitted else [],
        "answer": "我会重复投递，对照记录数。",
        "draft_intent": intent,
        "draft_anchor": "我会重复投递",
        "draft_need": need,
        "draft_link": "independent",
        "draft_next_step": "你会如何对照记录数？",
        "draft_reason": "核对实际次数",
        "draft_summary": "提出了检验方法。",
        "draft_unresolved": "记录数尚未核实。",
        "draft_evidence_ids": ["role"],
    }
    return check_output_node(**{**fields, **kwargs})


@pytest.mark.parametrize(
    ("intent", "need", "allowed", "result"),
    [
        ("withdraw", "runnable", True, "wait"),
        ("thinking", "runnable", True, "wait"),
        ("clarify_question", "runnable", True, "clarify"),
        ("oral_only", "runnable", True, "clarify"),
        ("correct", "runnable", True, "clarify"),
        ("correct", "resolved", True, "advance"),
        ("answer", "reconcile", True, "clarify"),
        ("propose_test", "runnable", False, "clarify"),
        ("propose_test", "runnable", True, "challenge"),
        ("answer", "scope", True, "clarify"),
        ("answer", "contrast", True, "clarify"),
        ("answer", "measurement", True, "clarify"),
        ("answer", "resolved", True, "advance"),
    ],
)
def test_current_intent_and_experimental_evidence_are_independent(intent, need, allowed, result):
    r = decide(intent, need, allowed)
    assert r["ok"] and r["payload"]["next_action"] == result


def test_evidence_link_and_invitation_are_not_issued_for_invented_quotes():
    r = decide(draft_anchor="我已验证没有问题", draft_link="addressed", draft_evidence_ids=["prior"])
    assert r["payload"]["next_action"] == "clarify"
    assert r["payload"]["anchor"] == "" and r["payload"]["link"] == "independent"
    assert decide(draft_link="continues")["payload"]["link"] == "independent"
    assert decide(draft_link="addressed", draft_evidence_ids=["prior"])["payload"]["link"] == "addressed"


def test_candidate_question_does_not_become_an_exercise():
    assert (
        decide("answer", "none", allowed_actions=["answer_employer"], draft_anchor="")["payload"]["next_action"]
        == "answer"
    )
    assert (
        decide("thinking", "none", allowed_actions=["answer_employer"], draft_anchor="")["payload"]["next_action"]
        == "wait"
    )


def test_recommendations_cannot_invent_a_task_or_open_a_lab():
    for choice in ("task1", "keep"):
        r = decide(allowed_actions=["task1", "stop"], draft_exercise=choice)
        assert r["ok"] and r["payload"]["next_action"] == "clarify"
    for choice in ("forged", "stop"):
        assert decide(allowed_actions=["task1", "stop"], draft_exercise=choice)["reason"] == "exercise_not_allowed"


def test_failure_mode_coverage_needs_three_distinct_exact_excerpts():
    case = {
        "answer": "索引更新会使原有映射失效，导致系统低估召回。我用相同样本重放两版。",
        "draft_trigger_quote": "索引更新会使原有映射失效",
        "draft_effect_quote": "低估召回",
        "draft_check_quote": "用相同样本重放两版",
        "draft_anchor": "原有映射失效",
    }
    result = decide(need="mechanism", **case)["payload"]
    assert result["next_action"] == "advance" and result["unresolved"] == ""
    assert result["coverage"]["check"] == "用相同样本重放两版"
    assert "check_quote" not in result
    for changed in ("", "这个结果是对的", "低估召回", "原有映射失效"):
        result = decide(need="mechanism", **{**case, "draft_check_quote": changed})["payload"]
        assert "coverage" not in result and result["next_action"] == "clarify"
    for intent, need, action in [
        ("thinking", "measurement", "wait"),
        ("answer", "reconcile", "clarify"),
        ("oral_only", "measurement", "clarify"),
    ]:
        result = decide(intent, need, **case)["payload"]
        assert "coverage" not in result and result["next_action"] == action
    result = decide(need="scope", allowed_actions=["task1"], draft_exercise="task1", **case)["payload"]
    assert result["next_action"] == "advance" and result["exercise"] == "task1"
    assert decide(need="scope", allowed_actions=["task1"], draft_exercise="forged", **case)["ok"] is False


@pytest.mark.parametrize("intent,action", [("ask_employer", "answer"), ("thinking", "wait"), ("withdraw", "wait"), ("no_questions", "finish")])
def test_employer_contract_returns_only_topic_and_excerpt(intent, action):
    fields = {
        "purpose": "stage_dialogue",
        "authorized_ids": ["role"],
        "used_ids": ["role"],
        "allowed_actions": ["answer_employer"],
        "draft_intent": intent,
        "draft_employer_topic": "hiring",
        "draft_employer_kind": "fact",
        "draft_employer_quote": "",
        "draft_evidence_ids": ["role"],
        "draft_next_step": "一定录取你。",
    }
    result = check_output_node(**fields)
    assert result["ok"] and result["payload"]["next_action"] == action
    assert "next_step" not in result["payload"]
    assert result["payload"]["employer_reply"] == ""
    said = "这点我不清楚。可以问招聘同事，后面还有几轮。"
    assert check_output_node(**fields, draft_employer_reply=said)["payload"]["employer_reply"] == said
    fields["allowed_actions"] = ["invite_practice"]
    assert check_output_node(**fields)["reason"] == "wrong_stage"
