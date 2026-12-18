"""只允许引用被选中的前后两答，按服务端提供的题面机会选择对照。"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from workflows.contracts import Request, workflow_inputs
from workflows.nodes import check_output_node, validate_request_node


def inputs():
    def answer(name, key):
        return {
            "id": name,
            "path": "本人回答",
            "source_type": "self_declared",
            "excerpt": json.dumps({"question": "你做了什么？", "answer": {key: "我复测过。"}}),
        }

    return workflow_inputs(
        Request(
            purpose="practice_compare",
            mode="training",
            claim="练习分工",
            candidates=[{"action": "guided", "eligible": True}],
            evidence=[answer("before", "上次第1段"), answer("after", "这次第1段")],
        )
    )


@pytest.mark.parametrize("field", ["未授权", "这次第1段", "上次第0段", "上次第2段"])
def test_reject_wrong_source_shape(field):
    data = inputs()
    data["evidence"][0]["excerpt"] = json.dumps({"question": "题", "answer": {field: "回答"}})
    with pytest.raises(ValueError):
        validate_request_node(**data)


@pytest.mark.parametrize(
    "change, reason",
    [
        ({}, None),
        ({"draft_before_ref": "这次第1段"}, "invalid_pair_ref"),
        ({"draft_after_ref": "这次第2段"}, "invalid_pair_ref"),
        ({"draft_opportunity": "parallel"}, "invalid_angle"),
        ({"authorized_ids": ["before", "after", "other"]}, "invalid_pair"),
        ({"used_ids": ["after"]}, "invalid_pair"),
    ],
)
def test_require_both_original_answers_and_allowed_angle(change, reason):
    verified = validate_request_node(**inputs())
    args = {
        "purpose": "practice_compare",
        "row_blocks": verified["row_blocks"],
        "allowed_actions": verified["allowed_actions"],
        "used_ids": verified["ids"],
        "authorized_ids": verified["ids"],
        "draft_opportunity": "guided",
        "draft_before_ref": "上次第1段",
        "draft_after_ref": "这次第1段",
        "draft_observation": "追问中明确询问本人做了什么。",
        "draft_next_question": "如何复测？",
        "draft_evidence_ids": ["before", "after"],
    }
    result = check_output_node(**{**args, **change})
    assert result["ok"] is (reason is None), result
    if reason:
        assert result["reason"] == reason
