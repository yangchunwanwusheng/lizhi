"""工作台公开题面和代码改动的契约。"""

from unittest.mock import AsyncMock

import pytest

from proofpilot.domain import sandbox_runner
from proofpilot.domain.models import Record
from proofpilot.domain.workbench import code_diff, handback, return_question, tasks
from proofpilot.domain.workbench_tasks import CATALOG, TICKET_REPRACTICE, TICKET_TASK, public_case_indices


def test_ticket_tasks_expose_only_named_public_examples():
    """题面包括能独立复现的公开样例，隐藏预期与演示源码不进入列表。"""
    catalog = {task["id"]: task for task in tasks()}
    task = catalog[TICKET_TASK]
    assert task["examples"][0]["expected"] == [["created", "reused", "conflict"], ["ops"]]
    assert {item["name"] for item in task["examples"]} == {"落库后超时，重复请求与异载荷", "请求未到达后重试成功"}
    assert catalog[TICKET_REPRACTICE]["examples"][0]["expected"] == ["confirmed", "retry", "manual"]
    assert {"tests", "demo_source"}.isdisjoint(task)
    assert all(not item["independent_retest"] for item in catalog.values())


def test_unified_diff_marks_missing_final_newline():
    """无末尾换行的源码修改仍形成可审查的独立补丁行。"""
    assert code_diff("return []", "return [1]\n") == (
        "--- a/solution.py\n+++ b/solution.py\n@@ -1 +1 @@\n-return []\n\\ No newline at end of file\n+return [1]\n"
    )
    assert code_diff("return []\n", "return []\n") == ""


def test_fallback_example_is_only_for_regular_python():
    """普通 Python 题仅回退第一例，复测与 SQL 不参与回退。"""
    task = {"kind": "python", "independent_retest": False, "tests": [{}, {}]}
    assert public_case_indices(task) == {0}
    assert public_case_indices({**task, "independent_retest": True}) == set()
    assert public_case_indices({**task, "kind": "sql"}) == set()
    assert public_case_indices({**task, "tests": [{}, {"public": True}]}) == {1}


@pytest.mark.parametrize(("task_id", "total"), [(TICKET_TASK, 4), ("python-boundary", 10)])
async def test_legacy_failure_uses_registered_version(task_id, total):
    """旧版未完成判分时恢复原题总数、未判分样例和隐藏汇总，不写回。"""
    db = AsyncMock()
    db.scalar.return_value = Record(data={"context": {"task_id": task_id}})
    data = {"workbench_mode": "code", "challenge_id": "old", "run_result": {"execution": "timeout"}}
    result = await handback(db, Record(kind="attempt", mission_id="m", data=data))
    for view in (result, result["run_result"]):
        assert (view["verdict"], view["passed_count"], view["total_count"]) == ("TLE", 0, total)
        assert view["tests"] and all(case["not_run"] for case in view["tests"])
        assert view["hidden_summary"] == {"passed": 0, "total": total - len(view["tests"])}
    assert data["run_result"] == {"execution": "timeout"} and "verdict" not in data


async def test_legacy_saved_counts_and_skip():
    """仅保留嵌套结果时沿用历史用例，跳过不伪造判分。"""
    db = AsyncMock()
    saved = {
        "execution": "completed",
        "passed": True,
        "tests": [{"passed": True}],
        "hidden_summary": {"total": 3, "passed": 3},
    }
    result = await handback(db, Record(kind="attempt", data={"workbench_mode": "vibe", "run_result": saved}))
    assert (result["verdict"], result["passed_count"], result["total_count"]) == ("AC", 4, 4)
    skipped = await handback(db, Record(kind="skip", data={"workbench_mode": "code"}))
    assert "verdict" not in skipped and "run_result" not in skipped
    db.scalar.assert_not_awaited()


@pytest.mark.parametrize(("length", "execution"), [(31996, "completed"), (31997, "invalid_output")])
async def test_workbench_output_byte_boundary(length, execution):
    """数组括号和字符串引号占四字节，等于上限时允许返回。"""
    task = {**CATALOG["python-boundary"], "custom": True, "workbench": True, "tests": [{"input": [[]]}]}
    result = await sandbox_runner.execute(task, f"def maximum(xs): return 'a' * {length}")
    assert result["execution"] == execution


@pytest.mark.parametrize("counts", [{}, {"provided_proposals": 1}, {"provided_advice": 1}])
def test_legacy_assistance_does_not_assume_adoption(counts):
    """旧回执缺少采纳次数时，不推断提案已采纳或未采纳。"""
    result = dict(execution="completed", total_count=3, passed_count=3, tests=[], passed=True, ai_assisted=True)
    assert return_question({**result, **counts}, "vibe") == return_question({**result, "ai_assisted": False}, "vibe")
