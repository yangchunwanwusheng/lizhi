"""执行成绩接线：隔离执行结果与题族契约合并后的作答事实。"""

import pytest

from proofpilot.domain.challenges import TASKS, grade
from proofpilot.domain.contracts import attempt_outcome, validate_result

CONTRACT_FIELDS = (
    "family_id",
    "split",
    "skill",
    "grade_version",
    "hint_level",
    "independent_retest",
    "status",
    "error_type",
)


def _execution(**overrides) -> dict:
    """执行器返回的最小形态：默认是一次跑完但未通过的测试。"""
    payload = {"passed": False, "tests": [], "feedback": "未通过", "execution": "completed"}
    payload.update(overrides)
    return payload


def test_completed_and_passed_is_correct():
    """跑完且通过：correct，没有错误类型。"""
    outcome = attempt_outcome(TASKS["python-boundary"], _execution(passed=True, tests=[{"name": "空列表", "ok": True}]))
    assert outcome["status"] == "correct"
    assert outcome["error_type"] is None
    assert outcome["passed"] is True
    assert outcome["tests"] == [{"name": "空列表", "ok": True}]


def test_completed_but_failed_is_incorrect():
    """跑完但未通过：这才是能力判断上的 incorrect。"""
    outcome = attempt_outcome(TASKS["python-boundary"], _execution())
    assert outcome["status"] == "incorrect"
    assert outcome["error_type"] == "tests_failed"


@pytest.mark.parametrize("code", ["timeout", "invalid_source", "invalid_output", "error"])
def test_execution_failure_is_not_evaluated(code):
    """超时、源码不合格、输出污染与执行错误都不构成答错。"""
    outcome = attempt_outcome(TASKS["python-boundary"], _execution(execution=code, passed=False))
    assert outcome["status"] == "not_evaluated"
    assert outcome["error_type"] == code
    # passed 仍按执行器结论保留，但状态表明这不是一次有效的成绩。
    assert outcome["passed"] is False


def test_unknown_execution_code_falls_back_to_not_evaluated():
    """未知终态按未评价处理：宁可少给结论，也不构造能力失败。"""
    outcome = attempt_outcome(TASKS["python-boundary"], _execution(execution="weird"))
    assert outcome["status"] == "not_evaluated"
    assert outcome["error_type"] == "error"


def test_contract_fields_come_from_task():
    """题族字段来自题库定义，不由执行器提供。"""
    task = TASKS["python-retest"]
    outcome = attempt_outcome(task, _execution(passed=True))
    assert outcome["family_id"] == task["family_id"]
    assert outcome["split"] == task["split"]
    assert outcome["skill"] == task["skill"]
    assert outcome["grade_version"] == task["grade_version"]
    assert outcome["hint_level"] == task["hint_level"]
    assert outcome["independent_retest"] is task["independent_retest"]
    assert outcome["difficulty"] == task["difficulty"]
    assert outcome["minutes"] == task["expected_minutes"]


def test_execution_output_is_kept_only_when_present():
    """执行失败时的截断输出用于排错，不参与成绩判断。"""
    assert "output" not in attempt_outcome(TASKS["python-boundary"], _execution())
    outcome = attempt_outcome(TASKS["python-boundary"], _execution(execution="error", output="Traceback..."))
    assert outcome["output"] == "Traceback..."


def test_choice_and_executable_attempts_share_the_contract_fields():
    """选择题与可执行题产出同一组字段名，前端与统计不必分叉。"""
    choice = grade("java-idempotency", 2)
    executed = attempt_outcome(TASKS["python-boundary"], _execution(passed=True))
    for field in CONTRACT_FIELDS:
        assert field in choice, field
        assert field in executed, field
    assert choice["status"] in {"correct", "incorrect", "not_evaluated"}
    assert executed["status"] in {"correct", "incorrect", "not_evaluated"}


def test_validate_result_rejects_not_evaluated_but_passed():
    """未评价的作答不能同时记为通过。"""
    with pytest.raises(ValueError):
        validate_result("attempt", {"passed": True, "status": "not_evaluated"})


def test_validate_result_rejects_unknown_status():
    """状态词表是封闭的。"""
    with pytest.raises(ValueError):
        validate_result("attempt", {"passed": False, "status": "maybe"})


@pytest.mark.parametrize("terminal", [{}, {"execution": None}, {"execution": ""}])
@pytest.mark.parametrize("reported_passed", [True, False])
def test_missing_execution_terminal_never_produces_ability_result(terminal, reported_passed):
    """缺失或空终态即使声称通过，也不能成为有效成绩。"""
    payload = {"passed": reported_passed, "tests": [], **terminal}
    validate_result("attempt", payload)
    outcome = attempt_outcome(TASKS["python-boundary"], payload)
    assert outcome["execution"] == "error"
    assert outcome["status"] == "not_evaluated"
    assert outcome["error_type"] == "error"
    assert outcome["passed"] is False
    validate_result("attempt", outcome)
