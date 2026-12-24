"""SQL 诊断离线对照。在仓库根目录运行 uv --directory backend run python ../benchmarks/legacy_eval/proofpilot_sql_diagnosis.py。

输出 JSON。每名模拟学生拥有固定技能和预生成的逐题作答；两种策略只揭示实际选中题的结果。
封存结果是独立随机生成的迁移题标签。该实验能检验算法在两种假设下的行为，无法估计真人准确率。
"""

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from proofpilot.domain.challenges import TASKS
from proofpilot.domain.sql_diagnosis import diagnose_sql, predict_sql, sql_skill_assessment

PRESERVE = "preserve_rows"
COUNT = "count_matches"
TYPES = ((PRESERVE,), (COUNT,), (PRESERVE, COUNT))


def balanced_pool():
    """交错排列同一批正式诊断题，每一轮各出一道单项、单项、综合题。"""
    groups = {q: [] for q in TYPES}
    for task_id, task in TASKS.items():
        if task.get("requires_issue") and task["kind"] == "sql":
            q = tuple(skill for skill in (PRESERVE, COUNT) if skill in task["sql_skills"])
            groups[q].append({"task_id": task_id, "expected_minutes": task["expected_minutes"], "sql_skills": list(q)})
    if any(not group for group in groups.values()):
        raise ValueError("SQL 诊断题库缺少单项题或综合题")
    return [group[i] for i in range(max(map(len, groups.values()))) for group in groups.values() if i < len(group)]


def draw_response(rng, mastery, q, scenario):
    """独立生成一次伯努利响应，第二种情景允许联合任务中的部分补偿。"""
    mastered = sum(mastery[skill] for skill in q)
    if scenario == "conjunctive":
        probability = 0.9 if mastered == len(q) else 0.1
    else:
        # 单项题失误和偶然通过增多；仅掌握一项时综合题仍可能通过。
        probability = 0.15 + 0.65 * mastered / len(q)
    return int(rng.random() < probability)


def draw_mastery(rng):
    """采样两个技能的真实状态，诊断器看不到模拟真值。"""
    return {skill: rng.randrange(2) for skill in (PRESERVE, COUNT)}


def population_rates(rng, count, scenario):
    """独立开发样本上的题型通过率，每名开发学生回答所有三种题型。"""
    totals = Counter()
    for _ in range(count):
        mastery = draw_mastery(rng)
        for q in TYPES:
            totals[q] += draw_response(rng, mastery, q, scenario)
    return {q: (totals[q] + 1) / (count + 2) for q in TYPES}


def take_measurements(pool, outcomes, minutes, adaptive):
    """让两种策略共享候选题和预算上限，只有选中题目的成绩进入记录。"""
    remaining = pool.copy()
    records = []
    spent = 0
    while remaining and spent < minutes:
        if adaptive:
            choice = diagnose_sql(records, remaining, minutes - spent)["next_task_id"]
            if choice is None:
                break
            item = next(task for task in remaining if task["task_id"] == choice)
        else:
            item = next((task for task in remaining if task["expected_minutes"] <= minutes - spent), None)
            if item is None:
                break
        spent += item["expected_minutes"]
        if spent > minutes:
            raise AssertionError("选题超出预算")
        remaining.remove(item)
        task_id = item["task_id"]
        records.append(
            {
                "record_id": task_id,
                "task_id": task_id,
                "basis": "explicit",
                "outcome": "correct" if outcomes[task_id] else "incorrect",
                "sql_skills": item["sql_skills"],
            }
        )
    return records, spent


def prediction_probabilities(records, rates, q):
    """所有模型在同一历史上预测同一个封存结果，按题型分别汇报。"""
    passed = sum(record["outcome"] == "correct" for record in records)
    same_type = [record for record in records if tuple(record["sql_skills"]) == q]
    same_type_passed = sum(record["outcome"] == "correct" for record in same_type)
    return {
        "population_type_rate": rates[q],
        "family_beta": (1 + passed) / (2 + len(records)),
        "type_beta": (1 + same_type_passed) / (2 + len(same_type)),
        "dina": predict_sql(records, list(q)),
    }


def count_status(records, skill):
    """单项计数基线至少要有两次独立单项观察，一致才下结论。"""
    outcomes = [record["outcome"] for record in records if record["sql_skills"] == [skill]]
    if len(outcomes) >= 2 and len(set(outcomes)) == 1:
        return "attained" if outcomes[0] == "correct" else "not_attained"
    return "undetermined"


def record_verdict(counts, status, mastered):
    """保留定向结论数与误判数，弃判进入覆盖率分母。"""
    counts["total"] += 1
    counts[status] += 1
    if status == "attained" and not mastered:
        counts["wrong_attained"] += 1
    elif status == "not_attained" and mastered:
        counts["wrong_not_attained"] += 1


def risk_summary(counts):
    """零分母风险以 null 返回，同时返回原始计数。"""

    def ratio(numerator, denominator):
        return round(numerator / denominator, 5) if denominator else None

    return {
        **{key: counts[key] for key in ("total", "attained", "not_attained", "undetermined", "wrong_attained", "wrong_not_attained")},
        "coverage": ratio(counts["attained"] + counts["not_attained"], counts["total"]),
        "risk_among_attained": ratio(counts["wrong_attained"], counts["attained"]),
        "risk_among_not_attained": ratio(counts["wrong_not_attained"], counts["not_attained"]),
    }


def evaluate(scenario, students, minutes, seed):
    """先在相同固定题序上比较模型，再固定 DINA 比较策略。"""
    rng = random.Random(seed)
    rates = population_rates(random.Random(seed + 1), students, scenario)
    pool = balanced_pool()
    summaries = {}
    for strategy in ("fixed", "direct_first", "adaptive"):
        summaries[strategy] = {"items": 0, "minutes": 0, "squared_errors": {}, "decisions": {}}
    for index in range(students):
        mastery = draw_mastery(rng)
        outcomes = {item["task_id"]: draw_response(rng, mastery, item["sql_skills"], scenario) for item in pool}
        holdout = {q: draw_response(rng, mastery, q, scenario) for q in TYPES}
        first_skill = PRESERVE if index % 2 == 0 else COUNT
        direct_first = sorted(pool, key=lambda item: (len(item["sql_skills"]), item["sql_skills"] != [first_skill]))
        for strategy, stats in summaries.items():
            order = direct_first if strategy == "direct_first" else pool
            records, spent = take_measurements(order, outcomes, minutes, strategy == "adaptive")
            stats["items"] += len(records)
            stats["minutes"] += spent
            for q, outcome in holdout.items():
                estimates = prediction_probabilities(records, rates, q)
                for model, probability in estimates.items():
                    totals = stats["squared_errors"].setdefault(model, Counter())
                    totals["+".join(q)] += (probability - outcome) ** 2
            for result in sql_skill_assessment(records)["skills"]:
                skill = result["skill_id"]
                statuses = {"dina": result["status"], "direct_count": count_status(records, skill)}
                for model, status in statuses.items():
                    by_skill = stats["decisions"].setdefault(model, {})
                    record_verdict(by_skill.setdefault(skill, Counter()), status, mastery[skill])
    return {
        strategy: {
            "mean_items": round(stats["items"] / students, 3),
            "mean_planned_minutes": round(stats["minutes"] / students, 3),
            "holdout_brier_by_type": {
                model: {q: round(total / students, 5) for q, total in errors.items()} for model, errors in stats["squared_errors"].items()
            },
            "diagnosis_against_simulated_mastery": {
                model: {skill: risk_summary(counts) for skill, counts in by_skill.items()} for model, by_skill in stats["decisions"].items()
            },
        }
        for strategy, stats in summaries.items()
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--students", type=int, default=256, help="每个情景的测试学生数，开发组另取等量学生")
    parser.add_argument("--minutes", type=int, default=32, help="每种策略的时间预算上限，单位为计划分钟")
    parser.add_argument("--seed", type=int, default=20261118)
    args = parser.parse_args()
    if args.students < 1 or args.minutes < 0:
        parser.error("学生数必须为正，预算必须非负")
    print(
        json.dumps(
            {
                "scope": "Synthetic responses. Conjunctive data match DINA; partial compensation tests misspecification.",
                "design": "Paired students under equal minute caps. One independent holdout response per student per type.",
                "config": vars(args),
                "scenarios": {
                    name: evaluate(name, args.students, args.minutes, args.seed) for name in ("conjunctive", "partial_compensation")
                },
            },
            indent=2,
        )
    )
