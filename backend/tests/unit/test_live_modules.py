from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from proofpilot.domain import interview_plan as agenda
from proofpilot.domain.studio_interview import active_seconds, change_clock

LABS = {
    "retries": {"title": "防止重复投递", "skill_id": "permissions-recovery", "kind": "python", "split": "train"},
    "retrieval": {"title": "撤销后的引用", "skill_id": "rag", "kind": "python", "split": "train"},
}
SCAN = {
    "scan_id": "demo",
    "repository": "test/orders",
    "evidence_origin": "example",
    "counterfactual_probes": [
        {"question": "消息入队在提交前会怎样？", "path": "jobs.py", "skill_domain": "permissions-recovery"}
    ],
}


def preview(minutes=45, scan=SCAN, contribution="我做了异步订单的去重", role="后端开发", **live):
    query = agenda.PlanningInput(
        profile={"role": role, "track": "rounds", "interviewer": "panel", "contribution": contribution},
        minutes=minutes,
        live=live,
    )
    source = agenda.material(query.profile, scan, [])
    choices = agenda.plan_catalog(query, source, scan, LABS)
    return agenda.recommend(query, source, choices), query


def ids(parts):
    return [item["id"] for item in parts]


def test_openings_require_a_task():
    _, query = preview(practice="code")
    request = agenda.ConfirmedPlan(**query.model_dump(), stages=[{"id": "code", "minutes": 45}])
    plan = agenda.build_plan(request, SCAN, LABS, [])
    assert "没有题面" in plan["stages"][0]["opening"]


def test_material_and_goal_determine_modules():
    with_source, _ = preview()
    assert "project" in ids(with_source)
    assert "code" in ids(with_source)
    assert ids(with_source)[-1] == "questions"
    minimal, _ = preview(scan=None, contribution="", role="技术产品经理")
    assert not {"resume", "project", "code", "vibe"}.intersection(ids(minimal))
    brief, _ = preview(minutes=3, kind="challenge")
    assert ids(brief) == ["project"]
    single, _ = preview(minutes=15, kind="sprint", round="hr")
    assert not {"code", "project", "knowledge", "vibe"}.intersection(ids(single))
    verbal, _ = preview(practice="oral")
    assert not {"code", "vibe"}.intersection(ids(verbal))
    lead, _ = preview(focus="design", practice="vibe")
    assert "vibe" in ids(lead) and "code" not in ids(lead)
    assert sum(s["minutes"] for s in lead) == 45
    assert next(x["minutes"] for x in lead if x["id"] == "design") > next(
        x["minutes"] for x in with_source if x["id"] == "design"
    )


def test_each_user_selected_module_keeps_its_time_and_order():
    _, q = preview()
    values = q.model_dump()
    values["stages"] = [{"id": "design", "minutes": 31}, {"id": "intro", "minutes": 14}]
    r = agenda.ConfirmedPlan(**values)
    plan = agenda.build_plan(r, None, LABS, [])
    assert [(v["id"], v["minutes"]) for v in plan["stages"]] == [("design", 31), ("intro", 14)]
    assert plan["live"]["kind"] == "full"
    with pytest.raises(ValidationError):
        agenda.ConfirmedPlan(**{**values, "stages": [{"id": "intro", "minutes": 23}, {"id": "intro", "minutes": 22}]})


def test_linked_coding_consumes_interview_time_but_user_pause_does_not():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    clock = change_clock(None, "start", 45, start)
    clock = change_clock(clock, "pause", None, start + timedelta(minutes=5))
    assert active_seconds(clock, start + timedelta(minutes=6)) == 300
    clock["challenge"] = {
        "workbench": True,
        "counts_in_session": True,
        "opened_at": (start + timedelta(minutes=5)).isoformat(),
    }
    assert active_seconds(clock, start + timedelta(minutes=7)) == 420
    back = change_clock(clock, "resume", None, start + timedelta(minutes=7))
    assert active_seconds(back, start + timedelta(minutes=8)) == 480
    assert "challenge" not in back


def test_code_entered_from_a_previous_question_counts_even_before_handback_answer():
    clock = {
        "stage_index": 1,
        "stage_history": [],
        "session_id": "s",
        "stage_start": 45,
        "status": "running",
        "revision": 8,
    }
    parts = [{"id": "knowledge", "minutes": 1}, {"id": "code", "minutes": 4}]
    plan = {"live": {"kind": "full"}, "stages": parts}
    row = {
        "turn_id": "k",
        "stage_id": "knowledge",
        "session_id": "s",
        "challenge_receipt": {"mode": "code", "session_id": "s", "attempt_id": "a"},
    }
    changed = agenda.move_stage(clock, plan, 155, [row], finishing=True)
    event = changed["stage_history"][-1]
    assert event["status"] == "completed" and event["turns"] == 0 and event["execution_turn_id"] == "k"
    assert (
        agenda.move_stage(clock, plan, 156, [{**row, "session_id": "other"}], finishing=True)["stage_history"][-1][
            "status"
        ]
        == "skipped"
    )


def test_displayed_duration_is_conserved_across_fractional_stage_boundaries():
    clock = {
        "stage_index": 0,
        "stage_history": [],
        "stage_start": 0,
        "session_id": "s",
        "status": "running",
        "revision": 1,
    }
    plan = {"stages": [{"id": "intro"}, {"id": "match"}, {"id": "questions"}]}
    for value in (40.6, 90.3):
        clock = agenda.move_stage(clock, plan, value, [])
    history = agenda.move_stage(clock, plan, 143.1, [], finishing=True)["stage_history"]
    assert [item["seconds"] for item in history] == [40, 50, 53]


def test_question_period_keeps_its_own_budget_if_earlier_stages_finish_early():
    parts = [{"id": "resume", "minutes": 44}, {"id": "questions", "minutes": 1}]
    plan = {"live": {"kind": "full"}, "stages": parts}
    clock = {"session_id": "s", "stage_index": 1, "stage_history": [], "duration_minutes": 45}
    for start, expected in ((46, 60), (2664, 36), (2702, 0)):
        clock["stage_start"] = start
        pace = agenda.stage_progress(clock, plan, start, [])
        assert pace["budget_seconds"] == expected
    # 提前转场后仍可继续提问。超出反问时长不强制结束，也不记为全场已超时。
    clock["stage_start"] = 46
    pace = agenda.stage_progress(clock, plan, 118, [])
    assert pace["spent_seconds"] == 72 and "本场预计时间已到" not in pace["advice"]
    assert "补充" in pace["advice"] or "收尾" in pace["advice"]


def test_spare_time_redistributed_to_substantive_interview_not_question_period():
    plan = {"live": {"kind": "full"}, "stages": [
        {"id": "resume", "minutes": 21}, {"id": "design", "minutes": 22}, {"id": "questions", "minutes": 2}
    ]}
    clock = {"session_id": "s", "stage_index": 1, "stage_history": [], "duration_minutes": 45, "stage_start": 60}
    assert agenda.stage_progress(clock, plan, 70, [])["budget_seconds"] == 42 * 60
