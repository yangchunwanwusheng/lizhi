"""离线验证逐轮讲评只定位已读原话，评语成句，原话与位置由服务端回填。"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from workflows.contracts import Request, generation_model, workflow_inputs
from workflows.nodes import check_output_node, validate_request_node

SENTENCE = "我们发现表里老是有空行，导致把标题当成数据，这个是我查出来的。"
LONG = SENTENCE * 6 + "线上情况没有统计。"
FIRST = SENTENCE * 4


def request():
    """两条原答，第二条足够长，会被切成两个片段。"""

    return Request(
        purpose="session_feedback",
        mode="training",
        claim="给每一问写一句讲评。",
        evidence=[
            {
                "id": "b1",
                "source_type": "self_declared",
                "path": "本场原话",
                "excerpt": json.dumps(
                    [
                        {
                            "ref": "t1",
                            "stage": "knowledge",
                            "q": "死锁怎么检测？",
                            "a": "靠等待图加心跳确认。",
                        },
                        {
                            "ref": "t2",
                            "stage": "design",
                            "q": "怎么判断子任务没做好？",
                            "a": LONG,
                        },
                    ],
                    ensure_ascii=False,
                ),
            }
        ],
    )


def checked():
    state = validate_request_node(**workflow_inputs(request()))
    return {
        "purpose": "session_feedback",
        "row_blocks": state["row_blocks"],
        "quotes": state["quotes"],
        "offsets": state["offsets"],
        "used_ids": state["ids"],
        "authorized_ids": state["ids"],
    }


PROPOSAL = {
    "turn_ats": ["t1", "t2s1"],
    "turn_grades": ["clear", "partial"],
    "turn_skills": ["permissions-recovery", "state-memory-context"],
    "turn_notes": [
        "你说清了用等待图确认环路的办法。",
        "你讲了发现问题的过程，但没说判定没做好的依据。",
    ],
    "point_ats": ["t1"],
    "point_kinds": ["keep"],
    "point_notes": ["这句给出了可以复用的检测手段。"],
    "point_practices": ["下次先说用什么确认，再说怎么恢复。"],
}


def draft(**override):
    return {f"draft_{key}": value for key, value in {**PROPOSAL, **override}.items()}


def test_long_answer_is_split_and_every_passage_can_be_cited():
    state = validate_request_node(**workflow_inputs(request()))
    assert list(state["row_blocks"]) == ["t1", "t2s1", "t2s2"]
    assert (
        state["quotes"]["t2s1"] == FIRST
        and state["quotes"]["t2s2"] == LONG[len(FIRST) :]
    )
    assert state["offsets"]["t2s2"] == len(FIRST)
    assert state["review_decisions"] == []


def test_feedback_returns_verbatim_quotes_with_original_rows():
    result = check_output_node(**checked(), **draft())
    assert result["ok"], result
    payload = result["payload"]
    first, second = payload["turns"]
    assert first == {
        "at": "t1",
        "quote": "靠等待图加心跳确认。",
        "offset": 0,
        "grade": "clear",
        "skill": "permissions-recovery",
        "note": PROPOSAL["turn_notes"][0],
    }
    assert second["at"] == "t2" and second["quote"] == FIRST and second["offset"] == 0
    assert payload["points"] == [
        {
            "at": "t1",
            "quote": "靠等待图加心跳确认。",
            "offset": 0,
            "kind": "keep",
            "note": PROPOSAL["point_notes"][0],
            "practice": PROPOSAL["point_practices"][0],
        }
    ]
    assert payload["evidence_ids"] == ["b1"] and payload["retrieval_used_ids"] == ["b1"]


def test_points_may_be_empty_when_nothing_is_worth_flagging():
    result = check_output_node(
        **checked(),
        **draft(point_ats=[], point_kinds=[], point_notes=[], point_practices=[]),
    )
    assert result["ok"], result
    assert result["payload"]["points"] == []


def test_two_passages_of_one_answer_keep_only_the_first_note():
    result = check_output_node(
        **checked(),
        **draft(
            turn_ats=["t2s2", "t2s1"],
            turn_grades=["partial", "clear"],
            turn_skills=["rag", "rag"],
            turn_notes=["后一段的评语。", "前一段的评语。"],
        ),
    )
    assert result["ok"], result
    turns = result["payload"]["turns"]
    assert [(row["at"], row["grade"], row["note"]) for row in turns] == [
        ("t2", "partial", "后一段的评语。")
    ]
    assert turns[0]["quote"] == LONG[len(FIRST) :] and turns[0]["offset"] == len(FIRST)


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"turn_grades": ["clear"]}, "feedback_misaligned"),
        ({"turn_skills": ["permissions-recovery"]}, "feedback_misaligned"),
        ({"point_kinds": []}, "feedback_misaligned"),
        (
            {
                "turn_ats": ["t1", "t9"],
                "turn_grades": ["clear", "clear"],
                "turn_skills": ["rag", "rag"],
                "turn_notes": ["甲。", "乙。"],
            },
            "unauthorized_citation",
        ),
        ({"point_ats": ["b1"]}, "unauthorized_citation"),
        (
            {"turn_notes": ["你说清了用等待图确认环路的办法。", "缺依据"]},
            "incomplete_coaching",
        ),
        ({"point_practices": ["先说检测手段"]}, "incomplete_coaching"),
        (
            {"turn_ats": [], "turn_grades": [], "turn_skills": [], "turn_notes": []},
            "output_schema_invalid",
        ),
        ({"turn_grades": ["great", "partial"]}, "output_schema_invalid"),
        ({"turn_skills": ["clear", "rag"]}, "output_schema_invalid"),
    ],
)
def test_misaligned_or_unread_feedback_is_rejected(override, reason):
    result = check_output_node(**checked(), **draft(**override))
    assert not result["ok"] and result["reason"] == reason, result


def test_unread_material_cannot_be_graded():
    args = checked()
    result = check_output_node(**{**args, "used_ids": []}, **draft())
    assert not result["ok"] and result["reason"] == "incomplete_review"


def test_feedback_reads_everything_once_in_training_mode():
    inputs = workflow_inputs(request())
    with pytest.raises(ValueError, match="一次读完"):
        validate_request_node(**{**inputs, "max_tool_calls": 0})
    with pytest.raises(ValueError, match="一次读完"):
        validate_request_node(**{**inputs, "mode": "interview"})


def test_feedback_uses_the_configured_review_model(monkeypatch):
    monkeypatch.setenv("STUDIO_REVIEW_MODEL", "qwen4-max")
    monkeypatch.setenv("MODEL", "qwen3.8-flash")
    assert generation_model(request()) == "qwen4-max"
