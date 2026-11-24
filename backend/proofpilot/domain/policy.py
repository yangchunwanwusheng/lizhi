"""多预算 BORA 决策引擎：硬过滤、岗位/观察排序、行动解释与显式停止（PP-B04）。

排序权重与优先级属于透明启发式，绝不代表掌握概率、最优策略或实测学习收益。
预算余额直接消费 ``budget`` 账本投影，不在策略层另建账本。
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from proofpilot.domain import budget as budget_ledger
from proofpilot.domain import roles
from proofpilot.domain.agent_content import FOUNDATIONAL_QUESTIONS
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.contracts import extract_jd_skills, jd_skill_links, latest_undisputed_answers, resolved_question_ids
from proofpilot.domain.identifiability import next_probe, verdict
from proofpilot.domain.comparison import comparison_options
from proofpilot.domain.sql_diagnosis import diagnose_sql
from proofpilot.domain.portfolio import SCORED_OUTCOMES, attempt_observations, classify_attempt, observation_judgments
from proofpilot.domain.practice_matching import feedback_practice_topics

POLICY_VERSION = "bora-v2"
HEURISTIC_DISCLAIMER = "启发权重排序，非掌握概率或实测学习收益"
CORE_CANDIDATE_LIMIT = 8

TASK_REQUIREMENTS = {
    "Python 边界条件": {"python"},
    "SQL 连接语义": {"sql"},
    "消息幂等": {"java", "idempotency"},
}

ACCOUNT_LABELS = {
    "minutes": "计划时间",
    "tokens": "模型 token",
    "cost_micros": "模型费用",
    "executions": "隔离执行次数",
}


def recommend(
    mission,
    records: list[dict],
    budget: dict | None = None,
    *,
    exclude_actions: set[str] | list[str] | None = None,
    exclude_tracks: set[str] | list[str] | None = None,
    exclude_task_ids: set[str] | list[str] | None = None,
    preferred_action: str | None = None,
    preferred_track: str | None = None,
    exposed_sql_tasks: set[str] | tuple = (),
) -> dict[str, Any]:
    """按硬过滤 → 岗位/观察/覆盖/反重复排序 → 解释与停止生成确定性可重放的下一步建议。"""
    budget_state = _budget_snapshot(mission, records, budget)
    jd = getattr(mission, "jd", "")
    role = getattr(mission, "role", "")
    role_id = getattr(mission, "role_id", None)
    profile_revision = getattr(mission, "profile_revision", None)
    if role_id:
        jd_skills = jd_skill_links(jd, role, role_id=role_id, profile_revision=profile_revision)["skills"]
    else:
        jd_skills = extract_jd_skills(jd, role)

    excluded_tasks = set(exclude_task_ids or ())
    sql_claims = [
        r["id"]
        for r in records
        if r["kind"] == "claim" and "sql" in (r["data"].get("text") or "").lower()
    ]
    ranked_skills, family_statuses, task_filtered = _rank_tasks(
        records,
        jd_skills,
        budget_state,
        sql_claims,
        exposed_sql_tasks=set(exposed_sql_tasks),
        role_id=role_id,
        profile_revision=profile_revision,
        exclude_task_ids=excluded_tasks,
    )
    raw_candidates = _build_action_candidates(
        records,
        ranked_skills,
        jd_skills=jd_skills,
        role_id=role_id,
        profile_revision=profile_revision,
    )
    feasible, budget_filtered, user_filtered = _filter_candidates(
        raw_candidates,
        budget_state=budget_state,
        exclude_actions=set(exclude_actions or ()),
        exclude_tracks=set(exclude_tracks or ()),
        exclude_task_ids=excluded_tasks,
    )
    filtered_out = [*task_filtered, *budget_filtered, *user_filtered]

    selected_actions, alternatives = _select_actions(
        feasible,
        preferred_action=preferred_action,
        preferred_track=preferred_track,
    )
    stop_code = None
    stop_reason = None
    if not selected_actions:
        stop_code, stop_reason = _stop_decision(
            raw_candidates=raw_candidates,
            budget_filtered=budget_filtered,
            user_filtered=user_filtered,
            task_filtered=task_filtered,
            family_statuses=family_statuses,
            remaining=budget_state["remaining"],
        )
        selected_actions = [
            {
                "action": "report",
                "track": "report",
                "title": "回顾今天的准备",
                "reason": stop_reason,
                "minutes": 0,
                "estimated_cost": _public_cost(_cost_dict(minutes=0)),
                "explanation": {
                    "summary": stop_reason,
                    "stop_code": stop_code,
                    "heuristic_score": 0,
                    "budget_fit": "无需消耗额外配额",
                    "note": HEURISTIC_DISCLAIMER,
                },
            }
        ]

    plan: dict[str, Any] = {
        "policy_version": POLICY_VERSION,
        "remaining_minutes": budget_state["remaining"]["minutes"],
        "spent_minutes": budget_state["spent_minutes"],
        "actions": selected_actions,
        "alternatives": alternatives,
        "filtered_out": filtered_out,
        "skills": ranked_skills,
        "jd_skills": jd_skills,
        "stop_code": stop_code,
        "stop_reason": stop_reason,
        "method": (
            "先检查材料与未答问题，再按多账户预算（计划时间、模型 token、模型费用、隔离执行次数）与已见/提示事实执行硬过滤；"
            "反馈明确提及一个训练主题时，优先给出对应练习。其余候选按岗位、最近作答和题族覆盖排序。"
            "条件相同时，题面用词更接近最近反馈的候选在前，用户可以另选。"
            "技能结论依照本题族独立复测的贝叶斯后验区间判定；判定未成立时继续推荐下一道干净独立复测，"
            "判定成立即停，不承诺做题次数。"
            "岗位候选待用户确认，提及不等于必需或权重；用户可通过切换行动/轨道参数或替代列表选择其他可行动作。"
            "时间与 token 估算仅用于规划过滤，不代表真实账单；启发权重不是掌握概率或实测学习收益。"
        ),
    }
    if budget is not None:
        # 账本分账户投影跟在计划里，避免顶层详情形状变动影响已冻结的契约。
        plan["budget"] = budget
    return plan


def core_action_candidates(plan: dict[str, Any], *, limit: int = CORE_CANDIDATE_LIMIT) -> list[dict[str, Any]]:
    """把策略输出的可行行动投影为 Core 工作流消费的 CandidateAction 列表（单一决策引擎，受上限约束）。"""
    projected: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str | None, str]] = set()
    for item in [*(plan.get("actions") or []), *(plan.get("alternatives") or [])]:
        if len(projected) >= limit:
            break
        action = item.get("action")
        if not action or action == "report":
            continue
        key = (action, item.get("task_id"), item.get("track", ""))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        projected.append(
            {
                "action": action,
                "detail": f"{item.get('title', '')}：{item.get('reason', '')}".strip("："),
                "track": item.get("track", ""),
                "eligible": True,
                "estimated_cost": dict(item.get("estimated_cost") or {}),
            }
        )
    return projected


def legacy_spent_minutes(records: list[dict]) -> int:
    """未接账本时的旧口径：只按当天 cost 记录累加。"""
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    return sum(
        r["data"].get("minutes", 0)
        for r in records
        if r["kind"] == "cost" and datetime.fromisoformat(r["created_at"]).astimezone(ZoneInfo("Asia/Shanghai")).date() == today
    )


def _sql_candidates(family_tasks: dict, records: list[dict], seen: set[str], excluded: set[str]) -> list[dict]:
    """SQL 诊断候选：未发放或已发放未作答的独立题；已见题不占复测预算。"""
    issued_here = {}
    for row in records:
        event = row["data"]
        if row["kind"] == "event" and event.get("action") == "issue_challenge":
            issued_here.setdefault(event.get("task_id"), event)

    candidates = []
    for task_id, task in family_tasks.items():
        if not task.get("requires_issue") or task_id in seen:
            continue
        issue = issued_here.get(task_id)
        if issue:
            if issue.get("previously_issued") is not False or issue.get("grade_version") != task["grade_version"]:
                continue
        elif task_id in excluded:
            continue
        candidates.append({"task_id": task_id, "sql_skills": task["sql_skills"], "expected_minutes": task.get("expected_minutes", 8)})
    return candidates


def _budget_snapshot(mission, records: list[dict], budget: dict | None) -> dict[str, Any]:
    """统一读取多账户余量；无账本时回退旧分钟口径，其余配额记为 None（不凭空限额）。"""
    if budget is None:
        spent = legacy_spent_minutes(records)
        remaining_minutes = max(0, mission.daily_minutes - spent)
        return {
            "spent_minutes": spent,
            "remaining": {
                "minutes": remaining_minutes,
                "tokens": None,
                "cost_micros": None,
                "executions": None,
            },
            "has_ledger": False,
        }
    accounts = budget.get("accounts") or {}
    minutes = accounts.get("minutes") or {}
    remaining = {
        "minutes": int(minutes.get("remaining", 0)),
        "tokens": accounts["tokens"].get("remaining") if "tokens" in accounts else None,
        "cost_micros": accounts["cost_micros"].get("remaining") if "cost_micros" in accounts else None,
        "executions": accounts["executions"].get("remaining") if "executions" in accounts else None,
    }
    return {
        "spent_minutes": int(minutes.get("committed", 0)),
        "remaining": remaining,
        "has_ledger": True,
    }


def _rank_tasks(
    records: list[dict],
    jd_skills: list[dict],
    budget_state: dict,
    sql_claims: list[str],
    exposed_sql_tasks: set[str] = frozenset(),
    *,
    role_id: str | None = None,
    profile_revision: str | None = None,
    exclude_task_ids: set[str] | None = None,
) -> tuple[list[dict], list[str], list[dict]]:
    """按题族执行硬过滤与透明启发排序（岗位相关 + 缺口 + 核心覆盖 + 连续与累计重复衰减）。

    返回（排序结果，各题族三态判定列表，题族级过滤记录）。用户 ``exclude_task_ids``
    与真实已见集合 ``seen`` 严格分离，避免把用户跳过误记为「未训练」或漏记过滤原因。
    """
    excluded = exclude_task_ids or set()
    feedback_topics, practice_options = feedback_practice_topics(records, role_id, profile_revision) if role_id == "agent-app-dev" else ({}, {})
    feedback_order = {family: index for index, family in enumerate(feedback_topics)}
    assessment_order = {
        record["id"]: index for index, record in enumerate(reversed(records)) if record["kind"] == "assessment" and record.get("id")
    }
    families = roles.task_families(role_id, profile_revision)
    # 排序使用与报告一致的有效成绩；已见集合仍从全部原始记录读取。
    attempts = []
    for record in records:
        if record["kind"] != "attempt" or record["data"].get("feedback_hidden"):
            continue
        result = classify_attempt(record)
        if result["outcome"] in SCORED_OUTCOMES:
            attempts.append({**record["data"], "passed": result["passed"]})
    seen = {r["data"]["task_id"] for r in records if r["kind"] in {"attempt", "hint"} and r["data"].get("task_id") is not None}
    mentioned = {item["skill_id"] for item in jd_skills}
    jd_mentioned = {item["skill_id"] for item in jd_skills if any(e["field"] == "jd" for e in item["evidence"])}

    # 独立证据资格只认投影层的 assess 口径（声明 ∧ 无阻塞事实），策略不再维护第二套字段判定。
    evidence_records = [r for r in records if r["kind"] != "attempt" or not r["data"].get("feedback_hidden")]
    observations_by_family: dict[str, list[dict]] = {}
    for observation in attempt_observations(evidence_records):
        if observation["family_id"]:
            observations_by_family.setdefault(observation["family_id"], []).append(observation)

    recent_families = [TASKS[item["task_id"]]["family_id"] for item in attempts if item.get("task_id") in TASKS]
    family_counts = Counter(recent_families)
    touched_families = set(recent_families)
    last_family = recent_families[-1] if recent_families else None
    consecutive_same_family = 0
    for fam in reversed(recent_families):
        if fam == last_family:
            consecutive_same_family += 1
        else:
            break
    consecutive_failures = 0
    for attempt in reversed(attempts):
        if TASKS.get(attempt.get("task_id"), {}).get("family_id") != last_family or attempt.get("passed"):
            break
        consecutive_failures += 1

    ranked: list[dict] = []
    family_statuses: list[str] = []
    filtered_tasks: list[dict] = []
    train_items = [
        (task_id, task) for task_id, task in TASKS.items() if task["split"] == "train" and roles.task_in_scope(task, role_id, families, profile_revision)
    ]

    for order_index, (task_id, task) in enumerate(train_items):
        skill = task["skill"]
        family = task["family_id"]
        family_tasks = {key: candidate for key, candidate in TASKS.items() if candidate["family_id"] == family and roles.task_in_scope(candidate, role_id, families, profile_revision)}
        previous = [item for item in attempts if item.get("task_id") in family_tasks]
        latest = previous[-1] if previous else None
        latest_failed = latest is not None and not latest.get("passed")
        family_observations = observations_by_family.get(family, [])
        judgments = observation_judgments(family_observations)
        family_status = verdict(judgments)["status"]
        family_statuses.append(family_status)

        latest_by_task = {item["task_id"]: item for item in previous}
        practice_tasks = {key: candidate for key, candidate in family_tasks.items() if candidate["split"] in {"train", "retest"} and not candidate.get("requires_issue")}

        practice_complete = all(latest_by_task.get(key, {}).get("passed") for key in practice_tasks)
        for key, candidate in family_tasks.items():
            if candidate["split"] == "retest" and not candidate.get("requires_issue"):
                result = latest_by_task.get(key, {})
                if result.get("passed") and (result.get("split") != "retest" or result.get("family_id") != family):
                    practice_complete = False

        family_hint_exposed = any(
            TASKS.get(hint_task_id, {}).get("family_id") == family
            for hint_task_id in (r["data"].get("task_id") for r in records if r["kind"] == "hint")
            if hint_task_id
        )
        # 真实干净探测仅由真实 seen 与 hint_exposed 决定，不把用户临时跳过混入已见集合。
        retest_candidates = [
            {"task_id": key, "seen": key in seen, "hint_exposed": family_hint_exposed}
            for key, candidate in family_tasks.items()
            if candidate["split"] == "retest" and not candidate.get("requires_issue")
        ]
        probe = next_probe(retest_candidates, judgments)
        # SQL 双技能试点：outer-join-count 族在通用探测之上叠加 DINA 子技能诊断——
        # 定位错因（保留行 vs 计数）、最近错因优先、预算可达性；题池穷尽时如实停止。
        if family == "outer-join-count":
            sql_relevant = "sql" in {item["skill_id"] for item in jd_skills}
            diagnostic_started = any(item.get("sql_diagnostic_task") for item in family_observations) or any(
                r["kind"] == "event" and r["data"].get("action") == "issue_challenge" and r["data"].get("task_id") in family_tasks
                for r in records
            )
            if diagnostic_started or ((sql_relevant or sql_claims) and bool(family_observations)):
                excluded_sql = excluded | set(exposed_sql_tasks)
                sql_candidates = [] if family_hint_exposed else _sql_candidates(family_tasks, records, seen, excluded_sql)
                diagnosis = diagnose_sql(
                    family_observations,
                    sql_candidates,
                    budget_state["remaining"]["minutes"],
                    remaining_executions=budget_state["remaining"]["executions"],
                )
                # 通用族状态用整题口径，会被子技能观测抬高；SQL 族改用子技能判定汇总，
                # 并覆盖局部 family_status，让随后的族停止检查与输出文案使用同一口径。
                sql_states = [item["status"] for item in diagnosis["skills"]]
                family_status = (
                    "attained"
                    if all(state == "attained" for state in sql_states)
                    else "not_attained"
                    if all(state == "not_attained" for state in sql_states)
                    else "undetermined"
                )
                family_statuses[-1] = (
                    "attained"
                    if all(state == "attained" for state in sql_states)
                    else "not_attained"
                    if all(state == "not_attained" for state in sql_states)
                    else "undetermined"
                )
                if diagnosis["next_task_id"] is not None:
                    target = next(item for item in diagnosis["skills"] if item["skill_id"] == diagnosis["target_skill_id"])
                    priority = 6 + 2 * int(sql_relevant)
                    ranked.append(
                        {
                            "skill": skill,
                            "family_id": family,
                            "task_id": diagnosis["next_task_id"],
                            "action": "retest",
                            "priority": priority,
                            "order_index": order_index,
                            "option_order": (len(records), 0),
                            "reason": diagnosis["reason"],
                            "record_ids": target["record_ids"] or sql_claims[:1],
                            "explanation": {
                                "summary": diagnosis["reason"],
                                "heuristic_score": priority,
                                "note": "SQL 双技能试点：按子技能错因与预算可达性定向选题。" + HEURISTIC_DISCLAIMER,
                            },
                        }
                    )
                    continue
                if any(item["status"] == "not_attained" for item in diagnosis["skills"]):
                    gaps = "、".join(item["label"] for item in diagnosis["skills"] if item["status"] == "not_attained")
                    priority = 4 + 2 * int(sql_relevant)
                    ranked.append(
                        {
                            "skill": skill,
                            "family_id": family,
                            "task_id": task_id,
                            "action": "challenge",
                            "priority": priority,
                            "order_index": order_index,
                            "option_order": (len(records), 0),
                            "reason": f"独立复测发现「{gaps}」仍需练习，先回到专项训练巩固。",
                            "explanation": {
                                "summary": "子技能判定给出未达标方向，回训练巩固后再复测。",
                                "heuristic_score": priority,
                                "note": HEURISTIC_DISCLAIMER,
                            },
                        }
                    )
                    continue
                filtered_tasks.append(
                    {
                        "action": "retest",
                        "track": "independent_retest",
                        "task_id": None,
                        "title": skill,
                        "reason_code": "sql_diagnosis_resolved"
                        if diagnosis["stop_reason"] == "skills_resolved"
                        else "sql_pool_exhausted",
                        "reason": diagnosis["reason"],
                    }
                )
                continue

        if family_status != "undetermined" and not latest_failed:
            filtered_tasks.append(
                {
                    "action": "retest",
                    "track": "independent_retest",
                    "task_id": None,
                    "title": skill,
                    "reason_code": f"family_verdict_{family_status}",
                    "reason": f"题族 {family} 已达成判定（{family_status}），停止继续推荐",
                }
            )
            continue
        if probe is None and practice_complete and not latest_failed:
            filtered_tasks.append(
                {
                    "action": "challenge",
                    "track": "practice",
                    "task_id": None,
                    "title": skill,
                    "reason_code": "family_pool_exhausted",
                    "reason": f"题族 {family} 干净复测与练习题已用完，不再回收已见题",
                }
            )
            continue

        training = latest_by_task.get(task_id, {})

        needs_probe = bool(training.get("passed") and probe and not latest_failed)
        practice_retest_id = next(
            (key for key, candidate in family_tasks.items() if candidate["split"] == "retest" and not candidate.get("requires_issue") and key not in seen),
            None,
        )
        needs_practice_retest = bool(probe is None and not latest_failed and practice_retest_id and training.get("passed"))

        if needs_probe:
            # 若首选复测被用户跳过，在同族未跳过干净复测中选择替代题并显式记录被跳过的题。
            eligible_probe = next_probe(
                [item for item in retest_candidates if item["task_id"] not in excluded],
                judgments,
            )
            if eligible_probe is None:
                for item in retest_candidates:
                    if item["seen"] or item["hint_exposed"]:
                        continue
                    filtered_tasks.append(
                        {
                            "action": "retest",
                            "track": "independent_retest",
                            "task_id": item["task_id"],
                            "title": TASKS[item["task_id"]]["title"],
                            "reason_code": "user_excluded_task",
                            "reason": f"用户已跳过题族 {family} 当前全部可用独立复测题",
                        }
                    )
                continue
            if eligible_probe["task_id"] != probe["task_id"]:
                filtered_tasks.append(
                    {
                        "action": "retest",
                        "track": "independent_retest",
                        "task_id": probe["task_id"],
                        "title": TASKS[probe["task_id"]]["title"],
                        "reason_code": "user_excluded_task",
                        "reason": f"用户主动跳过题目 {probe['task_id']}",
                    }
                )
            selected_id = eligible_probe["task_id"]
        elif needs_practice_retest:
            unexcluded_retest = next(
                (
                    key
                    for key, candidate in family_tasks.items()
                    if candidate["split"] == "retest" and not candidate.get("requires_issue") and key not in seen and key not in excluded
                ),
                None,
            )
            if unexcluded_retest is None:
                for key, candidate in family_tasks.items():
                    if candidate["split"] != "retest" or key in seen:
                        continue
                    filtered_tasks.append(
                        {
                            "action": "challenge",
                            "track": "practice",
                            "task_id": key,
                            "title": candidate["title"],
                            "reason_code": "user_excluded_task",
                            "reason": f"用户主动跳过题目 {key}",
                        }
                    )
                continue
            selected_id = unexcluded_retest
        else:
            selected_id = task_id

        requirements = set(TASK_REQUIREMENTS.get(skill, set()))
        if task.get("skill_id"):
            requirements.add(task["skill_id"])
        relevance = len(requirements & mentioned)
        jd_relevance = len(requirements & jd_mentioned)
        gap = 3 if latest_failed else 2 if not latest else 0

        coverage_bonus, repetition_penalty = _coverage_and_repetition_adjustments(
            family=family,
            total_attempts=len(recent_families),
            touched_families=touched_families,
            family_attempt_count=family_counts[family],
            last_family=last_family,
            consecutive_same_family=consecutive_same_family,
            latest_failed=latest_failed,
            pool_size=len(train_items),
        )
        feedback_ids = feedback_topics.get(family, []) if TASKS[selected_id].get("split") == "train" else []
        options = practice_options.get(selected_id, {})
        option_order = min(((assessment_order[record_id], rank) for record_id, rank in options.items()), default=(len(records), 0))
        priority = 2 * relevance + 2 * jd_relevance + gap + int(needs_probe) + coverage_bonus - repetition_penalty

        if needs_probe:
            observation = "训练已通过，做该族下一道独立复测；干净通过与未通过都计入能力证据，已用提示或协助的不计入"
        elif latest_failed:
            observation = "最近一次未通过，先回到训练；已见题不再算独立测评"
        elif needs_practice_retest:
            observation = "该族已暴露提示，复测作答不会计入独立证据；下一道复测题只作为练习"
        elif family_hint_exposed:
            observation = "该族已暴露提示，复测作答不会计入独立证据；当前提供训练"
        elif any(candidate["split"] == "retest" and key in seen for key, candidate in family_tasks.items()):
            observation = "同族复测题已用完且未达成判定，当前提供训练；无独立能力结论"
        else:
            observation = "尚无训练通过记录，先完成前置训练"

        if feedback_ids:
            reason = f"回答反馈提到了这道练习的主题。{observation}"
        elif options:
            reason = f"这道题和回答反馈有相近的用词，可先读题再决定是否练习。{observation}"
        else:
            reason = f"岗位原文提及 {relevance} 项受控技术候选（待确认）；{observation}"

        coverage_note = "优先补齐尚未覆盖的核心题族" if coverage_bonus else "已纳入当前覆盖进度"
        streak_now = consecutive_same_family if family == last_family else 0
        repetition_note = (
            f"该题族累计练习 {family_counts[family]} 次（连续 {streak_now} 次），已施加重复衰减" if repetition_penalty else "无重复惩罚"
        )
        ranked.append(
            {
                "skill": skill,
                "family_id": family,
                "task_id": selected_id,
                "action": "retest" if needs_probe else "challenge",
                "priority": priority,
                "order_index": order_index,
                "option_order": option_order,
                "reason": reason,
                "explanation": {
                    **({"feedback_record_ids": feedback_ids} if feedback_ids else {}),
                    **({"feedback_options": options} if options else {}),
                    "summary": observation,
                    "heuristic_score": priority,
                    "jd_relevance": relevance,
                    "jd_explicit_hits": jd_relevance,
                    "gap": gap,
                    "coverage_bonus": coverage_bonus,
                    "repetition_penalty": repetition_penalty,
                    "coverage_note": coverage_note,
                    "repetition_note": repetition_note,
                    "note": HEURISTIC_DISCLAIMER,
                },
            }
        )

    if len(ranked) == 1 and ranked[0]["explanation"].get("repetition_penalty"):
        penalty = ranked[0]["explanation"]["repetition_penalty"]
        ranked[0]["priority"] += penalty
        ranked[0]["explanation"]["heuristic_score"] = ranked[0]["priority"]
        ranked[0]["explanation"]["repetition_penalty"] = 0
        ranked[0]["explanation"]["repetition_note"] = "当前仅余唯一可行题族，不施加重复衰减"

    # 连续失败保留一次恢复机会；之后先给未触达题族机会，避免高 JD 权重永久饥饿其他族。
    rotate = consecutive_failures >= 2
    ranked.sort(
        key=lambda item: (
            0 if rotate and item["family_id"] not in touched_families else 1,
            feedback_order[item["family_id"]] if item["explanation"].get("feedback_record_ids") else len(feedback_order),
            -item["priority"],
            item["option_order"],
            item["order_index"],
            item["task_id"],
        )
    )
    for item in ranked:
        item.pop("option_order")
        item.pop("order_index", None)
    return ranked, family_statuses, filtered_tasks


def _coverage_and_repetition_adjustments(
    *,
    family: str,
    total_attempts: int,
    touched_families: set[str],
    family_attempt_count: int,
    last_family: str | None,
    consecutive_same_family: int,
    latest_failed: bool,
    pool_size: int,
) -> tuple[int, int]:
    """计算核心技能覆盖加权与连续/累计重复衰减。

    - 前 2 次作答仅轻度调节（允许「训练→首道复测」正常推进，不打断单技能 JD 首轮验证）；
    - 累计 >=3 次作答后，未触达的核心题族随会话长度递增获得覆盖加权，已多次作答的题族按
      累计次数与连续次数施加衰减，确保多关键词技能（如 Java+幂等）与三题族连续会话都能轮转覆盖。
    """
    if latest_failed or pool_size <= 1 or total_attempts < 2:
        return 0, 0
    if total_attempts == 2:
        coverage_bonus = 1 if family not in touched_families else 0
        repetition_penalty = 1 if (family == last_family and consecutive_same_family >= 2) else 0
        return coverage_bonus, repetition_penalty
    coverage_bonus = min(6, 2 + (total_attempts - 1)) if family not in touched_families else 0
    if family_attempt_count >= 2:
        streak_extra = 2 if (family == last_family and consecutive_same_family >= 2) else 0
        repetition_penalty = min(8, 2 * (family_attempt_count - 1) + streak_extra)
    else:
        repetition_penalty = 0
    return coverage_bonus, repetition_penalty


def _build_action_candidates(
    records: list[dict],
    ranked_skills: list[dict],
    *,
    jd_skills: list[dict],
    role_id: str | None,
    profile_revision: str | None,
) -> list[dict[str, Any]]:
    """阶段一：按当前任务事实生成全部候选动作（材料、未答续答、补证据、基础问答、项目追问、参考对照、实操/复测）。"""
    kinds = {r["kind"] for r in records}
    resolved = resolved_question_ids(records)
    unanswered = any(r["kind"] == "question" and r["id"] not in resolved for r in records)
    if unanswered:
        return [
            {
                "action": "interview",
                "track": "continue_question",
                "title": "继续回答当前问题",
                "reason": "已有问题等待回答，避免重复提问",
                "minutes": 3,
                "estimated_cost": _cost_dict(minutes=3),
                "base_order": 0,
                "heuristic_score": 100,
                "explanation": {
                    "summary": "当前存在未处理问题，先完成回答或显式跳过再开启新动作",
                    "heuristic_score": 100,
                    "budget_fit": "需 3 分钟计划时间，不额外触发模型调用",
                    "note": HEURISTIC_DISCLAIMER,
                },
            }
        ]

    candidates: list[dict[str, Any]] = []
    if "claim" not in kinds:
        candidates = [
            {
                "action": "materials",
                "track": "materials",
                "title": "确认一段项目经历",
                "reason": "先确认项目材料，后续提问才有依据",
                "minutes": 2,
                "estimated_cost": _cost_dict(minutes=2),
                "base_order": 0 if "material" in kinds else 5,
                "heuristic_score": 100,
                "explanation": {
                    "summary": "缺少已确认的项目主张，先补齐材料再进入追问与对照",
                    "heuristic_score": 100,
                    "budget_fit": "需 2 分钟计划时间，无需模型或执行配额",
                    "note": HEURISTIC_DISCLAIMER,
                },
            }
        ]
    model_tokens = budget_ledger.token_estimate()
    model_cost = budget_ledger.cost_estimate()
    model_budget = _cost_dict(minutes=6, tokens=model_tokens, cost_micros=model_cost, requires_model_cost=True)

    if "claim" in kinds and "evidence" not in kinds:
        candidates.append(
            {
                "action": "evidence",
                "track": "evidence",
                "title": "为项目主张补充证据",
                "reason": "尚未关联代码或测试记录，先缩小不确定范围",
                "minutes": 5,
                "estimated_cost": _cost_dict(minutes=5),
                "base_order": 1,
                "heuristic_score": 90,
                "explanation": {
                    "summary": "尚未关联仓库或测试证据，先补证据可避免纯自述降级",
                    "heuristic_score": 90,
                    "budget_fit": "需 5 分钟计划时间，不消耗模型或执行配额",
                    "note": HEURISTIC_DISCLAIMER,
                },
            }
        )

    answers = [r["data"] for r in latest_undisputed_answers(records)]
    answer_count = sum(1 for data in answers if data.get("track") not in {"foundational", "reference_compare"})
    if "claim" in kinds and answer_count < 3:
        candidates.append(
            {
                "action": "interview",
                "track": "project_deep_dive",
                "title": "练习一次项目追问",
                "reason": "用解释检验理解；口头回答不能替代实操",
                "minutes": 6,
                "estimated_cost": model_budget,
                "base_order": 2,
                "heuristic_score": 80,
                "explanation": {
                    "summary": f"已完成 {answer_count} 轮项目追问，继续深挖项目实现与边界",
                    "heuristic_score": 80,
                    "budget_fit": f"一轮需 6 分钟（提问和回答各 3 分钟）与约 {model_tokens} token 预留",
                    "note": HEURISTIC_DISCLAIMER,
                },
            }
        )

    # 基础问答轨：仅在钉住的岗位快照已启用 Agent 专属题族时开放，且仅针对未覆盖技能生成；
    # 全部技能覆盖或题族均已收敛且基础追问达标后自然停止，不兜底回第一题破坏停止语义。
    pinned_profile = roles.profile_at(role_id, profile_revision) if role_id else None
    has_agent_pack = bool(role_id == "agent-app-dev" and pinned_profile and pinned_profile.get("families"))
    if has_agent_pack and (ranked_skills or answer_count < 3):
        allowed_skill_ids = {item["skill_id"] for item in pinned_profile.get("skills") or []}
        covered_skills = {data.get("skill_id") for data in answers if data.get("track") == "foundational"}
        seen_bank_ids = {r["data"].get("question_bank_id") for r in records if r["kind"] == "question"}
        jd_ids = {item["skill_id"] for item in jd_skills}
        remaining_fq = [
            q
            for q in FOUNDATIONAL_QUESTIONS
            if q["skill_id"] in allowed_skill_ids and q["skill_id"] not in covered_skills and q["id"] not in seen_bank_ids
        ]
        next_fq = next((q for q in remaining_fq if q["skill_id"] in jd_ids), remaining_fq[0] if remaining_fq else None)
        if next_fq is not None:
            candidates.append(
                {
                    "action": "interview",
                    "track": "foundational",
                    "question_bank_id": next_fq["id"],
                    "skill_id": next_fq["skill_id"],
                    "title": f"基础专项问答 · {next_fq['skill']}",
                    "reason": f"围绕「{next_fq['target']}」检验基础概念，避免只聊单一项目漏掉核心域",
                    "minutes": 5,
                    "estimated_cost": _cost_dict(minutes=5, cost_micros=0),
                    "base_order": 4,
                    "heuristic_score": 72 if next_fq["skill_id"] in jd_ids else 64,
                    "explanation": {
                        "summary": f"基础问答覆盖未触达技能域 {next_fq['skill_id']}",
                        "heuristic_score": 72 if next_fq["skill_id"] in jd_ids else 64,
                        "budget_fit": "一轮需 5 分钟（出题 2 分钟、回答 3 分钟），不消耗模型配额",
                        "note": HEURISTIC_DISCLAIMER,
                    },
                }
            )

    # 与命令入口共用双侧审核及可追溯性条件，避免推荐用户无法启动的对照题。
    reference_compare_done = any(data.get("track") == "reference_compare" for data in answers)
    if not reference_compare_done and (ranked_skills or answer_count < 3) and comparison_options(records):
        candidates.append(
            {
                "action": "interview",
                "track": "reference_compare",
                "title": "开展参考实现对照讨论",
                "reason": "选择同一主张下的两段源码，判断做法和适用条件是否可比",
                "minutes": 6,
                "estimated_cost": _cost_dict(minutes=6, cost_micros=0),
                "base_order": 5,
                "heuristic_score": 68,
                "explanation": {
                    "summary": "双方均有可查看的源码候选，开始前可选择本次比较的片段",
                    "heuristic_score": 68,
                    "budget_fit": "一轮需 6 分钟（提问和回答各 3 分钟），不消耗模型配额",
                    "note": HEURISTIC_DISCLAIMER,
                },
            }
        )

    for index, skill_candidate in enumerate(ranked_skills):
        if "claim" not in kinds and not (
            skill_candidate["explanation"].get("feedback_record_ids") or skill_candidate["explanation"].get("feedback_options")
        ):
            continue
        task = TASKS[skill_candidate["task_id"]]
        # 与 commands.py 准入一致：非 choice 题占用 1 次隔离执行配额（兼容测试中省略 kind 的最小夹具）。
        kind = task.get("kind")
        executions = 1 if (kind is not None and kind != "choice") else 0
        minutes = task["expected_minutes"]
        cost = _cost_dict(minutes=minutes, executions=executions)
        candidates.append(
            {
                "action": skill_candidate["action"],
                "track": "independent_retest" if skill_candidate["action"] == "retest" else "practice",
                "task_id": skill_candidate["task_id"],
                "skill": skill_candidate["skill"],
                "family_id": skill_candidate["family_id"],
                "title": task["title"],
                "reason": skill_candidate["reason"],
                "record_ids": skill_candidate.get("record_ids") or [],
                "minutes": minutes,
                "estimated_cost": cost,
                "base_order": 3,
                "rank_index": index,
                "heuristic_score": skill_candidate["priority"],
                "explanation": {
                    **skill_candidate["explanation"],
                    "budget_fit": (f"需 {minutes} 分钟与 1 次隔离执行配额" if executions else f"需 {minutes} 分钟，无需模型或隔离执行配额"),
                },
            }
        )
    return candidates


def _filter_candidates(
    candidates: list[dict[str, Any]],
    *,
    budget_state: dict[str, Any],
    exclude_actions: set[str],
    exclude_tracks: set[str],
    exclude_task_ids: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """阶段二：按多账户预算与用户切换请求做确定性硬过滤，分别记录预算过滤与用户跳过。"""
    remaining = budget_state["remaining"]
    feasible: list[dict[str, Any]] = []
    budget_filtered: list[dict[str, Any]] = []
    user_filtered: list[dict[str, Any]] = []
    for candidate in candidates:
        cost = candidate["estimated_cost"]
        reason_code, reason = _budget_block_reason(cost, remaining)
        if reason_code is not None:
            budget_filtered.append(
                {
                    "action": candidate["action"],
                    "track": candidate.get("track", ""),
                    "task_id": candidate.get("task_id"),
                    "title": candidate["title"],
                    "reason_code": reason_code,
                    "reason": reason,
                }
            )
            continue
        if candidate["track"] != "continue_question":
            if candidate["action"] in exclude_actions:
                user_filtered.append(
                    {
                        "action": candidate["action"],
                        "track": candidate.get("track", ""),
                        "task_id": candidate.get("task_id"),
                        "title": candidate["title"],
                        "reason_code": "user_excluded_action",
                        "reason": f"用户主动跳过行动类型 {candidate['action']}",
                    }
                )
                continue
            if candidate.get("track") in exclude_tracks:
                user_filtered.append(
                    {
                        "action": candidate["action"],
                        "track": candidate.get("track", ""),
                        "task_id": candidate.get("task_id"),
                        "title": candidate["title"],
                        "reason_code": "user_excluded_track",
                        "reason": f"用户主动跳过轨道 {candidate['track']}",
                    }
                )
                continue
            if candidate.get("task_id") and candidate["task_id"] in exclude_task_ids:
                user_filtered.append(
                    {
                        "action": candidate["action"],
                        "track": candidate.get("track", ""),
                        "task_id": candidate.get("task_id"),
                        "title": candidate["title"],
                        "reason_code": "user_excluded_task",
                        "reason": f"用户主动跳过题目 {candidate['task_id']}",
                    }
                )
                continue
        feasible.append(candidate)
    return feasible, budget_filtered, user_filtered


def _select_actions(
    feasible: list[dict[str, Any]],
    *,
    preferred_action: str | None,
    preferred_track: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """阶段三：保留前端 action 键唯一约束（最多 3 条主推荐），其余可行候选进入 alternatives 供切换。"""
    ordered = sorted(
        feasible,
        key=lambda item: (
            0 if preferred_track and item.get("track") == preferred_track else 1,
            0 if preferred_action and item["action"] == preferred_action else 1,
            item["base_order"],
            item.get("rank_index", 0),
            -item["heuristic_score"],
            item.get("task_id") or item.get("track") or "",
        ),
    )
    selected: list[dict[str, Any]] = []
    alternatives: list[dict[str, Any]] = []
    offered_actions: set[str] = set()
    for item in ordered:
        public_item = _public_action(item)
        if len(selected) < 3 and item["action"] not in offered_actions:
            offered_actions.add(item["action"])
            selected.append(public_item)
        else:
            alternatives.append(public_item)
    return selected, alternatives


def _stop_decision(
    *,
    raw_candidates: list[dict[str, Any]],
    budget_filtered: list[dict[str, Any]],
    user_filtered: list[dict[str, Any]],
    task_filtered: list[dict[str, Any]],
    family_statuses: list[str],
    remaining: dict[str, int | None],
) -> tuple[str, str]:
    """阶段四：无可行动作时返回确定的停止码与可读理由。

    区分「全部候选均被预算拦截」与「存在可用动作（含题族级复测候选）但已被用户主动跳过」。
    """
    has_user_excluded = bool(user_filtered)
    # 材料与未答问题会锁住题目入口，此时题族排除并非当前可行动作。
    locked = any(item["track"] in {"materials", "continue_question"} for item in raw_candidates)
    for item in [] if locked else task_filtered:
        if item["reason_code"] != "user_excluded_task":
            continue
        task = TASKS[item["task_id"]]
        kind = task.get("kind")
        cost = _cost_dict(minutes=task["expected_minutes"], executions=int(kind is not None and kind != "choice"))
        code, reason = _budget_block_reason(cost, remaining)
        if code:
            budget_filtered.append({**item, "reason_code": code, "reason": reason})
        else:
            has_user_excluded = True
    if has_user_excluded:
        if budget_filtered:
            return (
                "user_excluded_all",
                "部分动作受当前配额限制，其余预算内可行动作已被你跳过；可查看报告或取消跳过后继续",
            )
        return ("user_excluded_all", "你已跳过当前全部可行动作，可查看报告或取消跳过后继续")
    if budget_filtered:
        budget_codes = {item["reason_code"] for item in budget_filtered}
        exhausted_accounts = []
        if "budget_minutes_insufficient" in budget_codes:
            exhausted_accounts.append(ACCOUNT_LABELS["minutes"])
        if "budget_tokens_insufficient" in budget_codes:
            exhausted_accounts.append(ACCOUNT_LABELS["tokens"])
        if "budget_cost_exhausted" in budget_codes or "budget_cost_insufficient" in budget_codes:
            exhausted_accounts.append(ACCOUNT_LABELS["cost_micros"])
        if "budget_executions_insufficient" in budget_codes:
            exhausted_accounts.append(ACCOUNT_LABELS["executions"])
        if exhausted_accounts == [ACCOUNT_LABELS["minutes"]]:
            return ("budget_exhausted", "今天的计划时间已不足，先整理已有证据")
        return (
            "budget_exhausted",
            f"当前可用配额不足（{'、'.join(exhausted_accounts)}），暂停新动作并回顾已有证据",
        )
    if family_statuses and all(status != "undetermined" for status in family_statuses):
        return ("all_verdicts_decided", "各技能的独立复测判定已完成，回顾报告查看结论；可继续补充其他能力证据")
    if family_statuses and any(status != "undetermined" for status in family_statuses):
        return (
            "mixed_verdicts_pool_exhausted",
            "部分技能已完成独立复测判定，其余技能的干净复测已用完且未判定；回顾报告查看结论与缺口",
        )
    if not family_statuses:
        return ("no_eligible_tasks", "当前岗位下暂无可调度的专项题族，回顾报告或补充其他材料证据")
    return ("pool_exhausted_undetermined", "当前题池的干净复测已用完且未达成判定，无独立能力结论；回顾报告并补充其他能力证据")


def _budget_block_reason(cost: dict[str, Any], remaining: dict[str, int | None]) -> tuple[str | None, str]:
    """逐账户检查多预算硬约束；任一配额不足即返回明确的阻断码与说明。"""
    if remaining["minutes"] is not None and cost["minutes"] > remaining["minutes"]:
        return (
            "budget_minutes_insufficient",
            f"计划时间不足：需 {cost['minutes']} 分钟，剩余 {remaining['minutes']} 分钟",
        )
    if cost["tokens"] > 0 and remaining["tokens"] is not None and cost["tokens"] > remaining["tokens"]:
        return (
            "budget_tokens_insufficient",
            f"模型 token 额度不足：预计需 {cost['tokens']}，剩余 {remaining['tokens']}",
        )
    if cost["requires_model_cost"] and remaining["cost_micros"] is not None:
        if remaining["cost_micros"] <= 0:
            return ("budget_cost_exhausted", "模型费用额度已用尽，暂不发起新的模型调用")
        if cost["cost_micros"] is not None and cost["cost_micros"] > remaining["cost_micros"]:
            return (
                "budget_cost_insufficient",
                f"模型费用额度不足：预计需 {cost['cost_micros']} 微元，剩余 {remaining['cost_micros']} 微元",
            )
    if cost["executions"] > 0 and remaining["executions"] is not None and cost["executions"] > remaining["executions"]:
        return (
            "budget_executions_insufficient",
            f"隔离执行次数已用尽：需 {cost['executions']} 次，剩余 {remaining['executions']} 次",
        )
    return None, ""


def _cost_dict(
    *,
    minutes: int,
    tokens: int = 0,
    cost_micros: int | None = None,
    executions: int = 0,
    requires_model_cost: bool = False,
) -> dict[str, Any]:
    """描述单个候选行动的多维预估成本，与 commands.py 的准入预留口径对齐。"""
    return {
        "minutes": minutes,
        "tokens": tokens,
        "cost_micros": cost_micros,
        "executions": executions,
        "requires_model_cost": requires_model_cost,
    }


def _public_cost(cost: dict[str, Any]) -> dict[str, int | None]:
    """仅暴露四账户公开预估成本，隐藏内部标记键。"""
    return {
        "minutes": cost["minutes"],
        "tokens": cost["tokens"],
        "cost_micros": cost["cost_micros"],
        "executions": cost["executions"],
    }


def _public_action(item: dict[str, Any]) -> dict[str, Any]:
    """组装对外动作对象，保留既有字段并附加多预算估算与结构化解释。"""
    result = {
        "action": item["action"],
        "track": item["track"],
        "title": item["title"],
        "reason": item["reason"],
        "minutes": item["minutes"],
        "estimated_cost": _public_cost(item["estimated_cost"]),
        "explanation": item["explanation"],
    }
    for optional in ("task_id", "skill", "family_id", "question_bank_id", "skill_id", "record_ids"):
        if item.get(optional) is not None:
            result[optional] = item[optional]
    return result
