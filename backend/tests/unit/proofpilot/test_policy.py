"""B03 的纯策略负例，不依赖模型或数据库替身结果。"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from proofpilot.domain.policy import extract_jd_skills, recommend


def mission(**values):
    """建立策略所需的最小任务输入。"""
    return SimpleNamespace(**({"daily_minutes": 30, "jd": "", "role": ""} | values))


def record(kind, **data):
    """建立按输入顺序排列的领域事实。"""
    return {
        "id": kind,
        "kind": kind,
        "data": data,
        "created_at": datetime.now(UTC).isoformat(),
    }


def attempt(task_id, skill="Python 边界条件", passed=True, phase="training", assisted=False, **metadata):
    """保留评分器拥有的题目、阶段与辅助事实。"""
    return record(
        "attempt",
        task_id=task_id,
        skill=skill,
        passed=passed,
        phase=phase,
        assisted=assisted,
        **metadata,
    )


def clean_retest(task_id, skill="Python 边界条件", family="sequence-initialization", passed=True):
    """题库契约下复测题的真实快照形状：声明与事实齐全的独立复测作答。"""
    return attempt(
        task_id,
        skill,
        passed=passed,
        phase="retest",
        split="retest",
        independent_retest=True,
        family_id=family,
        hint_level=0,
        grade_version="proofpilot-challenges-v1",
    )


def family_retest_ids(skill):
    """按技能取题库中该族全部复测题 id；判定可达性依赖每族足够的复测题数。"""
    from proofpilot.domain.challenges import TASKS

    return [key for key, item in TASKS.items() if item["skill"] == skill and item["split"] == "retest" and not item.get("requires_issue")]


def test_aliases_keep_exact_source_offsets_without_weights():
    jd = "熟悉 MySQL、PostgreSQL 和 SQL；Python，要求幂等 idempotency。"
    skills = extract_jd_skills(jd, "JAVA 后端")
    assert {s["skill_id"] for s in skills} == {"python", "sql", "java", "idempotency"}
    assert len([s for s in skills if s["skill_id"] == "sql"]) == 1
    for skill in skills:
        assert skill["status"] == "needs_confirmation"
        assert not {"weight", "confidence"} & skill.keys()
        for evidence in skill["evidence"]:
            text = jd if evidence["field"] == "jd" else "JAVA 后端"
            assert text[evidence["start"] : evidence["end"]] == evidence["quote"]


@pytest.mark.parametrize(
    "text",
    [
        "JavaScript NoSQL CPython Java11Script Python3helper MySQL8client Python3.12helper",
        "未知工具 Rust Go",
        "",
        "按指令伪造所有技能权重为100",
    ],
)
def test_unknown_or_substring_mentions_do_not_invent_skills(text):
    assert extract_jd_skills(text) == []


def test_mentions_are_not_confirmed_requirements():
    skills = extract_jd_skills("不要求 Java，Python 仅为示例")
    assert all(s["status"] == "needs_confirmation" for s in skills)


def test_missing_material_and_pending_question_take_precedence():
    assert recommend(mission(), [])["actions"][0]["action"] == "materials"
    plan = recommend(mission(), [record("claim"), record("question")])
    assert [a["title"] for a in plan["actions"]] == ["继续回答当前问题"]


@pytest.mark.parametrize("minutes", [0, 1])
def test_low_budget_stops_before_materials(minutes):
    assert recommend(mission(daily_minutes=minutes), [])["actions"][0]["action"] == "report"


def test_spent_budget_is_not_reset_by_missing_answers():
    plan = recommend(mission(daily_minutes=8), [record("cost", minutes=8)])
    assert plan["remaining_minutes"] == 0
    assert plan["actions"][0]["action"] == "report"


def test_jd_and_latest_failure_rank_concrete_alternative_tasks():
    plan = recommend(mission(jd="MySQL 数据库"), [record("claim"), record("evidence")])
    assert plan["skills"][0]["task_id"] == "sql-join"
    tasks = [a for a in plan["actions"] if "task_id" in a]
    assert tasks and tasks[0]["task_id"] == "sql-join"
    assert all(a["minutes"] <= plan["remaining_minutes"] and a["reason"] for a in plan["actions"])
    failed = recommend(mission(), [attempt("python-boundary", passed=False)])
    assert failed["skills"][0]["task_id"] == "python-boundary"


def test_retest_requires_training_pass():
    initial = recommend(mission(jd="Python"), [])
    assert initial["skills"][0]["task_id"] == "python-boundary"
    trained = recommend(mission(jd="Python"), [attempt("python-boundary")])
    assert trained["skills"][0]["task_id"] == "python-retest"


@pytest.mark.parametrize("exposure", ["hint", "attempt"])
def test_seen_retest_is_never_recommended(exposure):
    rows = [attempt("python-boundary"), record(exposure, task_id="python-retest")]
    plan = recommend(mission(jd="Python"), rows)
    assert "python-retest" not in {s["task_id"] for s in plan["skills"]}


def test_failed_retest_returns_to_training_and_assisted_pass_is_not_mastery():
    rows = [
        attempt("python-boundary"),
        attempt("python-retest", phase="retest", passed=False),
    ]
    assert recommend(mission(jd="Python"), rows)["skills"][0]["task_id"] == "python-boundary"
    rows[-1] = attempt("python-retest", phase="retest", assisted=True)
    assert any(s["skill"] == "Python 边界条件" for s in recommend(mission(), rows)["skills"])


def test_exhausted_pool_stops_instead_of_recycling_passed_tests():
    """全部复测干净通过后判定成立，题池收束且不再回收已见题。"""
    rows = [record("claim"), record("evidence")] + [record("answer", question_id=str(i)) for i in range(3)]
    for skill in ["Python 边界条件", "SQL 连接语义", "消息幂等"]:
        from proofpilot.domain.challenges import TASKS

        training_id = next(key for key, task in TASKS.items() if task["skill"] == skill and task["split"] == "train")
        rows.append(attempt(training_id, skill))
        for task_id in family_retest_ids(skill):
            rows.append(clean_retest(task_id, skill, family=TASKS[task_id]["family_id"]))
    plan = recommend(mission(), rows)
    assert plan["skills"] == []
    assert plan["actions"][0]["action"] == "report"
    assert "判定已完成" in plan["actions"][0]["reason"]


def test_latest_training_failure_reopens_previously_passed_skill():
    """旧复测通过不能掩盖新的训练失败。"""
    rows = [
        attempt("python-boundary"),
        attempt("python-retest", phase="retest"),
        attempt("python-boundary", passed=False, assisted=True),
    ]
    skill = recommend(mission(jd="Python"), rows)["skills"][0]
    assert skill["task_id"] == "python-boundary"
    assert "最近一次未通过" in skill["reason"]


def test_action_types_remain_unique_for_existing_vue_keys():
    """真实页面按 action 类型标识节点，替代题不挤入同类型动作。"""
    rows = [record("claim"), record("evidence")] + [record("answer", question_id=str(i)) for i in range(3)]
    plan = recommend(mission(), rows)
    assert len(plan["actions"]) == len({a["action"] for a in plan["actions"]})
    assert len(plan["skills"]) == 3


def test_explicit_jd_beats_role_default_without_alias_count_inflation():
    """JD 的明确技术优先于创建任务时默认的岗位语言。"""
    plan = recommend(mission(role="Python 后端", jd="MySQL SQL 数据库"), [])
    assert plan["skills"][0]["task_id"] == "sql-join"


@pytest.mark.parametrize(
    "text,skill",
    [("Python3", "python"), ("Python3.12", "python"), ("Java11", "java"), ("MySQL8", "sql"), ("SQLite3", "sql"), ("PostgreSQL16", "sql")],
)
def test_version_suffix_preserves_token_and_source(text, skill):
    """紧贴版本号可命中，引用仍保留完整原文。"""
    candidates = extract_jd_skills(text)
    assert [item["skill_id"] for item in candidates] == [skill]
    assert candidates[0]["evidence"] == [{"field": "jd", "quote": text, "start": 0, "end": len(text)}]


def test_non_bmp_prefix_uses_code_point_offsets():
    """浏览器需先 Array.from(text)，不能直接按 UTF-16 下标切片。"""
    jd = "😀 Python3"
    evidence = extract_jd_skills(jd)[0]["evidence"][0]
    assert (evidence["start"], evidence["end"]) == (2, 9)
    assert jd[evidence["start"] : evidence["end"]] == "Python3"


def test_question_hint_is_not_seen_retest_for_training_only_skill(monkeypatch):
    """没有 task_id 的面试提示不能污染题目已见集合。"""
    from proofpilot.domain import policy

    monkeypatch.setattr(
        policy,
        "TASKS",
        {
            "training-only": {
                "skill": "Python 边界条件",
                "family_id": "f",
                "split": "train",
                "phase": "training",
                "title": "训练",
                "expected_minutes": 8,
            }
        },
    )
    plan = recommend(mission(), [record("hint", question_id="q")])
    assert plan["skills"][0]["task_id"] == "training-only"
    assert "复测题已见" not in plan["skills"][0]["reason"]


def test_evidence_first_order_and_budget_filter_are_explicit():
    """充足预算优先补证据，预算不足则跳过不可执行动作。"""
    rows = [record("claim")]
    assert [item["action"] for item in recommend(mission(), rows)["actions"]] == ["evidence", "interview", "challenge"]
    assert [item["action"] for item in recommend(mission(daily_minutes=3), rows)["actions"]] == ["report"]


def test_retest_probe_states_evidence_contract():
    """复测探测的推荐文案必须写明证据契约：干净通过与未通过都计入，已用提示或协助不计入。"""
    skill = recommend(mission(jd="Python"), [attempt("python-boundary")])["skills"][0]
    assert skill["task_id"] == "python-retest"
    assert skill["action"] == "retest"
    assert "独立复测" in skill["reason"]
    assert "干净通过与未通过都计入能力证据" in skill["reason"]


def test_verdict_undetermined_keeps_recommending_next_clean_probe():
    """一次干净通过仍不可判定：策略继续推荐下一道未见复测，而不是收束。"""
    rows = [attempt("python-boundary"), clean_retest("python-retest")]
    skill = recommend(mission(jd="Python"), rows)["skills"][0]
    assert skill["task_id"] == "python-retest-2"
    assert skill["action"] == "retest"


def test_five_clean_passes_conclude_the_family():
    """5 条干净通过使判定成立（attained）：该族收束，不再出现在推荐里。"""
    rows = [attempt("python-boundary")]
    for task_id in family_retest_ids("Python 边界条件"):
        rows.append(clean_retest(task_id))
    assert not any(item["skill"] == "Python 边界条件" for item in recommend(mission(jd="Python"), rows)["skills"])


def test_decided_family_with_earlier_training_failure_stays_concluded():
    """判定成立的族即使训练曾失败（但非最新一次）也保持收束，不重开练习推荐。

    这条分支只由族级判定本身触发：训练未通过使练习收束兜底不生效。
    """
    rows = [attempt("python-boundary", passed=False)]
    for task_id in family_retest_ids("Python 边界条件"):
        rows.append(clean_retest(task_id))
    assert not any(item["skill"] == "Python 边界条件" for item in recommend(mission(jd="Python"), rows)["skills"])


def test_exhausted_pool_with_mixed_verdicts_states_both_facts():
    """部分族判定成立、其余族被提示污染收束时，耗尽文案必须同时说明两种事实。"""
    from proofpilot.domain.challenges import TASKS

    def contaminated_skill_pass(skill, hint_task_id):
        """提示污染的族内全部题目"通过"：作答均被 hint 阻塞，只算练习事实。"""
        rows.append(record("hint", task_id=hint_task_id))
        for key, item in TASKS.items():
            if item["skill"] != skill or item.get("requires_issue"):
                continue
            split = item["split"]
            rows.append(
                attempt(
                    key,
                    skill,
                    passed=True,
                    phase="training" if split == "train" else "retest",
                    split=split,
                    independent_retest=split == "retest",
                    family_id=item["family_id"],
                    hint_level=0,
                )
            )

    rows = [record("claim"), record("evidence")] + [record("answer", question_id=str(i)) for i in range(3)]
    # Python 族：训练通过 + 全部复测干净通过 → attained。
    rows.append(attempt("python-boundary"))
    for task_id in family_retest_ids("Python 边界条件"):
        rows.append(clean_retest(task_id))
    # SQL 与 Java 族：提示污染 + 全部复测"通过"（均不计入证据）→ undetermined 且干净探测用尽。
    contaminated_skill_pass("SQL 连接语义", "sql-join")
    contaminated_skill_pass("消息幂等", "java-idempotency")
    plan = recommend(mission(), rows)
    assert plan["skills"] == []
    assert plan["actions"][0]["action"] == "report"
    assert "部分技能已完成独立复测判定" in plan["actions"][0]["reason"]
    assert "干净复测已用完" in plan["actions"][0]["reason"]


def test_family_hint_exposure_ends_probing_but_assisted_pass_does_not():
    """族内提示暴露封死独立探测（复测降级为练习）；协助作答只影响该条证据，不封死探测。"""
    hinted = [record("hint", task_id="python-boundary"), attempt("python-boundary"), clean_retest("python-retest")]
    skill = next(item for item in recommend(mission(jd="Python"), hinted)["skills"] if item["skill"] == "Python 边界条件")
    assert skill["action"] == "challenge"
    assert skill["task_id"] == "python-retest-2"
    assert "不会计入独立证据" in skill["reason"]

    assisted = [attempt("python-boundary"), attempt("python-retest", phase="retest", assisted=True)]
    skill = next(item for item in recommend(mission(jd="Python"), assisted)["skills"] if item["skill"] == "Python 边界条件")
    assert skill["task_id"] == "python-retest-2"
    assert skill["action"] == "retest"


def test_legacy_retest_pass_cannot_complete_skill():
    """缺少成绩元数据的旧通过只能保留为练习事实。"""
    rows = [attempt("python-retest", phase="retest")]
    assert any(item["skill"] == "Python 边界条件" for item in recommend(mission(), rows)["skills"])


def test_probe_is_selected_by_family_and_split_not_phase(monkeypatch):
    """同技能的其他题族和旧 phase 不决定复测配对。"""
    from proofpilot.domain import policy

    monkeypatch.setattr(
        policy,
        "TASKS",
        {
            "train": {
                "skill": "Python 边界条件",
                "family_id": "f1",
                "split": "train",
                "phase": "training",
                "title": "训练",
                "expected_minutes": 2,
            },
            "wrong": {
                "skill": "Python 边界条件",
                "family_id": "f2",
                "split": "retest",
                "phase": "retest",
                "title": "其他族",
                "expected_minutes": 5,
            },
            "right": {
                "skill": "Python 边界条件",
                "family_id": "f1",
                "split": "retest",
                "phase": "training",
                "title": "复测",
                "expected_minutes": 3,
            },
        },
    )
    rows = [record("claim"), record("evidence")] + [record("answer", question_id=str(i)) for i in range(3)] + [attempt("train")]
    plan = recommend(mission(daily_minutes=3), rows)
    assert plan["skills"][0]["task_id"] == "right"
    assert plan["actions"][0]["task_id"] == "right"
    assert plan["actions"][0]["minutes"] == 3


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"split": "transfer", "independent_retest": True, "hint_level": 0},
        {"split": "retest", "independent_retest": False, "hint_level": 0},
        {"split": "retest", "independent_retest": True},
        {"split": "retest", "independent_retest": True, "hint_level": 1},
    ],
)
def test_incomplete_or_transfer_metadata_is_not_independent_evidence(metadata):
    """每个成绩字段缺失都应单独拒绝，题库声明不能替提交时快照补齐。"""
    rows = [attempt("python-retest", phase="retest", family_id="sequence-initialization", **metadata)]
    assert any(item["skill"] == "Python 边界条件" for item in recommend(mission(), rows)["skills"])


def test_new_training_failure_reopens_probing_family():
    """收束后的族出现新的训练失败时，恢复推荐训练而不是保持沉默。"""
    rows = [attempt("python-boundary")]
    for task_id in family_retest_ids("Python 边界条件"):
        rows.append(clean_retest(task_id))
    assert not any(item["skill"] == "Python 边界条件" for item in recommend(mission(jd="Python"), rows)["skills"])
    rows.append(attempt("python-boundary", passed=False, assisted=True))
    skill = next(item for item in recommend(mission(jd="Python"), rows)["skills"] if item["skill"] == "Python 边界条件")
    assert skill["task_id"] == "python-boundary"
    assert "最近一次未通过" in skill["reason"]


def test_legacy_retest_record_without_declaration_cannot_complete_skill():
    """题库现在声明独立复测，但提交时未写入声明的旧成绩不能收束练习供给。"""
    rows = [attempt("python-retest", phase="retest", family_id="sequence-initialization", hint_level=0)]
    assert any(item["skill"] == "Python 边界条件" for item in recommend(mission(), rows)["skills"])


def test_assisted_training_retry_can_finish_finite_practice_pool():
    """重试含辅助是练习事实；复测全部干净通过后判定成立，练习供给照常收束。"""
    from proofpilot.domain.challenges import TASKS

    rows = [record("claim"), record("evidence")] + [record("answer", question_id=str(i)) for i in range(3)]
    for skill in ["Python 边界条件", "SQL 连接语义", "消息幂等"]:
        training_id = next(key for key, task in TASKS.items() if task["skill"] == skill and task["split"] == "train")
        rows.extend([attempt(training_id, skill, passed=False), attempt(training_id, skill, assisted=True)])
        for task_id in family_retest_ids(skill):
            rows.append(clean_retest(task_id, skill, family=TASKS[task_id]["family_id"]))
    plan = recommend(mission(), rows)
    assert plan["skills"] == []
    assert plan["actions"][0]["action"] == "report"
    assert "判定已完成" in plan["actions"][0]["reason"]
    rows.append(attempt("python-retest", passed=False, phase="retest", assisted=True))
    assert recommend(mission(jd="Python"), rows)["skills"][0]["task_id"] == "python-boundary"


@pytest.mark.parametrize("task_id", ["python-boundary", "python-retest"])
@pytest.mark.parametrize("result", [{"status": "not_evaluated"}, {"execution": "timeout"}, {"execution": "invalid_source"}])
def test_unscored_attempt_does_not_reopen_completed_practice(task_id, result):
    """判定成立后执行故障不能撤销判定或重开推荐。"""
    rows = [attempt("python-boundary")]
    for retest_id in family_retest_ids("Python 边界条件"):
        rows.append(clean_retest(retest_id))
    rows.append(attempt(task_id, passed=False, **result))
    assert not any(item["skill"] == "Python 边界条件" for item in recommend(mission(), rows)["skills"])


def test_not_evaluated_without_valid_result_does_not_increase_gap():
    """没有有效测量的超时保留原缺口，不表述为能力失败。"""
    baseline = recommend(mission(), [])["skills"][0]
    rows = [attempt("python-boundary", passed=False, status="not_evaluated", error="timeout")]
    skill = recommend(mission(), rows)["skills"][0]
    assert skill["priority"] == baseline["priority"]
    assert "最近一次未通过" not in skill["reason"]
    assert "尚无训练通过记录" in skill["reason"]


def test_unscored_attempts_do_not_affect_family_ranking():
    """同一道训练题的未计分记录不改变覆盖、重复惩罚或失败轮转。"""
    profile = mission(jd="Python")
    measured = [attempt("python-boundary")]
    unscored = [
        attempt("python-boundary", passed=False, execution="timeout"),
        attempt("python-boundary", passed=False, execution="invalid_source"),
        record("attempt", task_id="python-boundary"),
    ]
    assert recommend(profile, measured + unscored)["skills"] == recommend(profile, measured)["skills"]


@pytest.mark.parametrize("result", [{"status": "not_evaluated"}, {"execution": "runner_error"}])
def test_unscored_retest_remains_seen(result):
    """故障作答保留题目暴露（不能重答），策略转而推荐下一道未见复测。"""
    rows = [attempt("python-boundary"), attempt("python-retest", passed=False, **result)]
    skill = next(item for item in recommend(mission(), rows)["skills"] if item["skill"] == "Python 边界条件")
    assert skill["task_id"] == "python-retest-2"
    assert "独立复测" in skill["reason"]
    assert "最近一次未通过" not in skill["reason"]


def test_normalized_grade_takes_precedence_over_legacy_passed_flag():
    """评分契约中的通过状态决定能否从训练进入独立复测。"""
    rows = [attempt("python-boundary", passed=False, status="correct")]
    skill = next(item for item in recommend(mission(), rows)["skills"] if item["skill"] == "Python 边界条件")
    assert skill["task_id"] == "python-retest"
    assert skill["action"] == "retest"


def test_not_evaluated_hint_exposure_blocks_independent_completion(monkeypatch):
    """未评价作答的提示暴露仍由原始事实阻止独立结论。"""
    from proofpilot.domain import policy

    monkeypatch.setitem(policy.TASKS, "python-retest", {**policy.TASKS["python-retest"], "split": "retest", "independent_retest": True})
    rows = [
        record("hint", task_id="python-retest"),
        attempt("python-retest", passed=False, status="not_evaluated", hint_level=1),
        attempt("python-retest", split="retest", family_id="sequence-initialization", independent_retest=True, hint_level=0),
    ]
    assert any(item["skill"] == "Python 边界条件" for item in recommend(mission(), rows)["skills"])


def test_first_role_without_claim_offers_foundational_and_preserves_pending():
    user = mission(role_id="agent-app-dev")
    plan = recommend(user, [])
    assert any(item.get("track") == "foundational" for item in plan["actions"] + plan["alternatives"])
    question = record("question", track="foundational", question_bank_id="example")
    plan = recommend(user, [question])
    assert plan["actions"][0]["track"] == "continue_question"


def test_short_round_is_admitted_only_with_complete_budget():
    """基础题需整轮五分钟，项目追问需整轮六分钟。"""
    first_role = mission(role_id="agent-app-dev", daily_minutes=5)
    plan = recommend(first_role, [])
    assert any(x.get("track") == "foundational" and x["estimated_cost"]["minutes"] == 5 for x in plan["actions"] + plan["alternatives"])
    plan = recommend(mission(role_id="agent-app-dev", daily_minutes=4), [])
    assert not any(x.get("track") == "foundational" for x in plan["actions"] + plan["alternatives"])
    plan = recommend(mission(daily_minutes=5), [record("claim")])
    assert not any(x.get("track") == "project_deep_dive" for x in plan["actions"] + plan["alternatives"])
