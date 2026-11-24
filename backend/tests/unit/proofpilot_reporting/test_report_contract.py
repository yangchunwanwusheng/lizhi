"""证据报告契约、技能分区与保守负例。"""

import json
from types import SimpleNamespace

import pytest

from proofpilot.domain.agent_content import FOUNDATIONAL_QUESTIONS
from proofpilot.domain.challenges import RETEST_SCOPE_NOTE, TASKS
from proofpilot.domain.policy import recommend
from proofpilot.domain.portfolio import project_portfolio
from proofpilot.domain.reporting import REPORT_SCHEMA_VERSION, build

AUTHORS = {"human", "rule", "model"}


@pytest.mark.parametrize(
    ("mode", "status", "visible"),
    [("training", "active", True), ("practice", "active", False), ("practice", "completed", True)],
)
def test_report_preserves_visible_record_integrity_warnings(mode, status, visible):
    """完整性问题属于同一报告快照，未结束实战的隐藏记录不泄露。"""
    rows = [record("orphan-check", "assessment", 0, mode=mode, target_id="missing-answer", summary="无对应回答的核对")]
    report = build(mission(mode=mode, status=status), rows)
    warnings = [item for item in report["uncertainties"] if item["kind"] == "record_integrity"]
    assert bool(warnings) is visible
    if visible:
        assert warnings[0]["text"] == "记录完整性：评估 orphan-check 未指向回答或主张"
        assert warnings[0]["author"] == "rule"
    else:
        assert "orphan-check" not in json.dumps(report, ensure_ascii=False)


def mission(status="active", mode="training", **overrides):
    values = {
        "id": "mission-1",
        "title": "后端实习准备",
        "role": "Python 后端",
        "jd": "熟悉 SQL 与并发",
        "mode": mode,
        "status": status,
        "version": 4,
        "material_revision": 2,
        "daily_minutes": 30,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def record(record_id, kind, second, **data):
    return {
        "id": record_id,
        "kind": kind,
        "data": data,
        "created_at": f"2026-11-03T00:00:{second:02d}+00:00",
    }


def test_foundational_feedback_can_reference_its_own_question_rubric_only():
    item = FOUNDATIONAL_QUESTIONS[0]
    rows = [
        record("q-1", "question", 0, question=item["prompt"], question_bank_id=item["id"], track="foundational"),
        record("a-1", "answer", 1, question_id="q-1", text="回传时用 call_id 关联结果。"),
        record(
            "feedback",
            "assessment",
            2,
            target_id="a-1",
            evidence_ids=["q-1", "q-other"],
            verdict="supported",
            question_rubric={"record_id": "q-1", "question_bank_id": item["id"], "content_pack_version": "old", "text": "原核对要点"},
        ),
    ]
    [explanation] = build(mission(), rows)["explanations"]

    assert [(item["record_id"], item["type"]) for item in explanation["citations"]] == [
        ("q-1", "question_rubric"),
        ("q-other", "missing"),
    ]
    assert explanation["status"] == "insufficient"
    assert explanation["citations"][0]["text"] == "原核对要点"
    assert explanation["citations"][0]["content_pack_version"] == "old"
    assert "基础题参考要点" in explanation["note"]


def evidence_dataset():
    return [
        record("material-1", "material", 0, name="项目经历", text="我实现了订单幂等处理。", confirmed=True),
        record("claim-1", "claim", 1, text="我实现了订单幂等处理。", material_id="material-1", status="declared"),
        record(
            "source-1",
            "source",
            2,
            url="https://github.com/example/orders",
            platform="github.com",
            repository="example/orders",
            commit="abc123",
            scanned_files=2,
            candidate_files=4,
            truncated=False,
            claim_ids=["claim-1"],
        ),
        record(
            "evidence-1",
            "evidence",
            3,
            source_id="source-1",
            commit="abc123",
            path="src/order.py",
            line_start=10,
            line_end=18,
            url="https://github.com/example/orders/blob/abc123/src/order.py",
            excerpt="def handle(event): ...",
            sha256="deadbeef",
            status="candidate",
            claim_ids=["claim-1"],
        ),
        record(
            "assessment-claim",
            "assessment",
            4,
            target_id="claim-1",
            claim_id="claim-1",
            verdict="supported",
            summary="代码包含唯一键处理。",
            strengths=["唯一键与业务更新同事务"],
            gaps=["未覆盖并发测试"],
            next_step="补充并发测试",
            uncertainty="并发窗口仍需验证。",
            evidence_ids=["evidence-1"],
            mode="training",
        ),
        record(
            "question-1",
            "question",
            5,
            question="你如何保证订单事件幂等？",
            evidence_ids=["evidence-1"],
            uncertainty="需要确认并发边界。",
            context_ids=["claim-1"],
            mode="training",
        ),
        record(
            "answer-1", "answer", 6, question_id="question-1", text="使用唯一键与同事务更新。", mode="training", assisted=False, revision=1
        ),
        record(
            "assessment-answer",
            "assessment",
            7,
            target_id="answer-1",
            verdict="supported",
            summary="回答说明了原子性。",
            strengths=["说明了事务边界"],
            gaps=[],
            next_step="补充失败重放场景",
            uncertainty="未讨论响应丢失。",
            evidence_ids=["evidence-1"],
            mode="training",
        ),
        record(
            "attempt-train",
            "attempt",
            8,
            task_id="java-idempotency",
            passed=True,
            feedback="秘密反馈",
            tests=[{"expected": "秘密测试"}],
            answer=2,
            skill="消息幂等",
            phase="training",
            family_id="transactional-deduplication",
            split="train",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            status="correct",
            error_type=None,
            assisted=False,
            mode="training",
        ),
        record(
            "attempt-transfer",
            "attempt",
            9,
            task_id="java-retest",
            passed=True,
            source="秘密代码",
            answer=0,
            skill="消息幂等",
            phase="retest",
            family_id="transactional-deduplication",
            split="transfer",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            status="correct",
            error_type=None,
            assisted=False,
            mode="training",
        ),
        record(
            "attempt-independent",
            "attempt",
            10,
            task_id="python-retest",
            passed=True,
            source="秘密代码",
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="retest",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=True,
            status="correct",
            error_type=None,
            assisted=False,
            mode="training",
        ),
    ]


def keys_in(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_in(item)


def test_report_builds_stable_partitions_with_traceable_sources():
    records = evidence_dataset()
    result = build(mission(), records)

    assert result["schema_version"] == REPORT_SCHEMA_VERSION
    assert result["mission"]["id"] == "mission-1"
    assert result["mission"]["mode"] == "training"
    assert {
        "claims",
        "explanations",
        "practice",
        "independent_retest",
        "skills",
        "jd_skill_coverage",
        "uncertainties",
        "next_actions",
        "limitations",
    } <= set(result)

    claim = result["claims"][0]
    assert claim["status"] == "supported"
    assert claim["author"] == "human"
    assert claim["assessment"]["author"] == "model"
    assert {"claim-1", "material-1", "source-1", "evidence-1", "assessment-claim"} <= set(claim["record_ids"])
    evidence = claim["evidence"][0]
    assert evidence["source_id"] == "source-1"
    assert evidence["commit"] == "abc123"
    assert evidence["path"] == "src/order.py"
    assert evidence["line_start"] == 10
    assert evidence["line_end"] == 18
    assert evidence["association_grain"] == "source"
    assert evidence["shared_with_claim_ids"] == ["claim-1"]
    assert claim["sources"][0]["commit"] == "abc123"

    explanation = result["explanations"][0]
    assert explanation["status"] == "supported"
    assert explanation["author"] == "human"
    assert {citation["record_id"] for citation in explanation["citations"]} == {"evidence-1"}

    assert {item["attempt_id"] for item in result["practice"]} == {"attempt-train", "attempt-transfer"}
    independent = result["independent_retest"]
    assert [item["attempt_id"] for item in independent] == ["attempt-independent"]
    assert independent[0]["basis"] == "explicit"
    assert independent[0]["passed"] is True
    assert "source" not in result["practice"][0]

    families = {item["family_id"]: item for item in result["skills"]}
    assert families["transactional-deduplication"]["training"]["correct_count"] == 1
    assert families["transactional-deduplication"]["transfer"]["correct_count"] == 1
    assert families["transactional-deduplication"]["independent_retest"]["attempt_ids"] == []
    assert families["sequence-initialization"]["independent_retest"]["attempt_ids"] == ["attempt-independent"]

    coverage = {item["skill_id"]: item for item in result["jd_skill_coverage"]}
    # JD/岗位提及 python 与 sql；系统有记录但岗位未提及的技能（如幂等）不进对照表。
    assert set(coverage) == {"python", "sql"}
    assert coverage["python"]["tier"] == "measured"
    assert coverage["python"]["verdict_status"] == "undetermined"
    assert coverage["python"]["evidence_count"] == 1
    assert coverage["sql"]["tier"] == "unrecorded"
    assert coverage["sql"]["record_ids"] == []
    assert all(item["author"] == "rule" for item in result["jd_skill_coverage"])

    assert [item["action"] for item in result["next_actions"]] == [item["action"] for item in recommend(mission(), records)["actions"]]
    for action in result["next_actions"]:
        assert action["author"] == "rule"
        assert action["method"] == "policy.recommend"
    for section in ("claims", "explanations", "practice", "independent_retest", "skills", "uncertainties"):
        for item in result[section]:
            assert item["record_ids"]
            assert item["author"] in AUTHORS
    for item in result["next_actions"] + result["limitations"]:
        assert "record_ids" in item
        assert item["author"] in AUTHORS
    assert not {"score", "percent", "percentage", "mastery", "radar"}.intersection(keys_in(result))


@pytest.mark.parametrize("status", ["paused", "completed", "archived"])
def test_inactive_report_offers_no_live_training(status):
    """非活动任务保留原始观察，但报告不给当前不能开始的动作。"""
    assert build(mission(status=status), evidence_dataset())["next_actions"] == []


def test_reanswering_one_question_does_not_complete_three_project_interviews():
    """同一题的三版回答仍只覆盖一次项目追问。"""
    rows = [
        record("claim", "claim", 0, text="项目说明"),
        record("q", "question", 1, question="解释重试语义"),
        *[record(f"a{n}", "answer", 2 + n, question_id="q", revision=n + 1) for n in range(3)],
    ]
    plan = recommend(mission(), rows)
    assert any(action["track"] == "project_deep_dive" for action in [*plan["actions"], *plan["alternatives"]])


@pytest.mark.parametrize(
    ("gaps", "expected"),
    [
        (["没有说明重复投递怎样避免重复副作用"], "agent-idem-recovery-train"),
        (["评测指标没有扣除无效样本"], "agent-eval-metrics-train"),
        (["还缺一份工具授权示例"], "agent-tool-auth-train"),
        (["引用来源撤销后仍在候选中"], "agent-rag-filter-train"),
        (["工程实现的命名可以再清晰一些"], None),
        (["工具授权和检索过滤都缺边界验证"], None),
        (["storage capacity"], None),
        ([], None),
    ],
)
def test_visible_feedback_opens_only_a_matching_feasible_training(gaps, expected):
    """比较题族、逐条报告按钮以及无法建立唯一关联的输入。"""
    task = mission(role_id="agent-app-dev", profile_revision="2026-11-19.2", role="Agent 应用开发", jd="")
    rows = [
        record("c", "claim", 0, text="这是我的项目"),
        record("q", "question", 1, question="讲讲你的实现"),
        record("a", "answer", 2, question_id="q", text="我的说明"),
        record("f", "assessment", 3, target_id="a", gaps=gaps, strengths=["工具调用清晰"]),
    ]
    report = build(task, rows)
    feedback = report["explanations"][0]["assessment"]
    assert (feedback.get("practice_action") or {}).get("task_id") == expected
    if expected:
        training = next(a for a in report["next_actions"] if a["action"] == "challenge")
        assert training["task_id"] == expected
        assert "f" in training["record_ids"]
        blocked = build(task, rows, {"accounts": {"minutes": {"remaining": 0}}})
        assert "practice_action" not in blocked["explanations"][0]["assessment"]
        replaced = build(task, [*rows, record("f2", "assessment", 4, target_id="a", gaps=[])])
        assert "practice_action" not in replaced["explanations"][0]["assessment"]
        revised = build(task, [*rows, record("a2", "answer", 4, question_id="q", text="我重新说明了边界", revision=2)])
        previous = revised["explanations"][0]["assessment"]
        assert not previous.get("practice_action") and not previous.get("practice_options")
    elif gaps and "工具授权和检索过滤" in gaps[0]:
        options = feedback["practice_options"]
        assert 1 <= len(options) <= 2
        assert all(TASKS[option["task_id"]]["split"] == "train" for option in options)
    elif not gaps:
        assert not feedback.get("practice_options")


def test_latest_wording_orders_equal_priority_exercises_without_asserting_a_diagnosis():
    """题库顺序、反馈时间与相似度不同时，计划与报告给出同一首选并保留依据。"""
    task = mission(role_id="agent-app-dev", profile_revision="2026-11-19.2", role="Agent 应用开发", jd="")
    rows = [record("c", "claim", 0, text="这是我的项目")]
    for n, (gap, expected_id) in enumerate(
        [("按任务统计已经提交的去重请求数", "agent-idem-recovery-train"), ("排除系统故障后的有效测量统计", "agent-eval-metrics-train")]
    ):
        rows.extend(
            [
                record(f"q{n}", "question", 3 * n + 1, question="请说明你的处理过程"),
                record(f"a{n}", "answer", 3 * n + 2, question_id=f"q{n}"),
                record(f"f{n}", "assessment", 3 * n + 3, target_id=f"a{n}", gaps=[gap]),
            ]
        )
        report = build(task, rows)
        training = next(action for action in report["next_actions"] if action["action"] == "challenge")
        feedback = next(item["assessment"] for item in report["explanations"] if f"f{n}" in item["record_ids"])
        assert training["task_id"] == feedback["practice_options"][0]["task_id"] == expected_id
        assert "practice_action" not in feedback
        assert f"f{n}" in training["record_ids"]

    for change in (
        record("revision", "answer", 7, question_id="q1", revision=2),
        record("dispute", "event", 7, question_id="q1", action="dispute_question"),
    ):
        report = build(task, [*rows, change])
        training = next(action for action in report["next_actions"] if action["action"] == "challenge")
        assert training["task_id"] == "agent-idem-recovery-train"
        assert training["record_ids"] == ["f0"]
    blocked = build(task, rows, {"accounts": {"minutes": {"remaining": 0}}})
    assert not any(action["action"] == "challenge" for action in blocked["next_actions"])
    assert all(not item["assessment"].get("practice_options") for item in blocked["explanations"])


def test_claim_without_repository_evidence_is_insufficient():
    records = [record("claim-1", "claim", 0, text="我实现了订单幂等处理。", material_id="material-1")]
    claim = build(mission(), records)["claims"][0]

    assert claim["status"] == "insufficient"
    assert claim["evidence"] == []
    assert claim["sources"] == []
    assert claim["assessment"] is None
    assert any(item["kind"] == "claim_insufficient" for item in build(mission(), records)["uncertainties"])
    assert any("没有仓库证据" in item["text"] for item in build(mission(), records)["limitations"])


def test_self_declared_citation_cannot_promote_claim():
    records = [
        record("claim-1", "claim", 0, text="我实现了订单幂等处理。", material_id="material-1"),
        record(
            "assessment-1",
            "assessment",
            1,
            target_id="claim-1",
            verdict="supported",
            summary="用户说自己实现了。",
            strengths=[],
            gaps=[],
            next_step="补充代码",
            uncertainty="只有自述。",
            evidence_ids=["claim-1"],
            mode="training",
        ),
    ]
    result = build(mission(), records)
    claim = result["claims"][0]

    assert claim["status"] == "insufficient"
    assert claim["assessment"]["verdict"] == "supported"
    assert claim["assessment"]["repository_evidence_ids"] == []
    assert any(item["kind"] == "model_claim_without_repository_evidence" for item in result["uncertainties"])


def test_removing_source_recomputes_claim_and_sources():
    records = evidence_dataset()[:5]
    before = build(mission(), records)
    assert before["claims"][0]["status"] == "supported"

    after = build(mission(), [records[0], records[1]])
    claim = after["claims"][0]
    assert claim["status"] == "insufficient"
    assert claim["evidence"] == []
    assert claim["sources"] == []
    assert set(claim["record_ids"]) == {"material-1", "claim-1"}


def test_active_practice_hides_answers_assessments_and_feedback():
    records = [
        record(
            "attempt-practice",
            "attempt",
            0,
            task_id="java-idempotency",
            passed=True,
            feedback="SECRET_FEEDBACK",
            tests=[{"expected": "SECRET_EXPECTED"}],
            answer=2,
            source="SECRET_SOURCE",
            skill="消息幂等",
            phase="training",
            family_id="transactional-deduplication",
            split="train",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="practice",
        ),
        record(
            "assessment-practice",
            "assessment",
            1,
            target_id="answer-practice",
            verdict="supported",
            summary="SECRET_ASSESSMENT",
            strengths=[],
            gaps=[],
            next_step="SECRET_NEXT",
            uncertainty="SECRET_UNCERTAINTY",
            evidence_ids=["answer-practice"],
            mode="practice",
        ),
        record(
            "question-practice", "question", 2, question="SECRET_QUESTION", evidence_ids=["missing"], uncertainty="SECRET", mode="practice"
        ),
        record(
            "answer-practice",
            "answer",
            3,
            question_id="question-practice",
            text="SECRET_ANSWER",
            mode="practice",
            assisted=False,
            revision=1,
        ),
    ]
    active = build(mission(status="active", mode="practice"), records)
    payload = json.dumps(active, ensure_ascii=False)
    for secret in ("SECRET_FEEDBACK", "SECRET_EXPECTED", "SECRET_SOURCE", "SECRET_ASSESSMENT", "SECRET_QUESTION", "SECRET_ANSWER"):
        assert secret not in payload
    assert "feedback_hidden" not in payload
    assert active["practice"] == []
    assert active["independent_retest"] == []
    assert active["explanations"] == []
    assert active["skills"] == []
    assert any("实战未结束" in item["text"] for item in active["limitations"])

    completed = build(mission(status="completed", mode="practice"), records)
    practice = completed["practice"][0]
    assert practice["attempt_id"] == "attempt-practice"
    assert practice["passed"] is True
    assert not {"answer", "feedback", "tests", "source", "feedback_hidden"}.intersection(practice)
    assert "SECRET_FEEDBACK" not in json.dumps(completed, ensure_ascii=False)
    assert completed["explanations"][0]["answer"] == "SECRET_ANSWER"


@pytest.mark.parametrize("assisted", [True, False])
def test_hint_contaminated_retest_is_not_independent(assisted):
    records = [
        record("hint-1", "hint", 0, task_id="python-boundary", text="同族训练提示", mode="training"),
        record(
            "attempt-1",
            "attempt",
            1,
            task_id="python-retest",
            passed=True,
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="transfer",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=assisted,
            mode="training",
        ),
    ]
    result = build(mission(), records)

    assert result["independent_retest"] == []
    assert result["practice"][0]["attempt_id"] == "attempt-1"
    assert result["practice"][0]["assisted"] is assisted
    assert {"attempt-1", "hint-1"} <= set(result["practice"][0]["record_ids"])
    assert result["skills"][0]["independent_retest"]["attempt_ids"] == []


def test_current_catalog_cannot_promote_legacy_transfer(monkeypatch):
    monkeypatch.setitem(TASKS["python-retest"], "split", "retest")
    monkeypatch.setitem(TASKS["python-retest"], "independent_retest", True)
    records = [
        record(
            "attempt-legacy",
            "attempt",
            0,
            task_id="python-retest",
            passed=True,
            mode="training",
        )
    ]
    result = build(mission(), records)

    assert result["independent_retest"] == []
    assert result["practice"][0]["metadata_source"] == "current_catalog"


@pytest.mark.parametrize("prior_practice", [False, True])
def test_transfer_stays_transfer_when_practice_history_is_hidden(prior_practice):
    """首次迁移及实战后迁移均无独立资格，隐藏实战时不泄露结果。"""
    transfer = record(
        "transfer",
        "attempt",
        1,
        task_id="python-retest",
        phase="retest",
        split="transfer",
        family_id="sequence-initialization",
        grade_version="proofpilot-challenges-v1",
        independent_retest=False,
        hint_level=0,
        assisted=False,
        passed=True,
        mode="training",
    )
    history = [transfer]
    if prior_practice:
        history.insert(
            0,
            record("hidden-practice", "attempt", 0, task_id="python-boundary", mode="practice", passed=True, source="HIDDEN"),
        )
    report = build(mission(), history)

    assert report["independent_retest"] == []
    assert [attempt["attempt_id"] for attempt in report["practice"]] == ["transfer"]
    payload = json.dumps(report)
    assert "HIDDEN" not in payload
    assert "hidden-practice" not in payload


def test_assisted_first_family_retest_is_not_independent_without_hint_record():
    records = [
        record(
            "attempt-assisted",
            "attempt",
            0,
            task_id="python-retest",
            passed=True,
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="transfer",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=True,
            mode="training",
        )
    ]
    result = build(mission(), records)

    assert result["independent_retest"] == []
    assert result["practice"][0]["assisted"] is True
    assert result["skills"][0]["independent_retest"]["attempt_ids"] == []


def test_explicit_retest_with_invalid_submission_is_not_scored():
    """显式复测元数据的无效提交不进入独立复测分母，只在分区计数。"""
    records = [
        record(
            "attempt-invalid",
            "attempt",
            0,
            task_id="python-retest",
            passed=False,
            execution="error",
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="retest",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=True,
            assisted=False,
            mode="training",
        )
    ]
    result = build(mission(), records)
    portfolio = project_portfolio(records)

    assert result["independent_retest"] == []
    assert result["practice"][0]["outcome"] == "invalid_submission"
    assert portfolio["skills"][0]["independent_retests"] == 0
    assert portfolio["skills"][0]["retest_passes"] == 0
    assert result["skills"][0]["unadmitted_retest"]["invalid_submission_count"] == 1


def test_legacy_attempt_without_metadata_uses_catalog_backfill():
    """旧记录缺 skill/phase 时按当前题库回填，旧字段分组随之更准确。"""
    records = [
        record(
            "attempt-legacy",
            "attempt",
            0,
            task_id="java-idempotency",
            passed=True,
            mode="training",
        )
    ]
    portfolio = project_portfolio(records)
    skill = portfolio["skills"][0]

    assert skill["skill"] == "消息幂等"
    assert skill["training_passes"] == 1
    assert skill["last_passed"] is True
    assert skill["attempt_ids"] == ["attempt-legacy"]


def test_not_evaluated_retest_stays_out_of_independent_denominator():
    """E01 未评价契约记录不进入独立复测分母与有效测量统计。"""
    records = [
        record(
            "attempt-timeout",
            "attempt",
            0,
            task_id="python-retest",
            passed=False,
            execution="timeout",
            error_type="timeout",
            status="not_evaluated",
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="retest",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=True,
            assisted=False,
            mode="training",
        )
    ]
    result = build(mission(), records)
    portfolio = project_portfolio(records)

    assert result["independent_retest"] == []
    assert result["practice"][0]["outcome"] == "not_evaluated"
    assert result["practice"][0]["passed"] is None
    assert any(item["kind"] == "not_evaluated" for item in result["uncertainties"])
    assert portfolio["skills"][0]["independent_retests"] == 0
    assert portfolio["skills"][0]["retest_passes"] == 0
    assert portfolio["skills"][0]["last_passed"] is None
    assert portfolio["skills"][0]["attempt_ids"] == ["attempt-timeout"]
    family = result["skills"][0]
    assert family["unadmitted_retest"]["not_evaluated_count"] == 1
    assert family["independent_retest"]["attempt_ids"] == []


def test_not_evaluated_status_beats_claimed_pass():
    """发布边界拒绝未评价且通过的回执；投影同样不把它当有效通过。"""
    records = [
        record(
            "attempt-corrupt",
            "attempt",
            0,
            task_id="python-retest",
            passed=True,
            execution="timeout",
            status="not_evaluated",
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="retest",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=True,
            assisted=False,
            mode="training",
        )
    ]
    result = build(mission(), records)
    portfolio = project_portfolio(records)

    assert result["independent_retest"] == []
    assert result["practice"][0]["passed"] is None
    assert portfolio["skills"][0]["last_passed"] is None
    assert portfolio["skills"][0]["training_passes"] == 0


def test_not_evaluated_does_not_overwrite_latest_measured_result():
    """执行故障保留来源，但不能覆盖最近有效测量。"""
    records = [
        record(
            "attempt-measured",
            "attempt",
            0,
            task_id="python-boundary",
            passed=True,
            status="correct",
            skill="Python 边界条件",
            phase="training",
            family_id="sequence-initialization",
            split="train",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="training",
        ),
        record(
            "attempt-timeout",
            "attempt",
            1,
            task_id="python-boundary",
            passed=False,
            execution="timeout",
            error_type="timeout",
            status="not_evaluated",
            skill="Python 边界条件",
            phase="training",
            family_id="sequence-initialization",
            split="train",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="training",
        ),
    ]
    portfolio = project_portfolio(records)
    skill = portfolio["skills"][0]

    assert skill["attempt_ids"] == ["attempt-measured", "attempt-timeout"]
    assert skill["last_passed"] is True
    assert skill["training_passes"] == 1
    family = {item["family_id"]: item for item in portfolio["family_observations"]}["sequence-initialization"]
    assert family["training"]["correct_count"] == 1
    assert family["training"]["not_evaluated_count"] == 1


def test_system_error_is_not_counted_as_answer_failure_or_independent_result():
    records = [
        record(
            "attempt-timeout",
            "attempt",
            0,
            task_id="python-retest",
            passed=False,
            execution="timeout",
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="retest",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=True,
            assisted=False,
            mode="training",
        )
    ]
    result = build(mission(), records)

    retest = result["practice"][0]
    assert retest["outcome"] == "system_error"
    assert retest["passed"] is None
    assert retest["error_type"] == "timeout"
    assert result["independent_retest"] == []
    family = result["skills"][0]
    assert family["unadmitted_retest"]["system_error_count"] == 1
    assert family["unadmitted_retest"]["incorrect_count"] == 0
    skill = project_portfolio(records)["skills"][0]
    assert skill["independent_retests"] == 0
    assert skill["last_passed"] is None
    correct = record(
        "attempt-correct", "attempt", 0, task_id="python-boundary", skill="Python 边界条件", phase="training", status="correct"
    )
    assert project_portfolio([correct, *records])["skills"][0]["last_passed"] is True
    assert any(item["kind"] == "system_error" for item in result["uncertainties"])


def test_execution_error_is_invalid_submission_not_wrong_answer():
    records = [
        record(
            "attempt-error",
            "attempt",
            0,
            task_id="python-retest",
            passed=False,
            execution="error",
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="transfer",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="training",
        )
    ]
    result = build(mission(), records)

    attempt = result["practice"][0]
    assert attempt["outcome"] == "invalid_submission"
    assert attempt["passed"] is None
    family = result["skills"][0]
    assert family["transfer"]["invalid_submission_count"] == 1
    assert family["transfer"]["incorrect_count"] == 0
    assert any(item["kind"] == "invalid_submission" for item in result["uncertainties"])


def test_same_family_training_does_not_infer_transfer():
    records = [
        record(
            "attempt-train",
            "attempt",
            0,
            task_id="java-idempotency",
            passed=True,
            skill="消息幂等",
            phase="training",
            family_id="transactional-deduplication",
            split="train",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="training",
        ),
        record(
            "attempt-retest",
            "attempt",
            1,
            task_id="java-retest",
            passed=True,
            skill="消息幂等",
            phase="retest",
            family_id="transactional-deduplication",
            split="transfer",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="training",
        ),
    ]
    result = build(mission(), records)

    assert result["independent_retest"] == []
    family = result["skills"][0]
    assert family["training"]["attempt_ids"] == ["attempt-train"]
    assert family["transfer"]["attempt_ids"] == ["attempt-retest"]
    assert family["independent_retest"]["attempt_ids"] == []
    assert "训练通过不推断迁移" in family["note"]
    assert any("0 条不代表能力不足" in item["text"] for item in result["limitations"])


def test_grade_version_is_snapshotted_or_marked_as_current_catalog_projection():
    records = [
        record(
            "attempt-old",
            "attempt",
            0,
            task_id="java-idempotency",
            passed=True,
            phase="training",
            family_id="legacy-family",
            split="train",
            grade_version="proofpilot-challenges-v0",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="training",
        ),
        record(
            "attempt-new",
            "attempt",
            1,
            task_id="python-retest",
            passed=True,
            phase="retest",
            assisted=False,
            mode="training",
        ),
    ]
    result = build(mission(), records)

    old = result["practice"][0]
    assert old["grade_version"] == "proofpilot-challenges-v0"
    assert old["metadata_source"] == "attempt_snapshot"
    assert old["projected_from_current_catalog"] is False
    assert old["missing_metadata_fields"] == []

    current = result["practice"][1]
    assert current["grade_version"] == "proofpilot-challenges-v1"
    assert current["metadata_source"] == "current_catalog"
    assert current["projected_from_current_catalog"] is True
    assert current["missing_metadata_fields"] == ["family_id", "split", "grade_version"]
    assert any("当前题库版本 proofpilot-challenges-v1" in item["text"] for item in result["limitations"])
    assert any(item["kind"] == "grade_projection" for item in result["uncertainties"])


def test_shared_claim_ids_are_reported_as_source_level_association():
    records = [
        record("claim-1", "claim", 0, text="实现幂等", material_id="material-1"),
        record("claim-2", "claim", 1, text="处理并发", material_id="material-1"),
        record(
            "source-1",
            "source",
            2,
            url="https://github.com/example/orders",
            platform="github.com",
            repository="example/orders",
            commit="abc123",
            scanned_files=2,
            candidate_files=2,
            truncated=False,
            claim_ids=["claim-1", "claim-2"],
        ),
        record(
            "evidence-1",
            "evidence",
            3,
            source_id="source-1",
            commit="abc123",
            path="a.py",
            line_start=1,
            line_end=2,
            url="https://github.com/example/orders/blob/abc123/a.py",
            excerpt="a",
            sha256="a",
            status="candidate",
            claim_ids=["claim-1", "claim-2"],
        ),
        record(
            "evidence-2",
            "evidence",
            4,
            source_id="source-1",
            commit="abc123",
            path="b.py",
            line_start=3,
            line_end=4,
            url="https://github.com/example/orders/blob/abc123/b.py",
            excerpt="b",
            sha256="b",
            status="candidate",
            claim_ids=["claim-1", "claim-2"],
        ),
    ]
    result = build(mission(), records)

    for claim in result["claims"]:
        assert claim["status"] == "candidate"
        assert len(claim["evidence"]) == 2
        assert all(item["association_grain"] == "source" for item in claim["evidence"])
        assert all(item["shared_with_claim_ids"] == ["claim-1", "claim-2"] for item in claim["evidence"])
        assert claim["sources"][0]["claim_ids"] == ["claim-1", "claim-2"]
    assert any("来源级" in item["text"] for item in result["limitations"])
    assert any(item["kind"] == "claim_candidate" for item in result["uncertainties"])


def test_portfolio_keeps_strict_fields_and_adds_family_partitions():
    records = [
        record(
            "attempt-train",
            "attempt",
            0,
            task_id="java-idempotency",
            passed=True,
            skill="消息幂等",
            phase="training",
            family_id="transactional-deduplication",
            split="train",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
        ),
        record(
            "attempt-cold-transfer",
            "attempt",
            1,
            task_id="python-retest",
            passed=True,
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="transfer",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
        ),
    ]
    portfolio = project_portfolio(records)
    skills = {item["skill"]: item for item in portfolio["skills"]}
    families = {item["family_id"]: item for item in portfolio["family_observations"]}

    assert skills["Python 边界条件"]["independent_retests"] == 0
    assert families["sequence-initialization"]["transfer"]["attempt_ids"] == ["attempt-cold-transfer"]
    assert families["sequence-initialization"]["independent_retest"]["attempt_ids"] == []
    assert families["sequence-initialization"]["author"] == "rule"
    assert "training" in families["transactional-deduplication"]
    assert "transfer" in families["transactional-deduplication"]
    assert "independent_retest" in families["transactional-deduplication"]
    assert not {"score", "percent", "percentage", "mastery", "radar"}.intersection(keys_in(portfolio))


def test_explicit_retest_metadata_still_counts_in_strict_portfolio_field():
    records = [
        record(
            "attempt-explicit",
            "attempt",
            0,
            task_id="java-retest",
            passed=True,
            skill="消息幂等",
            phase="retest",
            family_id="transactional-deduplication",
            split="retest",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=True,
            assisted=False,
        )
    ]
    result = build(mission(), records)
    portfolio = project_portfolio(records)

    assert result["independent_retest"][0]["basis"] == "explicit"
    assert portfolio["skills"][0]["independent_retests"] == 1


def test_unknown_task_is_uncertainty_not_skill_observation():
    records = [
        record(
            "attempt-unknown",
            "attempt",
            0,
            task_id="missing-task",
            passed=True,
            skill="自定义技能",
            mode="training",
        )
    ]
    result = build(mission(), records)

    assert result["practice"][0]["metadata_source"] == "unknown"
    assert result["practice"][0]["family_id"] is None
    assert result["skills"] == []
    assert any(item["kind"] == "attempt_metadata_incomplete" for item in result["uncertainties"])


def test_report_shows_family_verdict_and_evidence_shortfall():
    """报告按三态展示族级判定；证据不足要说明"需要新题"，不得写成"再答几次"。"""
    declared = record(
        "attempt-1",
        "attempt",
        0,
        task_id="python-retest",
        passed=True,
        skill="Python 边界条件",
        phase="retest",
        family_id="sequence-initialization",
        split="retest",
        grade_version="proofpilot-challenges-v1",
        hint_level=0,
        independent_retest=True,
        assisted=False,
        mode="training",
    )
    result = build(mission(), [declared])

    family = result["skills"][0]
    assert family["verdict"]["status"] == "undetermined"
    assert family["verdict"]["evidence_count"] == 1
    assert family["verdict"]["correct_count"] == 1
    assert family["missing_conditions"] == ("insufficient_clean_observations",)
    assert result["independent_retest"][0]["evidence_blockers"] == []
    assert any("数量仍不足以判定" in item["text"] for item in result["limitations"])
    assert any("继续完成推荐的干净复测" in item["text"] for item in result["limitations"])
    assert not {"remaining_clean_observations", "posterior_mean"}.intersection(keys_in(result))


def test_report_lists_blockers_for_contaminated_retest_attempt():
    """被提示污染的复测作答带阻塞事实进报告，不进独立复测分区，且与 limitations 同源。"""
    records = [
        record("hint-1", "hint", 0, task_id="python-boundary", text="同族训练提示", mode="training"),
        record(
            "attempt-1",
            "attempt",
            1,
            task_id="python-retest",
            passed=True,
            skill="Python 边界条件",
            phase="retest",
            family_id="sequence-initialization",
            split="retest",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=True,
            assisted=False,
            mode="training",
        ),
    ]
    result = build(mission(), records)

    assert result["independent_retest"] == []
    assert result["practice"][0]["evidence_blockers"] == ["hinted"]
    family = result["skills"][0]
    assert family["verdict"]["evidence_count"] == 0
    assert family["missing_conditions"] == ("hinted",)
    assert any("作答前已暴露提示" in item["text"] for item in result["limitations"])
    assert any("0 条不代表能力不足" in item["text"] for item in result["limitations"])


def test_report_family_without_retest_attempts_has_empty_missing_conditions():
    """尚未复测与"复测被阻塞"是两种事实：前者条件列表为空，不冒充证据不足。"""
    records = [
        record(
            "attempt-1",
            "attempt",
            0,
            task_id="python-boundary",
            passed=True,
            skill="Python 边界条件",
            phase="training",
            family_id="sequence-initialization",
            split="train",
            grade_version="proofpilot-challenges-v1",
            hint_level=0,
            independent_retest=False,
            assisted=False,
            mode="training",
        )
    ]
    result = build(mission(), records)

    family = result["skills"][0]
    assert family["verdict"]["evidence_count"] == 0
    assert family["verdict"]["status"] == "undetermined"
    assert family["missing_conditions"] == ()
    assert not any("数量仍不足以判定" in item["text"] for item in result["limitations"])


def test_report_retest_scope_discloses_unobserved_exposure():
    """报告必须明确说明未记录的曝光，不能把任务内统计写成全局独立。"""
    note = build(mission(), [])["retest_scope_note"]
    assert note == RETEST_SCOPE_NOTE
    assert "任务内已记录的作答和提示" in note
    assert "其他任务" in note
    assert "仅浏览未作答" in note
    assert "不能证明" in note


def test_disputed_question_suppresses_existing_assessment_for_every_revision():
    rows = [
        record("q", "question", 0, question="丢包后如何恢复不存在的观测值？"),
        record("a1", "answer", 1, question_id="q", text="无法恢复原始值"),
        record("f1", "assessment", 2, target_id="a1", verdict="contradicted", gaps=["没有恢复数据"]),
        record("a2", "answer", 3, question_id="q", text="这个前提有误", question_disputed=True),
    ]
    explanations = build(mission(), rows)["explanations"]
    assert len(explanations) == 2
    assert all(item["question_disputed"] and item["assessment"] is None for item in explanations)
    assert all("f1" not in item["record_ids"] for item in explanations)

def test_report_does_not_mention_hidden_practice_answers_in_coverage():
    """P2 负例：实战未结束时 practice 回答原文不得进入岗位技能对照的提及阶梯。"""
    rows = [
        record("answer-hidden", "answer", 0, question_id="q1", text="我用 MySQL 分库分表", mode="practice"),
    ]
    active = build(mission(status="active", mode="practice", jd="熟悉 MySQL 数据库"), rows)
    coverage = {item["skill_id"]: item for item in active["jd_skill_coverage"]}
    assert coverage["sql"]["tier"] == "unrecorded"
    assert coverage["sql"]["record_ids"] == []
    assert "answer-hidden" not in json.dumps(active, ensure_ascii=False)
    # 结束后同一回答可见，提及阶梯才升级——证明差异来自可见性过滤而非词表漂移。
    revealed = build(mission(status="completed", mode="practice", jd="熟悉 MySQL 数据库"), rows)
    assert {item["skill_id"]: item for item in revealed["jd_skill_coverage"]}["sql"]["tier"] == "mentioned"
