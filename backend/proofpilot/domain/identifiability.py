"""判定一组作答观测是否足以支撑技能结论，并说明不可判定时缺什么。

证据资格由两把锁共同决定：producer 的显式独立复测声明，以及事实层没有阻塞项。任一把不开，
该记录就不进似然——声明不能代替事实，事实也不能代替声明（后者会重开 !36 否决过的推断）。
不产生能力分数、不做跨技能聚合、不读模型的自我评价。

判定用置信集而不是后验均值过线：区间整体落在阈值带某一侧才下结论，跨越阈值带即弃答。
污染观测（看过题、用过提示、有协助）只提供单侧信息，因此直接排除出似然，不做"打折计入"。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import NamedTuple

# 后验区间须整体越过判定阈值；ALPHA 是区间外的后验质量，未用独立样本估计业务误判率。
GATE_LOW = 0.45
GATE_HIGH = 0.55
ALPHA = 0.10
PRIOR = (1.0, 1.0)

# 估算剩余观测数的上限；超过即认为当前条件下给不出结论。
MAX_ESTIMATED_OBSERVATIONS = 40

MEASURED_OUTCOMES = frozenset({"correct", "incorrect"})

# 阻塞事实的固定顺序；assess 与 missing_conditions 都由它派生，避免两处顺序分叉。
REASON_ORDER = (
    "not_measured",
    "practice_only",
    "no_independence_declaration",
    "hinted",
    "assisted",
    "no_snapshot",
    "unverified_issue",
    "previous_exposure",
    "task_repeated",
)
INSUFFICIENT = "insufficient_clean_observations"


class Observation(NamedTuple):
    """一次作答能否作为证据；只有无阻塞事实且结果已测量时才进入似然。"""

    passed: bool | None
    reasons: tuple[str, ...]

    @property
    def admissible(self) -> bool:
        return self.passed is not None and not self.reasons


def assess(
    *,
    outcome: str,
    phase: str | None,
    independence_declared: bool,
    snapshot_complete: bool,
    hint_level: int | None,
    hint_exposed: bool,
    assisted: bool,
    prior_same_task_attempts: int,
    issue_verified: bool = True,
    previously_issued: bool = False,
) -> Observation:
    """判定单次作答能否作为能力证据；任一事实不满足即否决。

    所有事实都是必填参数：缺少字段时调用方必须显式传值，不能由默认值悄悄放行。
    independence_declared 由 producer 经 ``grade()`` / ``attempt_outcome()`` 在提交时快照写入；
    缺声明的旧记录得到 no_independence_declaration，这是"0 条"的可解释原因，不能用今天的题库补写。
    只有复测阶段（phase="retest"）的作答才可能成为证据，训练与迁移属于练习。
    hint_level 只反映本次作答的提示档位；同族提示记录要由 hint_exposed 单独传入。
    snapshot_complete 要求 phase/hint_level 等判定所需事实都来自提交时快照，用当前题库回填的不算。
    """
    blocked = {
        "not_measured": outcome not in MEASURED_OUTCOMES,
        "practice_only": phase != "retest",
        "no_independence_declaration": not independence_declared,
        # 提示档位缺失或类型异常一律按已暴露处理：不知道就不能当成没提示。
        "hinted": type(hint_level) is not int or hint_level != 0 or hint_exposed,
        "assisted": assisted,
        "no_snapshot": not snapshot_complete,
        "unverified_issue": not issue_verified,
        "previous_exposure": previously_issued,
        "task_repeated": prior_same_task_attempts > 0,
    }
    reasons = tuple(reason for reason in REASON_ORDER if blocked[reason])
    passed = None if outcome not in MEASURED_OUTCOMES else outcome == "correct"
    return Observation(passed=passed, reasons=reasons)


def verdict(observations: Iterable[Observation]) -> dict:
    """对被采信观测给出三态判定；不可判定时附剩余干净观测数的下界。

    只返回计数与区间边界，不返回后验均值：逐技能通过概率会被当成能力分数展示。
    """
    usable = [item for item in observations if item.admissible]
    correct = sum(1 for item in usable if item.passed)
    incorrect = len(usable) - correct
    alpha = PRIOR[0] + correct
    beta = PRIOR[1] + incorrect
    # 先舍入再比较，避免出现"区间 [0.55, …] 却仍判不可判定"的自相矛盾输出。
    low = round(_beta_quantile(alpha, beta, ALPHA / 2), 4)
    high = round(_beta_quantile(alpha, beta, 1.0 - ALPHA / 2), 4)
    if low > GATE_HIGH:
        status = "attained"
    elif high < GATE_LOW:
        status = "not_attained"
    else:
        status = "undetermined"
    return {
        "status": status,
        "interval_mass": 1.0 - ALPHA,
        "low": low,
        "high": high,
        "correct_count": correct,
        "incorrect_count": incorrect,
        "evidence_count": len(usable),
        "remaining_clean_observations": _remaining(alpha, beta) if status == "undetermined" else 0,
    }


def missing_conditions(observations: Iterable[Observation]) -> tuple[str, ...]:
    """列出阻塞结论的具体事实；已能下结论时为空。

    已有可用观测但仍不足以判定时，在阻塞事实后补 INSUFFICIENT：只报"缺提示"会让用户以为
    补掉提示就能出结论。
    """
    items = list(observations)
    result = verdict(items)
    if result["status"] != "undetermined":
        return ()
    blocked = {reason for item in items if not item.admissible for reason in item.reasons}
    ordered = [reason for reason in REASON_ORDER if reason in blocked]
    if result["evidence_count"]:
        ordered.append(INSUFFICIENT)
    return tuple(ordered) if ordered else (INSUFFICIENT,)


def next_probe(candidates: Iterable[dict], observations: Iterable[Observation]) -> dict | None:
    """选出下一条干净复测探测；判定已成立或没有干净候选时返回 None。

    candidates 是同一题族的复测题候选，由调用方携带推荐时点事实：task_id、是否已见
    （seen）与该族是否已有提示暴露（hint_exposed）。判定门槛是族级三态：已能下结论就
    不再探测。干净候选＝未见过且族内无提示暴露；作答后是否真的构成证据仍由 assess 判定，
    这里只把推荐时点已知的脏候选排除，避免把预算花在必然无效的作答上。同族多道干净候选
    按调用方给出的顺序取第一道（题库目录序即推荐序）：逐题难度未校准前，期望信息增益
    排序无法实现，透明顺序优于不可复核的打分。
    """
    if verdict(list(observations))["status"] != "undetermined":
        return None
    for candidate in candidates:
        if not candidate.get("seen") and not candidate.get("hint_exposed"):
            return candidate
    return None


def _remaining(alpha: float, beta: float) -> int | None:
    """估计还需多少次干净观测才可能判定，取"全通过"与"全失败"两条路径中较快者。

    这是必要条件而非承诺：混合结果对两个方向都更差，所以任何真实序列都不会更快收敛；
    但候选题数量不足时，这个数在题池里拿不到，调用方不得把它当成可执行计划。
    """
    for step in range(1, MAX_ESTIMATED_OBSERVATIONS + 1):
        for all_passed in (True, False):
            a = alpha + step if all_passed else alpha
            b = beta if all_passed else beta + step
            low = round(_beta_quantile(a, b, ALPHA / 2), 4)
            high = round(_beta_quantile(a, b, 1.0 - ALPHA / 2), 4)
            if low > GATE_HIGH or high < GATE_LOW:
                return step
    return None


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """不完全 Beta 函数的连分式（Numerical Recipes），供 _beta_cdf 调用。"""
    max_iterations, epsilon, floor = 200, 3e-12, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < floor:
        d = floor
    d = 1.0 / d
    result = d
    for m in range(1, max_iterations + 1):
        even = 2 * m
        numerator = m * (b - m) * x / ((qam + even) * (a + even))
        d = 1.0 + numerator * d
        if abs(d) < floor:
            d = floor
        c = 1.0 + numerator / c
        if abs(c) < floor:
            c = floor
        d = 1.0 / d
        result *= d * c
        numerator = -(a + m) * (qab + m) * x / ((a + even) * (qap + even))
        d = 1.0 + numerator * d
        if abs(d) < floor:
            d = floor
        c = 1.0 + numerator / c
        if abs(c) < floor:
            c = floor
        d = 1.0 / d
        delta = d * c
        result *= delta
        if abs(delta - 1.0) < epsilon:
            break
    return result


def _beta_cdf(a: float, b: float, x: float) -> float:
    """Beta(a,b) 在 x 处的累积概率。

    上尾走对称分支 I_x(a,b)=1-I_{1-x}(b,a)，前置因子按 b 归一；写成 a 会把上尾概率算小，
    进而高估"未达标"一侧的分位数。
    """
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_beta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
    front = math.exp(a * math.log(x) + b * math.log1p(-x) - log_beta)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_continued_fraction(a, b, x) / a
    return 1.0 - front * _beta_continued_fraction(b, a, 1.0 - x) / b


def _beta_quantile(a: float, b: float, probability: float) -> float:
    """二分求 Beta(a,b) 的分位数；参数较小时仍稳定。"""
    low, high = 0.0, 1.0
    for _ in range(80):
        middle = (low + high) / 2.0
        if _beta_cdf(a, b, middle) < probability:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0
