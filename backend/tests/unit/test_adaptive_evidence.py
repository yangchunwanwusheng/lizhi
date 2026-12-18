"""候选人原话、输入选择、执行许可与预测分别核对。"""

from copy import deepcopy

import pytest

from proofpilot.domain.counterfactual.contrast import distinguish_rule
from proofpilot.domain.counterfactual.retry_probe import (
    answer_retry_probe,
    offer_retry_probe,
    retry_task,
    select_retry_probe,
)
from proofpilot.domain.source_practice import (
    apply_plan,
    comparison_input,
    focused_task,
    offer_rule_check,
    plan_prediction,
    project_probe,
    run_snapshot,
)


def pages():
    """同一已知样例，两种取整在相邻页上给出不同预测。"""
    code = "def pages(n):\n    return (n + 2) // 3"
    probe = project_probe("pages.py", code, ["assert pages(3) == 1"])
    turn = dict(
        turn_id="original",
        verdict="supported",
        next_action="advance",
        retained_quote="除以三向下取整",
        rule_expression="x // 3",
        rule_summary="除以三向下取整",
    )
    offer_rule_check(turn, probe, turn["retained_quote"])
    return probe, turn


def test_partition_reduces_worst_group_without_disclosing_outputs():
    probe, turn = pages()
    offer = turn["rule_offer"]
    assert offer["input"] == 4 and "actual" not in offer and "expected" not in offer
    stat = offer["selection"]
    assert stat["max_remaining"] == 3 < stat["nearest_remaining"] == 4
    assert stat["eligible_inputs"] > 1 and stat["behaviors"] == 5
    assert distinguish_rule(probe["before_code"], probe["project_task"], "(x + 2) // 3") is None


@pytest.mark.parametrize(
    "prediction,allowed,action",
    [
        ("1", True, "verify_boundary"),
        ("1", False, "discuss_boundary"),
        ("2", True, "explain_revision"),
        ("None", True, "clarify_value"),
    ],
)
def test_same_rule_different_next_action(prediction, allowed, action):
    probe, prior = pages()
    plan = plan_prediction(probe, prior, prediction, available=allowed)
    assert plan["action"] == action
    result = dict(route_basis=action, next_action="challenge" if action == "verify_boundary" else "clarify")
    apply_plan(result, probe, plan)
    if action == "verify_boundary":
        assert result["assessment_snapshot"] != probe["assessment_snapshot"]
        task = focused_task(probe, plan)
        assert task["tests"][0]["input"] == [4] and task["tests"][0]["expected"] == 1
        assert probe["project_task"]["tests"][0]["input"] == [3]
        assert result["assessment_snapshot"] == run_snapshot(probe["lab_id"], task, probe["before_code"])
        assert (
            comparison_input({**result, "answer": "本人的原话"}, {"attempt_id": "a", "suite_passed": False})[
                "predicted"
            ]
            == "pass"
        )
    else:
        assert result["verdict"] == "ungraded" and "challenge_goal" not in result


def test_focus_cannot_be_reassigned_or_forced_after_wait():
    probe, prior = pages()
    plan = plan_prediction(probe, prior, "1", available=True)
    for status in ["wait", "clarify"]:
        result = dict(next_action=status)
        apply_plan(result, probe, plan)
        assert result["next_action"] == status and "challenge_goal" not in result
    with pytest.raises(ValueError):
        focused_task({**probe, "assessment_snapshot": "unrelated"}, plan)
    with pytest.raises(ValueError):
        plan_prediction(probe, prior, "pages(4)", available=True)


@pytest.mark.parametrize(
    "focus,count,expected",
    [
        ("retry", 2, "replay"),
        ("ignore_payload", 2, "conflict"),
        ("global_id", 2, "accept"),
        ("fingerprint_only", 2, "accept"),
        ("overwrite", 3, "replay"),
    ],
)
def test_followup_and_execution_have_identical_deliveries(focus, count, expected):
    probe = select_retry_probe(focus)
    assert probe["answer_id"] == expected and probe["steps"] == count
    first, second = probe["records"][:2]
    assert sum(a != b for a, b in zip(first, second, strict=True)) == (0 if focus == "retry" else 1)
    name, task = retry_task(focus)
    assert name.startswith("retry-") and len(task["tests"]) >= 5
    (case,) = (c for c in task["tests"] if c["name"] == task["focus_test"])
    assert case["input"] == [probe["records"]]
    assert case["expected"][0][-1] == expected


def test_malformed_or_unissued_probes_and_unconfirmed_predictions():
    draft = dict(retained_quote="只用请求号", turn_id="turn-1", retry_focus="ignore_payload", next_action="clarify")
    assert not offer_retry_probe(draft.copy(), "另一个人的说法")
    assert not offer_retry_probe(dict(draft, next_action="wait"), "只用请求号")
    assert offer_retry_probe(draft, "只用请求号")
    assert draft["verdict"] == "ungraded" and "answer_id" not in draft["verify_prompt"]
    assert answer_retry_probe("我想更正一下", draft, "e1", allow_invite=True) is None
    stale = deepcopy(draft)
    stale["verify_prompt"]["choices"].pop()
    assert answer_retry_probe("重放首次结果", stale, "e1", allow_invite=True) is None
    for text, consent, expected in [
        ("重放首次结果", False, "clarify"),
        ("拒绝这次冲突", True, "clarify"),
        ("重放首次结果", True, "challenge"),
    ]:
        next_turn = answer_retry_probe(text, draft, "e1", allow_invite=consent)
        assert next_turn["next_action"] == expected
