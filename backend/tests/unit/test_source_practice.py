"""原文件与训练测试必须同时一致，才有可能复核原判。"""

from copy import deepcopy

from proofpilot.domain.challenges import TASKS
from proofpilot.domain.source_practice import comparison_input, make_probe, run_snapshot

LAB = "agent-python-idempotent-deliveries"
TASK = TASKS[LAB]
SOURCE = TASK["starter"]


def test_source_and_suite_are_both_bound():
    prompt = make_probe("worker.py", SOURCE, {LAB: TASK})
    key = prompt["assessment_snapshot"]
    assert key == run_snapshot(LAB, TASK, SOURCE)
    assert key != run_snapshot(LAB, TASK, SOURCE + "\n")
    changed = deepcopy(TASK)
    changed["tests"][0]["input"] = [[1]]
    assert key != run_snapshot(LAB, changed, SOURCE)
    assert key != run_snapshot("other", TASK, SOURCE)
    assert make_probe("worker.py", SOURCE, {LAB: {**TASK, "split": "retest"}}) is None
    assert make_probe("worker.py", "import os\n" + SOURCE, {LAB: TASK}) is None
    assert make_probe("worker.py", SOURCE.replace("process_deliveries", "other"), {LAB: TASK}) is None


def test_review_needs_a_specific_prediction_and_a_completed_matching_run():
    prior = dict(answer="我预测全部通过。", verdict="contradicted", assessment_snapshot="suite:1")
    receipt = dict(run_snapshot="suite:1", suite_passed=True, attempt_id="run-1")
    assert comparison_input(prior, receipt) == {"receipt_id": "run-1", "predicted": "pass", "observed": "pass"}
    assert comparison_input(dict(prior, answer="我预测至少一项不通过。我同意实战验证。"), receipt)["predicted"] == "fail"
    assert comparison_input(prior, dict(receipt, suite_passed=None))["observed"] == "unknown"
    assert comparison_input(dict(prior, answer="我预测全部通过。不对，我收回。"), receipt)["predicted"] == "unknown"
