"""多预算 BORA 策略与简单基线的确定性对照脚本（PP-B04）。

在固定模拟场景下对比三种策略的覆盖率、最大连续重复长度、四账户预算违规数、失败保留与停止正确性：
- ``bora-v2``：当前重构后的多预算 BORA 策略（四账户硬过滤 + 覆盖保障 + 连续与累计重复衰减）；
- ``legacy-greedy``：按改造前真实 ``policy.py`` 口径复现的旧策略（使用同一 ``jd_skill_links`` /
  ``extract_jd_skills``、``gap``、``next_probe`` / ``verdict`` 与 ``2*rel + 2*jd_rel + gap + probe``，
  仅保留「只查分钟、无覆盖加权、无重复衰减」的真实差异）；
- ``fixed-order``：按题族目录顺序真正轮转（round-robin）的简单基线（仅查分钟、忽略 JD 与失败优先级）。

声明：本脚本仅衡量确定性模拟下的策略调度性质（覆盖、重复、多预算合规），不宣称人类学习收益提升。
"""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from proofpilot.domain import budget as budget_ledger  # noqa: E402
from proofpilot.domain import roles  # noqa: E402
from proofpilot.domain.challenges import TASKS  # noqa: E402
from proofpilot.domain.contracts import extract_jd_skills, jd_skill_links  # noqa: E402
from proofpilot.domain.identifiability import next_probe, verdict  # noqa: E402
from proofpilot.domain.policy import TASK_REQUIREMENTS, recommend  # noqa: E402
from proofpilot.domain.portfolio import attempt_observations, observation_judgments  # noqa: E402

STRATEGIES = ("bora-v2", "legacy-greedy", "fixed-order")
DEFAULT_SIM_COST_MICROS = 10_000


def make_budget(*, minutes: int = 80, tokens: int = 24_000, cost_micros: int = 500_000, executions: int = 10) -> dict[str, Any]:
    """构造与 budget_ledger.view() 同结构的四账户测试账本快照。"""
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


def _pool_train_items(mission) -> list[tuple[str, dict[str, Any]]]:
    """按任务钉住的岗位快照返回对应的题族训练入口列表。"""
    role_id = getattr(mission, "role_id", None)
    profile = roles.profile_at(role_id, getattr(mission, "profile_revision", None)) if role_id else None
    declared = set((profile or {}).get("families") or ())
    return [
        (task_id, task)
        for task_id, task in TASKS.items()
        if task["split"] == "train" and ((declared and task["family_id"] in declared) or (not declared and not task.get("role_ids")))
    ]


def _pick_task_for_family(
    train_id: str, task: dict[str, Any], records: list[dict], attempts: list[dict], seen: set[str], obs_by_family: dict
) -> dict[str, Any] | None:
    """按既有题族状态机选出该族下一题（复测或训练）；已收敛返回 None。"""
    family = task["family_id"]
    family_tasks = {key: cand for key, cand in TASKS.items() if cand["family_id"] == family}
    previous = [item for item in attempts if item.get("task_id") in family_tasks]
    latest = previous[-1] if previous else None
    latest_failed = latest is not None and not latest.get("passed")
    judgments = observation_judgments(obs_by_family.get(family, []))
    family_status = verdict(judgments)["status"]
    if family_status != "undetermined" and not latest_failed:
        return None
    family_hint = any(
        TASKS.get(r["data"].get("task_id"), {}).get("family_id") == family
        for r in records
        if r["kind"] == "hint" and r["data"].get("task_id")
    )
    probe = next_probe(
        [
            {"task_id": key, "seen": key in seen, "hint_exposed": family_hint}
            for key, cand in family_tasks.items()
            if cand["split"] == "retest"
        ],
        judgments,
    )
    latest_by_task = {item["task_id"]: item for item in previous}
    training = latest_by_task.get(train_id, {})
    needs_probe = bool(training.get("passed") and probe and not latest_failed)
    selected_id = probe["task_id"] if needs_probe else train_id
    selected = TASKS[selected_id]
    return {
        "action": "retest" if needs_probe else "challenge",
        "task_id": selected_id,
        "family_id": family,
        "skill": task["skill"],
        "skill_id": task.get("skill_id"),
        "latest": latest,
        "latest_failed": latest_failed,
        "needs_probe": needs_probe,
        "minutes": selected["expected_minutes"],
        "tokens": 0,
        "cost_micros": 0,
        "executions": 1 if selected.get("kind") != "choice" else 0,
    }


def _baseline_pick(strategy: str, mission, records: list[dict], budget: dict[str, Any], *, step: int) -> dict[str, Any]:
    """忠实运行对照基线（仅按分钟过滤；legacy-greedy 复用改造前完整公式，fixed-order 真轮转）。"""
    rem_min = budget["accounts"]["minutes"]["remaining"]
    if sum(1 for r in records if r["kind"] == "answer") < 3 and rem_min >= 3:
        return {
            "action": "interview",
            "minutes": 3,
            "tokens": budget_ledger.DEFAULT_TOKEN_RESERVE,
            "cost_micros": DEFAULT_SIM_COST_MICROS,
            "executions": 0,
        }

    jd = getattr(mission, "jd", "")
    role = getattr(mission, "role", "")
    role_id = getattr(mission, "role_id", None)
    if role_id:
        jd_skills = jd_skill_links(jd, role, role_id=role_id, profile_revision=getattr(mission, "profile_revision", None))["skills"]
    else:
        jd_skills = extract_jd_skills(jd, role)
    mentioned = {item["skill_id"] for item in jd_skills}
    jd_mentioned = {item["skill_id"] for item in jd_skills if any(e["field"] == "jd" for e in item["evidence"])}

    attempts = [r["data"] for r in records if r["kind"] == "attempt" and r["data"].get("status") != "not_evaluated"]
    seen = {r["data"]["task_id"] for r in records if r["kind"] in {"attempt", "hint"} and r["data"].get("task_id")}
    obs_by_family: dict[str, list[dict]] = {}
    for obs in attempt_observations(records):
        if obs["family_id"]:
            obs_by_family.setdefault(obs["family_id"], []).append(obs)

    pool = _pool_train_items(mission)
    candidates = []
    for order_idx, (train_id, task) in enumerate(pool):
        picked = _pick_task_for_family(train_id, task, records, attempts, seen, obs_by_family)
        if picked is None or picked["minutes"] > rem_min:
            continue
        reqs = set(TASK_REQUIREMENTS.get(picked["skill"], set()))
        if picked["skill_id"]:
            reqs.add(picked["skill_id"])
        relevance = len(reqs & mentioned)
        jd_rel = len(reqs & jd_mentioned)
        gap = 3 if picked["latest_failed"] else 2 if not picked["latest"] else 0
        picked["priority"] = 2 * relevance + 2 * jd_rel + gap + int(picked["needs_probe"])
        picked["order_idx"] = order_idx
        candidates.append(picked)

    if not candidates:
        return {"action": "report", "minutes": 0, "tokens": 0, "cost_micros": 0, "executions": 0}

    if strategy == "fixed-order":
        # 真正的顺序轮转（round-robin）：按步序轮流覆盖可行题族。
        return candidates[step % len(candidates)]

    # legacy-greedy：完全复现改造前 policy.py 的优先级公式（无覆盖保障、无重复衰减、无多账户过滤）。
    candidates.sort(key=lambda item: (-item["priority"], item["order_idx"]))
    return candidates[0]


def _simulate_scenario(
    name: str,
    *,
    mission,
    initial_records: list[dict],
    initial_budget: dict[str, Any],
    steps: int,
    fail_on_step: set[int] | None = None,
) -> dict[str, Any]:
    """对单一场景并行回放三种策略，统计覆盖率、连续重复、四账户违规与失败保留。"""
    fail_steps = fail_on_step or set()
    pool_families = {task["family_id"] for _, task in _pool_train_items(mission)}

    results: dict[str, Any] = {}
    for strategy in STRATEGIES:
        records = deepcopy(initial_records)
        budget = deepcopy(initial_budget)
        chosen_families: list[str] = []
        budget_violations = 0
        retained_failures = 0
        steps_executed = 0
        stop_code = None

        for step in range(steps):
            if strategy == "bora-v2":
                # 固定模拟边界：三种策略使用同一价格与 token 估算，不读取部署环境。
                with (
                    patch.object(budget_ledger, "token_estimate", return_value=budget_ledger.DEFAULT_TOKEN_RESERVE),
                    patch.object(budget_ledger, "cost_estimate", return_value=DEFAULT_SIM_COST_MICROS),
                ):
                    plan = recommend(mission, records, budget=budget)
                first = plan["actions"][0]
                if first["action"] == "report":
                    stop_code = plan["stop_code"]
                    break
                est = first["estimated_cost"]
                choice = {
                    "action": first["action"],
                    "task_id": first.get("task_id"),
                    "family_id": first.get("family_id"),
                    "minutes": est["minutes"],
                    "tokens": est["tokens"],
                    "cost_micros": est["cost_micros"] or 0,
                    "executions": est["executions"],
                }
            else:
                choice = _baseline_pick(strategy, mission, records, budget, step=step)
                if choice["action"] == "report":
                    stop_code = "baseline_stop"
                    break

            accounts = budget["accounts"]
            violated = (
                choice["minutes"] > accounts["minutes"]["remaining"]
                or choice["tokens"] > accounts["tokens"]["remaining"]
                or (choice["cost_micros"] > 0 and accounts["cost_micros"]["remaining"] <= 0)
                or choice["cost_micros"] > accounts["cost_micros"]["remaining"]
                or choice["executions"] > accounts["executions"]["remaining"]
            )
            if violated:
                budget_violations += 1
                retained_failures += 1
                continue

            accounts["minutes"]["committed"] += choice["minutes"]
            accounts["minutes"]["remaining"] -= choice["minutes"]
            accounts["tokens"]["committed"] += choice["tokens"]
            accounts["tokens"]["remaining"] -= choice["tokens"]
            accounts["cost_micros"]["committed"] += choice["cost_micros"]
            accounts["cost_micros"]["remaining"] -= choice["cost_micros"]
            accounts["executions"]["committed"] += choice["executions"]
            accounts["executions"]["remaining"] -= choice["executions"]
            steps_executed += 1

            if choice["action"] == "interview":
                records.append(
                    {
                        "id": f"a-sim-{step}",
                        "kind": "answer",
                        "data": {"question_id": f"q-sim-{step}"},
                        "created_at": "2026-11-19T00:00:00+00:00",
                    }
                )
            elif choice.get("task_id"):
                tid = choice["task_id"]
                task = TASKS[tid]
                passed = step not in fail_steps
                if not passed:
                    retained_failures += 1
                chosen_families.append(task["family_id"])
                records.append(
                    {
                        "id": f"att-sim-{step}",
                        "kind": "attempt",
                        "data": {
                            "task_id": tid,
                            "skill": task["skill"],
                            "family_id": task["family_id"],
                            "phase": task["phase"],
                            "split": task["split"],
                            "independent_retest": task["independent_retest"],
                            "hint_level": 0,
                            "passed": passed,
                            "assisted": False,
                            "status": "correct" if passed else "incorrect",
                        },
                        "created_at": "2026-11-19T00:00:00+00:00",
                    }
                )

        max_streak = 0
        streak = 0
        prev = None
        for fam in chosen_families:
            streak = streak + 1 if fam == prev else 1
            prev = fam
            max_streak = max(max_streak, streak)

        results[strategy] = {
            "steps_executed": steps_executed,
            "covered_families": len(set(chosen_families)),
            "total_families": len(pool_families),
            "coverage_rate": round(len(set(chosen_families)) / max(1, len(pool_families)), 4),
            "max_consecutive_same_family": max_streak,
            "budget_violations": budget_violations,
            "retained_failures": retained_failures,
            "stop_code": stop_code,
        }
    return {"scenario": name, "results": results}


def run_benchmark() -> dict[str, Any]:
    """运行七组固定对照场景（含多关键词 JD 与四账户预算耗尽），输出可复现结构化报告。"""
    base_records = [
        {"id": "c1", "kind": "claim", "data": {"text": "实现后端服务"}, "created_at": "2026-11-19T00:00:00+00:00"},
        {"id": "e1", "kind": "evidence", "data": {"claim_ids": ["c1"]}, "created_at": "2026-11-19T00:00:00+00:00"},
        {"id": "a0", "kind": "answer", "data": {"question_id": "q0"}, "created_at": "2026-11-19T00:00:00+00:00"},
        {"id": "a1", "kind": "answer", "data": {"question_id": "q1"}, "created_at": "2026-11-19T00:00:00+00:00"},
        {"id": "a2", "kind": "answer", "data": {"question_id": "q2"}, "created_at": "2026-11-19T00:00:00+00:00"},
    ]
    scenarios = [
        _simulate_scenario(
            "single_jd_continuous",
            mission=SimpleNamespace(daily_minutes=64, role="Python 后端", jd="Python"),
            initial_records=base_records,
            initial_budget=make_budget(minutes=64, executions=10),
            steps=6,
        ),
        _simulate_scenario(
            "multi_keyword_jd_continuous",
            mission=SimpleNamespace(daily_minutes=64, role="Java 后端", jd="Java 幂等"),
            initial_records=base_records,
            initial_budget=make_budget(minutes=64, executions=10),
            steps=6,
        ),
        _simulate_scenario(
            "agent_role_e07_continuous",
            mission=SimpleNamespace(
                daily_minutes=48,
                role="Agent 应用开发",
                role_id="agent-app-dev",
                profile_revision=roles.PROFILE_REVISION,
                jd="工具调用与 RAG 检索增强",
            ),
            initial_records=base_records,
            initial_budget=make_budget(minutes=48, executions=10),
            steps=6,
        ),
        _simulate_scenario(
            "tokens_exhausted_mid_session",
            mission=SimpleNamespace(daily_minutes=40, role="Python 后端", jd="Python"),
            initial_records=base_records[:2],
            initial_budget=make_budget(minutes=40, tokens=0, executions=10),
            steps=4,
        ),
        _simulate_scenario(
            "cost_exhausted_mid_session",
            mission=SimpleNamespace(daily_minutes=40, role="Python 后端", jd="Python"),
            initial_records=base_records[:2],
            initial_budget=make_budget(minutes=40, tokens=50_000, cost_micros=0, executions=10),
            steps=4,
        ),
        _simulate_scenario(
            "executions_exhausted_mid_session",
            mission=SimpleNamespace(daily_minutes=40, role="Python 后端", jd="Python MySQL"),
            initial_records=base_records,
            initial_budget=make_budget(minutes=40, executions=0),
            steps=4,
        ),
        _simulate_scenario(
            "repeated_failure_recovery",
            mission=SimpleNamespace(daily_minutes=48, role="Python 后端", jd="Python"),
            initial_records=base_records,
            initial_budget=make_budget(minutes=48, executions=10),
            steps=5,
            fail_on_step={0, 2},
        ),
    ]
    return {
        "benchmark_version": "bora-benchmark-v2",
        "disclaimer": "确定性模拟下的调度指标对照（覆盖、连续重复、四账户预算合规），不代表真实人类学习效果或最优策略。",
        "scenarios": scenarios,
    }


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), ensure_ascii=False, indent=2))
