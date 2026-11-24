"""岗位技能证据对照的纯投影负例：提及不升级为实测，判定状态如实透传。"""

from types import SimpleNamespace

from proofpilot.domain.coverage import project_jd_skill_coverage

DECLARED_RETEST = {
    "split": "retest",
    "independent_retest": True,
    "family_id": "outer-join-count",
    "grade_version": "proofpilot-challenges-v1",
    "hint_level": 0,
}


def record(record_id, kind, **data):
    return {"id": record_id, "kind": kind, "data": data, "created_at": "2026-11-12T10:00:00+00:00"}


def attempt(record_id, task_id, skill, passed=True, phase="training", **metadata):
    return record(record_id, "attempt", task_id=task_id, skill=skill, passed=passed, phase=phase, assisted=False, **metadata)


def coverage_of(mission, records):
    from proofpilot.domain.portfolio import attempt_observations, group_family_observations

    return project_jd_skill_coverage(mission, records, group_family_observations(attempt_observations(records)))


def test_empty_jd_returns_no_coverage():
    mission = SimpleNamespace(jd="", role="")
    assert coverage_of(mission, []) == []


def test_unrecorded_tier_for_jd_term_without_any_evidence():
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    rows = [record("claim-1", "claim", text="我做了订单服务。")]
    rows.append(attempt("a1", "python-boundary", "Python 边界条件"))
    result = coverage_of(mission, rows)
    # 对照表只按岗位提及的技能生成行：JD 没提 python，即使有实测也不出现在这里。
    assert [item["skill_id"] for item in result] == ["sql"]
    sql = result[0]
    assert sql["tier"] == "unrecorded"
    assert sql["record_ids"] == []
    assert sql["verdict_status"] is None
    assert "暂无任何记录" in sql["note"]
    # 引用保留岗位原文，区间事实不伪造。
    assert any("MySQL" in quote for quote in sql["quotes"])


def test_mentioned_tier_from_claim_and_answer_text():
    mission = SimpleNamespace(jd="熟悉 MySQL 与消息幂等", role="")
    rows = [
        record("claim-1", "claim", text="我用 MySQL 做了订单存储。"),
        record("answer-1", "answer", question_id="q1", text="幂等键用了数据库唯一约束。"),
    ]
    result = coverage_of(mission, rows)
    sql = next(item for item in result if item["skill_id"] == "sql")
    assert sql["tier"] == "mentioned"
    # 回答里"数据库唯一约束"命中 sql 的"数据库"别名，与 claim 一同计入提及来源。
    assert sql["record_ids"] == ["answer-1", "claim-1"]
    assert "提及不等于掌握" in sql["note"]
    idem = next(item for item in result if item["skill_id"] == "idempotency")
    assert idem["tier"] == "mentioned"
    assert idem["record_ids"] == ["answer-1"]


def test_measured_tier_carries_family_verdict_status():
    """有实测作答时阶梯进入 measured，并透传族级三态判定与干净证据数。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    rows = [
        record(
            "a1",
            "attempt",
            task_id="sql-join",
            skill="SQL 连接语义",
            passed=True,
            phase="training",
            split="train",
            family_id="outer-join-count",
            hint_level=0,
        ),
        record(
            "a2",
            "attempt",
            task_id="sql-retest",
            skill="SQL 连接语义",
            passed=True,
            phase="retest",
            assisted=False,
            split="retest",
            independent_retest=True,
            family_id="outer-join-count",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
        ),
    ]
    sql = coverage_of(mission, rows)[0]
    assert sql["tier"] == "measured"
    assert sql["challenge_skill"] == "SQL 连接语义"
    assert sql["verdict_status"] == "undetermined"
    assert sql["evidence_count"] == 1
    assert "数量不足" in sql["note"]
    assert set(sql["record_ids"]) == {"a1", "a2"}


def test_training_only_family_note_reports_no_retest():
    """复审 P2：只做过训练、从未复测的族，note 不得说"复测题不可重做"。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    rows = [
        attempt(
            "a1",
            "sql-join",
            "SQL 连接语义",
            passed=True,
            phase="training",
            split="train",
            family_id="outer-join-count",
            hint_level=0,
        )
    ]
    sql = coverage_of(mission, rows)[0]
    assert sql["tier"] == "measured"
    assert sql["verdict_status"] == "undetermined"
    assert "尚未做独立复测" in sql["note"]
    assert "不可重做" not in sql["note"]


def test_contaminated_attempt_still_measured_but_undetermined():
    """提示污染的作答保持实测阶梯，但判定状态如实为未判定且干净证据数为零。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    rows = [record("hint-1", "hint", task_id="sql-join")]
    rows.append(
        record(
            "a1",
            "attempt",
            task_id="sql-retest",
            skill="SQL 连接语义",
            passed=True,
            phase="retest",
            split="retest",
            independent_retest=True,
            family_id="outer-join-count",
            hint_level=0,
        )
    )
    sql = coverage_of(mission, rows)[0]
    assert sql["tier"] == "measured"
    assert sql["verdict_status"] == "undetermined"
    assert sql["evidence_count"] == 0


def test_java_row_not_borrowed_from_idempotency_family():
    """复审 P1：幂等题族只测量幂等技能，Java 行不得借它冒充实测。

    JD 提 Java 与幂等、用户只做幂等选择题时：幂等行是实测，Java 行降档为
    unrecorded（没有测量 Java 的题族，尝试记录也不构成材料提及）。
    """
    mission = SimpleNamespace(jd="要求 Java 与幂等设计", role="")
    rows = [
        record(
            "a1",
            "attempt",
            task_id="java-idempotency",
            skill="消息幂等",
            passed=True,
            phase="training",
            split="train",
            family_id="transactional-deduplication",
            hint_level=0,
            assisted=False,
        ),
        record(
            "a2",
            "attempt",
            task_id="java-retest",
            skill="消息幂等",
            passed=True,
            phase="retest",
            split="retest",
            independent_retest=True,
            family_id="transactional-deduplication",
            hint_level=0,
            assisted=False,
        ),
    ]
    result = coverage_of(mission, rows)
    java = next(item for item in result if item["skill_id"] == "java")
    idem = next(item for item in result if item["skill_id"] == "idempotency")
    assert idem["tier"] == "measured"
    assert idem["challenge_skill"] == "消息幂等"
    assert idem["verdict_status"] == "undetermined"
    assert java["tier"] == "unrecorded"
    assert java["challenge_skill"] is None
    assert java["verdict_status"] is None
    assert java["record_ids"] == []


def test_java_mention_from_material_downgrades_to_mentioned():
    """复审 P1：Java 只被材料提及、实测的是幂等题族时，Java 行如实降为 mentioned。"""
    mission = SimpleNamespace(jd="要求 Java 与幂等设计", role="")
    rows = [
        record("claim-1", "claim", text="后端用 Java 写的消息服务。"),
        record(
            "a1",
            "attempt",
            task_id="java-idempotency",
            skill="消息幂等",
            passed=True,
            phase="training",
            split="train",
            family_id="transactional-deduplication",
            hint_level=0,
            assisted=False,
        ),
    ]
    result = coverage_of(mission, rows)
    java = next(item for item in result if item["skill_id"] == "java")
    idem = next(item for item in result if item["skill_id"] == "idempotency")
    assert java["tier"] == "mentioned"
    assert java["verdict_status"] is None
    assert java["record_ids"] == ["claim-1"]
    assert "提及不等于掌握" in java["note"]
    # 幂等技能的实测档不受影响。
    assert idem["tier"] == "measured"


def _timeout_attempt(record_id):
    return attempt(
        record_id,
        "sql-join",
        "SQL 连接语义",
        passed=None,
        phase="training",
        split="train",
        family_id="outer-join-count",
        hint_level=0,
        status="not_evaluated",
        execution="timeout",
    )


def test_unevaluated_timeout_alone_is_not_measured():
    """复审 P1：仅有一次执行超时作答的族不构成实测档，覆盖表不得称有实测记录。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    rows = [_timeout_attempt("a1")]
    sql = coverage_of(mission, rows)[0]
    assert sql["tier"] == "unrecorded"
    assert sql["verdict_status"] is None
    assert sql["evidence_count"] == 0
    assert sql["record_ids"] == []
    # 族内确实有作答记录，note 不能谎称"暂无任何记录"。
    assert "未构成有效测量" in sql["note"]
    assert "暂无任何记录" not in sql["note"]
    assert "有实测作答" not in sql["note"]


def test_timeout_with_material_mention_reports_mentioned():
    """复审 P1 回归：超时作答加材料提及，覆盖行是提及档而不是实测档。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    rows = [record("claim-1", "claim", text="我用 MySQL 做了订单存储。")]
    rows.append(_timeout_attempt("a1"))
    sql = coverage_of(mission, rows)[0]
    assert sql["tier"] == "mentioned"
    assert sql["verdict_status"] is None
    assert sql["record_ids"] == ["claim-1"]
    assert "提及不等于掌握" in sql["note"]


def test_valid_measurement_before_timeout_stays_measured():
    """复审 P1 回归：族内已有有效测量后再超时，实测档保持，判定仍为未判定。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    rows = [
        attempt(
            "a1",
            "sql-join",
            "SQL 连接语义",
            passed=True,
            phase="training",
            split="train",
            family_id="outer-join-count",
            hint_level=0,
        ),
        _timeout_attempt("a2"),
    ]
    sql = coverage_of(mission, rows)[0]
    assert sql["tier"] == "measured"
    assert sql["verdict_status"] == "undetermined"
    assert sql["evidence_count"] == 0
    assert "尚未做独立复测" in sql["note"]


def test_practice_answers_hidden_until_mission_revealed():
    """实战未结束时报告传入的是过滤后的记录，practice 回答不进入提及阶梯。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    practice_answer = record("answer-1", "answer", question_id="q1", text="MySQL 分库分表。", mode="practice")
    assert coverage_of(mission, [practice_answer])[0]["tier"] == "mentioned"
    # 报告的 visible_records 在实战未结束时隐藏 practice 记录，coverage 只见过滤后输入。
    assert coverage_of(mission, [])[0]["tier"] == "unrecorded"


# --- 复审 P1/P2：与详情共用版本化岗位词表，空结果三态可区分 ---


def test_agent_role_uses_versioned_vocabulary_not_legacy_terms():
    """当前 Agent 岗位的 JD 用岗位包词表命中 tool-calling/retrieval，旧词表会漏掉。"""
    mission = SimpleNamespace(
        jd="熟悉工具调用和 RAG",
        role="Agent 应用开发",
        role_id="agent-app-dev",
        profile_revision=None,
    )
    result = coverage_of(mission, [])
    assert [item["skill_id"] for item in result] == ["tool-calling", "retrieval"]
    # 新词表技能暂无挑战题族：如实落在提及/无记录档，不冒充有实测。
    assert all(item["challenge_skill"] is None for item in result)
    assert all(item["tier"] == "unrecorded" for item in result)
    assert all("当前题库未覆盖" in item["note"] for item in result)
    assert any("工具调用" in quote or "tool" in quote.lower() for quote in result[0]["quotes"])

    mentioned = coverage_of(mission, [record("claim-rag", "claim", text="我负责了 RAG 检索。")])
    assert mentioned[0]["tier"] == "unrecorded"
    assert mentioned[1]["tier"] == "mentioned"
    assert mentioned[1]["record_ids"] == ["claim-rag"]
    assert "独立实操能力尚未测量" in mentioned[1]["note"]
    assert mentioned[1]["verdict_status"] is None


def test_mention_detection_uses_versioned_vocabulary_for_agent_role():
    """复审 P1：主张/回答命中岗位包词表时按 mentioned 分层，不能漏成 unrecorded。"""
    mission = SimpleNamespace(
        jd="熟悉工具调用和 RAG",
        role="Agent 应用开发",
        role_id="agent-app-dev",
        profile_revision=None,
    )
    rows = [
        record("claim-1", "claim", text="项目里我实现了工具调用编排。"),
        record("answer-1", "answer", question_id="q1", text="用 RAG 接入了知识库。"),
    ]
    result = coverage_of(mission, rows)
    tool = next(item for item in result if item["skill_id"] == "tool-calling")
    retrieval = next(item for item in result if item["skill_id"] == "retrieval")
    assert tool["tier"] == "mentioned"
    assert tool["record_ids"] == ["claim-1"]
    assert "提及不等于掌握" in tool["note"]
    assert retrieval["tier"] == "mentioned"
    assert retrieval["record_ids"] == ["answer-1"]


def test_unrestorable_revision_also_skips_versioned_mention_detection():
    """词表不可还原时提及检测同样不得退回旧词表；对照与提及一起为空。"""
    mission = SimpleNamespace(
        jd="熟悉工具调用",
        role="建任务时的文本",
        role_id="agent-app-dev",
        profile_revision="2099-01-01.9",
    )
    claim = record("claim-1", "claim", text="我用 Python 和工具调用做了 Agent。")
    assert coverage_of(mission, [claim]) == []


def test_unrestorable_role_revision_does_not_fall_back_to_legacy_vocabulary():
    """版本不可还原时不得用旧词表继续出对照，状态明确报 vocabulary_unavailable。"""
    from proofpilot.domain.coverage import vocabulary_status

    mission = SimpleNamespace(
        jd="熟悉 Python 与工具调用",
        role="建任务时的文本",
        role_id="agent-app-dev",
        profile_revision="2099-01-01.9",
    )
    assert coverage_of(mission, []) == []
    status = vocabulary_status(mission)
    assert status["status"] == "vocabulary_unavailable"
    assert status["vocabulary"] == "role_package"
    assert "不退回旧词表" in status["reason"]


def test_legacy_text_role_uses_legacy_vocabulary_and_status():
    """旧文本岗位没有 role_id，退回旧词表且状态标 legacy，不冒充岗位包。"""
    from proofpilot.domain.coverage import vocabulary_status

    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")  # role 文本不带 Python，避免命中 python
    result = coverage_of(mission, [])
    assert [item["skill_id"] for item in result] == ["sql"]
    assert vocabulary_status(mission) == {
        "status": "needs_confirmation",
        "reason": "命中只是原文提及，需用户确认后才作为准备方向；不构成能力结论。",
        "vocabulary": "legacy",
    }


def test_no_text_and_no_match_have_distinct_statuses():
    """没 JD 与有 JD 没命中是两种事实，状态不同。"""
    from proofpilot.domain.coverage import vocabulary_status

    assert vocabulary_status(SimpleNamespace(jd="", role=""))["status"] == "no_text"
    assert vocabulary_status(SimpleNamespace(jd="今天天气不错", role=""))["status"] == "no_match"


def test_undetermined_note_distinguishes_shortfall_from_contamination():
    """复审 P2-1：缺证据与提示污染是两种原因，对照行文案不得混为一谈。"""
    mission = SimpleNamespace(jd="熟悉 MySQL 数据库", role="")
    # 干净但只有 1 条：缺证据量。
    shortfall = coverage_of(
        mission,
        [
            attempt(
                "a1",
                "sql-retest",
                "SQL 连接语义",
                passed=True,
                phase="retest",
                split="retest",
                independent_retest=True,
                family_id="outer-join-count",
                hint_level=0,
                grade_version="proofpilot-challenges-v1",
            )
        ],
    )[0]
    assert "数量不足" in shortfall["note"]
    assert "污染" not in shortfall["note"]
    # 同族提示污染：条件不满足。
    rows = [record("h1", "hint", task_id="sql-join")]
    rows.append(
        attempt(
            "a2",
            "sql-retest",
            "SQL 连接语义",
            passed=True,
            phase="retest",
            split="retest",
            independent_retest=True,
            family_id="outer-join-count",
            hint_level=0,
        )
    )
    contaminated = coverage_of(mission, rows)[0]
    assert "提示暴露或作答条件不满足" in contaminated["note"]


def test_legacy_retest_missing_snapshot_is_visible_but_not_independent_evidence():
    """历史成绩可见，但缺版本或辅助事实时不能补猜为干净复测。"""
    from proofpilot.domain.portfolio import attempt_observations

    row = record("old", "attempt", task_id="sql-retest", skill="SQL 连接语义",
                 passed=True, phase="retest", split="retest", independent_retest=True,
                 family_id="outer-join-count", hint_level=0)
    observation = attempt_observations([row])[0]
    assert observation["passed"] is True
    assert observation["basis"] is None
    assert "no_snapshot" in observation["evidence_blockers"]
