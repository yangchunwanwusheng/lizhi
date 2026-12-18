"""Regression tests for the executable receipt check. No model or remote service."""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workflows.nodes import check_output_node
from workflows.receipt_review import ReceiptReview, compare


@pytest.mark.parametrize(("predicted", "observed", "prior", "expected"), [
    ("pass", "pass", "contradicted", "retract"),
    ("fail", "pass", "supported", "retract"),
    ("fail", "fail", "supported", "confirm"),
    ("pass", "fail", "contradicted", "confirm"),
    ("unknown", "pass", "contradicted", "unresolved"),
    ("pass", "unknown", "supported", "unresolved"),
    ("pass", "pass", "insufficient", "unresolved"),
])
def test_receipt_truth_is_independent_of_the_prior(predicted, observed, prior, expected):
    run = {"predicted": predicted, "observed": observed}
    assert compare(run, prior, "same", "same")[0] == expected
    assert compare(run, prior, "a", "b")[0] == "unresolved"
    assert compare(run, prior, "", "")[0] == "unresolved"


def test_review_keeps_the_first_decision_and_requires_a_cited_matching_receipt():
    params = {
        "checked": {"ok": True, "payload": {"evidence_ids": ["r"], "previous_change": "confirm"}},
        "comparison": {"receipt_id": "r", "predicted": "pass", "observed": "pass"},
        "receipt_ids": ["r"], "prior_verdict": "contradicted", "prior_snapshot": "s", "run_snapshot": "s",
    }
    node = ReceiptReview()
    result = asyncio.run(node.invoke(params, None, None))["verdict"]["payload"]
    assert result["previous_change"] == "retract" and result["workflow_previous_change"] == "confirm"
    assert params["checked"]["payload"]["previous_change"] == "confirm"
    for change in ({"receipt_ids": ["other"]}, {"receipt_ids": ["r", "other"]},
                   {"checked": {"ok": True, "payload": {"evidence_ids": ["other"]}}}):
        assert not asyncio.run(node.invoke({**params, **change}, None, None))["verdict"]["ok"]
    rejected = {"ok": False, "reason": "unread_citation"}
    assert asyncio.run(node.invoke({"checked": rejected}, None, None))["verdict"] == rejected


@pytest.mark.parametrize(("readiness", "verdict", "allowed", "expected"), [
    ("practice_permitted", "contradicted", True, "challenge"),
    ("speaking", "contradicted", True, "wait"),
    ("oral_only", "contradicted", True, "advance"),
    ("practice_permitted", "contradicted", False, "advance"),
    ("practice_permitted", "supported", True, "advance"),
])
def test_disagreement_only_invites_when_authorized(readiness, verdict, allowed, expected):
    result = check_output_node(
        purpose="interview_turn", evidence_types={"e1": "repository"}, authorized_ids=["e1"], used_ids=["e1"],
        allowed_actions=["verify_prediction"] if allowed else [], draft_evidence_ids=["e1"],
        draft_readiness=readiness, draft_evidence_state="resolved", draft_feasible_outputs=["pass"],
        draft_retained_quote="", draft_change_reason="", draft_summary="仅判断整组预测。",
        draft_verdict=verdict, draft_strengths=[], draft_gaps=[], draft_uncertainty="覆盖范围待确认", draft_next_step="",
    )
    assert result["payload"]["next_action"] == expected
