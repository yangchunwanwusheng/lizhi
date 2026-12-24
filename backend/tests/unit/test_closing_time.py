"""反问要留得出时间：排计划时先给它留位置，面到后面时间不够了，没开始的环节让给它。"""

from types import SimpleNamespace as Row

import pytest

from proofpilot.domain import interview_plan as agenda
from proofpilot.domain import live_dialogue
from tests.unit.test_live_modules import SCAN, ids, preview

FLOOR = {15: 2, 20: 2, 30: 3, 45: 3, 60: 4}


@pytest.mark.parametrize("minutes", FLOOR)
@pytest.mark.parametrize("focus", ["balanced", "project", "design", "communication"])
@pytest.mark.parametrize("material", [SCAN, None], ids=["有源码", "没有源码"])
def test_every_length_leaves_time_for_his_questions(minutes, focus, material):
    parts, _ = preview(minutes=minutes, scan=material, focus=focus)
    assert ids(parts)[-1] == "questions" and parts[-1]["minutes"] >= 2
    assert sum(s["minutes"] for s in parts) == minutes and min(s["minutes"] for s in parts) >= 2
    if focus == "balanced" and material:
        assert parts[-1]["minutes"] >= FLOOR[minutes]


def walk(minutes, answer, *, long=(None, 0)):
    """照着计划面一场：每答用answer秒，long里那个环节的第一答特别长。返回到反问时还剩几秒、聊过哪些环节、最后的场次状态。"""
    parts, _ = preview(minutes=minutes)
    plan = {"session_id": "s", "live": {"kind": "full"}, "profile": {"language": "zh"}, "material": {}, "stages": [{**s, "title": s["id"], "host": "面试官"} for s in parts]}
    records, seen, elapsed = [Row(kind="interview_plan", data=plan)], [], 0
    clock = {"session_id": "s", "stage_index": 0, "stage_history": [], "stage_start": 0, "duration_minutes": minutes, "status": "running", "revision": 1}
    while elapsed < minutes * 60:
        now = agenda.plan_for(records, clock)
        stage = agenda.current_stage(now, clock)
        if stage["id"] == "questions":
            return minutes * 60 - elapsed, seen, clock
        spent = long[1] if stage["id"] == long[0] and stage["id"] not in seen else answer
        elapsed += spent
        turns = [r.data for r in records if r.kind == "counterfactual_turn"]
        pace = {**agenda.stage_progress(clock, now, elapsed, turns), "elapsed": elapsed}
        _, allowed, _ = live_dialogue.transition_options(now, stage, turns, pace, None, Row(oral_only=True, correction_of=None))
        turn = {"turn_id": f"t{len(turns)}", "session_id": "s", "stage_id": stage["id"], "answer": "做法" * 20, "question": "问", "answer_seconds": spent, "end_elapsed": elapsed, "oral_only": True}
        records.append(Row(kind="counterfactual_turn", data=turn, id=turn["turn_id"]))
        if stage["id"] not in seen:
            seen.append(stage["id"])
        if "next" in allowed and "ask" not in allowed:
            clock = agenda.move_stage(clock, now, elapsed, [*turns, turn])
    return 0, seen, clock


@pytest.mark.parametrize("minutes", FLOOR)
@pytest.mark.parametrize("answer", [30, 50, 75, 110, 150])
def test_an_ordinary_interview_reaches_his_questions(minutes, answer):
    left, _, _ = walk(minutes, answer)
    assert left >= 100


@pytest.mark.parametrize(("minutes", "answer", "long"), [
    (20, 110, ("intro", 480)), (30, 110, ("resume", 630)), (30, 150, ("code", 810)), (45, 150, ("code", 1215)), (45, 110, ("code", 1215)), (60, 150, ("resume", 1260)),
])
def test_when_one_part_runs_over_the_unopened_ones_give_way(minutes, answer, long):
    left, seen, clock = walk(minutes, answer, long=long)
    assert left >= 60
    given = [c["title"] for c in clock["replans"][-1]["changes"]]
    assert given and not set(given) & set(seen) and all(c["to"] == 0 for c in clock["replans"][-1]["changes"])
    assert clock["replans"][-1]["why"] == "时间不多了，先留给你反问"


def test_nothing_is_given_up_while_there_is_time():
    _, seen, clock = walk(45, 75)
    parts, _ = preview(minutes=45)
    assert seen == ids(parts)[:-1] and not any(c["to"] == 0 for r in clock.get("replans", ()) for c in r["changes"])
