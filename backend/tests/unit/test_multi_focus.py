"""Issue #106：多个练习重点各自成为考察方向，时长不够时按点选顺序取舍。"""
from proofpilot.domain import interview_objectives

PRIORITY = "熟悉向量检索和召回评测\n了解幂等与重试设计"


def plan(minutes):
    return interview_objectives.plan_objectives(
        {"role": "后端开发", "jd": ""}, {"dossier": {"priority": PRIORITY}}, minutes)


def test_each_selected_line_keeps_its_own_quote_in_pick_order():
    assert [o["quote"] for o in plan(15)] == PRIORITY.split("\n")
    assert [o["quote"] for o in plan(3)] == PRIORITY.split("\n")[:1]


def test_selected_lines_spread_over_stages():
    stages = [{"id": "knowledge", "opening": "a", "reason": ""}, {"id": "resume", "opening": "b", "reason": ""}]
    interview_objectives.bind(stages, plan(15))
    assert [s["objective_ref"]["quote"] for s in stages] == PRIORITY.split("\n")
