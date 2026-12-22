"""离线验证逐轮讲评只定位已读原话，评语成句，原话与位置由服务端回填。"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from openjiuwen.core.foundation.llm import ModelClientConfig, ModelRequestConfig

from workflows import graphs
from workflows.contracts import Request, generation_model, workflow_inputs
from workflows.episode_review import _parts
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


def turn(at, grade="clear", note="你说清了做法。", skill="rag"):
    return {"at": at, "fault": "none", "premise": "", "grade": grade, "skill": skill, "note": note}


def point(at, kind="keep", note="这句给出了可以复用的检测手段。", practice="下次先说用什么确认，再说怎么恢复。"):
    return {"at": at, "kind": kind, "note": note, "practice": practice, "know": "", "say": "",
            "variant": ""}


PROPOSAL = {
    "turns": [
        turn("t1", "clear", "你说清了用等待图确认环路的办法。", "permissions-recovery"),
        turn("t2s1", "partial", "你讲了发现问题的过程，但没说判定没做好的依据。", "state-memory-context"),
    ],
    "points": [point("t1")],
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
    assert first == {**PROPOSAL["turns"][0], "quote": "靠等待图加心跳确认。", "offset": 0}
    assert second["at"] == "t2" and second["quote"] == FIRST and second["offset"] == 0
    assert payload["points"] == [{**PROPOSAL["points"][0], "quote": "靠等待图加心跳确认。", "offset": 0}]
    assert payload["evidence_ids"] == ["b1"] and payload["retrieval_used_ids"] == ["b1"]


def test_points_may_be_empty_when_nothing_is_worth_flagging():
    result = check_output_node(**checked(), **draft(points=[]))
    assert result["ok"], result
    assert result["payload"]["points"] == []


def test_two_passages_of_one_answer_keep_only_the_first_note():
    result = check_output_node(
        **checked(), **draft(turns=[turn("t2s2", "partial", "后一段的评语。"), turn("t2s1", "clear", "前一段的评语。")])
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
        ({"turns": [turn("t1"), turn("t9")]}, "unauthorized_citation"),
        ({"points": [point("b1")]}, "unauthorized_citation"),
        ({"turns": [turn("t1", note="缺依据")]}, "incomplete_coaching"),
        ({"points": [point("t1", practice="先说检测手段")]}, "incomplete_coaching"),
        ({"turns": []}, "output_schema_invalid"),
        ({"turns": [turn("t1", "great")]}, "output_schema_invalid"),
        ({"turns": [turn("t1", skill="clear")]}, "output_schema_invalid"),
    ],
)
def test_misaligned_or_unread_feedback_is_rejected(override, reason):
    result = check_output_node(**checked(), **draft(**override))
    assert not result["ok"] and result["reason"] == reason, result


def test_code_in_an_answer_does_not_split_a_sentence():
    spoken = "扣减用的是 update stock set n=n-1 where id=? and n>0 这条语句，靠行锁避免超卖。" * 3
    for piece in _parts(spoken)[1:]:
        assert piece.startswith("扣减用的是"), piece


def test_the_schema_asks_for_every_answer_and_allows_one_per_segment(monkeypatch):
    seen = {}

    class Captured(Exception):
        pass

    def capture(**kwargs):
        seen.update(kwargs)
        raise Captured

    # 只要看发给模型的结构约束，不必把整张图接上运行时。
    monkeypatch.setattr(graphs, "LLMCompConfig", capture)
    monkeypatch.setattr(graphs, "ToolComponent", lambda config: graphs.Start())
    async def build():
        # SDK建图时要拿当前事件循环，别的用例跑完后主线程里可能已经没有。
        graphs.build_workflow(graphs.GraphConfig(
            purpose="session_feedback",
            model_client_config=ModelClientConfig(client_provider="OpenAI", api_key="x", api_base="http://127.0.0.1:9/v1"),
            model_request_config=ModelRequestConfig(model="qwen3.7-plus"),
            evidence_ids=["b1"], has_history=False, review_refs=("t1", "t2s1", "t2s2"),
        ))

    with pytest.raises(Captured):
        asyncio.run(build())
    turns = seen["output_config"]["properties"]["turns"]
    # 长答分段时按段各评一次不能让整次生成失败。
    assert turns["minItems"] == 2 and turns["maxItems"] == 3
    assert turns["items"]["properties"]["at"]["enum"] == ["t1", "t2s1", "t2s2"]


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
