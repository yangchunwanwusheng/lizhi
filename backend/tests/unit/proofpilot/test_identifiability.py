"""可辨识性判定的纯逻辑负例：被污染或未测量的作答不得成为能力证据。"""

import math

import pytest

from proofpilot.domain.identifiability import (
    GATE_HIGH,
    GATE_LOW,
    INSUFFICIENT,
    _beta_cdf,
    assess,
    missing_conditions,
    next_probe,
    verdict,
)
from proofpilot.domain.portfolio import attempt_observations, group_family_observations, project_portfolio


def clean(passed=True, **overrides):
    """建立一次声明与事实都满足的复测作答，仅覆盖需要的字段。"""
    facts = {
        "outcome": "correct" if passed else "incorrect",
        "phase": "retest",
        "independence_declared": True,
        "snapshot_complete": True,
        "hint_level": 0,
        "hint_exposed": False,
        "assisted": False,
        "prior_same_task_attempts": 0,
    }
    facts.update(overrides)
    return assess(**facts)


def test_clean_retest_without_hint_is_evidence():
    observation = clean(passed=True)
    assert observation.admissible
    assert observation.passed is True
    assert observation.reasons == ()


@pytest.mark.parametrize("hint_level", [1, 2, 3])
def test_hinted_attempt_is_not_evidence(hint_level):
    observation = clean(hint_level=hint_level)
    assert not observation.admissible
    assert observation.reasons == ("hinted",)


def test_family_hint_exposure_blocks_evidence_even_at_zero_hint_level():
    # 本次未用提示（hint_level=0），但同族提示记录已经暴露过解法。
    observation = clean(hint_exposed=True)
    assert not observation.admissible
    assert observation.reasons == ("hinted",)


def test_assisted_attempt_is_not_evidence():
    observation = clean(assisted=True)
    assert not observation.admissible
    assert observation.reasons == ("assisted",)


def test_without_producer_declaration_there_is_no_evidence():
    # 当前没有 producer 声明独立复测；这一项就是报告里"0 条"的可解释原因。
    observation = clean(independence_declared=False)
    assert not observation.admissible
    assert observation.reasons == ("no_independence_declaration",)


@pytest.mark.parametrize("phase", ["training", "transfer", None])
def test_practice_phase_is_never_evidence(phase):
    observation = clean(phase=phase)
    assert not observation.admissible
    assert observation.reasons == ("practice_only",)


def test_metadata_filled_from_current_catalog_is_not_evidence():
    # 用当前题库回填 phase/hint_level 的旧记录，等于按今天的题目猜当时的独立性，必须否决。
    observation = clean(snapshot_complete=False)
    assert not observation.admissible
    assert observation.reasons == ("no_snapshot",)


def test_repeated_task_blocks_evidence():
    observation = clean(prior_same_task_attempts=1)
    assert not observation.admissible
    assert observation.reasons == ("task_repeated",)


@pytest.mark.parametrize("outcome", ["system_error", "not_evaluated", "invalid_submission", "unknown"])
def test_unmeasured_outcome_never_contributes_a_failure(outcome):
    observation = clean(outcome=outcome)
    assert not observation.admissible
    assert observation.passed is None
    assert observation.reasons == ("not_measured",)
    # 系统故障既不能证明会，也不能证明不会：证据数为 0，且不得给出未达标结论。
    result = verdict([observation])
    assert result["evidence_count"] == 0
    assert result["status"] == "undetermined"


def test_blockers_follow_fixed_order():
    observation = clean(phase="training", hint_level=1, assisted=True, snapshot_complete=False)
    assert observation.reasons == ("practice_only", "hinted", "assisted", "no_snapshot")
    # missing_conditions 与 assess 共用同一顺序表，不得分叉。
    assert missing_conditions([observation]) == observation.reasons


def test_interval_crossing_gate_refuses_conclusion():
    # 唯一的干净观测是通过，原始通过率 100%，但区间仍覆盖阈值带，必须弃答。
    result = verdict([clean()])
    assert result["correct_count"] == 1
    assert result["status"] == "undetermined"
    assert result["low"] < GATE_HIGH < result["high"]


def test_all_blocked_reports_reasons_not_deficiency():
    observations = [clean(hint_level=1), clean(assisted=True)]
    result = verdict(observations)
    assert result["evidence_count"] == 0
    assert result["status"] == "undetermined"
    assert missing_conditions(observations) == ("hinted", "assisted")


def test_attained_needs_interval_above_gate():
    observations = [clean() for _ in range(5)]
    result = verdict(observations)
    assert result["status"] == "attained"
    assert result["low"] > GATE_HIGH
    assert missing_conditions(observations) == ()


def test_failures_lead_to_not_attained_only_after_enough_evidence():
    assert verdict([clean(passed=False)])["status"] == "undetermined"
    result = verdict([clean(passed=False) for _ in range(5)])
    assert result["status"] == "not_attained"
    assert result["high"] < GATE_LOW


def test_practice_never_changes_verdict():
    practice = [clean(phase="training") for _ in range(10)]
    assert verdict(practice)["evidence_count"] == 0
    mixed = [clean() for _ in range(5)] + practice
    assert verdict(mixed)["status"] == verdict([clean() for _ in range(5)])["status"]


def test_mixed_evidence_reports_blocker_and_shortfall():
    # 只报"缺提示"会让用户以为补掉提示就能出结论，因此还要说明证据本身不够。
    observations = [clean(), clean(hint_level=1)]
    assert missing_conditions(observations) == ("hinted", INSUFFICIENT)


def test_insufficient_clean_evidence_is_its_own_reason():
    observation = clean()
    assert missing_conditions([observation]) == (INSUFFICIENT,)
    assert 1 <= verdict([observation])["remaining_clean_observations"] <= 10


def probe_candidate(**overrides):
    """建立一条复测候选，仅覆盖需要的推荐时点事实。"""
    facts = {"task_id": "python-retest", "seen": False, "hint_exposed": False}
    facts.update(overrides)
    return facts


def test_next_probe_returns_clean_candidate_before_conclusion():
    probe = next_probe([probe_candidate()], [clean()])
    assert probe is not None
    assert probe["task_id"] == "python-retest"


def test_next_probe_stops_once_conclusion_reached():
    observations = [clean() for _ in range(5)]
    assert verdict(observations)["status"] == "attained"
    assert next_probe([probe_candidate()], observations) is None


def test_next_probe_skips_seen_or_hint_exposed_candidates():
    # 已见题与已暴露提示的族做复测必然不计入证据，不把预算花在必然无效的作答上。
    assert next_probe([probe_candidate(seen=True)], []) is None
    assert next_probe([probe_candidate(hint_exposed=True)], []) is None
    assert next_probe([], []) is None


def test_next_probe_is_deterministic_and_keeps_input_order_for_ties():
    candidates = [probe_candidate(task_id="a"), probe_candidate(task_id="b")]
    assert next_probe(candidates, [])["task_id"] == "a"
    assert next_probe(candidates, []) == next_probe(candidates, [])


def test_beta_cdf_matches_closed_form():
    # 整数参数下 Beta CDF 有闭式：I_x(a,b)=Σ C(n,k)x^k(1-x)^(n-k)，n=a+b-1。
    # 上尾分支曾把前置因子除成 a 而非 b，使"未达标"分位数被高估、该结论被吞掉。
    for a, b in [(1, 6), (2, 3), (6, 1), (4, 4)]:
        n = a + b - 1
        for x in (0.2, 0.45, 0.55, 0.8):
            expected = sum(math.comb(n, k) * x**k * (1 - x) ** (n - k) for k in range(a, n + 1))
            assert _beta_cdf(a, b, x) == pytest.approx(expected, abs=1e-10)


def test_unknown_hint_level_is_treated_as_exposed():
    # 提示档位缺失或类型异常时不能当成"没提示"。
    for value in (None, "0", True):
        observation = clean(hint_level=value)
        assert observation.reasons == ("hinted",)


def test_assess_refuses_partial_facts():
    # 8 项事实缺任何一项都必须报错，不能靠默认值静默放行。
    facts = {
        "outcome": "correct",
        "phase": "retest",
        "independence_declared": True,
        "snapshot_complete": True,
        "hint_level": 0,
        "hint_exposed": False,
        "assisted": False,
        "prior_same_task_attempts": 0,
    }
    for missing in facts:
        partial = {key: value for key, value in facts.items() if key != missing}
        with pytest.raises(TypeError):
            assess(**partial)


def attempt_record(record_id, task_id="python-retest", **data):
    """建立一条最小作答记录，用于验证投影层的证据资格。"""
    return {
        "id": record_id,
        "kind": "attempt",
        "created_at": f"2026-11-11T10:0{record_id}:00+00:00",
        "data": {"task_id": task_id, "assisted": False, **data},
    }


def hint_record(record_id, task_id="python-boundary"):
    """建立一条提示记录；同族提示会污染该族的后续复测。"""
    return {
        "id": record_id,
        "kind": "hint",
        "created_at": f"2026-11-11T09:0{record_id}:00+00:00",
        "data": {"task_id": task_id},
    }


# 提交时未写入独立声明的快照（旧 producer 或旧记录）：题族元数据齐全，但没有显式声明。
CURRENT_SNAPSHOT = {
    "family_id": "sequence-initialization",
    "split": "transfer",
    "grade_version": "proofpilot-challenges-v1",
    "phase": "retest",
    "hint_level": 0,
}
# 当前 producer 写入的形状：复测题在提交时快照里显式声明独立复测。
DECLARED = {**CURRENT_SNAPSHOT, "split": "retest", "independent_retest": True}


def test_projection_reports_missing_declaration_for_current_producer():
    # 真实记录的事实全部干净，但 producer 没有显式声明独立复测，因此不得计入证据。
    record = attempt_record(1, passed=True, assisted=False, **CURRENT_SNAPSHOT)
    observation = attempt_observations([record])[0]
    assert observation["basis"] is None
    assert observation["evidence_blockers"] == ["no_independence_declaration"]


def test_projection_accepts_record_that_satisfies_both_locks():
    record = attempt_record(1, passed=True, assisted=False, **DECLARED)
    observation = attempt_observations([record])[0]
    assert observation["basis"] == "explicit"
    assert observation["evidence_blockers"] == []


def test_projection_requires_snapshot_for_phase_and_hint_level():
    # family_id/split/grade_version 齐全，但 phase 与 hint_level 缺失，仍不算快照完整。
    partial = {key: value for key, value in DECLARED.items() if key not in {"phase", "hint_level"}}
    observation = attempt_observations([attempt_record(1, passed=True, assisted=False, **partial)])[0]
    assert "no_snapshot" in observation["evidence_blockers"]


def test_projection_does_not_treat_flag_alone_as_a_declaration():
    # 只有 independent_retest=True 而 split 仍是 transfer，不构成契约声明的独立复测。
    record = attempt_record(1, passed=True, assisted=False, **{**CURRENT_SNAPSHOT, "independent_retest": True})
    observation = attempt_observations([record])[0]
    assert observation["basis"] is None
    assert observation["evidence_blockers"] == ["no_independence_declaration"]


def test_projection_marks_hinted_retest_blocked():
    observation = attempt_observations([hint_record(1), attempt_record(2, passed=True, **DECLARED)])[0]
    assert observation["evidence_blockers"] == ["hinted"]


def test_declared_but_hinted_record_is_not_counted_as_independent():
    # 声明成立也不能绕过事实层：分区与报告统计只认 evidence.admissible。
    records = [hint_record(0), attempt_record(1, passed=True, **DECLARED)]
    observation = attempt_observations(records)[0]
    assert observation["basis"] is None
    assert project_portfolio(records)["skills"][0]["independent_retests"] == 0


def test_declared_but_repeated_task_is_not_counted_as_independent():
    # 同题第二次作答即使带完整声明，也不得再进独立复测统计。
    records = [attempt_record(1, passed=True, **DECLARED), attempt_record(2, passed=True, **DECLARED)]
    second = attempt_observations(records)[1]
    assert second["basis"] is None
    assert project_portfolio(records)["skills"][0]["independent_retests"] == 1


def test_projection_ignores_hint_added_after_the_attempt():
    # 时间上更晚的提示不能倒过来污染已经完成的作答；前提是调用方按发生顺序传入。
    observation = attempt_observations([attempt_record(1, passed=True, **DECLARED), hint_record(2)])[0]
    assert observation["evidence_blockers"] == []


def test_projection_marks_repeated_task_blocked():
    records = [attempt_record(1, passed=True, **DECLARED), attempt_record(2, passed=True, **DECLARED)]
    second = attempt_observations(records)[1]
    assert second["evidence_blockers"] == ["task_repeated"]


def family_projection(records):
    """按报告同口径投影题族分区。"""
    return group_family_observations(attempt_observations(records))


def test_family_verdict_counts_only_admissible_retest_observations():
    # 干净复测进入判定，但证据量不足以区分阈值带：三态必须弃答并说明还缺什么。
    family = family_projection([attempt_record(1, passed=True, **DECLARED)])[0]
    assert family["verdict"]["status"] == "undetermined"
    assert family["verdict"]["evidence_count"] == 1
    assert family["verdict"]["correct_count"] == 1
    assert family["verdict"]["low"] < 0.45 < 0.55 < family["verdict"]["high"]
    assert family["missing_conditions"] == (INSUFFICIENT,)
    # remaining_clean_observations 不进投影：它是必要条件不是承诺。
    assert "remaining_clean_observations" not in family["verdict"]


def test_family_verdict_lists_blockers_for_contaminated_retest():
    family = family_projection([hint_record(0), attempt_record(1, passed=True, **DECLARED)])[0]
    assert family["verdict"]["evidence_count"] == 0
    assert family["missing_conditions"] == ("hinted",)


def test_family_verdict_excludes_training_phase_noise():
    # 训练作答只贡献 practice_only，把它列进判定条件会误导为"补掉练习就能判定"。
    records = [
        attempt_record(
            0, "python-boundary", passed=True, phase="training", split="train", family_id="sequence-initialization", hint_level=0
        ),
        attempt_record(1, passed=True, **DECLARED),
    ]
    family = family_projection(records)[0]
    assert family["missing_conditions"] == (INSUFFICIENT,)
    assert "practice_only" not in family["missing_conditions"]


def test_family_without_retest_attempts_has_no_missing_conditions():
    # 尚未复测与"复测被阻塞"是两种事实：前者由空分区表达，条件列表为空。
    records = [
        attempt_record(
            0, "python-boundary", passed=True, phase="training", split="train", family_id="sequence-initialization", hint_level=0
        )
    ]
    family = family_projection(records)[0]
    assert family["verdict"]["evidence_count"] == 0
    assert family["verdict"]["status"] == "undetermined"
    assert family["missing_conditions"] == ()


def test_five_clean_retest_passes_reach_attained():
    # 每族 5 道复测题的题池契约：5 条干净通过使区间整体越过阈值带，判定可达。
    records = [
        attempt_record(index, f"python-retest-{index}", passed=True, assisted=False, **DECLARED)
        if index > 1
        else attempt_record(index, "python-retest", passed=True, assisted=False, **DECLARED)
        for index in range(1, 6)
    ]
    family = family_projection(records)[0]
    assert family["verdict"]["status"] == "attained"
    assert family["verdict"]["evidence_count"] == 5
    assert family["verdict"]["low"] > 0.55
    assert family["missing_conditions"] == ()


def test_five_clean_retest_failures_reach_not_attained():
    # 与达标对称：5 条干净未通过使区间整体低于阈值带，"未达标"同样可达。
    records = [
        attempt_record(index, f"python-retest-{index}", passed=False, assisted=False, **DECLARED)
        if index > 1
        else attempt_record(index, "python-retest", passed=False, assisted=False, **DECLARED)
        for index in range(1, 6)
    ]
    family = family_projection(records)[0]
    assert family["verdict"]["status"] == "not_attained"
    assert family["verdict"]["high"] < 0.45
    assert family["missing_conditions"] == ()


def test_mixed_clean_results_stay_undetermined_with_shortfall():
    # 3 通过 2 失败：证据量已够但区间仍跨阈值带，如实弃答并说明证据不足。
    records = [
        attempt_record(index, f"python-retest-{index}", passed=index <= 3, assisted=False, **DECLARED)
        if index > 1
        else attempt_record(index, "python-retest", passed=True, assisted=False, **DECLARED)
        for index in range(1, 6)
    ]
    family = family_projection(records)[0]
    assert family["verdict"]["status"] == "undetermined"
    assert family["verdict"]["correct_count"] == 3
    assert family["verdict"]["incorrect_count"] == 2
    assert family["missing_conditions"] == (INSUFFICIENT,)


# --- 复审 P2：未被采信的复测作答保留复测身份，不降级成迁移题 ---


def test_unadmitted_retest_keeps_identity_in_own_partition():
    # 提示污染的复测作答：不能算独立证据，但也不能冒充迁移题。
    records = [hint_record(0), attempt_record(1, passed=True, **DECLARED)]
    family = family_projection(records)[0]
    assert family["independent_retest"]["attempt_ids"] == []
    assert family["transfer"]["attempt_ids"] == []
    assert family["unadmitted_retest"]["attempt_ids"] == [1]
    assert family["unadmitted_retest"]["outcomes"][0]["evidence_blockers"] == ["hinted"]


def test_legacy_transfer_split_stays_in_transfer_partition():
    # 行内原因来自 assess，与 missing_conditions 共用同一顺序表，不另起口径。
    records = [
        attempt_record(1, passed=True, **CURRENT_SNAPSHOT)  # split=transfer：旧迁移题，不是复测
    ]
    family = family_projection(records)[0]
    assert family["unadmitted_retest"]["attempt_ids"] == []
    assert family["transfer"]["attempt_ids"] == [1]


def test_declared_but_hinted_retest_not_counted_as_transfer():
    # 关键回归：split=retest 且被污染时，旧逻辑落入 transfer 让报告显示"迁移题"。
    records = [hint_record(0), attempt_record(1, passed=True, **DECLARED)]
    family = family_projection(records)[0]
    assert "1" not in family["transfer"]["attempt_ids"]
    assert family["transfer"]["correct_count"] == 0
    assert family["unadmitted_retest"]["correct_count"] == 1


def test_unadmitted_retest_carries_no_independence_declaration_reason():
    # 旧 producer 形状 split=retest、无声明：身份仍是复测，原因写明缺声明。
    old_shape = {**CURRENT_SNAPSHOT, "split": "retest"}
    family = family_projection([attempt_record(1, passed=True, **old_shape)])[0]
    assert family["unadmitted_retest"]["attempt_ids"] == [1]
    assert family["unadmitted_retest"]["outcomes"][0]["evidence_blockers"] == ["no_independence_declaration"]
