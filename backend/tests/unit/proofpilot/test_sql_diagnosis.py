"""双技能推断与预算选题，使用手算和逐路径展开作为独立参照。"""

from itertools import permutations, product

import pytest

from proofpilot.domain.sql_diagnosis import diagnose_sql, predict_sql, sql_skill_assessment

A = "preserve_rows"
B = "count_matches"


def record(record_id, skills, passed=True, **overrides):
    return {"record_id": record_id, "basis": "explicit", "outcome": "correct" if passed else "incorrect", "sql_skills": skills, **overrides}


def candidate(task_id, skills, cost=1):
    return {"task_id": task_id, "sql_skills": skills, "expected_minutes": cost}


@pytest.mark.parametrize(("a_correct", "next_skill"), [(True, B), (False, A)])
def test_equal_scores_have_different_predictions_and_probes(a_correct, next_skill):
    observations = [record("a", [A], a_correct), record("b", [B], not a_correct)]
    assert predict_sql(observations, [A]) == pytest.approx(0.82 if a_correct else 0.18)
    assert predict_sql(observations, [B]) == pytest.approx(0.18 if a_correct else 0.82)
    assert predict_sql(observations, [A, B]) == pytest.approx(0.172)
    pool = [candidate("composite", [A, B]), candidate(A, [A]), candidate(B, [B])]
    report = sql_skill_assessment(observations)
    decision = diagnose_sql(observations, pool, 1)
    assert decision["skills"] == report["skills"]
    assert decision["target_skill_id"] == next_skill
    assert decision["next_task_id"] == next_skill
    assert all(skill["status"] == "undetermined" for skill in report["skills"])


def test_only_clean_versioned_direct_evidence_can_establish_a_direction():
    eligible = [record("a1", [A]), record("a2", [A]), record("b1", [B], False), record("b2", [B], False)]
    blocked = [
        record("training", [A], False, basis=None),
        record("runner_error", [B], outcome="not_evaluated"),
        record("old", None),
        record("malformed", [B, {}]),
        eligible[0],
    ]
    a, b = sql_skill_assessment(eligible + blocked)["skills"]
    assert (a["status"], b["status"]) == ("attained", "not_attained")
    assert a["direct_record_ids"] == a["record_ids"] == ["a1", "a2"]
    assert b["direct_record_ids"] == b["record_ids"] == ["b1", "b2"]
    assert diagnose_sql(eligible, [candidate("unused", [A])], 10)["stop_reason"] == "skills_resolved"
    assert predict_sql(eligible + blocked, [A]) == predict_sql(eligible, [A])


def test_joint_success_and_hidden_test_cases_do_not_count_as_independent_direct_probes():
    joint = [record(str(i), [A, B], sql_observations={A: "matched", B: "matched"}) for i in range(4)]
    assert all(item["status"] == "undetermined" and not item["direct_record_ids"] for item in sql_skill_assessment(joint)["skills"])
    observed_once = [record("combined", [A, B], False, sql_observations={A: "mismatched", B: "unobserved"})]
    assert predict_sql(observed_once, [B]) == predict_sql([record("combined", [A, B], False)], [B])
    # 次序故意反过来，确保验证的是已观察到的缺行。
    pool = [candidate("b", [B]), candidate("b2", [B]), candidate("a", [A]), candidate("a2", [A])]
    assert diagnose_sql(observed_once, pool, 2)["next_task_id"] == "a"


def test_unaffordable_now_and_unattainable_in_pool_are_different_reasons():
    costly = [candidate("a1", [A], 5), candidate("a2", [A], 5)]
    assert diagnose_sql([], costly, 5)["stop_reason"] == "insufficient_budget"
    assert diagnose_sql([], costly[:1], 90)["stop_reason"] == "unreachable"
    assert diagnose_sql([], [], 90)["stop_reason"] == "no_clean_probe"
    assert diagnose_sql([], costly, 10)["next_task_id"] == "a1"


def test_reachability_matches_exhaustive_paths_including_first_probe():
    # 使用条件独立似然逐条相乘，穷举所有可发放顺序、作答结果和中途停止。
    pool = [candidate("a", [A], 2), candidate("b", [B]), candidate("ab", [A, B], 2)]
    cases = [[], [record("ha", [A])], [record("hb", [B], False)], [record("ha", [A]), record("hab", [A, B], False)]]
    for history, budget in product(cases, range(6)):
        reachable = {skill: set() for skill in (A, B)}
        for length in range(1, len(pool) + 1):
            for path in permutations(pool, length):
                if sum(item["expected_minutes"] for item in path) > budget:
                    continue
                for answers in product((False, True), repeat=length):
                    records = history + [
                        record(item["task_id"], item["sql_skills"], answer) for item, answer in zip(path, answers, strict=True)
                    ]
                    for skill in (A, B):
                        if independent_oracle(records, skill):
                            reachable[skill].add(path[0]["task_id"])
        decision = diagnose_sql(history, pool, budget)
        if any(reachable.values()):
            assert decision["next_task_id"] in reachable[decision["target_skill_id"]]
        else:
            assert decision["next_task_id"] is None


def independent_oracle(records, skill):
    """直接对四状态乘条件似然作为独立 oracle，不使用产品的压缩后验或角点。"""
    if sum(item["sql_skills"] == [skill] for item in records) < 2:
        return False
    weights = []
    for a, b in product((False, True), repeat=2):
        state = {A: a, B: b}
        weight = 0.25
        for item in records:
            ideal = all(state[required] for required in item["sql_skills"])
            weight *= 0.9 if ideal == (item["outcome"] == "correct") else 0.1
        weights.append((state[skill], weight))
    probability = sum(weight for has_skill, weight in weights if has_skill) / sum(weight for _, weight in weights)
    return probability >= 0.95 or probability <= 0.05


def _sql_tasks():
    from proofpilot.domain.challenges import TASKS

    return [
        {"task_id": key, "sql_skills": task["sql_skills"]}
        for key, task in TASKS.items()
        if task.get("requires_issue")
    ]


def test_sql_pool_q_matrix_is_structurally_sufficient():
    """当前六道 SQL 诊断题的 Q 矩阵满足 Gu-Xu 结构条件，作为题库变更门禁。"""
    from proofpilot.domain.sql_diagnosis import q_matrix_report

    report = q_matrix_report(_sql_tasks())
    assert report["complete"], report["conclusion"]
    assert not report["indistinguishable_groups"]
    assert not report["missing_single_probes"]
    assert not report["removable_conflicts"]
    assert "两两不同" in report["conclusion"]


def test_removing_all_single_skill_probes_hides_a_and_b_apart():
    """移除全部单项题后，仅 A 与仅 B 混同，程序须指出缺单项探测。"""
    from proofpilot.domain.sql_diagnosis import q_matrix_report

    tasks = [item for item in _sql_tasks() if len(item["sql_skills"]) == 2]
    report = q_matrix_report(tasks)
    assert not report["complete"]
    groups = {frozenset(group) for group in report["indistinguishable_groups"]}
    assert frozenset({"10", "01"}) in groups or frozenset({"00", "10", "01"}) in groups
    assert report["missing_single_probes"] == ["保留无匹配行", "统计有效匹配数"]


def test_removing_one_b_single_probe_merges_double_deficit_with_b_only():
    """移除一道 B 单项后，双缺与仅 B 混同；其余状态仍可区分。"""
    from proofpilot.domain.sql_diagnosis import q_matrix_report

    tasks = [item for item in _sql_tasks() if not item["sql_skills"] == ["count_matches"]]
    report = q_matrix_report(tasks)
    assert not report["complete"], report["conclusion"]
    assert frozenset({"00", "01"}) in [frozenset(g) for g in report["indistinguishable_groups"]]
    assert "统计有效匹配数" in report["missing_single_probes"]
