"""从作答记录经同一投影核对计划和报告。"""

import json

from types import SimpleNamespace

import pytest

from proofpilot.domain.challenges import TASKS
from proofpilot.domain.policy import recommend
from proofpilot.domain.portfolio import attempt_observations, group_family_observations
from proofpilot.domain.reporting.report import build


def _diagnostic_attempt(task_id, passed, *, exposed=False, mode="training"):
    task = TASKS[task_id]
    fields = {key: task[key] for key in ("family_id", "split", "skill", "phase", "grade_version", "sql_skills")}
    proof = {
        "task_id": task_id,
        "grade_version": task["grade_version"],
        "sql_skills": task["sql_skills"],
        "previously_issued": exposed,
    }
    issue_id = f"issue-{task_id}"
    return [
        {"kind": "event", "id": issue_id, "data": {"action": "issue_challenge", **proof}},
        {
            "kind": "attempt",
            "id": task_id,
            "data": {
                **fields,
                "task_id": task_id,
                "issue_id": issue_id,
                "status": "correct" if passed else "incorrect",
                "sql_observations": dict.fromkeys(task["sql_skills"], "matched" if passed else "mismatched"),
                "passed": passed,
                "hint_level": 0,
                "assisted": False,
                "independent_retest": True,
                "mode": mode,
            },
        },
    ]


def _mission(minutes=24):
    return SimpleNamespace(daily_minutes=minutes, jd="熟悉 SQL", role="", status="active")


@pytest.mark.parametrize(("preserve_correct", "next_task"), [(True, "sql-count-2"), (False, "sql-preserve-2")])
def test_equal_total_scores_lead_to_distinct_policy_actions(preserve_correct, next_task):
    records = [{"kind": "claim", "id": "c", "data": {"text": "使用 SQL"}}]
    records += _diagnostic_attempt("sql-preserve-1", preserve_correct)
    records += _diagnostic_attempt("sql-count-1", not preserve_correct)
    plan = recommend(_mission(8), records)
    retest = next(action for action in plan["actions"] if action["action"] == "retest")
    assert retest["task_id"] == next_task
    family = group_family_observations(attempt_observations(records))[0]
    assert family["verdict"]["evidence_count"] == 0
    assert [part["direct_record_ids"] for part in family["sql_diagnosis"]["skills"]] == [["sql-preserve-1"], ["sql-count-1"]]
    report = build(_mission(8), records)
    assert report["skills"][0]["sql_diagnosis"] == family["sql_diagnosis"]
    report_action = next(action for action in report["next_actions"] if action["action"] == "retest")
    assert report_action["task_id"] == next_task
    assert report_action["record_ids"] == [next_task.replace("-2", "-1")]


def test_issue_provenance_and_hint_block_fallback_to_catalog():
    issue, attempt = _diagnostic_attempt("sql-count-1", True)
    assert attempt_observations([issue, attempt])[0]["basis"] == "explicit"
    assert "unverified_issue" in attempt_observations([attempt, issue])[0]["evidence_blockers"]
    mismatch = {**attempt, "data": {**attempt["data"], "sql_skills": ["preserve_rows"]}}
    assert "unverified_issue" in attempt_observations([issue, mismatch])[0]["evidence_blockers"]
    incomplete = {**attempt, "data": {**attempt["data"], "grade_version": None}}
    assert "no_snapshot" in attempt_observations([issue, incomplete])[0]["evidence_blockers"]
    prior_issue, prior_attempt = _diagnostic_attempt("sql-count-1", True, exposed=True)
    assert "previous_exposure" in attempt_observations([prior_issue, prior_attempt])[0]["evidence_blockers"]
    hint = {"kind": "hint", "id": "hint", "data": {"task_id": "sql-join"}}
    assert "hinted" in attempt_observations([hint, issue, attempt])[0]["evidence_blockers"]


def test_budget_and_other_mission_exposure_affect_probes():
    records = [{"kind": "claim", "id": "c", "data": {"text": "使用 SQL"}}]
    records += _diagnostic_attempt("sql-preserve-1", True) + _diagnostic_attempt("sql-count-1", False)
    # 紧预算/题池用尽：不可达的探测转入停止解释并说明原因，而不是推荐做不到的题。
    limited = recommend(_mission(7), records)
    stop = [item for item in limited["filtered_out"] if item.get("reason_code") in ("insufficient_budget", "sql_pool_exhausted")]
    assert stop and ("额度" in stop[0]["reason"] or "无法" in stop[0]["reason"]), limited["stop_reason"]
    # 跨任务曝光由调用方传入；被曝光的题不再出现在推荐里。
    exposed = recommend(_mission(8), records, exposed_sql_tasks={"sql-count-2"})
    assert all(item.get("task_id") != "sql-count-2" for item in exposed["actions"])
    local_prior = _diagnostic_attempt("sql-count-2", False, exposed=True)[0]
    after_other_mission_removed = recommend(_mission(8), records + [local_prior])
    assert all(item.get("task_id") != "sql-count-2" for item in after_other_mission_removed["actions"])
    budget = {"accounts": {"minutes": {"committed": 0, "remaining": 60}, "executions": {"remaining": 0}}}
    limited_budget = recommend(_mission(), records, budget)
    assert all(item.get("task_id") != "sql-preserve-2" for item in limited_budget["actions"]), "执行额度为 0 时不再安排核验题"
    stop_codes = {item.get("reason_code") for item in limited_budget["filtered_out"]}
    assert stop_codes & {"insufficient_budget", "sql_pool_exhausted"}, "额度或题池受限要有可读解释"


def test_scope_failure_without_skill_mismatch_does_not_count_as_negative_measurement():
    records = _diagnostic_attempt("sql-count-1", False) + _diagnostic_attempt("sql-count-2", False)
    records[1]["data"]["sql_observations"] = {"count_matches": "matched"}
    records[3]["data"]["sql_observations"] = {"count_matches": "unobserved"}
    observations = attempt_observations(records)
    assert [item["outcome"] for item in observations] == ["incorrect", "incorrect"]
    count = group_family_observations(observations)[0]["sql_diagnosis"]["skills"][1]
    assert count["status"] == "undetermined"
    assert count["direct_record_ids"] == []


def test_retry_of_unmeasured_submission_can_provide_first_independent_result():
    issue, attempt = _diagnostic_attempt("sql-count-1", True)
    retryable = {
        **attempt,
        "id": "timeout",
        "data": {**attempt["data"], "status": "not_evaluated", "retry_without_measurement": True},
    }
    observations = attempt_observations([issue, retryable, attempt])
    assert observations[0]["basis"] is None
    assert observations[1]["basis"] == "explicit"


def test_sql_project_claim_can_trigger_diagnosis_without_jd():
    mission = SimpleNamespace(daily_minutes=24, jd="", role="", role_id=None, profile_revision=None)
    training = {"kind": "attempt", "id": "practice", "data": {"task_id": "sql-join", "passed": True}}
    claim = {"kind": "claim", "id": "sql-claim", "data": {"text": "在项目中编写 SQL 查询"}}
    plan = recommend(mission, [claim, training])
    action = next(item for item in plan["actions"] if item["action"] == "retest")
    assert TASKS[action["task_id"]]["requires_issue"]
    # claim 触发诊断时，推荐可回溯到该主张；project claim 无独立作答，record_ids 指向 claim。
    assert action.get("record_ids") in ([claim["id"]], [])


def test_practice_receipt_prevents_reissue_without_revealing_outcome():
    records = [{"kind": "claim", "id": "c", "data": {"text": "使用 SQL"}}]
    records += _diagnostic_attempt("sql-preserve-1", True, mode="practice")
    records[-1]["data"]["sql_observations"] = {"preserve_rows": "matched"}
    report = build(_mission(), records)
    assert report["skills"] == []
    assert not report["independent_retest"]
    assert all(action.get("task_id") != "sql-preserve-1" for action in report["next_actions"])


def test_clean_by_skill_distinguishes_probes_left_from_exhausted_pool():
    """有未发放题时提示可安排核验；全部曝光后如实报告题池穷尽。"""
    records = [{"kind": "claim", "id": "c", "data": {"text": "使用 SQL"}}]
    records += _diagnostic_attempt("sql-preserve-1", True)
    records += _diagnostic_attempt("sql-count-1", False)
    family = group_family_observations(attempt_observations(records))[0]
    clean = family["sql_diagnosis"]["clean_by_skill"]
    # 综合题也携带两个子技能，同为合法探测候选（决策记录：AB 题提供双向观测）。
    assert clean["preserve_rows"] == 3, "未发放的 A 相关题：preserve-2 + 两道综合"
    assert clean["count_matches"] == 3, "未发放的 B 相关题：count-2 + 两道综合"

    exhausted = [{"kind": "claim", "id": "c", "data": {"text": "使用 SQL"}}]
    exhausted += _diagnostic_attempt("sql-preserve-1", True)
    exhausted += _diagnostic_attempt("sql-preserve-2", True)
    exhausted += _diagnostic_attempt("sql-count-1", False)
    exhausted += _diagnostic_attempt("sql-count-2", False)
    family_exhausted = group_family_observations(attempt_observations(exhausted))[0]
    clean_exhausted = family_exhausted["sql_diagnosis"]["clean_by_skill"]
    # 单项全部曝光后，未曝光综合题仍如实计入剩余候选；但研究报告 §2 已验证：
    # 仅剩综合题时 00/10/01 三状态不可区分——该边界由 q_matrix_report 的
    # 移除单项负例与生产策略的透明顺序共同覆盖，这里核对的是投影本身。
    assert clean_exhausted["preserve_rows"] == 2 and clean_exhausted["count_matches"] == 2


def test_late_family_hint_exhausts_clean_probes_without_rewriting_prior_result():
    """后来的同族提示影响余题，不改变既有复测的采信。"""
    records = _diagnostic_attempt("sql-count-1", True)
    before = group_family_observations(attempt_observations(records))[0]
    records.append({"kind": "hint", "id": "late-hint", "data": {"task_id": "sql-join"}})
    after = group_family_observations(attempt_observations(records))[0]
    assert before["independent_retest"]["attempt_ids"] == after["independent_retest"]["attempt_ids"]
    assert any(before["sql_diagnosis"]["clean_by_skill"].values())
    assert not any(after["sql_diagnosis"]["clean_by_skill"].values())
