"""公开题目必须保持训练提示与独立复测答案的边界。"""

import pytest

from proofpilot.domain.challenges import TASKS, catalog, grade
from proofpilot.domain import roles


def test_executable_tasks_have_no_legacy_choice_solution():
    """旧 choice.update 实现会提前泄漏 Python 算法与 SQL 正确写法。"""
    for task in catalog():
        if task["kind"] != "choice":
            assert "options" not in task
            assert "answer" not in TASKS[task["id"]]
        assert not {"hint", "tests", "explanation", "function", "answer"} & task.keys()


def test_catalog_is_allowlist_even_when_private_metadata_is_added(monkeypatch):
    monkeypatch.setitem(TASKS["python-retest"], "grader_solution", "sensitive answer")
    assert all("grader_solution" not in task for task in catalog())


def test_only_choices_can_be_graded_without_execution():
    with pytest.raises(ValueError, match="隔离执行"):
        grade("python-boundary", 1)
    with pytest.raises(ValueError, match="无效"):
        grade("java-retest", False)
    assert grade("java-retest", 0)["passed"] is True


def test_future_generic_family_remains_available_to_legacy_missions(monkeypatch):
    """新增通用题按自身字段进入旧范围，不依赖冻结的旧题 ID 清单。"""
    task = {**TASKS["java-idempotency"], "family_id": "future-general-family"}
    monkeypatch.setitem(TASKS, "future-general-task", task)
    assert "future-general-task" in {item["id"] for item in catalog()}
    for role_id, revision in [(None, None), ("agent-app-dev", "2026-11-07.1"), ("ai-infra", roles.PROFILE_REVISION)]:
        assert roles.task_in_scope(task, role_id, roles.task_families(role_id, revision))
