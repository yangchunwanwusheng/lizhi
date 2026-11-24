"""评估文本的结构键占位项不能进入报告或持久化记录。"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from proofpilot.domain.contracts import validate_result
from proofpilot.domain.jobs import require_result
from proofpilot.domain.projections import record_dict
from proofpilot.domain.reporting.report import _assessment_item


def assessment(**overrides):
    value = {
        "summary": "回答说明了事务边界，但没有独立测试证据。",
        "verdict": "insufficient",
        "evidence_ids": ["evidence-1"],
        "strengths": ["说明了事务内的唯一键约束。", "summary"],
        "gaps": ["未说明冲突后的结果读取。", "The summary omits retry behavior.", "next_step", "verdict"],
        "next_step": "补充并发冲突后的结果读取测试。",
        "uncertainty": "uncertainty",
    }
    value.update(overrides)
    return value


def test_new_assessment_removes_only_exact_schema_key_items():
    value = assessment(uncertainty="无法确认异常处理是否经过并发测试。")

    accepted = validate_result("assessment", value, allowed_ids={"evidence-1"})

    assert accepted["gaps"] == ["未说明冲突后的结果读取。", "The summary omits retry behavior."]
    assert accepted["strengths"] == ["说明了事务内的唯一键约束。"]
    assert value["gaps"][-1] == "verdict"


def test_job_result_preflight_returns_the_cleaned_assessment_for_persistence():
    accepted = require_result("assessment", assessment(uncertainty="待验证并发测试覆盖。"))

    assert accepted["gaps"] == ["未说明冲突后的结果读取。", "The summary omits retry behavior."]
    assert accepted["strengths"] == ["说明了事务内的唯一键约束。"]


@pytest.mark.parametrize("field", ["summary", "next_step", "uncertainty"])
def test_new_assessment_rejects_scalar_schema_key_artifact(field):
    value = assessment(uncertainty="有待确认的不确定性。")
    value[field] = field

    with pytest.raises(ValueError, match="字段名占位项"):
        validate_result("assessment", value)


def test_report_projection_hides_historical_schema_key_items_but_keeps_feedback():
    projected = _assessment_item(
        {
            "id": "assessment-1",
            "data": assessment(
                summary="summary",
                next_step="next_step",
                uncertainty="uncertainty",
            ),
        }
    )

    assert projected["gaps"] == ["未说明冲突后的结果读取。", "The summary omits retry behavior."]
    assert projected["strengths"] == ["说明了事务内的唯一键约束。"]
    assert projected["summary"] is None
    assert projected["next_step"] is None
    assert projected["uncertainty"] is None


def test_mission_detail_record_projection_cleans_legacy_feedback_without_mutating_row():
    data = assessment(
        summary="summary",
        next_step="next_step",
        uncertainty="uncertainty",
        gaps=["有意义的缺口", "   ", "gaps"],
        context_ids=["question-1"],
    )
    row = SimpleNamespace(
        id="assessment-1",
        kind="assessment",
        data=data,
        created_at=datetime(2026, 11, 19, tzinfo=UTC),
    )

    projected = record_dict(row)

    assert projected["data"]["summary"] is None
    assert projected["data"]["next_step"] is None
    assert projected["data"]["uncertainty"] is None
    assert projected["data"]["gaps"] == ["有意义的缺口"]
    assert projected["data"]["context_ids"] == ["question-1"]
    assert row.data is data
    assert row.data["gaps"] == ["有意义的缺口", "   ", "gaps"]


def test_next_step_may_be_explicitly_empty_but_cannot_be_missing_or_blank():
    value = assessment(uncertainty="只能核对静态代码。", next_step="")
    assert validate_result("assessment", value, allowed_ids={"evidence-1"})["next_step"] == ""
    for invalid in (None, "   ", "next_step"):
        value["next_step"] = invalid
        with pytest.raises(ValueError):
            validate_result("assessment", value, allowed_ids={"evidence-1"})
    del value["next_step"]
    with pytest.raises(ValueError):
        validate_result("assessment", value, allowed_ids={"evidence-1"})
