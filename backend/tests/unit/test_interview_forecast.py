"""Only verified pre-close observations may forecast the first eligible retest."""

from types import SimpleNamespace

import pytest

from proofpilot.domain.interview_forecast import freeze, review, task_digest
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS as LABS

TARGET = "lab-py-eval-audit-retest-1"


def row(key, kind, **data):
    return SimpleNamespace(id=key, kind=kind, data=data)


def history():
    turn = row(
        "turn",
        "counterfactual_turn",
        session_id="s",
        assessment_snapshot="frozen",
        answer="我预测至少一项不通过。",
        skill_domain="eval-evidence",
        verdict="contradicted",
    )
    receipt = dict(
        attempt_id="run", session_id="s", run_snapshot="frozen", suite_passed=False, hinted=False, trial_count=0
    )
    run = row(
        "run",
        "attempt",
        challenge_turn_id="turn",
        challenge_receipt=receipt,
        skill_id="eval-evidence",
        execution="completed",
        split="train",
        task_id="training",
    )
    return [turn, run]


def finish():
    return row(
        "end",
        "event",
        session_id="s",
        action="studio_interview",
        status="finished",
        transfer_forecasts=freeze("s", history(), LABS, set()),
    )


def attempt(**fields):
    data = dict(
        task_id=TARGET,
        skill_id="eval-evidence",
        execution="completed",
        passed=False,
        independent_retest=True,
        forecast_event="end",
        task_digest=task_digest(TARGET, LABS[TARGET]),
    )
    return row("test", "attempt", **(data | fields))


def test_receipt_beats_initial_judgment_and_repeats_cannot_replace_first_result():
    records = history()
    plans = freeze("s", records + records, LABS, set())
    assert len(plans) == 1 and plans[0]["probability"] == 0.6 and len(plans[0]["evidence"]) == 1
    close = finish()
    (pending,) = review([close], LABS)
    assert pending["status"] == "pending" and "probability" not in pending
    (result,) = review([close, attempt(), attempt(passed=True)], LABS)
    assert result["passed"] is False and result["brier"] == 0.36
    assert result["digest"] == pending["digest"]
    close.data["transfer_forecasts"][0]["probability"] = 0.01
    assert review([close, attempt()], LABS)[0]["status"] == "invalid"


@pytest.mark.parametrize(
    "change",
    [
        dict(run_snapshot="different"),
        dict(trial_count=1),
        dict(hinted=True),
        dict(suite_passed=None),
        dict(session_id="other"),
        dict(attempt_id="other"),
    ],
)
def test_no_assisted_or_mismatched_evidence(change):
    rows = history()
    rows[-1].data["challenge_receipt"].update(change)
    assert not freeze("s", rows, LABS, set())


@pytest.mark.parametrize(
    "status,change",
    [
        ("unlinked", dict(forecast_event=None)),
        ("exposed", dict(hinted=True)),
        ("exposed", dict(seen_elsewhere=True)),
        ("changed", dict(task_digest="other")),
        ("incomplete", dict(execution="timeout")),
        ("intervened", dict(task_id="another")),
    ],
)
def test_exclusion_cannot_be_erased_by_later_pass(status, change):
    (item,) = review([finish(), attempt(**change), attempt(passed=True)], LABS)
    assert item["status"] == status and "brier" not in item


def test_scope_and_expiration():
    records = history()
    assert not freeze("s", records, LABS, {"training"})
    assert not freeze("s", [row("old", "attempt", task_id="training"), *records], LABS, set())
    assert freeze("s", records, LABS, {TARGET})[0]["lab_id"] != TARGET
    assert freeze("s", [attempt(), *records], LABS, set())[0]["lab_id"] != TARGET
    records[0].data.update(answer="我还没想好。")
    assert not freeze("s", records, LABS, set())
    started = row("new", "event", action="studio_interview", status="running", session_id="other")
    assert review([finish(), started, attempt()], LABS)[0]["status"] == "expired"
    changed = {**LABS, TARGET: {**LABS[TARGET], "prompt": "different contract"}}
    assert review([finish()], changed)[0]["status"] == "changed"
