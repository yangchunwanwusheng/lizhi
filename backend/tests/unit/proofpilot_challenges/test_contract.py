"""题库公开边界、固定版本与独立人工解答的回归证据。"""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from proofpilot.domain.challenges import LEGACY_TASK_IDS, TASKS, catalog, grade

FIXTURES = Path(__file__).parents[2] / "fixtures/proofpilot/challenges"
ORACLES = json.loads((FIXTURES / "v1-oracles.json").read_text(encoding="utf-8"))
SQL_ORACLES = json.loads((FIXTURES / "sql-v2-oracles.json").read_text(encoding="utf-8"))


def test_catalog_allowlist_excludes_future_private_fields(monkeypatch):
    """新增私有字段也不能意外公开。"""
    monkeypatch.setitem(TASKS["java-idempotency"], "reference_solution", "secret")
    for task in catalog():
        assert not {"answer", "hint", "explanation", "tests", "function", "reference_solution"}.intersection(task)
        assert task["hint_level"] == 0
    assert all("options" not in task for task in catalog() if task["kind"] != "choice")


def test_catalog_exposes_contract_metadata():
    """公开契约字段必须存在，且原有三题族与新增 Agent 题族彼此可区分。"""
    tasks = catalog()
    required = {"family_id", "split", "difficulty", "grade_version", "hint_level", "expected_minutes", "independent_retest"}
    for task in tasks:
        assert required <= set(task)
        assert task["split"] in {"train", "retest"}
    assert {"sequence-initialization", "outer-join-count", "transactional-deduplication"} <= {task["family_id"] for task in tasks}


def test_sealed_sql_pool_has_two_probes_for_each_skill_pattern_without_preview():
    """目录只展示封存入口；每类单项与综合任务均有两道。"""
    from collections import Counter

    sealed = [entry for entry in catalog() if entry.get("requires_issue")]
    patterns = Counter(tuple(TASKS[item["id"]]["sql_skills"]) for item in sealed)
    assert patterns == {("preserve_rows",): 2, ("count_matches",): 2, ("preserve_rows", "count_matches"): 2}
    for entry in sealed:
        assert {"prompt", "starter", "options", "tests"}.isdisjoint(entry)
        assert TASKS[entry["id"]]["prompt"]


def test_every_family_has_enough_retest_tasks_for_a_verdict():
    """每族至少 5 道独立复测题：ALPHA=0.10 双侧区间需要约 5 条干净观测才能越过阈值带。

    少于 5 道时 attained/not_attained 结构性不可达；删除复测题必须同步复审 identifiability
    的判定常量与本契约。
    """
    retests_by_family: dict[str, int] = {}
    for task in TASKS.values():
        if task["split"] == "retest" and not task.get("requires_issue"):
            retests_by_family[task["family_id"]] = retests_by_family.get(task["family_id"], 0) + 1
    assert {"sequence-initialization", "outer-join-count", "transactional-deduplication"} <= set(retests_by_family)
    assert all(count >= 5 for count in retests_by_family.values())


def test_sql_skill_observations_separate_missing_rows_placeholders_and_counts():
    """错配占位行和不可观察的计数必须在输出对照中区分。"""
    from proofpilot.domain.sandbox_runner import sql_observations

    assert sql_observations(["preserve_rows"], [{"expected": [[4, None]]}], [[[4, 9]]]) == {"preserve_rows": "mismatched"}
    assert sql_observations(["preserve_rows", "count_matches"], [{"expected": [[4, 0], [7, 2]]}], [[[7, 2]]]) == {
        "preserve_rows": "mismatched",
        "count_matches": "unobserved",
    }


def test_catalog_mutation_cannot_change_grading():
    """公开对象不能反向修改服务端题库。"""
    task = next(item for item in catalog() if item["id"] == "java-idempotency")
    task["options"].clear()
    task["hint_levels"].append(99)
    task["prerequisite"].append("fake")
    assert grade("java-idempotency", 2)["passed"] is True
    assert TASKS["java-idempotency"]["hint_levels"] == [1]
    assert TASKS["java-idempotency"]["prerequisite"] == []


@pytest.mark.parametrize(
    "training,transfer",
    [
        ("python-boundary", "python-retest"),
        ("sql-join", "sql-retest"),
        ("java-idempotency", "java-retest"),
    ],
)
def test_retest_declaration_comes_from_producer_and_training_never_independent(training, transfer):
    """独立声明只由题库在复测题上给出；训练题永不构成独立证据，同族关系不变。"""
    train, retest = TASKS[training], TASKS[transfer]
    assert train["family_id"] == retest["family_id"]
    assert train["split"] == "train"
    assert train["independent_retest"] is False
    assert retest["split"] == "retest"
    assert retest["independent_retest"] is True


@pytest.mark.parametrize("task_id", list(LEGACY_TASK_IDS))
def test_frozen_task_content_and_independent_oracles(task_id):
    """人工正确解必须通过，已知错误解必须被固定 oracle 拒绝。"""
    task = TASKS[task_id]
    versioned = SQL_ORACLES if task["kind"] == "sql" else ORACLES
    oracle = versioned["tasks"][task_id]
    digest = hashlib.sha256(json.dumps(task, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert digest == oracle["sha256"], "题库有漂移；显式审阅 oracle 并升级版本，禁止自动更新快照"
    assert task["grade_version"] == versioned["grade_version"]
    assert task["difficulty"] == "introductory"
    assert task["expected_minutes"] > 0
    for label in ("correct", "wrong"):
        if task["kind"] == "choice":
            passed = grade(task_id, oracle[label])["passed"]
        else:
            checks = []
            for case in task["tests"]:
                if task["kind"] == "python":
                    namespace = {}
                    exec(oracle[label], namespace)  # 只执行版本控制中的人工 fixture，不执行用户输入。
                    actual = namespace[task["function"]](*case["input"])
                else:
                    with sqlite3.connect(":memory:") as db:
                        db.executescript(case["input"])
                        actual = [list(row) for row in db.execute(oracle[label]).fetchall()]
                checks.append(actual == case["expected"])
            passed = all(checks)
        assert passed is (label == "correct")


@pytest.mark.parametrize("answer", [True, False, -1, 3, "2", None, 2.0, {}])
def test_invalid_choice_does_not_create_failed_assessment(answer):
    """无效提交必须拒绝，不能伪造能力失败。"""
    with pytest.raises(ValueError, match="有效选项"):
        grade("java-idempotency", answer)


@pytest.mark.parametrize("task_id", ["python-boundary", "python-retest", "sql-join", "sql-retest"])
def test_executable_tasks_cannot_bypass_runner_with_choice_answer(task_id):
    """旧选择题答案不能绕过实际执行。"""
    with pytest.raises(ValueError, match="隔离执行器"):
        grade(task_id, 1)


def test_unknown_task_is_not_a_capability_failure():
    """题库配置缺失不能转换成错误成绩。"""
    with pytest.raises(KeyError):
        grade("unknown", 0)


def test_choice_assessment_carries_scope_and_version():
    """评分结果保留题族、版本及错误语义，兼容原字段。"""
    correct = grade("java-retest", 0)
    assert correct["status"] == "correct"
    assert correct["error_type"] is None
    assert correct["split"] == "retest"
    assert correct["independent_retest"] is True
    assert correct["grade_version"] == "proofpilot-challenges-v1"
    assert correct["hint_level"] == 0
    wrong = grade("java-retest", 1)
    assert wrong["status"] == "incorrect"
    assert wrong["error_type"] == "answer_incorrect"
    assert wrong["passed"] is False


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"independent_retest": False, "split": "transfer", "hint_level": 0},
        {"independent_retest": True, "split": "transfer", "hint_level": 0},
        {"independent_retest": False, "split": "retest", "hint_level": 0},
        {"phase": "training", "independent_retest": True, "split": "retest", "hint_level": 0},
        {"independent_retest": True, "split": "retest", "hint_level": 1},
        {"independent_retest": True, "split": "retest", "hint_level": 0, "assisted": True},
    ],
)
def test_report_excludes_legacy_transfer_and_hint_contamination(metadata):
    """旧 phase 标签和提示污染不能升级为独立复测。"""
    from proofpilot.domain.portfolio import project_portfolio

    records = [
        {
            "id": "attempt",
            "kind": "attempt",
            "data": {
                "skill": "消息幂等",
                "phase": "retest",
                "passed": True,
                **metadata,
            },
        }
    ]
    result = project_portfolio(records)["skills"][0]
    assert result["attempt_ids"] == ["attempt"]
    assert result["independent_retests"] == 0
    assert result["retest_passes"] == 0


def test_report_counts_only_explicit_independent_unassisted_retest():
    """完整独立复测元数据才进入统计。"""
    from proofpilot.domain.portfolio import project_portfolio

    records = [
        {
            "id": "attempt",
            "kind": "attempt",
            "data": {
                "skill": "消息幂等",
                "phase": "retest",
                "passed": True,
                "independent_retest": True,
                "split": "retest",
                "hint_level": 0,
                "family_id": "transactional-deduplication",
                "grade_version": "proofpilot-challenges-v1",
                "assisted": False,
            },
        }
    ]
    result = project_portfolio(records)["skills"][0]
    assert result["independent_retests"] == 1
    assert result["retest_passes"] == 1


@pytest.mark.parametrize("previous_passed", [None, True, False])
def test_report_keeps_latest_measured_result_after_execution_failure(previous_passed):
    """执行故障保留来源，但不能覆盖最近有效测量或凭空构造失败。"""
    from proofpilot.domain.portfolio import project_portfolio

    records = []
    if previous_passed is not None:
        records.append(
            {
                "id": "measured",
                "kind": "attempt",
                "data": {
                    "skill": "Python 边界条件",
                    "phase": "training",
                    "passed": previous_passed,
                    "status": "correct" if previous_passed else "incorrect",
                },
            }
        )
    records.append(
        {
            "id": "timeout",
            "kind": "attempt",
            "data": {
                "skill": "Python 边界条件",
                "phase": "training",
                "passed": False,
                "status": "not_evaluated",
                "execution": "timeout",
            },
        }
    )
    skill = project_portfolio(records)["skills"][0]
    assert skill["last_passed"] is previous_passed
    assert skill["attempt_ids"] == [row["id"] for row in records]
    assert skill["training_passes"] == int(previous_passed is True)


def test_report_excludes_unmeasured_independent_attempt_from_denominator():
    """独立题执行故障同样没有测量，不能增加能力测评分母。"""
    from proofpilot.domain.portfolio import project_portfolio

    records = [
        {
            "id": "timeout",
            "kind": "attempt",
            "data": {
                "skill": "消息幂等",
                "phase": "retest",
                "split": "retest",
                "independent_retest": True,
                "hint_level": 0,
                "passed": False,
                "status": "not_evaluated",
                "execution": "timeout",
            },
        }
    ]
    skill = project_portfolio(records)["skills"][0]
    assert skill["attempt_ids"] == ["timeout"]
    assert skill["independent_retests"] == 0
    assert skill["retest_passes"] == 0
    assert skill["last_passed"] is None
