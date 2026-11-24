"""SQL 双技能试点。固定参数只用于推断与选题，等待独立样本校准。"""

from itertools import accumulate, product
from math import log2

from proofpilot.domain.identifiability import MEASURED_OUTCOMES

MODEL_VERSION = "sql-dina-pilot-v1"
SKILLS = {"preserve_rows": "保留无匹配行", "count_matches": "统计有效匹配数"}
_MASK = {"preserve_rows": 1, "count_matches": 2}
_SLIP = _GUESS = 0.1
_ODDS_RATIO = (1 - _SLIP) / _GUESS
_MIN_DIRECT = 2


def sql_skill_assessment(observations: list[dict]) -> dict:
    """把一次独立提交作为一次观测，输出可追溯的单项判断。"""
    _, _, skills, _ = _assessment(observations)
    return {"model_version": MODEL_VERSION, "skills": skills}


def predict_sql(observations: list[dict], sql_skills: list[str]) -> float:
    """预测指定 Q 行独立新题的通过概率，供留出评估使用。"""
    mask = _task_mask(sql_skills)
    if not mask:
        raise ValueError("预测需要一个已知的 SQL 子技能组合")
    balances, _, _, _ = _assessment(observations)
    return _GUESS + (1 - _SLIP - _GUESS) * _marginal(_weights(balances), mask)


def diagnose_sql(
    observations: list[dict], candidates: list[dict], remaining_minutes: int, *, remaining_executions: int | None = None
) -> dict:
    """从未曝光的干净候选中选择可在预算内支持单项结论的探测题。"""
    balances, direct, skills, recent_mismatches = _assessment(observations)
    result = {
        "model_version": MODEL_VERSION,
        "skills": skills,
        "target_skill_id": None,
        "next_task_id": None,
        "stop_reason": None,
    }
    weights = _weights(balances)
    targets = [skill for skill in skills if skill["status"] == "undetermined"]
    # 优先核验最近的实际错误；没有执行错因时，先看独立作答中表现较弱的技能。
    targets.sort(key=lambda skill: (skill["skill_id"] not in recent_mismatches, _marginal(weights, _MASK[skill["skill_id"]])))
    pool = []
    seen_ids = set()
    for item in candidates:
        mask = _task_mask(item.get("sql_skills"))
        task_id = item["task_id"]
        if mask and task_id not in seen_ids:
            pool.append((task_id, mask, item["expected_minutes"]))
            seen_ids.add(task_id)

    if not targets:
        return {**result, "stop_reason": "skills_resolved", "reason": "两项 SQL 操作均已有独立判定，可回顾明细。"}
    if not pool:
        return {**result, "stop_reason": "no_clean_probe", "reason": "当前没有可用于 SQL 子技能判定的新题。"}

    total_cost = sum(cost for _, _, cost in pool)
    execution_limit = len(pool) if remaining_executions is None else remaining_executions
    reachable_without_budget = False
    for skill in targets:
        target = _MASK[skill["skill_id"]]
        direct_count = direct[target - 1]
        best_index = None
        best_gain = -1.0
        for index, (_, mask, cost) in enumerate(pool):
            if cost > remaining_minutes:
                continue
            gain = _information_gain(weights, mask, target) / max(1, cost)
            if gain > best_gain and _can_reach(balances, direct_count, target, pool, remaining_minutes, execution_limit, required=index):
                best_index, best_gain = index, gain
        if best_index is not None:
            return {
                **result,
                "target_skill_id": skill["skill_id"],
                "next_task_id": pool[best_index][0],
                "reason": f"优先核验「{skill['label']}」；此题在可达候选中每分钟预计减少的判断不确定性最多。",
            }
        if (remaining_minutes < total_cost or execution_limit < len(pool)) and not reachable_without_budget:
            reachable_without_budget = _can_reach(balances, direct_count, target, pool, total_cost, len(pool))

    if reachable_without_budget:
        reason = "剩余独立题可以支持进一步判定，但今天的时间或隔离执行额度不足。"
        return {**result, "stop_reason": "insufficient_budget", "reason": reason}
    return {**result, "stop_reason": "unreachable", "reason": "按试点规则，即使完成剩余独立题，本轮也无法为未决技能形成判定。"}


def _assessment(observations):
    """统计三类题各自的正负净次数；执行错因只指导选题，不重复更新后验。"""
    balances = [0, 0, 0]
    direct = [0, 0]
    evidence_ids = {}
    direct_ids = {skill: [] for skill in SKILLS}
    recent_mismatches = set()
    for observation in observations:
        outcome = observation.get("sql_measurement", observation.get("outcome"))
        if observation.get("basis") != "explicit" or outcome not in MEASURED_OUTCOMES:
            continue
        mask = _task_mask(observation.get("sql_skills"))
        record_id = observation["record_id"]
        if not mask or record_id in evidence_ids:
            continue
        evidence_ids[record_id] = mask
        balances[mask - 1] += 1 if outcome == "correct" else -1
        if mask in (1, 2):
            direct[mask - 1] += 1
            skill = "preserve_rows" if mask == 1 else "count_matches"
            direct_ids[skill].append(record_id)
        observed = observation.get("sql_observations") or {}
        for skill, value in observed.items():
            if skill in SKILLS and value == "mismatched":
                recent_mismatches.add(skill)
            elif value == "matched":
                recent_mismatches.discard(skill)

    weights = _weights(balances)
    skills = []
    for skill, label in SKILLS.items():
        count = len(direct_ids[skill])
        status = _status(_marginal(weights, _MASK[skill]), count)
        if count < _MIN_DIRECT:
            reason = f"已有 {count} 道可采信的单项复测，试点判定至少需要 {_MIN_DIRECT} 道。"
        elif status == "undetermined":
            reason = "已有单项复测，当前观察仍不足以支持一个方向的判断。"
        else:
            direction = "达标" if status == "attained" else "未达标"
            reason = f"已有 {count} 道单项复测，结合独立作答，试点规则判定此项{direction}。"
        skills.append(
            {
                "skill_id": skill,
                "label": label,
                "status": status,
                "record_ids": list(evidence_ids) if 3 in evidence_ids.values() else list(direct_ids[skill]),
                "direct_record_ids": direct_ids[skill],
                "reason": reason,
            }
        )
    return tuple(balances), direct, skills, recent_mismatches


def _task_mask(skills):
    """只接受本版本完整已知的 Q 行；旧记录缺失的标注不能由当前题库补写。"""
    if not isinstance(skills, (list, tuple)) or any(not isinstance(skill, str) or skill not in _MASK for skill in skills):
        return 0
    return sum(_MASK[skill] for skill in set(skills))


def _weights(balances):
    """等先验、对称失误/偶然通过率下，以对数似然比精确表示四种状态。"""
    a, b, joint = balances
    powers = (0, a, b, a + b + joint)
    maximum = max(powers)
    scaled = [_ODDS_RATIO ** (power - maximum) for power in powers]
    total = sum(scaled)
    return tuple(weight / total for weight in scaled)


def _marginal(weights, mask):
    """求具有指定全部技能的状态后验概率。"""
    return sum(weight for state, weight in enumerate(weights) if state & mask == mask)


def _status(probability, direct_count):
    """在最低独立单项证据数和试点后验门槛同时满足时给出方向。"""
    if direct_count >= _MIN_DIRECT:
        if probability >= 0.95:
            return "attained"
        if probability <= 0.05:
            return "not_attained"
    return "undetermined"


def _can_reach(balances, direct_count, target, pool, budget, execution_limit, required=None):
    """固定首先发放的候选后，枚举三种 Q 行可负担的题数与极端结果。"""
    base_counts = [0, 0, 0]
    costs = [[], [], []]
    for index, (_, mask, cost) in enumerate(pool):
        if index == required:
            base_counts[mask - 1] = 1
            budget -= cost
        else:
            costs[mask - 1].append(cost)
    # 同一 Q 行共用参数，取 k 道只需核对最便宜的 k 道。题目次序不改变后验。
    choices = []
    for base, values in zip(base_counts, costs, strict=True):
        prefix = accumulate(sorted(values), initial=0)
        choices.append([(base + k, total) for k, total in enumerate(prefix) if total <= budget])
    for selection in product(*choices):
        if sum(cost for _, cost in selection) > budget:
            continue
        counts = [n for n, _ in selection]
        if sum(counts) > execution_limit:
            continue
        new_direct = direct_count + counts[target - 1]
        if new_direct < _MIN_DIRECT:
            continue
        # 固定其它两维时，边际后验是单个似然比的分式线性函数，极值必在端点。
        # 因此各题型分别全对或全错的至多八个角点足以严格检查任一可达方向。
        endpoints = [(balance + n, balance - n) if n else (balance,) for balance, n in zip(balances, counts, strict=True)]
        for possible in product(*endpoints):
            if _status(_marginal(_weights(possible), target), new_direct) != "undetermined":
                return True
    return False


def _information_gain(weights, mask, target):
    """计算候选题对目标技能的互信息 H(作答) − H(作答 | 技能)。"""
    passed = _GUESS + (1 - _SLIP - _GUESS) * _marginal(weights, mask)
    gain = _entropy(passed)
    for has_skill in (False, True):
        group = [(state, weight) for state, weight in enumerate(weights) if bool(state & target) == has_skill]
        mass = sum(weight for _, weight in group)
        if mass:
            ideal = sum(weight for state, weight in group if state & mask == mask) / mass
            gain -= mass * _entropy(_GUESS + (1 - _SLIP - _GUESS) * ideal)
    return max(0.0, gain)


def _entropy(p):
    """二项观测的香农熵，单位为比特。"""
    return -p * log2(p) - (1 - p) * log2(1 - p)


def q_matrix_report(tasks: list[dict]) -> dict:
    """按 Gu 与 Xu 的 DINA 题库结构条件核对 SQL 题族，题库变更时的自动门禁。

    输入是带 ``sql_skills`` 的题目列表。四种潜在状态（双缺、仅 A、仅 B、双全）的
    理想作答向量两两不同时结构充分；否则列出混同状态与缺失的单项探测，并核对
    移除任一单题后是否仍可区分（最小冗余）。
    """
    states = ["00", "10", "01", "11"]
    labels = {"00": "双缺", "10": "仅 A（保留无匹配行）", "01": "仅 B（统计有效匹配数）", "11": "双全"}
    rows = []
    for item in tasks:
        mask = _task_mask(item.get("sql_skills"))
        if not mask:
            continue
        rows.append((item.get("task_id", ""), mask))
    ideals = {}
    for state in states:
        owned = int(state[0]) * _MASK["preserve_rows"] | int(state[1]) * _MASK["count_matches"]
        ideals[state] = tuple(1 if owned & mask == mask else 0 for _, mask in rows)
    groups = {}
    for state, ideal in ideals.items():
        groups.setdefault(ideal, []).append(state)
    conflicts = [group for group in groups.values() if len(group) > 1]
    singles = {skill for skill in SKILLS if any(mask == _MASK[skill] for _, mask in rows)}
    missing_singles = [SKILLS[skill] for skill in SKILLS if skill not in singles]
    removable_conflicts = []
    for index in range(len(rows)):
        reduced = [row for position, row in enumerate(rows) if position != index]
        reduced_ideals = {}
        for state in states:
            owned = int(state[0]) * _MASK["preserve_rows"] | int(state[1]) * _MASK["count_matches"]
            reduced_ideals[state] = tuple(1 if owned & mask == mask else 0 for _, mask in reduced)
        reduced_groups = {}
        for state, ideal in reduced_ideals.items():
            reduced_groups.setdefault(ideal, []).append(state)
        mixed = [group for group in reduced_groups.values() if len(group) > 1]
        for group in mixed:
            removable_conflicts.append((rows[index][0], group))
    complete = not conflicts
    if complete:
        conclusion = "四种状态的理想作答向量两两不同，当前题池结构上可区分全部状态。"
    else:
        mixed_desc = "；".join("与".join(labels[state] for state in group) for group in conflicts)
        missing_desc = "、".join(missing_singles) if missing_singles else "无"
        conclusion = f"以下状态理想作答相同，无法区分：{mixed_desc}。缺少的单项探测题：{missing_desc}。"
    if removable_conflicts:
        removable_desc = "；".join(
            f"移除{task_id}后{'与'.join(labels[state] for state in group)}混同" for task_id, group in removable_conflicts
        )
        conclusion += f"最小性核对：{removable_desc}。"
    else:
        conclusion += "最小性核对：移除任一单题后四种状态仍两两可区分，无冗余依赖。"
    return {
        "complete": complete,
        "items": [task_id for task_id, _ in rows],
        "ideal_responses": ideals,
        "indistinguishable_groups": conflicts,
        "missing_single_probes": missing_singles,
        "removable_conflicts": [task_id for task_id, _ in removable_conflicts],
        "conclusion": conclusion,
    }
