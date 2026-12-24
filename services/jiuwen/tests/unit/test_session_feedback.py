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
    return {"told": "他说的意思。", "lacks": "" if grade == "clear" else "怎么", "at": at, "fault": "none", "premise": "",
            "grade": grade, "skill": skill, "note": note}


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


def built(monkeypatch, refs, decisions=()):
    """只要看发给模型的结构约束，不必把整张图接上运行时。"""
    seen = {}

    class Captured(Exception):
        pass

    def capture(**kwargs):
        seen.update(kwargs)
        raise Captured

    monkeypatch.setattr(graphs, "LLMCompConfig", capture)
    monkeypatch.setattr(graphs, "ToolComponent", lambda config: graphs.Start())
    async def build():
        # SDK建图时要拿当前事件循环，别的用例跑完后主线程里可能已经没有。
        graphs.build_workflow(graphs.GraphConfig(
            purpose="session_feedback",
            model_client_config=ModelClientConfig(client_provider="OpenAI", api_key="x", api_base="http://127.0.0.1:9/v1"),
            model_request_config=ModelRequestConfig(model="qwen3.7-plus"),
            evidence_ids=["b1"], has_history=False, review_refs=refs, review_decisions=decisions,
        ))

    with pytest.raises(Captured):
        asyncio.run(build())
    return seen["output_config"]["properties"]


def test_the_schema_asks_for_every_answer_and_allows_one_per_segment(monkeypatch):
    turns = built(monkeypatch, ("t1", "t2s1", "t2s2"))["turns"]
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


CODE = "while _tries:\n    _tries -= 1\n    if not _tries:\n        raise"
ASKED = "如果把判断反过来，举一个结果会不一样的情况。"


def grouped(candidates=(), **override):
    """同一道原题答了两次，前后各有一条别处的回答，另带题面源码。"""
    rows = [
        {"ref": "c1", "stage": "project", "q": "你负责哪部分？", "a": "重试和退避都是我写的。"},
        {"ref": "t3v1", "stage": "project", "q": ASKED, "a": "没太明白。"},
        {"ref": "t3v2", "stage": "project", "q": ASKED, "asked": "tries传几时不进循环？", "hint": 2,
         "a": "一直报错时，原来次数用完才抛，反过来第一次失败就抛了。"},
        {"ref": "c4", "stage": "project", "q": "还有别的吗？", "a": "没有了。"},
    ]
    evidence = [
        {"id": "code", "source_type": "repository", "path": "retry/api.py", "excerpt": CODE},
        {"id": "b1", "source_type": "self_declared", "path": "本场原话", "excerpt": json.dumps(rows, ensure_ascii=False)},
    ]
    return Request(**{"purpose": "session_feedback", "mode": "training", "claim": "评这道题。",
                      "evidence": evidence, "candidates": list(candidates), **override})


CHECK = {"action": "check_gap", "eligible": True, "detail": "核对一条缺口"}


def state_of(req):
    state = validate_request_node(**workflow_inputs(req))
    return state, {"purpose": "session_feedback", "row_blocks": state["row_blocks"], "quotes": state["quotes"],
                   "offsets": state["offsets"], "used_ids": state["ids"], "authorized_ids": state["ids"]}


def test_answers_to_one_question_are_graded_once_against_the_original(monkeypatch):
    state, given = state_of(grouped())
    # 源码是依据，不是他说的话，所以没有可引用的行号。
    assert list(state["row_blocks"]) == ["c1", "t3v1", "t3v2", "c4"] and set(state["ids"]) == {"code", "b1"}
    result = check_output_node(**given, **draft(turns=[turn("t3v2"), turn("t3v1", "missing")], points=[]))
    assert result["ok"], result
    assert [(row["at"], row["grade"]) for row in result["payload"]["turns"]] == [("t3v2", "clear")]

    turns = built(monkeypatch, tuple(state["row_blocks"]))["turns"]
    assert turns["minItems"] == 1 and turns["items"]["properties"]["at"]["enum"] == ["t3v1", "t3v2"]


@pytest.mark.parametrize("override", [{"turns": [turn("c1")], "points": []}, {"turns": [turn("t3v2")], "points": [point("c4")]}])
def test_words_from_another_question_are_context_and_never_graded(override):
    result = check_output_node(**state_of(grouped())[1], **draft(**override))
    assert not result["ok"] and result["reason"] == "unauthorized_citation", result


def test_source_alone_is_not_an_answer():
    alone = [{"id": "code", "source_type": "repository", "path": "retry/api.py", "excerpt": CODE}]
    with pytest.raises(ValueError, match="至少一条有效原答"):
        state_of(grouped(evidence=alone))


def gap(where="t3v2", verdict="said", reason="你说清了原来用完次数才抛，反过来第一次失败就抛。", grade="clear"):
    values = {"advice": "none", "told": "两种写法抛出的时机不同。", "need": "结果会不一样的情况", "by": "" if verdict == "stands" else "一直报错时", "where": where,
              "verdict": verdict, "grade": grade, "reason": reason}
    return {f"draft_{key}": value for key, value in values.items()}


def test_a_gap_check_points_at_the_words_that_already_cover_it(monkeypatch):
    state, given = state_of(grouped([CHECK]))
    assert state["review_decisions"] == ["check_gap"]
    result = check_output_node(**given, **gap())
    assert result["ok"], result
    check = result["payload"]["check"]
    assert (check["at"], check["verdict"], check["grade"]) == ("t3v2", "said", "clear")
    assert check["quote"].startswith("一直报错时") and check["offset"] == 0

    # 别处说过的话也能用来撤掉缺口，一处都没有时才选none。
    where = built(monkeypatch, tuple(state["row_blocks"]), ("check_gap",))["where"]
    assert where["enum"] == ["c1", "t3v1", "t3v2", "c4", "none"]
    kept = check_output_node(**given, **gap("none", "stands", "你还没举出结果不同的情况。", "partial"))
    assert kept["ok"] and kept["payload"]["check"]["at"] is None, kept


@pytest.mark.parametrize(("where", "verdict", "reason"), [
    ("none", "said", "invalid_support"),
    ("t9", "said", "unauthorized_citation"),
])
def test_a_gap_check_cannot_claim_words_that_are_not_there(where, verdict, reason):
    result = check_output_node(**state_of(grouped([CHECK]))[1], **gap(where, verdict))
    assert not result["ok"] and result["reason"] == reason, result
