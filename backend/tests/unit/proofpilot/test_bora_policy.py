"""PP-B04：多预算 BORA 决策、覆盖与重复控制、用户换行动、Core 候选适配与基线对照测试。"""

from __future__ import annotations

import importlib
import itertools
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from proofpilot.domain import budget as budget_ledger
from proofpilot.domain import roles, sources
from proofpilot.domain.agent_content import FOUNDATIONAL_QUESTIONS
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.policy import HEURISTIC_DISCLAIMER, POLICY_VERSION, core_action_candidates, recommend

_SEQ = itertools.count(1)


def _mission(**overrides):
    defaults = {"daily_minutes": 40, "jd": "", "role": "Python 后端"}
    return SimpleNamespace(**(defaults | overrides))


def _record(kind: str, **data):
    return {"id": f"{kind}-{next(_SEQ)}", "kind": kind, "data": data, "created_at": datetime.now(UTC).isoformat()}


def _comparison_records(claim_id, *, reference_status="reviewed"):
    """构造同一主张下可单独改变审核状态的两侧记录。"""
    records = []
    for kind, purpose, status in (
        ("user_project", "claim_evidence", "reviewed"),
        ("reference_project", "background", reference_status),
    ):
        source = _record("source", **sources.normalise(kind, purpose, review_status=status, commit="a" * 40))
        evidence = _record(
            "evidence",
            claim_ids=[claim_id],
            source_id=source["id"],
            path="sample.py",
            excerpt="return normalize(value)" if kind == "user_project" else "return value.strip()",
            commit=source["data"]["commit"],
            line_start=1,
            line_end=1,
        )
        records.extend((source, evidence))
    return records


def _budget(*, minutes: int = 40, tokens: int = 40_000, cost_micros: int = 500_000, executions: int = 5):
    return {
        "day": "2026-11-19",
        "accounts": {
            "minutes": {"reserved": 0, "committed": 0, "limit": minutes, "remaining": minutes, "over_limit": False},
            "elapsed_ms": {"reserved": 0, "committed": 0, "limit": None},
            "tokens": {"reserved": 0, "committed": 0, "limit": tokens, "remaining": tokens, "over_limit": False},
            "cost_micros": {
                "reserved": 0,
                "committed": 0,
                "limit": cost_micros,
                "remaining": cost_micros,
                "over_limit": False,
            },
            "executions": {"reserved": 0, "committed": 0, "limit": executions, "remaining": executions, "over_limit": False},
        },
        "flags": {"unknown_price": False, "missing_usage": False, "over_limit": []},
        "entries": [],
    }


def _clean_attempt(task_id: str, passed: bool = True):
    task = TASKS[task_id]
    return _record(
        "attempt",
        task_id=task_id,
        skill=task["skill"],
        family_id=task["family_id"],
        grade_version=task["grade_version"],
        phase=task["phase"],
        split=task["split"],
        independent_retest=task["independent_retest"],
        hint_level=0,
        passed=passed,
        assisted=False,
        status="correct" if passed else "incorrect",
    )


def _answered_three(claim_id: str) -> list[dict]:
    return [
        _record("evidence", claim_ids=[claim_id]),
        _record("answer", question_id="q-a"),
        _record("answer", question_id="q-b"),
        _record("answer", question_id="q-c"),
    ]


def test_deterministic_replay_produces_identical_plan():
    """固定输入必须可以确定性重放完全一致的候选、选择与理由。"""
    mission = _mission(
        role="Agent 应用开发",
        role_id="agent-app-dev",
        profile_revision=roles.PROFILE_REVISION,
        jd="要求熟悉工具调用与 RAG 检索增强",
    )
    claim = _record("claim", text="实现 RAG 检索")
    records = [claim, _record("evidence", claim_ids=[claim["id"]])]
    budget = _budget(minutes=30, tokens=20_000, executions=4)

    first = recommend(mission, records, budget=budget)
    second = recommend(mission, records, budget=budget)
    assert first == second
    assert first["policy_version"] == POLICY_VERSION
    for action in first["actions"]:
        assert action["explanation"]["note"] == HEURISTIC_DISCLAIMER
        assert "掌握概率" not in action["reason"]
        assert set(action["estimated_cost"]) == {"minutes", "tokens", "cost_micros", "executions"}


def test_multibudget_tokens_and_cost_filter_model_actions_including_cost_insufficient(monkeypatch):
    """token、费用耗尽（<=0）及费用不足（0 < remaining < estimate）均拦截模型追问，同时放行线下动作。"""
    claim = _record("claim", text="项目")
    records = [claim, _record("evidence", claim_ids=[claim["id"]])]

    no_tokens = recommend(_mission(jd="Python"), records, budget=_budget(minutes=30, tokens=0, executions=5))
    assert all(a["action"] != "interview" for a in no_tokens["actions"])
    assert any(a["action"] == "challenge" for a in no_tokens["actions"])
    assert any(item["reason_code"] == "budget_tokens_insufficient" for item in no_tokens["filtered_out"])

    no_cost = recommend(_mission(jd="Python"), records, budget=_budget(minutes=30, tokens=50_000, cost_micros=0, executions=5))
    assert all(a["action"] != "interview" for a in no_cost["actions"])
    assert any(item["reason_code"] == "budget_cost_exhausted" for item in no_cost["filtered_out"])

    monkeypatch.setattr(budget_ledger, "cost_estimate", lambda: 15_000)
    low_cost = recommend(_mission(jd="Python"), records, budget=_budget(minutes=30, tokens=50_000, cost_micros=5_000, executions=5))
    assert all(a["action"] != "interview" for a in low_cost["actions"])
    assert any(item["reason_code"] == "budget_cost_insufficient" for item in low_cost["filtered_out"])


def test_multibudget_executions_exhausted_blocks_sandbox_tasks_but_allows_choice_tasks():
    """隔离执行次数耗尽时过滤 Python/SQL 可执行题，但仍允许不占沙盒额度的选择题。"""
    claim = _record("claim", text="项目")
    records = [claim, *_answered_three(claim["id"])]
    plan = recommend(_mission(jd="Python MySQL Java 幂等"), records, budget=_budget(minutes=30, executions=0))
    assert plan["actions"][0]["action"] == "challenge"
    assert plan["actions"][0]["task_id"] == "java-idempotency"
    assert plan["actions"][0]["estimated_cost"]["executions"] == 0
    filtered_ids = {item["task_id"] for item in plan["filtered_out"] if item["reason_code"] == "budget_executions_insufficient"}
    assert {"python-boundary", "sql-join"} <= filtered_ids


def test_stop_codes_cover_budget_user_excluded_verdicts_and_no_eligible_tasks(monkeypatch):
    """区分纯预算耗尽、混合用户跳过、全部判定完成、混合判定耗尽、全未判定耗尽与无题族等全部停止码。"""
    claim = _record("claim", text="项目")
    base = [claim, *_answered_three(claim["id"])]

    # 1. 纯预算耗尽（无用户排除）：分钟与执行次数不足，且 report 公开成本不含内部键。
    only_budget = recommend(_mission(jd="Python"), base, budget=_budget(minutes=2, tokens=0, executions=0))
    assert only_budget["actions"][0]["action"] == "report"
    assert only_budget["stop_code"] == "budget_exhausted"
    assert set(only_budget["actions"][0]["estimated_cost"]) == {"minutes", "tokens", "cost_micros", "executions"}

    # 2. 混合情形：钉在 2026-11-19.1（两族快照），token=0 拦截模型，剩余预算内可执行题被用户跳过 -> 返回 user_excluded_all。
    agent_mission = _mission(
        role="Agent 应用开发",
        role_id="agent-app-dev",
        profile_revision="2026-11-19.1",
        jd="RAG",
    )
    agent_base = [
        *base,
        *[
            _record("answer", track="foundational", skill_id=skill_id)
            for skill_id in sorted({item["skill_id"] for item in FOUNDATIONAL_QUESTIONS})
        ],
    ]
    mixed_user_skip = recommend(
        agent_mission,
        agent_base,
        budget=_budget(minutes=30, tokens=0, executions=0),
        exclude_task_ids={"agent-tool-auth-train"},
    )
    assert mixed_user_skip["actions"][0]["action"] == "report"
    assert mixed_user_skip["stop_code"] == "user_excluded_all"
    assert "跳过" in mixed_user_skip["stop_reason"]

    # 2b. 全部可用复测题在题族阶段被 exclude_task_ids 跳过时，必须返回 user_excluded_all 而非误报 pool_exhausted_undetermined。
    all_retests_excluded = {
        tid
        for tid, task in TASKS.items()
        if task["family_id"] in {"agent-tool-authorization", "agent-rag-evidence"} and task["split"] == "retest"
    }
    trained_both = [
        *agent_base,
        _clean_attempt("agent-tool-auth-train", passed=True),
        _clean_attempt("agent-rag-filter-train", passed=True),
    ]
    retest_skip_stop = recommend(agent_mission, trained_both, budget=_budget(minutes=40, tokens=0), exclude_task_ids=all_retests_excluded)
    assert retest_skip_stop["actions"][0]["action"] == "report"
    assert retest_skip_stop["stop_code"] == "user_excluded_all"

    # 3. Agent 岗位（含参考来源）全部题族达成判定后，foundational 与 reference_compare 不再阻塞 all_verdicts_decided。
    decided_records = [
        *base,
        _record("source", **sources.normalise("reference_project", "claim_evidence", review_status="reviewed", title="ref")),
    ]
    for tid, task in TASKS.items():
        if task["family_id"] in {"agent-tool-authorization", "agent-rag-evidence"}:
            decided_records.append(_clean_attempt(tid, passed=True))
    decided = recommend(agent_mission, decided_records, budget=_budget(minutes=40))
    assert decided["actions"][0]["action"] == "report"
    assert decided["stop_code"] == "all_verdicts_decided"

    # 4. 混合判定耗尽（一族达标，一族提示污染后练完仍未判定）。
    mixed_records = [*base, _record("hint", task_id="agent-rag-filter-train")]
    for tid, task in TASKS.items():
        if task["family_id"] == "agent-tool-authorization":
            mixed_records.append(_clean_attempt(tid, passed=True))
        elif task["family_id"] == "agent-rag-evidence":
            mixed_records.append(_clean_attempt(tid, passed=True))
    mixed_verdict = recommend(agent_mission, mixed_records, budget=_budget(minutes=40))
    assert mixed_verdict["stop_code"] == "mixed_verdicts_pool_exhausted"

    # 5. 全未判定耗尽（两族均提示污染练完）。
    undetermined_records = [
        *base,
        _record("hint", task_id="agent-tool-auth-train"),
        _record("hint", task_id="agent-rag-filter-train"),
    ]
    for tid, task in TASKS.items():
        if task["family_id"] in {"agent-tool-authorization", "agent-rag-evidence"}:
            undetermined_records.append(_clean_attempt(tid, passed=True))
    undetermined = recommend(agent_mission, undetermined_records, budget=_budget(minutes=40))
    assert undetermined["stop_code"] == "pool_exhausted_undetermined"

    # 6. 无可调度题族。
    from proofpilot.domain import policy as policy_mod

    monkeypatch.setattr(policy_mod, "TASKS", {})
    no_tasks = recommend(_mission(), base, budget=_budget(minutes=40))
    assert no_tasks["stop_code"] == "no_eligible_tasks"


def test_five_tracks_use_real_reference_project_source_and_respect_revision_and_convergence():
    """参考对照认真实 reference_project 来源并拒绝 rejected；基础问答遵守版本快照且覆完收敛不兜底。"""
    agent_mission = _mission(
        role="Agent 应用开发",
        role_id="agent-app-dev",
        profile_revision=roles.PROFILE_REVISION,
        jd="工具调用与 RAG 检索增强",
    )
    claim = _record("claim", text="实现 Agent 工具循环")
    records = [
        claim,
        *_comparison_records(claim["id"]),
        _clean_attempt("agent-tool-auth-train", passed=True),
    ]
    plan = recommend(agent_mission, records, budget=_budget(minutes=40, tokens=40_000, executions=5))
    all_candidates = [*plan["actions"], *plan["alternatives"]]
    tracks = {item["track"] for item in all_candidates}
    assert {"project_deep_dive", "foundational", "reference_compare", "independent_retest", "practice"} <= tracks

    # 负例 1：rejected 参考来源绝不触发 reference_compare。
    plan_rejected = recommend(agent_mission, [claim, *_comparison_records(claim["id"], reference_status="rejected")], budget=_budget())
    assert "reference_compare" not in {item["track"] for item in [*plan_rejected["actions"], *plan_rejected["alternatives"]]}

    # 负例 2：历史版本 2026-11-07.1（families=[]）不泄漏 E07 基础问答轨。
    old_mission = _mission(role="Agent 应用开发", role_id="agent-app-dev", profile_revision="2026-11-07.1", jd="RAG")
    old_plan = recommend(old_mission, [claim, _record("evidence", claim_ids=[claim["id"]])], budget=_budget())
    assert "foundational" not in {item["track"] for item in [*old_plan["actions"], *old_plan["alternatives"]]}

    # 负例 3：8 个基础技能全部覆盖后，不再兜底回退 FOUNDATIONAL_QUESTIONS[0]。
    all_covered_records = [
        claim,
        _record("evidence", claim_ids=[claim["id"]]),
        *[
            _record("answer", question_id=f"fq-{idx}", skill_id=q["skill_id"], track="foundational")
            for idx, q in enumerate(FOUNDATIONAL_QUESTIONS)
        ],
    ]
    covered_plan = recommend(agent_mission, all_covered_records, budget=_budget())
    assert "foundational" not in {item["track"] for item in [*covered_plan["actions"], *covered_plan["alternatives"]]}


def test_skipped_foundational_question_does_not_count_as_coverage():
    """跳过基础题后继续推荐同技能的另一道题，只有实际回答建立覆盖。"""
    mission = _mission(role_id="agent-app-dev", profile_revision=roles.PROFILE_REVISION, jd="RAG")
    current = [item for item in FOUNDATIONAL_QUESTIONS if item["skill_id"] == "retrieval"]
    question = _record("question", track="foundational", skill_id="retrieval", question_bank_id=current[0]["id"])
    records = [_record("claim", text="构建检索工具"), question, _record("skip", question_id=question["id"])]
    plan = recommend(mission, records, budget=_budget(), preferred_track="foundational")
    assert plan["actions"][0]["question_bank_id"] == current[1]["id"]


def test_continuous_session_rotates_multi_keyword_jd_and_covers_all_three_families():
    """多关键词 JD（如 Java 幂等，双命中得分 8）在连续会话中仍能轮转并覆盖全部 3/3 核心题族。"""
    claim = _record("claim", text="项目")
    records = [claim, *_answered_three(claim["id"])]
    budget = _budget(minutes=64, executions=10)
    mission = _mission(role="Java 后端", jd="Java 幂等")
    visited_families: list[str] = []
    for _ in range(6):
        plan = recommend(mission, records, budget=budget)
        first = plan["actions"][0]
        assert first["action"] in {"challenge", "retest"}
        visited_families.append(first["family_id"])
        records.append(_clean_attempt(first["task_id"], passed=True))
    assert len(set(visited_families)) == 3
    assert "sequence-initialization" in visited_families
    assert "outer-join-count" in visited_families
    assert "transactional-deduplication" in visited_families


def test_continuous_failures_do_not_starve_unvisited_families():
    """连续失败保留首次恢复机会，也要让其他未触达题族获得机会。"""
    claim = _record("claim", text="项目")
    records = [claim, *_answered_three(claim["id"])]
    mission = _mission(role="Java 后端", jd="Java 幂等")
    visited = []
    for _ in range(8):
        first = recommend(mission, records, budget=_budget(minutes=100, executions=20))["actions"][0]
        visited.append(first["family_id"])
        records.append(_clean_attempt(first["task_id"], passed=False))
    assert visited[0] == visited[1]
    assert len(set(visited)) == 3


@pytest.mark.parametrize("minutes,executions", [(0, 5), (40, 0)])
def test_excluded_retests_blocked_by_budget_report_budget_exhausted(minutes, executions):
    """题族级排除的复测只有在预算可行时才能归因为用户跳过。"""
    claim = _record("claim", text="项目")
    records = [claim, *_answered_three(claim["id"]), _clean_attempt("agent-rag-filter-train")]
    # 工具族先完成判定，剩余的 RAG 复测需要隔离执行。
    records.extend(_clean_attempt(tid) for tid, task in TASKS.items() if task["family_id"] == "agent-tool-authorization")
    excluded = {tid for tid, task in TASKS.items() if task["family_id"] == "agent-rag-evidence" and task["split"] == "retest"}
    # 只使用 E07 两族，避免 E03 新题族触发另一个可行的基础问答。
    mission = _mission(role="Agent 应用开发", role_id="agent-app-dev", profile_revision="2026-11-19.1", jd="RAG")
    plan = recommend(mission, records, budget=_budget(minutes=minutes, tokens=0, executions=executions), exclude_task_ids=excluded)
    assert plan["stop_code"] == "budget_exhausted"


def test_excluded_retests_cannot_override_unanswered_question_lock():
    """等待回答锁住题目时，预算不足不能归咎于无关的复测排除。"""
    claim = _record("claim", text="项目")
    records = [claim, *_answered_three(claim["id"]), _clean_attempt("agent-rag-filter-train"), _record("question", text="问题")]
    excluded = {tid for tid, task in TASKS.items() if task["family_id"] == "agent-rag-evidence" and task["split"] == "retest"}
    mission = _mission(role="Agent 应用开发", role_id="agent-app-dev", profile_revision=roles.PROFILE_REVISION, jd="RAG")
    plan = recommend(mission, records, budget=_budget(minutes=0), exclude_task_ids=excluded)
    assert plan["stop_code"] == "budget_exhausted"


def test_user_switch_action_and_track_cannot_bypass_hard_gates():
    """用户可按 action/track/task 切换，但不能绕过未答锁、预算硬约束、已见复测与提示暴露。"""
    agent_mission = _mission(
        role="Agent 应用开发",
        role_id="agent-app-dev",
        profile_revision=roles.PROFILE_REVISION,
        jd="工具调用",
    )
    claim = _record("claim", text="项目")
    records = [claim, *_comparison_records(claim["id"])]

    # 按 track 切换至 foundational 或 reference_compare。
    to_fq = recommend(agent_mission, records, budget=_budget(), preferred_track="foundational")
    assert to_fq["actions"][0]["track"] == "foundational"
    to_ref = recommend(agent_mission, records, budget=_budget(), preferred_track="reference_compare")
    assert to_ref["actions"][0]["track"] == "reference_compare"

    # 跳过某复测题时，不与 seen 混淆，记录 user_excluded_task 且改推下一道干净复测。
    retest_records = [*records, _clean_attempt("agent-tool-auth-train", passed=True)]
    skipped_retest = recommend(agent_mission, retest_records, budget=_budget(), exclude_task_ids={"agent-tool-auth-retest-1"})
    tool_skill = next(s for s in skipped_retest["skills"] if s["family_id"] == "agent-tool-authorization")
    assert tool_skill["task_id"] == "agent-tool-auth-retest-2"
    assert any(
        f["task_id"] == "agent-tool-auth-retest-1" and f["reason_code"] == "user_excluded_task" for f in skipped_retest["filtered_out"]
    )

    # 模型预算耗尽时仍可做确定性题目，用户切换不能越过付费追问所需的预算。
    no_tokens = recommend(agent_mission, records, budget=_budget(tokens=0, cost_micros=0), preferred_track="foundational")
    no_model_actions = [*no_tokens["actions"], *no_tokens["alternatives"]]
    assert no_model_actions[0]["track"] == "foundational"
    assert not any(a["track"] == "project_deep_dive" for a in no_model_actions)
    assert {"foundational", "reference_compare"} <= {a["track"] for a in no_model_actions}

    # 负例 2：未答问题锁不可被 exclude_actions 或 preferred_action 绕过。
    locked = recommend(
        agent_mission,
        [claim, _record("question", text="请解释工具授权边界")],
        budget=_budget(),
        exclude_actions={"interview"},
        preferred_action="challenge",
    )
    assert locked["actions"][0]["track"] == "continue_question"

    # 负例 3：已见复测与提示暴露即使切换 preferred_action="retest" 也绝不返回脏复测。
    hinted_records = [*retest_records, _record("hint", task_id="agent-tool-auth-train")]
    hinted = recommend(agent_mission, hinted_records, budget=_budget(), preferred_action="retest")
    assert all(a["action"] != "retest" or a.get("family_id") != "agent-tool-authorization" for a in hinted["actions"])


def test_core_action_candidates_validates_with_jiuwen_request_and_check_node():
    """策略投影遵守 Request.candidates 长度上限，且被 Core validate/check 节点端到端裁决。"""
    jiuwen_root = Path(__file__).parents[4] / "services/jiuwen"
    if not jiuwen_root.exists():
        pytest.skip("仅挂载 backend 目录时无法读取 services/jiuwen")
    if str(jiuwen_root) not in sys.path:
        sys.path.insert(0, str(jiuwen_root))
    contracts = importlib.import_module("workflows.contracts")
    nodes = importlib.import_module("workflows.nodes")

    claim = _record("claim", text="项目")
    records = [claim, _record("evidence", claim_ids=[claim["id"]])]
    plan = recommend(_mission(jd="Python"), records, budget=_budget(minutes=30))
    projected = core_action_candidates(plan)
    assert 0 < len(projected) <= 8
    assert len(core_action_candidates(plan, limit=2)) <= 2

    req = contracts.Request(
        request_id="req-b04-1",
        purpose="action",
        claim="实现缓存策略",
        evidence=[{"id": "e1", "path": "cache.py", "excerpt": "ttl", "source_type": "repository"}],
        candidates=projected,
    )
    prepared = nodes.validate_request_node(
        **{
            **contracts.workflow_inputs(req),
            "candidates": [*contracts.workflow_inputs(req)["candidates"], {"action": "forbidden_action", "eligible": False}],
        }
    )
    assert "forbidden_action" not in prepared["allowed_actions"]
    verdict_rejected = nodes.check_output_node(
        purpose="action",
        authorized_ids=["e1"],
        used_ids=["e1"],
        allowed_actions=prepared["allowed_actions"],
        evidence_types={"e1": "repository"},
        draft_action="forbidden_action",
        draft_reason="试图选择被策略过滤掉的动作",
        draft_evidence_ids=["e1"],
        draft_uncertainty="不应被允许执行",
    )
    assert verdict_rejected["ok"] is False and "不在候选集合" in verdict_rejected["error"]


def test_bora_benchmark_compares_fair_baselines_with_four_budget_accounts(monkeypatch):
    """对照忠实复现的 legacy-greedy 与真轮转 fixed-order：bora-v2 四账户零违规且覆盖表现明确。"""
    eval_dir = Path(__file__).parents[4] / "scripts/eval"
    if not eval_dir.exists():
        pytest.skip("仅挂载 backend 目录时无法读取 scripts/eval")
    if str(eval_dir) not in sys.path:
        sys.path.insert(0, str(eval_dir))
    benchmark = importlib.import_module("proofpilot_bora_benchmark")
    report = benchmark.run_benchmark()
    assert report == benchmark.run_benchmark()
    monkeypatch.setenv("MODEL", "synthetic-model")
    monkeypatch.setenv("PROOFPILOT_MODEL_PRICES", '{"synthetic-model":{"input_micros_per_1k":9000,"output_micros_per_1k":12000}}')
    monkeypatch.setenv("PROOFPILOT_TOKEN_RESERVE_ESTIMATE", "1234")
    monkeypatch.setenv("PROOFPILOT_COST_RESERVE_ESTIMATE", "456789")
    assert benchmark.run_benchmark() == report
    monkeypatch.delenv("PROOFPILOT_COST_RESERVE_ESTIMATE")
    assert budget_ledger.cost_estimate() == 14_808
    assert benchmark.run_benchmark() == report
    assert budget_ledger.cost_estimate() == 14_808
    claim = _record("claim", text="项目")
    low_cost = benchmark._simulate_scenario(
        "low_cost",
        mission=_mission(jd="Python"),
        initial_records=[claim, _record("evidence", claim_ids=[claim["id"]])],
        initial_budget=benchmark.make_budget(minutes=30, cost_micros=5_000),
        steps=1,
    )["results"]
    assert low_cost["bora-v2"]["budget_violations"] == 0
    assert low_cost["legacy-greedy"]["budget_violations"] == 1
    assert low_cost["fixed-order"]["budget_violations"] == 1
    by_name = {item["scenario"]: item["results"] for item in report["scenarios"]}

    for budget_scenario in ("tokens_exhausted_mid_session", "cost_exhausted_mid_session", "executions_exhausted_mid_session"):
        assert by_name[budget_scenario]["bora-v2"]["budget_violations"] == 0
        assert by_name[budget_scenario]["legacy-greedy"]["budget_violations"] > 0

    # 多关键词 JD（Java 幂等）：旧贪心基线卡在单族（0.3333），bora-v2 覆盖全部 3/3 题族（1.0）。
    multi_kw = by_name["multi_keyword_jd_continuous"]
    assert multi_kw["bora-v2"]["coverage_rate"] == 1.0
    assert multi_kw["bora-v2"]["coverage_rate"] > multi_kw["legacy-greedy"]["coverage_rate"]
    assert multi_kw["fixed-order"]["coverage_rate"] == 1.0  # 确认 fixed-order 是真轮转而非稻草人。
    assert by_name["repeated_failure_recovery"]["bora-v2"]["retained_failures"] == 2
