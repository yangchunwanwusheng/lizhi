"""消费工作台回执时核对冻结范围、身份与帮助事实。"""
import hashlib
from types import SimpleNamespace

import pytest

from proofpilot.domain.interview_runs import project


def row(id, kind, **data):
    return SimpleNamespace(id=id, mission_id="m", kind=kind, data=data)


def history():
    source = "def solve():\n    return 1\n"
    sha = hashlib.sha256(source.encode()).hexdigest()
    context = dict(entry_source="interview", mission_id="m", challenge_id="ch", task_id="task",
                   mode="code", mode_locked=True, interview_session_id="s", stage_id="project",
                   linked_turn="turn", return_to={"tab": "counterfactual", "anchor": "turn"})
    frozen = dict(task_version="v1", case_scope_id="scope", title="订单", tests=[{"name": "private"}])
    event = row("event", "event", action="workbench_challenge", context=context,
                task_revision=1, frozen_task=frozen)
    turn = row("turn", "counterfactual_turn", session_id="s", stage_id="project", answer="我会检查返回值。")
    receipt = dict(challenge_id="ch", task_version="v1", case_scope_id="scope", source_sha256=sha,
                   run_id="run", attempt_id="attempt", session_id="s", question="解释本次结果", mode="code",
                   hinted=False, practice_seconds=10, observations=[{"name": "公开", "passed": True}],
                   source_excerpt=source, suite_passed=True, passed_count=2, total_count=2, verdict="AC")
    run = dict(run_id="run", task_version="v1", case_scope_id="scope", source_sha256=sha,
               execution="completed", passed=True, passed_count=2, total_count=2, verdict="AC",
               tests=[{"name": "公开", "passed": True}])
    attempt = row("attempt", "attempt", **{k: v for k, v in context.items() if k != "mode"},
                  workbench_mode="code", status="submitted", ai_assisted=False, provided_advice=0,
                  provided_proposals=0, applied_proposals=0, hinted=False, source=source, execution="completed", run_result=run,
                  task_version="v1", case_scope_id="scope", source_sha256=sha, run_id="run",
                  passed=True, passed_count=2, total_count=2, verdict="AC", challenge_turn_id="turn",
                  challenge_receipt=receipt)
    return [event, turn, attempt]


@pytest.mark.parametrize("target,key,value", [
    ("attempt", "mission_id", "other"), ("attempt", "interview_session_id", "other"),
    ("attempt", "challenge_turn_id", "other"), ("attempt", "task_id", "other"),
    ("attempt", "source", "tampered"), ("attempt", "run_id", "other"),
    ("receipt", "attempt_id", "other"), ("receipt", "session_id", "other"),
    ("receipt", "case_scope_id", "other"), ("receipt", "task_version", "other"),
    ("receipt", "source_sha256", "other"), ("receipt", "run_id", "other"),
    ("receipt", "hinted", True), ("receipt", "suite_passed", False),
])
def test_tampered_receipt_never_exposes_result(target, key, value):
    records = history()
    attempt = records[-1]
    if target == "attempt" and key == "mission_id":
        attempt.mission_id = value
    elif target == "attempt":
        attempt.data[key] = value
    else:
        attempt.data["challenge_receipt"][key] = value
    result = project(records).get("attempt", {})
    assert result.get("verification") == "unverified"
    assert not {"source_excerpt", "source", "passed_count", "total_count", "verdict", "observations"} & result.keys()
    assert result.get("suite_passed") is None


def test_valid_and_helped_receipts_keep_help_distinct():
    records = history()
    result = project(records)["attempt"]
    assert result["verification"] == "verified" and result["help_kind"] == "none"
    attempt = records[-1].data
    attempt.update(ai_assisted=True, provided_advice=1, hinted=True)
    attempt["challenge_receipt"]["hinted"] = True
    assert project(records)["attempt"]["help_kind"] == "advice"
    attempt.update(provided_proposals=1, applied_proposals=1)
    assert project(records)["attempt"]["help_kind"] == "applied"
    attempt.update(provided_advice=0, applied_proposals=0)
    assert project(records)["attempt"]["help_kind"] == "proposal"


def test_missing_frozen_event_and_failed_execution_do_not_claim_pass():
    records = history()
    missing = project(records[1:])["attempt"]
    assert missing["verification"] == "unverified" and missing.get("suite_passed") is None
    records[-1].data.update(execution="timeout", passed=False, verdict="TLE")
    result = project(records)["attempt"]
    assert result.get("suite_passed") is not True


def test_legacy_without_version_does_not_upgrade_to_verified():
    records = history()
    event, _, attempt = records
    event.data.pop("frozen_task")
    attempt.data.pop("task_version")
    attempt.data.pop("case_scope_id")
    attempt.data["challenge_receipt"].pop("task_version")
    attempt.data["challenge_receipt"].pop("case_scope_id")
    result = project(records)["attempt"]
    assert result.get("verification") != "verified"


@pytest.mark.parametrize("position", [0, 1])
def test_cross_mission_freeze_or_turn_is_not_authority(position):
    records = history()
    records[position].mission_id = "other"
    assert project(records)["attempt"]["verification"] == "unverified"


@pytest.mark.parametrize("key,value", [("run_id", "other"), ("execution", "timeout"),
                                       ("passed_count", 0), ("source_sha256", "other")])
def test_nested_run_result_must_match_top_level(key, value):
    records = history()
    records[-1].data["run_result"][key] = value
    result = project(records)["attempt"]
    assert result["verification"] == "unverified" and result.get("suite_passed") is None


def test_legacy_studio_receipt_remains_readable_without_new_verification():
    legacy = dict(attempt_id="attempt", session_id="s", question="请解释刚才的结果。",
                  source_excerpt="def solve(): return 1", run_snapshot="lab:task:hash",
                  suite_passed=False, hinted=True, trial_count=1, mode="code",
                  observations=[{"name": "公开", "passed": False}])
    records = [row("turn", "counterfactual_turn", session_id="s"),
               row("attempt", "attempt", challenge_turn_id="turn", challenge_receipt=legacy)]
    result = project(records)["attempt"]
    assert result["question"] == legacy["question"] and result["suite_passed"] is False
    assert result.get("verification") != "verified"
