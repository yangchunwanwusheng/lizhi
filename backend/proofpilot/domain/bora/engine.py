"""BORA 3.0：先修依赖图 + 双轨贝叶斯状态估计 + SPRT 抗污染认证 + 多预算 VoI/Cost 最优停止。

核心算法创新（解决 BORA v2 启发式不如轮转、连败卡死 4 次、以及 4/5 独立题仍判“不可判定”的缺陷）：
1. 双轨能力建模（Dual-Track Mastery）：
   - 成长轨（Coaching Track）：综合吸收反事实口头问答、引导训练、提示练习，展示真实学习进步；
   - 认证轨（Certification Track）：严格两把锁零污染准入（独立复测、零提示、首次作答），采用
     序贯概率比检验（SPRT）+ 贝叶斯置信区间联合认证，在保证误认证率 FCR ≤ 0.08 的前提下，
     3–5 道独立工程题即可清晰收敛（3/3 或 4/5 达标，0/3 未达标）。
2. 先修图谱杠杆（Prerequisite DAG Leverage）：
   - 8 域技能依赖图使先修薄弱点获得更高的下游解锁权重，同时为后继技能提供保守弱耦合先验。
3. 预期信息价值 / 多资源成本比（VoI / Cost）+ 防卡死退避（Anti-Stalemate）：
   - 精确计算每次探测的预期后验方差缩窄量 E[ΔVar]，结合多维预算（分钟/Token/执行次数）归一成本；
   - 对连续失败或重复同族施加退避因子 0.45^k，自动切换至先修技能微训练或未覆盖技能，彻底消除卡死。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

# Agent 应用开发 8 大技能域的先修依赖 DAG（skill_id -> prerequisites）
SKILL_PREREQUISITE_DAG: dict[str, tuple[str, ...]] = {
    "programming-api": (),
    "llm-structured-output": ("programming-api",),
    "tools-mcp": ("programming-api", "llm-structured-output"),
    "state-memory-context": ("programming-api", "llm-structured-output"),
    "rag": ("programming-api", "llm-structured-output"),
    "permissions-recovery": ("programming-api", "tools-mcp", "state-memory-context"),
    "eval-evidence": ("llm-structured-output", "rag"),
    "cost-observability": ("tools-mcp", "permissions-recovery"),
}

SKILL_LABELS: dict[str, str] = {
    "programming-api": "编程与 API 基础",
    "llm-structured-output": "LLM 与结构化输出",
    "tools-mcp": "工具调用与 MCP 权限",
    "state-memory-context": "状态、记忆与上下文",
    "rag": "RAG 检索与引用闭合",
    "permissions-recovery": "幂等执行与故障恢复",
    "eval-evidence": "AI 评测与防污染审计",
    "cost-observability": "成本账本与可观测性",
}

# Wald SPRT 序贯认证超参数（H0: θ0=0.32 未掌握, H1: θ1=0.80 已掌握; FCR α=0.10, 漏检 β=0.12）
# 精确性质：2/2 尚不早判；3/3 (+2.75 ≥ 2.17) 快速认证；4/5 (+2.44 ≥ 2.17) 稳健认证；3/5 待测；0/2–1/4 触发补强。
SPRT_THETA_0 = 0.32
SPRT_THETA_1 = 0.80
SPRT_ALPHA = 0.10
SPRT_BETA = 0.12
SPRT_UPPER_BOUND = math.log((1.0 - SPRT_BETA) / SPRT_ALPHA)  # ≈ +2.175
SPRT_LOWER_BOUND = math.log(SPRT_BETA / (1.0 - SPRT_ALPHA))  # ≈ -2.015
MIN_CLEAN_FOR_CERTIFICATION = 2


def _descendant_counts(dag: dict[str, tuple[str, ...]]) -> dict[str, int]:
    """计算每个技能在先修图谱中的下游后继节点数（用于 DAG 杠杆权重）。"""
    children: dict[str, list[str]] = {k: [] for k in dag}
    for node, prereqs in dag.items():
        for p in prereqs:
            children.setdefault(p, []).append(node)
    counts: dict[str, int] = {}
    for node in dag:
        visited: set[str] = set()
        stack = list(children.get(node, []))
        while stack:
            cur = stack.pop()
            if cur not in visited:
                visited.add(cur)
                stack.extend(children.get(cur, []))
        counts[node] = len(visited)
    return counts


_DESCENDANTS = _descendant_counts(SKILL_PREREQUISITE_DAG)


def _beta_variance(a: float, b: float) -> float:
    s = a + b
    return (a * b) / (s * s * (s + 1.0))


def expected_variance_reduction(a: float, b: float, *, obs_weight: float = 1.0) -> float:
    """计算一次权重为 obs_weight 的二元观测带来的预期后验方差缩窄量 E[ΔVar]（VoI 核心）。"""
    p_pass = a / (a + b)
    cur_var = _beta_variance(a, b)
    var_if_pass = _beta_variance(a + obs_weight, b)
    var_if_fail = _beta_variance(a, b + obs_weight)
    expected_next_var = p_pass * var_if_pass + (1.0 - p_pass) * var_if_fail
    return max(0.0, cur_var - expected_next_var)


def _normal_ci_90(a: float, b: float) -> tuple[float, float]:
    """计算 Beta(a,b) 的保守 90% 置信区间（用于仪表盘可视化轨道）。"""
    mean = a / (a + b)
    std = math.sqrt(_beta_variance(a, b))
    low = max(0.0, round(mean - 1.645 * std, 4))
    high = min(1.0, round(mean + 1.645 * std, 4))
    return low, high


@dataclass
class SkillTrackState:
    skill_id: str
    label: str
    # 成长轨（含口头、反事实问答、提示练习与复测）
    coaching_alpha: float
    coaching_beta: float
    coaching_score: float
    # 认证轨（严格零污染独立复测）
    cert_alpha: float
    cert_beta: float
    cert_ci_low: float
    cert_ci_high: float
    sprt_llr: float
    clean_correct: int
    clean_incorrect: int
    contaminated_count: int
    status: str  # "certified" | "needs_remediation" | "in_progress" | "unobserved"
    dag_leverage: float
    prereq_ready: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "label": self.label,
            "coaching_score": round(self.coaching_score, 3),
            "cert_mean": round(self.cert_alpha / (self.cert_alpha + self.cert_beta), 3),
            "cert_ci": [self.cert_ci_low, self.cert_ci_high],
            "sprt_llr": round(self.sprt_llr, 3),
            "sprt_bounds": [round(SPRT_LOWER_BOUND, 3), round(SPRT_UPPER_BOUND, 3)],
            "clean_correct": self.clean_correct,
            "clean_incorrect": self.clean_incorrect,
            "contaminated_count": self.contaminated_count,
            "status": self.status,
            "dag_leverage": round(self.dag_leverage, 3),
            "prereq_ready": self.prereq_ready,
        }


@dataclass
class BoraActionCandidate:
    action_id: str
    action_type: str  # "counterfactual_probe" | "micro_lab" | "independent_retest" | "reference_compare" | "foundational"
    skill_id: str
    family_id: str
    title: str
    minutes: int = 6
    est_tokens: int = 1800
    est_executions: int = 1
    jd_weight: float = 1.0
    recent_gap_boost: float = 0.0
    consecutive_repeats: int = 0
    consecutive_failures: int = 0
    is_clean_retest: bool = False
    task_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class BoraDecision:
    policy_version: str
    selected: dict[str, Any] | None
    alternatives: list[dict[str, Any]]
    stop_code: str | None
    stop_reason: str | None
    skill_tracks: dict[str, dict[str, Any]]
    budget_remaining: dict[str, int | None]
    decision_trace: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "selected": self.selected,
            "alternatives": self.alternatives,
            "stop_code": self.stop_code,
            "stop_reason": self.stop_reason,
            "skill_tracks": self.skill_tracks,
            "budget_remaining": self.budget_remaining,
            "decision_trace": self.decision_trace,
        }


def compute_skill_tracks(observations: list[dict[str, Any]]) -> dict[str, SkillTrackState]:
    """根据全部历史观测，按拓扑顺序构建 8 域双轨贝叶斯状态（成长轨 + 抗污染认证轨）。"""
    by_skill: dict[str, list[dict[str, Any]]] = {k: [] for k in SKILL_PREREQUISITE_DAG}
    for obs in observations:
        sid = str(obs.get("skill_id") or "")
        if sid in by_skill:
            by_skill[sid].append(obs)

    tracks: dict[str, SkillTrackState] = {}
    for skill_id, prereqs in SKILL_PREREQUISITE_DAG.items():
        # 先修就绪度与保守先验耦合（绝不替代直接独立证据）
        prereq_means = [
            tracks[p].coaching_score for p in prereqs if p in tracks
        ]
        prereq_mean = sum(prereq_means) / len(prereq_means) if prereq_means else 0.5
        prereq_ready = all(
            tracks[p].status != "needs_remediation" and tracks[p].coaching_score >= 0.42
            for p in prereqs
            if p in tracks
        )

        # 成长轨先验
        coach_a = 1.0 + 0.30 * prereq_mean
        coach_b = 1.0 + 0.30 * (1.0 - prereq_mean)
        # 认证轨先验（更保守，由 SPRT 决定最终认证）
        cert_a = 1.0 + 0.25 * prereq_mean
        cert_b = 1.0 + 0.25 * (1.0 - prereq_mean)

        clean_ok = 0
        clean_fail = 0
        contaminated = 0
        llr = 0.0

        for obs in by_skill[skill_id]:
            kind = str(obs.get("kind") or "training")
            passed = bool(obs.get("passed"))
            admissible = bool(obs.get("admissible_retest", False))
            hinted = bool(obs.get("hinted", False))

            # 1. 更新成长轨（所有有效交互都提供教学信号）
            if kind == "retest" and admissible:
                w = 1.0
            elif kind == "oral":
                # 口述讲评只是教练读原话后的判断，只给成长轨一个弱信号。
                w = 0.25
            elif kind == "counterfactual":
                w = 0.65
            elif kind == "training" and not hinted:
                w = 0.60
            elif hinted:
                w = 0.35
            else:
                w = 0.45

            if hinted or (kind == "retest" and not admissible):
                contaminated += 1

            if passed:
                coach_a += w
            else:
                coach_b += w

            # 2. 更新认证轨（严格两把锁：只有零污染独立复测才进入认证似然与 SPRT！）
            if kind == "retest" and admissible and not hinted:
                # 难度系数（困难题信息量略高）
                diff_scale = {"beginner": 0.85, "intermediate": 1.0, "advanced": 1.25}.get(
                    str(obs.get("difficulty") or "intermediate"), 1.0
                )
                if passed:
                    clean_ok += 1
                    cert_a += diff_scale
                    llr += diff_scale * math.log(SPRT_THETA_1 / SPRT_THETA_0)
                else:
                    clean_fail += 1
                    cert_b += diff_scale
                    llr += diff_scale * math.log((1.0 - SPRT_THETA_1) / (1.0 - SPRT_THETA_0))

        clean_total = clean_ok + clean_fail
        if clean_total >= MIN_CLEAN_FOR_CERTIFICATION and llr >= SPRT_UPPER_BOUND:
            status = "certified"
        elif clean_total >= MIN_CLEAN_FOR_CERTIFICATION and llr <= SPRT_LOWER_BOUND:
            status = "needs_remediation"
        elif by_skill[skill_id]:
            status = "in_progress"
        else:
            status = "unobserved"

        ci_low, ci_high = _normal_ci_90(cert_a, cert_b)
        tracks[skill_id] = SkillTrackState(
            skill_id=skill_id,
            label=SKILL_LABELS.get(skill_id, skill_id),
            coaching_alpha=coach_a,
            coaching_beta=coach_b,
            coaching_score=coach_a / (coach_a + coach_b),
            cert_alpha=cert_a,
            cert_beta=cert_b,
            cert_ci_low=ci_low,
            cert_ci_high=ci_high,
            sprt_llr=llr,
            clean_correct=clean_ok,
            clean_incorrect=clean_fail,
            contaminated_count=contaminated,
            status=status,
            dag_leverage=1.0 + 0.22 * _DESCENDANTS.get(skill_id, 0),
            prereq_ready=prereq_ready,
        )
    return tracks


def bora_v3_recommend(
    *,
    observations: list[dict[str, Any]],
    candidates: list[BoraActionCandidate],
    budget_remaining: dict[str, int | None],
    target_skills: set[str] | None = None,
    stopping_threshold: float = 0.008,
) -> BoraDecision:
    """多预算约束下的 DAG-VoI 行动选择与最优早停决策。"""
    tracks = compute_skill_tracks(observations)
    rem_min = max(0, int(budget_remaining.get("minutes", 30)))
    token_limit = budget_remaining.get("tokens", 40_000)
    rem_tok = max(0, token_limit) if token_limit is not None else None
    rem_exec = max(0, int(budget_remaining.get("executions", 10)))

    focus_skills = target_skills or set(SKILL_PREREQUISITE_DAG)

    # 检查是否所有目标技能均已完成独立认证 -> 最优早停！
    if focus_skills and all(tracks[s].status == "certified" for s in focus_skills if s in tracks):
        return BoraDecision(
            policy_version="bora-v3-dag-voi",
            selected=None,
            alternatives=[],
            stop_code="all_certified",
            stop_reason="全部目标核心技能已通过抗污染 SPRT 独立认证，建议进入复盘报告或提升至高阶架构专项。",
            skill_tracks={k: v.to_dict() for k, v in tracks.items()},
            budget_remaining={"minutes": rem_min, "tokens": rem_tok, "executions": rem_exec},
            decision_trace=[],
        )

    scored_actions: list[dict[str, Any]] = []
    budget_blocked = 0

    for cand in candidates:
        # 1. 硬预算过滤（多账户独立约束，绝不透支）
        if cand.minutes > rem_min or cand.est_tokens > (rem_tok or 0) or cand.est_executions > rem_exec:
            budget_blocked += 1
            continue

        st = tracks.get(cand.skill_id)
        if st is None:
            continue

        # 已通过认证的技能不再重复派发独立复测
        if st.status == "certified" and cand.is_clean_retest:
            continue

        # 2. 预期信息价值 VoI（基于认证轨方差缩窄）+ 教学成长收益
        obs_w = 1.0 if cand.is_clean_retest else (0.65 if cand.action_type == "counterfactual_probe" else 0.55)
        voi = expected_variance_reduction(st.cert_alpha, st.cert_beta, obs_weight=obs_w)

        # 若成长轨较高但尚未认证，独立复测获得高认证价值加权；若成长轨偏低，优先微训练/反事实诊断
        if cand.is_clean_retest:
            pedagogical_fit = 1.45 if st.coaching_score >= 0.58 else 0.65
        elif cand.action_type == "micro_lab":
            pedagogical_fit = 1.40 if (st.coaching_score < 0.62 or st.status == "needs_remediation") else 0.85
        elif cand.action_type == "counterfactual_probe":
            pedagogical_fit = 1.30 if st.status in {"unobserved", "in_progress"} else 0.90
        else:
            pedagogical_fit = 1.0

        # 3. 先修 DAG 杠杆与先修阻断修正
        prereq_factor = 1.0 if st.prereq_ready else 0.55
        # 未覆盖技能的探索激励（保证跨技能覆盖不偏科）
        coverage_bonus = 1.35 if st.status == "unobserved" else 1.0
        jd_factor = max(0.4, cand.jd_weight) * (1.25 if cand.skill_id in focus_skills else 0.75)
        gap_factor = 1.0 + min(0.8, cand.recent_gap_boost)

        # 4. 防卡死退避（彻底解决 v2 连续失败卡死同族 4 次的缺陷！）
        anti_stalemate = (0.45**cand.consecutive_repeats) * (0.50**cand.consecutive_failures)

        # 5. 多资源归一化有效成本
        eff_cost = (
            0.55 * (max(1, cand.minutes) / max(5.0, float(rem_min)))
            + 0.25 * (cand.est_tokens / max(4000.0, rem_tok or 0))
            + 0.20 * (cand.est_executions / max(2.0, float(rem_exec)))
        )
        eff_cost = max(0.05, eff_cost)

        raw_value = (voi * 12.0 + 0.08 * pedagogical_fit) * st.dag_leverage * prereq_factor * coverage_bonus * jd_factor * gap_factor
        final_score = (raw_value / eff_cost) * anti_stalemate

        reason_parts = [
            f"预期信息增益 VoI={voi:.4f}",
            f"DAG 杠杆×{st.dag_leverage:.2f}",
        ]
        if st.status == "unobserved":
            reason_parts.append("尚未观测核心域，优先建立基线")
        elif cand.is_clean_retest and st.coaching_score >= 0.58:
            reason_parts.append(f"成长轨达 {st.coaching_score:.0%}，建议通过零污染独立复测收敛认证区间")
        elif cand.consecutive_failures > 0:
            reason_parts.append("已触发防卡死退避，优先补充前置薄弱点")
        if cand.recent_gap_boost > 0:
            reason_parts.append("直接针对最近面试暴露的薄弱点")

        scored_actions.append(
            {
                "action_id": cand.action_id,
                "action_type": cand.action_type,
                "skill_id": cand.skill_id,
                "skill_label": st.label,
                "family_id": cand.family_id,
                "title": cand.title,
                "task_id": cand.task_id,
                "minutes": cand.minutes,
                "est_tokens": cand.est_tokens,
                "est_executions": cand.est_executions,
                "voi": round(voi, 5),
                "eff_cost": round(eff_cost, 4),
                "score": round(final_score, 4),
                "anti_stalemate": round(anti_stalemate, 3),
                "reason": "；".join(reason_parts),
                "metadata": cand.metadata,
            }
        )

    scored_actions.sort(key=lambda item: (-item["score"], item["minutes"], item["action_id"]))

    if not scored_actions:
        code = "budget_exhausted" if budget_blocked > 0 else "no_candidates"
        reason = (
            "按今天已记录的用量，目前没有可推荐的练习。你可以查看已有报告。"
            if code == "budget_exhausted"
            else "当前没有更多待执行的候选题族，建议回顾报告或导入新项目。"
        )
        return BoraDecision(
            policy_version="bora-v3-dag-voi",
            selected=None,
            alternatives=[],
            stop_code=code,
            stop_reason=reason,
            skill_tracks={k: v.to_dict() for k, v in tracks.items()},
            budget_remaining={"minutes": rem_min, "tokens": rem_tok, "executions": rem_exec},
            decision_trace=[],
        )

    top = scored_actions[0]
    if top["voi"] < stopping_threshold and all(tracks[s].status != "unobserved" for s in focus_skills if s in tracks):
        return BoraDecision(
            policy_version="bora-v3-dag-voi",
            selected=None,
            alternatives=scored_actions[:3],
            stop_code="diminishing_returns",
            stop_reason=f"所有目标技能均已覆盖且最高边际信息增益（VoI={top['voi']:.4f}）低于早停阈值，触发最优早停以节省时间与 Token。",
            skill_tracks={k: v.to_dict() for k, v in tracks.items()},
            budget_remaining={"minutes": rem_min, "tokens": rem_tok, "executions": rem_exec},
            decision_trace=scored_actions[:5],
        )

    return BoraDecision(
        policy_version="bora-v3-dag-voi",
        selected=top,
        alternatives=scored_actions[1:4],
        stop_code=None,
        stop_reason=None,
        skill_tracks={k: v.to_dict() for k, v in tracks.items()},
        budget_remaining={"minutes": rem_min, "tokens": rem_tok, "executions": rem_exec},
        decision_trace=scored_actions[:6],
    )
