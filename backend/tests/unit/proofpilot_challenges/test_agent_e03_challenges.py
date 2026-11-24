"""PP-E03：Agent/RAG 四类工程实操题族、只读沙盒冻结 Oracle、系统故障区分与 D06 候选隔离验证。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from proofpilot.domain import roles
from proofpilot.domain.agent_challenges import (
    AGENT_ALL_ENGINEERING_FAMILIES,
    AGENT_E03_FAMILIES,
    AGENT_E03_TASKS,
    AGENT_ENGINEERING_CATEGORIES,
    CANDIDATE_TASKS,
    candidate_contracts_summary,
    training_enhancement_for,
)
from proofpilot.domain.agent_content import ROLE_ID
from proofpilot.domain.challenges import LEGACY_TASK_IDS, TASKS, catalog, grade
from proofpilot.domain.contracts import attempt_outcome
from proofpilot.domain.policy import recommend
from proofpilot.domain.portfolio import project_portfolio

ORACLES = json.loads((Path(__file__).parents[2] / "fixtures/proofpilot/challenges/agent-e03-oracles.json").read_text(encoding="utf-8"))
CORPUS_MANIFEST_PATH = Path(__file__).parents[4] / "corpus/agent-app-dev/manifest.json"


def _run_readonly_sql(setup_sql: str, query_sql: str) -> list[list]:
    """按 sandbox_runner.py 同款 SQLite authorizer 运行只读查询。"""
    with sqlite3.connect(":memory:") as db:
        db.executescript(setup_sql)
        db.set_authorizer(
            lambda action, *_: (
                sqlite3.SQLITE_OK
                if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION)
                else sqlite3.SQLITE_DENY
            )
        )
        return [list(row) for row in db.execute(query_sql).fetchall()]


def test_four_agent_engineering_categories_have_runnable_families_and_candidates():
    """四类 Agent 工程题均具备可运行题族（1 训练 + >=5 独立新情境复测）与待 D06 候选契约。"""
    assert len(AGENT_ENGINEERING_CATEGORIES) == 4
    expected_categories = {
        "tool_schema_permissions",
        "retrieval_filter_citations",
        "idempotency_recovery",
        "eval_metrics_misuse",
    }
    assert {item["category"] for item in AGENT_ENGINEERING_CATEGORIES} == expected_categories

    for item in AGENT_ENGINEERING_CATEGORIES:
        family = item["runnable_family_id"]
        family_tasks = [task for task in TASKS.values() if task["family_id"] == family]
        trains = [task for task in family_tasks if task["split"] == "train"]
        retests = [task for task in family_tasks if task["split"] == "retest"]
        assert len(trains) == 1
        assert len(retests) >= 5
        assert trains[0]["independent_retest"] is False
        assert all(task["independent_retest"] is True and "hint" not in task for task in retests)
        signatures = [task["scenario_signature"] for task in family_tasks]
        assert len(set(signatures)) == len(signatures)
        assert item["candidate_task_id"] in CANDIDATE_TASKS


def test_candidate_tasks_stay_unpublished_and_blocked_until_d06():
    """需要 D06 新执行能力的候选任务绝不能进入 TASKS、catalog() 或被 grade() 执行。"""
    public_ids = {entry["id"] for entry in catalog()}
    for cand_id, cand in CANDIDATE_TASKS.items():
        assert cand["status"] == "candidate"
        assert cand["published"] is False
        assert cand["requires_runner_capability"] == "d06_python_agent_sandbox"
        assert cand_id not in TASKS
        assert cand_id not in public_ids
        with pytest.raises(KeyError):
            grade(cand_id, 0)

    summaries = candidate_contracts_summary()
    assert len(summaries) == 4
    private = {
        "tests",
        "rubric",
        "acceptable_alternatives",
        "error_anchors",
        "function",
        "prompt",
        "starter",
        "source_ids",
        "scenario_signature",
    }
    for item in summaries:
        assert not private.intersection(item)
        assert item["status"] == "candidate"
        assert item["published"] is False

    first = summaries[0]
    first["enhancement_modes"].clear()
    first["status"] = "published"
    refreshed = candidate_contracts_summary()[0]
    assert refreshed["enhancement_modes"] == CANDIDATE_TASKS[first["id"]]["enhancement_modes"]
    assert refreshed["enhancement_modes"]
    assert refreshed["status"] == "candidate"


def test_e03_sources_exist_in_c06_manifest_when_repo_root_mounted():
    """新增可运行题与 D06 候选只引用 C06 清单中存在的非用户项目来源。"""
    if not CORPUS_MANIFEST_PATH.is_file() and not (CORPUS_MANIFEST_PATH.parents[2] / "docker-compose.yml").is_file():
        pytest.skip("仅挂载 backend 目录时无法读取仓库根目录 corpus/agent-app-dev/manifest.json")

    manifest = json.loads(CORPUS_MANIFEST_PATH.read_text(encoding="utf-8"))
    by_id = {item["id"]: item for item in manifest["sources"]}
    for task_id, task in (AGENT_E03_TASKS | CANDIDATE_TASKS).items():
        assert task["source_ids"], task_id
        for source_id in task["source_ids"]:
            assert source_id in by_id, (task_id, source_id)
            assert by_id[source_id]["source_kind"] != "user_project", (task_id, source_id)


@pytest.mark.parametrize("task_id", list(AGENT_E03_TASKS))
def test_e03_runnable_tasks_have_complete_grading_metadata(task_id):
    """每道新增可运行题都声明判分依据、替代正解、错误锚点和外部先验口径。"""
    task = TASKS[task_id]
    for key in ("rubric", "acceptable_alternatives", "error_anchors"):
        assert task[key], key
    assert task["external_prior_exposure_policy"] == "self_reported_or_unknown"


def test_training_enhancements_augment_without_replacing_base_or_legacy_tasks():
    """故障推演与先预测再运行仅作训练期增强，保留全部原有 18 道 Python/SQL/Java 历史题。"""
    assert set(LEGACY_TASK_IDS) <= set(TASKS)
    for train_id in (
        "agent-tool-auth-train",
        "agent-rag-filter-train",
        "agent-idem-recovery-train",
        "agent-eval-metrics-train",
    ):
        enh = training_enhancement_for(train_id)
        assert enh is not None
        assert set(enh["modes"]) == {"predict_before_run", "failure_deduction"}
        assert enh["predict_prompt"] and enh["failure_drill"]
        enh["modes"].clear()
        enh["predict_prompt"] = ""
        refreshed = training_enhancement_for(train_id)
        assert set(refreshed["modes"]) == {"predict_before_run", "failure_deduction"}
        assert refreshed["predict_prompt"]
    # 复测题不挂训练增强，防止提前泄露解题思路。
    assert training_enhancement_for("agent-idem-recovery-retest-1") is None
    assert training_enhancement_for("agent-eval-metrics-retest-1") is None


@pytest.mark.parametrize("statement", ["DELETE FROM obs", "DROP TABLE obs", "UPDATE obs SET id = 2"])
def test_readonly_sql_authorizer_denies_writes(statement):
    """只读 authorizer 在成功创建测试表后拒绝数据及结构写入。"""
    setup_sql = "CREATE TABLE obs(id INTEGER); INSERT INTO obs VALUES (1);"
    assert _run_readonly_sql(setup_sql, "SELECT id FROM obs") == [[1]]
    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        _run_readonly_sql(setup_sql, statement)


@pytest.mark.parametrize(
    ("task_id", "required_sql", "replacement"),
    [
        ("agent-eval-metrics-retest-1", "split = 'retest' AND ", ""),
        ("agent-eval-metrics-retest-1", " ORDER BY id ASC", ""),
        ("agent-eval-metrics-retest-5", " ORDER BY id ASC", ""),
    ],
    ids=["missing-retest-split", "unordered-observations", "unordered-batches"],
)
def test_e03_fixtures_reject_known_sql_defects(task_id, required_sql, replacement):
    """仅注入一处已知缺陷，确认首个隐藏用例能区分缺陷解和正解。"""
    correct = ORACLES["tasks"][task_id]["correct"]
    assert required_sql in correct
    defective = correct.replace(required_sql, replacement, 1)
    case = TASKS[task_id]["tests"][0]
    assert _run_readonly_sql(case["input"], correct) == case["expected"]
    assert _run_readonly_sql(case["input"], defective) != case["expected"]


def test_e03_metric_fixture_rejects_inner_join_with_conditional_counts():
    """即使以条件聚合排除系统错误，内连接仍会漏掉没有作答记录的题族。"""
    correct = (
        "SELECT f.code, COUNT(CASE WHEN a.status IN ('correct', 'incorrect') THEN 1 END), "
        "SUM(CASE WHEN a.status = 'correct' THEN 1 ELSE 0 END) "
        "FROM families f LEFT JOIN attempts a ON a.family_id = f.id GROUP BY f.code ORDER BY f.code ASC"
    )
    defective = correct.replace("LEFT JOIN", "INNER JOIN")
    case = TASKS["agent-eval-metrics-train"]["tests"][0]
    assert _run_readonly_sql(case["input"], correct) == case["expected"]
    assert _run_readonly_sql(case["input"], defective) == [row for row in case["expected"] if row[0] != "tool"]


@pytest.mark.parametrize("task_id", ["agent-idem-recovery-train", "agent-eval-metrics-train"])
def test_e03_executable_tasks_require_isolated_grading(task_id):
    """可执行题不能经选择题评分入口判分。"""
    with pytest.raises(ValueError, match="隔离执行"):
        grade(task_id, 0)


@pytest.mark.parametrize("task_id", list(AGENT_E03_TASKS))
def test_frozen_e03_runnable_oracles_verify_correct_wrong_and_shortcut(task_id):
    """12 道新增可运行 SQL 题冻结摘要匹配，在只读 authorizer 下正解通过、缺陷与投机解全拒。"""
    task = TASKS[task_id]
    oracle = ORACLES["tasks"][task_id]
    digest = hashlib.sha256(json.dumps(task, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert digest == oracle["sha256"], "E03 题库发生漂移；请显式审阅 oracle 后再升级版本"
    assert task["grade_version"] == oracle.get("grade_version", ORACLES["grade_version"])
    for label in ("correct", "wrong", "shortcut"):
        checks = [_run_readonly_sql(case["input"], oracle[label]) == case["expected"] for case in task["tests"]]
        assert all(checks) is (label == "correct"), f"{task_id} 的 {label} 解判定不符合预期"


@pytest.mark.parametrize("cand_id", list(CANDIDATE_TASKS))
def test_frozen_e03_candidate_contracts_verify_correct_wrong_and_shortcut(cand_id):
    """4 道待 D06 候选 Python 契约的隐藏测试自洽：正解全过、缺陷解与投机解全拒，但不对外发布。"""
    task = CANDIDATE_TASKS[cand_id]
    oracle = ORACLES["candidates"][cand_id]
    digest = hashlib.sha256(json.dumps(task, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert digest == oracle["sha256"]
    for label in ("correct", "wrong", "shortcut"):
        namespace: dict = {}
        exec(oracle[label], namespace)  # 仅执行版本控制中的人工冻结 oracle，不执行用户输入。
        fn = namespace[task["function"]]
        checks = [fn(*case["input"]) == case["expected"] for case in task["tests"]]
        assert all(checks) is (label == "correct"), f"候选契约 {cand_id} 的 {label} 解判定不符合预期"


def test_e03_catalog_allowlist_and_system_error_isolation():
    """公开目录隐藏 E03 私有字段；系统错误（not_evaluated）不计入能力失败且不污染分母。"""
    private = {
        "answer",
        "hint",
        "explanation",
        "tests",
        "function",
        "rubric",
        "acceptable_alternatives",
        "error_anchors",
        "source_ids",
        "scenario_signature",
    }
    entries = [item for item in catalog(role_id=ROLE_ID) if item["family_id"] in AGENT_E03_FAMILIES]
    assert len(entries) == len(AGENT_E03_TASKS)
    for entry in entries:
        assert not private.intersection(entry)
    infra_entries = catalog(role_id="ai-infra")
    assert infra_entries
    assert not set(AGENT_E03_FAMILIES).intersection(item["family_id"] for item in infra_entries)

    train_data = {
        "task_id": "agent-eval-metrics-train",
        **attempt_outcome(TASKS["agent-eval-metrics-train"], {"execution": "completed", "passed": True, "feedback": "通过"}),
    }
    err_data = {
        "task_id": "agent-eval-metrics-retest-1",
        **attempt_outcome(TASKS["agent-eval-metrics-retest-1"], {"execution": "error", "passed": False, "feedback": "执行器错误"}),
    }
    assert err_data["status"] == "not_evaluated"
    assert err_data["error_type"] == "error"
    records = [
        {"id": "c1", "kind": "claim", "data": {"text": "搭建回归评测"}, "created_at": "2026-11-19T00:00:00+00:00"},
        {"id": "a1", "kind": "attempt", "data": train_data, "created_at": "2026-11-19T00:01:00+00:00"},
        {"id": "a2", "kind": "attempt", "data": err_data, "created_at": "2026-11-19T00:02:00+00:00"},
    ]
    skill = next(item for item in project_portfolio(records)["skills"] if item["skill"] == "Agent 评测与指标审计")
    assert skill["independent_retests"] == 0
    assert skill["last_passed"] is True

    # 保持题目和历史相同，仅改变执行终态，比较能力证据口径。
    incorrect_data = {
        "task_id": err_data["task_id"],
        "assisted": False,
        **attempt_outcome(TASKS[err_data["task_id"]], {"execution": "completed", "passed": False, "feedback": "用例未通过"}),
    }
    assert incorrect_data["status"] == "incorrect"
    assert incorrect_data["error_type"] == "tests_failed"
    incorrect_records = [*records[:-1], {**records[-1], "data": incorrect_data}]
    incorrect_skill = next(item for item in project_portfolio(incorrect_records)["skills"] if item["skill"] == skill["skill"])
    assert incorrect_skill["independent_retests"] == 1
    assert incorrect_skill["last_passed"] is False

    mission = SimpleNamespace(
        daily_minutes=40,
        role="Agent 应用开发",
        role_id=ROLE_ID,
        profile_revision=roles.PROFILE_REVISION,
        jd="Agent 评测与回归、权限隔离与故障恢复",
    )
    plan = recommend(mission, records)
    eval_skill = next(item for item in plan["skills"] if item["family_id"] == "agent-eval-metrics")
    assert eval_skill["task_id"] == "agent-eval-metrics-retest-2"
    assert eval_skill["action"] == "retest"


def test_roles_2026_11_19_2_wires_all_four_families_and_preserves_2026_11_19_1():
    """升级至 2026-11-19.2 关联全部四类题族并保持 preview，同时完整保留 2026-11-19.1 历史快照。"""
    prev = roles.profile_at(ROLE_ID, "2026-11-19.1")
    curr = roles.profile_at(ROLE_ID, "2026-11-19.2")
    assert prev is not None and prev["families"] == ["agent-tool-authorization", "agent-rag-evidence"]
    assert curr is not None and curr["families"] == list(AGENT_ALL_ENGINEERING_FAMILIES)
    assert curr["status"] == "preview"

    # 新版任务可调度全部 4 类题族，不要求用户提交个人仓库。
    mission = SimpleNamespace(
        daily_minutes=40,
        role="Agent 应用开发",
        role_id=ROLE_ID,
        profile_revision="2026-11-19.2",
        jd="工具调用、RAG、故障恢复、评测",
    )
    plan = recommend(mission, [{"id": "c1", "kind": "claim", "data": {"text": "基础训练"}, "created_at": "2026-11-19T00:00:00+00:00"}])
    assert {item["family_id"] for item in plan["skills"]} == set(AGENT_ALL_ENGINEERING_FAMILIES)


def test_cross_mission_request_ids_are_counted_independently():
    """同一请求号可属于不同任务，全局去重不能通过。"""
    task = TASKS["agent-idem-recovery-train"]
    correct = ORACLES["tasks"]["agent-idem-recovery-train"]["correct"]
    global_dedup = (
        "SELECT mission_id, COUNT(*) FROM (SELECT MIN(mission_id) AS mission_id, request_id "
        "FROM job_deliveries WHERE status='committed' GROUP BY request_id) "
        "GROUP BY mission_id ORDER BY mission_id"
    )
    assert all(_run_readonly_sql(case["input"], correct) == case["expected"] for case in task["tests"])
    assert any(_run_readonly_sql(case["input"], global_dedup) != case["expected"] for case in task["tests"])
