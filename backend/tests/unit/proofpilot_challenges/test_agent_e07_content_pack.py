"""PP-E07：Agent 应用岗位八域基础题、首批两组独立复测与发布门控的回归验证。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from proofpilot.domain import agent_content, roles
from proofpilot.domain.agent_content import (
    AGENT_E07_FAMILIES,
    AGENT_E07_TASKS,
    AGENT_SKILL_IDS,
    CONTENT_PACK_VERSION,
    FOUNDATIONAL_QUESTIONS,
    ROLE_ID,
    content_pack_readiness,
    foundational_feedback_exposure,
    foundational_hint_exposure,
    public_foundational_catalog,
)
from proofpilot.domain.challenges import TASKS, catalog, grade
from proofpilot.domain.contracts import attempt_outcome
from proofpilot.domain.policy import recommend
from proofpilot.domain.portfolio import project_portfolio

ORACLES = json.loads((Path(__file__).parents[2] / "fixtures/proofpilot/challenges/agent-e07-oracles.json").read_text(encoding="utf-8"))
CORPUS_MANIFEST_PATH = Path(__file__).parents[4] / "corpus/agent-app-dev/manifest.json"


def _corpus_manifest() -> dict | None:
    if not CORPUS_MANIFEST_PATH.exists():
        return None
    return json.loads(CORPUS_MANIFEST_PATH.read_text(encoding="utf-8"))


def _reviewed_manifest() -> dict:
    """构造全部引用来源均已 reviewed 的测试用 manifest。"""
    return {
        "sources": [
            {"id": sid, "source_kind": "knowledge", "review_status": "reviewed"} for sid in sorted(agent_content.referenced_source_ids())
        ]
    }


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


def test_agent_skill_ids_stay_aligned_with_roles_catalog():
    """E07 的八域 skill_id 列表必须与 roles.py 中 agent-app-dev 技能词表完全一致。"""
    role_skills = {item["skill_id"] for item in roles.profile(ROLE_ID)["skills"]}
    assert set(AGENT_SKILL_IDS) == role_skills


def test_foundational_bank_covers_all_eight_domains_with_unique_targets():
    """八域每域至少 2 道不同目标基础题，共 >=16 题，均带依据、rubric、替代正解与错误锚点。"""
    assert len(FOUNDATIONAL_QUESTIONS) >= 16
    by_skill: dict[str, list[dict]] = {skill: [] for skill in AGENT_SKILL_IDS}
    targets: list[str] = []
    for item in FOUNDATIONAL_QUESTIONS:
        assert item["role_id"] == ROLE_ID
        assert item["skill_id"] in by_skill
        assert item["source_ids"]
        assert len(item["rubric"]) >= 2
        assert item["acceptable_alternatives"]
        assert item["error_anchors"]
        assert foundational_hint_exposure(item) == "training_only"
        assert foundational_feedback_exposure(item) == "immediate"
        assert item["external_prior_exposure_policy"] == "self_reported_or_unknown"
        by_skill[item["skill_id"]].append(item)
        targets.append(item["target"])
    assert all(len(items) >= 2 for items in by_skill.values())
    assert len(set(targets)) == len(targets), "基础题考察目标不能重复"


def test_public_foundational_catalog_hides_private_rubric_and_hints():
    """公开基础题目录不得泄漏评分 rubric、替代正解、错误锚点或提示正文，且空字符串不退回全量。"""
    items = public_foundational_catalog()
    assert len(items) == len(FOUNDATIONAL_QUESTIONS)
    private = {"rubric", "acceptable_alternatives", "error_anchors", "hint", "source_ids"}
    for item in items:
        assert not private.intersection(item)
        assert item["hint_exposure"] == "training_only"
        assert item["feedback_exposure"] == "immediate"
        assert item["external_prior_exposure_policy"] == "self_reported_or_unknown"
    filtered = public_foundational_catalog(skill_id="tool-calling")
    assert len(filtered) == 2
    assert all(item["skill_id"] == "tool-calling" for item in filtered)
    assert public_foundational_catalog(skill_id="") == []


def test_agent_e07_sources_exist_in_c06_manifest_when_repo_root_mounted():
    """所有 E07 引用的来源 ID 必须真实存在于 C06 manifest，且不得引用用户私有模板。"""
    manifest = _corpus_manifest()
    if manifest is None:
        pytest.skip("仅挂载 backend 目录时无法读取仓库根目录 corpus/agent-app-dev/manifest.json")
    by_id = {item["id"]: item for item in manifest["sources"]}
    for item in FOUNDATIONAL_QUESTIONS:
        assert set(item["source_ids"]) <= set(by_id)
        assert all(by_id[sid]["source_kind"] != "user_project" for sid in item["source_ids"])
    for task in AGENT_E07_TASKS.values():
        assert set(task["source_ids"]) <= set(by_id)
        assert all(by_id[sid]["source_kind"] != "user_project" for sid in task["source_ids"])


def test_agent_e07_retest_families_have_distinct_scenarios_and_verdict_size():
    """至少两组可运行题族，每族 1 训练 + >=5 独立新情境复测，场景签名互不重复。"""
    assert len(AGENT_E07_FAMILIES) >= 2
    for family in AGENT_E07_FAMILIES:
        family_tasks = [task for task in AGENT_E07_TASKS.values() if task["family_id"] == family]
        trains = [task for task in family_tasks if task["split"] == "train"]
        retests = [task for task in family_tasks if task["split"] == "retest"]
        assert len(trains) == 1
        assert len(retests) >= 5
        assert trains[0]["independent_retest"] is False
        assert "hint" in trains[0]
        assert all(task["independent_retest"] is True and "hint" not in task for task in retests)
        signatures = [task["scenario_signature"] for task in family_tasks]
        assert len(set(signatures)) == len(signatures), "复测题必须是不同情境，不能只是改变量名"


def test_catalog_allowlist_and_role_filtering():
    """公开挑战目录不得泄漏私有字段，且按 role_id 过滤时隔离其他岗位专属题。"""
    private = {"answer", "hint", "explanation", "tests", "function", "rubric", "acceptable_alternatives", "error_anchors"}
    agent_entries = [item for item in catalog(role_id=ROLE_ID) if item["family_id"] in AGENT_E07_FAMILIES]
    assert len(agent_entries) == len(AGENT_E07_TASKS)
    for entry in agent_entries:
        assert not private.intersection(entry)
        assert entry["hint_exposure"] == ("training_only" if entry["phase"] == "training" else "none")
        assert entry["feedback_exposure"] == ("immediate" if entry["phase"] == "training" else "after_mission")
    # 非 Agent 岗位过滤视图不包含 agent-app-dev 专属题。
    infra_entries = catalog(role_id="ai-infra")
    assert all(entry["family_id"] not in AGENT_E07_FAMILIES for entry in infra_entries)


def test_invalid_inputs_on_agent_tasks_fail_closed():
    """E07 选择题越界序号与 SQL 题直调 grade() 必须显式报错，不产出错误能力成绩。"""
    with pytest.raises(ValueError, match="无效"):
        grade("agent-tool-auth-train", 99)
    with pytest.raises(ValueError, match="无效"):
        grade("agent-tool-auth-retest-1", True)
    with pytest.raises(ValueError, match="隔离执行"):
        grade("agent-rag-filter-train", 0)


@pytest.mark.parametrize("task_id", list(AGENT_E07_TASKS))
def test_frozen_agent_e07_oracles_verify_correct_wrong_and_shortcut(task_id):
    """每道 E07 题的冻结摘要必须匹配；正解在只读沙盒约束下通过，缺陷解与投机解均被拒绝。"""
    task = TASKS[task_id]
    oracle = ORACLES["tasks"][task_id]
    digest = hashlib.sha256(json.dumps(task, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert digest == oracle["sha256"], "E07 题库发生漂移；请显式审阅 oracle 后再升级版本"
    assert task["grade_version"] == ORACLES["grade_version"] == CONTENT_PACK_VERSION
    for label in ("correct", "wrong", "shortcut"):
        if task["kind"] == "choice":
            passed = grade(task_id, oracle[label])["passed"]
        else:
            checks = [_run_readonly_sql(case["input"], oracle[label]) == case["expected"] for case in task["tests"]]
            passed = all(checks)
        assert passed is (label == "correct"), f"{task_id} 的 {label} 解判定不符合预期"


def test_agent_rag_permission_intersection_rejects_duplicate_documents():
    """直接连接重复授权与会话记录会重复返回文档，不能通过集合交集复测。"""
    task_id = "agent-rag-filter-retest-4"
    case = TASKS[task_id]["tests"][0]
    duplicate_join = (
        "SELECT d.id, d.title FROM kb_docs d "
        "JOIN user_kb_grants g ON g.kb_id = d.kb_id AND g.user_id = 3 "
        "JOIN session_kbs s ON s.kb_id = d.kb_id AND s.session_id = 99 ORDER BY d.id ASC;"
    )
    assert _run_readonly_sql(case["input"], duplicate_join) != case["expected"]
    assert _run_readonly_sql(case["input"], ORACLES["tasks"][task_id]["correct"]) == case["expected"]


def test_agent_rag_train_rejects_omitted_secondary_sort_and_deleted_leak():
    """回归负例：漏掉二级排序 c.id ASC 或只排除 revoked 而放过 deleted 的查询必须失败。"""
    task = TASKS["agent-rag-filter-train"]
    only_score_desc = (
        "SELECT c.id, c.score FROM chunks c JOIN sources s ON s.id = c.source_id "
        "WHERE s.mission_id = 10 AND s.status = 'active' ORDER BY c.score DESC;"
    )
    leaks_deleted = (
        "SELECT c.id, c.score FROM chunks c JOIN sources s ON s.id = c.source_id "
        "WHERE s.mission_id = 10 AND s.status != 'revoked' ORDER BY c.score DESC, c.id ASC;"
    )
    assert not all(_run_readonly_sql(case["input"], only_score_desc) == case["expected"] for case in task["tests"])
    assert not all(_run_readonly_sql(case["input"], leaks_deleted) == case["expected"] for case in task["tests"])


def test_agent_system_error_wired_through_attempt_outcome_portfolio_and_policy():
    """经由 attempt_outcome 产生的超时未评价记录不计入能力失败，也不把策略退回失败训练。"""
    train_data = {
        "task_id": "agent-rag-filter-train",
        **attempt_outcome(TASKS["agent-rag-filter-train"], {"execution": "completed", "passed": True, "feedback": "通过"}),
    }
    timeout_data = {
        "task_id": "agent-rag-filter-retest-1",
        **attempt_outcome(TASKS["agent-rag-filter-retest-1"], {"execution": "timeout", "passed": False, "feedback": "超时"}),
    }
    assert timeout_data["status"] == "not_evaluated"
    assert timeout_data["independent_retest"] is True

    records = [
        {"id": "c1", "kind": "claim", "data": {"text": "实现了 RAG 权限过滤"}, "created_at": "2026-11-19T00:00:00+00:00"},
        {"id": "att-train", "kind": "attempt", "data": train_data, "created_at": "2026-11-19T00:01:00+00:00"},
        {"id": "att-timeout", "kind": "attempt", "data": timeout_data, "created_at": "2026-11-19T00:02:00+00:00"},
    ]
    portfolio = project_portfolio(records)
    rag_skill = next(item for item in portfolio["skills"] if item["skill"] == "Agent RAG 检索与引用")
    assert rag_skill["independent_retests"] == 0
    assert rag_skill["retest_passes"] == 0
    assert rag_skill["last_passed"] is True

    agent_mission = SimpleNamespace(
        daily_minutes=30,
        role="Agent 应用开发",
        role_id=ROLE_ID,
        profile_revision=roles.PROFILE_REVISION,
        jd="RAG 检索增强",
    )
    plan = recommend(agent_mission, records)
    rag_plan = next(item for item in plan["skills"] if item["skill"] == "Agent RAG 检索与引用")
    # 故障作答仍标记 retest-1 已见，但不算答错，策略推进到下一道独立复测 retest-2。
    assert rag_plan["task_id"] == "agent-rag-filter-retest-2"
    assert rag_plan["action"] == "retest"


def test_readiness_stays_preview_while_corpus_sources_are_draft():
    """C06 来源仍为 draft 时必须阻断发布；仅当全部引用来源 reviewed 且结构完整才返回就绪。"""
    manifest = _corpus_manifest() or {
        "sources": [
            {"id": sid, "source_kind": "knowledge", "review_status": "draft"} for sid in sorted(agent_content.referenced_source_ids())
        ]
    }
    draft_status = content_pack_readiness(manifest)
    assert draft_status["publish_ready"] is False
    assert draft_status["recommended_role_status"] == "preview"
    assert "unreviewed_corpus_sources" in draft_status["blocking_reasons"]
    assert roles.capability_state(ROLE_ID) == "preview"

    reviewed_status = content_pack_readiness(_reviewed_manifest())
    assert reviewed_status["publish_ready"] is True
    assert reviewed_status["recommended_role_status"] == "available"
    assert reviewed_status["blocking_reasons"] == []


def test_readiness_guards_reject_each_negative_condition(monkeypatch):
    """content_pack_readiness 的每条守卫都必须由对应负向案例触发正确阻断原因。"""
    # 1. 未提供 manifest
    missing_manifest = content_pack_readiness(None)
    assert missing_manifest["publish_ready"] is False
    assert "corpus_manifest_not_provided" in missing_manifest["blocking_reasons"]

    # 2. 非法 manifest 结构
    invalid_manifest = content_pack_readiness({"sources": "bad"})
    assert "invalid_corpus_manifest" in invalid_manifest["blocking_reasons"]

    # 3. 重复 source id（防止前 rejected 被后 reviewed 静默覆盖）
    dup_manifest = _reviewed_manifest()
    first = deepcopy(dup_manifest["sources"][0])
    dup_manifest["sources"].insert(0, {**first, "review_status": "rejected"})
    dup_res = content_pack_readiness(dup_manifest)
    assert dup_res["publish_ready"] is False
    assert "duplicate_corpus_source_ids" in dup_res["blocking_reasons"]
    assert "rejected_corpus_sources" in dup_res["blocking_reasons"]

    # 4. 缺失引用来源
    incomplete_manifest = _reviewed_manifest()
    incomplete_manifest["sources"].pop()
    missing_src = content_pack_readiness(incomplete_manifest)
    assert "missing_corpus_sources" in missing_src["blocking_reasons"]

    # 5. 引用 user_project 私有来源模板
    private_manifest = _reviewed_manifest()
    private_manifest["sources"][0]["source_kind"] = "user_project"
    private_res = content_pack_readiness(private_manifest)
    assert "forbidden_source_kind" in private_res["blocking_reasons"]

    # 6. 缺少基础题覆盖或目标重复
    monkeypatch.setattr(agent_content, "FOUNDATIONAL_QUESTIONS", FOUNDATIONAL_QUESTIONS[:-1])
    assert "incomplete_foundational_coverage" in content_pack_readiness(_reviewed_manifest())["blocking_reasons"]
    monkeypatch.undo()

    # 7. 缺少训练题
    no_train = {k: v for k, v in AGENT_E07_TASKS.items() if k != "agent-rag-filter-train"}
    monkeypatch.setattr(agent_content, "AGENT_E07_TASKS", no_train)
    assert "missing_training_task" in content_pack_readiness(_reviewed_manifest())["blocking_reasons"]
    monkeypatch.undo()

    # 8. 复测题不足 5 道
    short_retest = {k: v for k, v in AGENT_E07_TASKS.items() if k != "agent-rag-filter-retest-5"}
    monkeypatch.setattr(agent_content, "AGENT_E07_TASKS", short_retest)
    assert "insufficient_retest_pool" in content_pack_readiness(_reviewed_manifest())["blocking_reasons"]
    monkeypatch.undo()

    # 9. 同族复测场景签名重复（改变量名复制）
    dup_sig = deepcopy(AGENT_E07_TASKS)
    dup_sig["agent-rag-filter-retest-2"]["scenario_signature"] = dup_sig["agent-rag-filter-retest-1"]["scenario_signature"]
    monkeypatch.setattr(agent_content, "AGENT_E07_TASKS", dup_sig)
    assert "duplicate_scenario_signature" in content_pack_readiness(_reviewed_manifest())["blocking_reasons"]
    monkeypatch.undo()

    # 10. 单题缺少 source_ids
    empty_src = deepcopy(AGENT_E07_TASKS)
    empty_src["agent-tool-auth-train"]["source_ids"] = []
    monkeypatch.setattr(agent_content, "AGENT_E07_TASKS", empty_src)
    assert "invalid_task_metadata" in content_pack_readiness(_reviewed_manifest())["blocking_reasons"]


def test_policy_routes_agent_role_missions_to_e07_families_and_preserves_legacy():
    """Agent 新版任务调度 E07 题族；2026-11-07.1 历史快照与旧文本任务均继续只走旧三族。"""
    agent_mission = SimpleNamespace(
        daily_minutes=30,
        role="Agent 应用开发",
        role_id=ROLE_ID,
        profile_revision=roles.PROFILE_REVISION,
        jd="要求熟悉 RAG 检索增强与向量检索，能把引用与权限闭合。",
    )
    plan = recommend(agent_mission, [{"id": "c1", "kind": "claim", "data": {}, "created_at": "2026-11-19T00:00:00+00:00"}])
    skill_tasks = [item["task_id"] for item in plan["skills"]]
    assert skill_tasks[0] == "agent-rag-filter-train"
    assert {"agent-rag-filter-train", "agent-tool-auth-train"} <= set(skill_tasks)

    # 历史快照 2026-11-07.1 的任务经 recommend() 也不会被改写成 E07 题族。
    old_mission = SimpleNamespace(
        daily_minutes=30,
        role="Agent 应用开发",
        role_id=ROLE_ID,
        profile_revision="2026-11-07.1",
        jd="要求熟悉 RAG 检索增强与工具调用。",
    )
    old_plan = recommend(old_mission, [])
    assert all(not TASKS[item["task_id"]].get("role_ids") for item in old_plan["skills"])

    legacy_mission = SimpleNamespace(daily_minutes=30, role="Python 后端", jd="Python")
    legacy_plan = recommend(legacy_mission, [])
    assert all(not TASKS[item["task_id"]].get("role_ids") for item in legacy_plan["skills"])
