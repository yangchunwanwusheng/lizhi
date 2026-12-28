"""答疑和引路用一份更短的契约。同一次调用里先回应他，再把题递回去。"""

import asyncio

import pytest
from openjiuwen.core.foundation.llm import ModelClientConfig, ModelRequestConfig
from pydantic import ValidationError

from workflows import graphs
from workflows.contracts import (
    ASKS,
    GUIDE_ACTIONS,
    GuideTurn,
    InquiryTurn,
    LiveTurn,
    Request,
    generation_model,
    live_contract,
    workflow_inputs,
)
from workflows.nodes import check_output_node

EVIDENCE = [{"id": "reply", "path": "本轮原话", "excerpt": "这个我不会。"}]


def request(actions, **extra):
    return Request(purpose="live_turn", claim="技术交流", evidence=EVIDENCE, answer="这个我不会。",
                   candidates=[{"action": a, "eligible": True} for a in actions], **extra)


def checked(actions, **draft):
    values = {"heard": "说不上来", "reply": "先只看第二次点击。", "line": "后端先查什么？", "evidence_ids": ["reply"], **draft}
    return check_output_node(purpose="live_turn", authorized_ids=["reply"], used_ids=["reply"], allowed_actions=actions,
                             **{f"draft_{k}": v for k, v in values.items()})


def built(monkeypatch, actions, **config):
    seen = {}

    class Captured(Exception):
        pass

    def capture(**kwargs):
        seen.update(kwargs)
        raise Captured

    monkeypatch.setattr(graphs, "LLMCompConfig", capture)
    monkeypatch.setattr(graphs, "ToolComponent", lambda config: graphs.Start())

    async def build():
        graphs.build_workflow(graphs.GraphConfig(
            purpose="live_turn", live_actions=actions, live_medium="text", evidence_ids=["reply"], has_history=False,
            model_client_config=ModelClientConfig(client_provider="OpenAI", api_key="x", api_base="http://127.0.0.1:9/v1"),
            model_request_config=ModelRequestConfig(model="stub").model_copy(update={"model": "stub"}), **config))

    with pytest.raises(Captured):
        asyncio.run(build())
    return seen["output_config"], str(seen["template_content"])


@pytest.mark.parametrize("actions", [["observe", "pivot"], ["explain"]])
def test_both_prompts_disclose_identity(monkeypatch, actions):
    _, prompt = built(monkeypatch, actions)
    assert "AI面试官" in prompt and "不是真人" in prompt


@pytest.mark.parametrize("action", GUIDE_ACTIONS)
def test_only_guiding_uses_the_short_contract(action):
    assert live_contract([action]) is GuideTurn
    assert live_contract([action, "ask"]) is LiveTurn and issubclass(live_contract([action, "pivot", "observe"]), InquiryTurn)


def test_the_single_open_action_is_filled_in():
    assert checked(["hint"])["payload"]["action"] == "hint"
    assert checked(["explain"], reply=None)["ok"]  # 没写回应不丢掉整轮，业务侧会补
    assert not checked(["hint"], line=None)["ok"]
    assert checked(["hint"], evidence_ids=["job"])["reason"] == "unread_citation"


@pytest.mark.parametrize(("action", "example"), [("hint", "【讲明白】"), ("explain", "【问对不对】"), ("reword", "请你换个说法"), ("slower", "想慢一点"), ("harder", "想要难一点")])
def test_each_kind_of_help_carries_only_its_own_examples(monkeypatch, action, example):
    schema, prompt = built(monkeypatch, [action])
    assert example in prompt and prompt.count("这次") >= 1
    assert "action" not in schema["properties"] and schema["required"] == list(schema["properties"])
    assert ("reply" in schema["properties"]) is (action in {"hint", "explain"})
    others = {"【讲明白】", "【问对不对】"} - {example}
    assert not any(other in prompt for other in others)


def test_an_aside_is_answered_in_the_same_call(monkeypatch):
    actions = ["observe", "pivot", "tradeoff"]
    plain, quiet = built(monkeypatch, actions)
    schema, prompt = built(monkeypatch, actions, aside=True, read_answer=True)
    assert "reply" not in plain["properties"] and "又问了你一句" not in quiet
    keys = list(schema["properties"])
    assert keys.index("reply") < keys.index("line") and "clarity" in keys and "又问了你一句" in prompt


@pytest.mark.parametrize("actions", [["observe", "pivot", "tradeoff"], ["ask", "next"], ["next"]])
def test_what_he_waits_for_is_found_before_anything_is_written(monkeypatch, actions):
    """先照抄他等着回的那一句，再选他在问什么，然后才写回应和下一问。"""
    schema, prompt = built(monkeypatch, actions, listen=True)
    keys = list(schema["properties"])
    assert keys[:2] == ["waiting", "asks"] and keys.index("asks") < keys.index("reply") < keys.index("line")
    assert schema["properties"]["asks"]["enum"] == list(ASKS) and "还等着你回" in prompt
    plain, quiet = built(monkeypatch, actions)
    assert not {"waiting", "asks", "reply"} & set(plain["properties"]) and "还等着你回" not in quiet


@pytest.mark.parametrize("actions", [["observe", "pivot", "tradeoff"], ["ask", "next"], ["next"]])
def test_when_he_is_known_to_be_waiting_the_reply_comes_first(monkeypatch, actions):
    """话停在问句上，后端已经听出他在等哪一句：不用再抄一遍，也不能说他没有在问，先把回应写了。"""
    schema, prompt = built(monkeypatch, actions, listen=True, awaiting=("对不对", "做法"))
    keys = list(schema["properties"])
    assert keys[:2] == ["asks", "reply"] and "waiting" not in keys and schema["required"][:2] == ["asks", "reply"]
    assert schema["properties"]["asks"]["enum"] == ["对不对", "做法"] and schema["properties"]["reply"]["minLength"] == 4
    assert "正等着你回" in prompt and "没有在问" not in prompt and "招聘方" not in prompt.split("正等着你回")[1].split("再写line")[0]


def test_with_one_thing_he_can_mean_there_is_nothing_to_choose(monkeypatch):
    schema, prompt = built(monkeypatch, ["ask", "next"], listen=True, awaiting=("题意",))
    assert next(iter(schema["properties"])) == "reply" and "asks" not in schema["properties"] and "asks" not in prompt
    assert "line留空" in prompt and "line留空" not in built(monkeypatch, ["ask", "next"], listen=True, awaiting=("对不对",))[1]


def test_what_he_may_be_asking_is_one_of_the_known_kinds():
    assert request(["ask"], listen=True, awaiting=["做法"]).awaiting == ["做法"]
    with pytest.raises(ValidationError):
        request(["ask"], listen=True, awaiting=["没有在问"])


def test_listening_can_also_hear_that_he_is_stuck(monkeypatch):
    actions = ["observe", "pivot", "hint"]
    prompt = built(monkeypatch, actions, listen=True)[1]
    assert "unknown.hint" in prompt and "candidate_asks.explain" not in prompt
    assert "unknown.hint" not in built(monkeypatch, actions[:2], listen=True)[1]


def test_once_he_is_known_to_be_asking_there_is_nothing_to_find(monkeypatch):
    schema, prompt = built(monkeypatch, ["observe", "pivot"], aside=True)
    assert "waiting" not in schema["properties"] and "还等着你回" not in prompt
    assert "waiting" not in built(monkeypatch, ["hint"], listen=True)[0]["properties"]  # 引路用的短格式不找


@pytest.mark.parametrize(("asks", "kept"), [("题意", True), ("没有在问", False), ("", False)])
def test_only_a_real_question_is_passed_on(asks, kept):
    out = check_output_node(purpose="live_turn", authorized_ids=["reply"], used_ids=["reply"], allowed_actions=["ask", "next"],
                            draft_action="ask", draft_line="", draft_reply="我问的是第二种。", draft_evidence_ids=["reply"],
                            draft_waiting="是同一秒点的吗？", draft_asks=asks)
    assert out["ok"] and ({"waiting", "asks"} <= out["payload"].keys()) is kept


@pytest.mark.parametrize("actions", [["hint"], ["ask", "next"], ["observe", "pivot"]])
def test_the_learned_manner_has_the_last_word(monkeypatch, actions):
    schema, prompt = built(monkeypatch, actions, manner=True)
    assert prompt.rindex("怎么问：{{manner}}") > max(prompt.rindex("{{answer}}"), prompt.rindex("{{claim}}"))
    assert "只问一件事" not in schema["properties"]["line"].get("description", "")
    assert "怎么问" not in built(monkeypatch, actions)[1]
    assert workflow_inputs(request(actions, manner="开口就问。"))["manner"] == "开口就问。"


@pytest.mark.parametrize("actions", [["hint"], ["explain"], ["observe", "pivot"], ["observe", "pivot", "explain", "hint"]])
def test_the_model_writes_nothing_that_is_thrown_away(monkeypatch, actions):
    """他等着听的时候，每多写一个字都是在让他等。写出来的每一项后面都要用上。"""
    schema, prompt = built(monkeypatch, actions)
    assert not {"key", "expect", "observed"} & schema["properties"].keys()
    assert "expect" not in prompt and "observed" not in prompt and "key=" not in prompt


def test_library(monkeypatch):
    _, prompt = built(monkeypatch, ["hint"])
    example = prompt.split("【讲明白】", 1)[1].split("差：", 1)[0]
    assert "只改一个" in prompt and "条件" in prompt and "给全" in prompt
    assert "又借" in example and "为什么" not in example and "你用自己的话" not in example


def test_after_hint(monkeypatch):
    for config in ({"aside": True}, {"listen": True, "awaiting": ("题意",)}):
        _, prompt = built(monkeypatch, ["observe", "pivot"], **config)
        assert "提示过" in prompt and "两问" in prompt


def test_still_trying(monkeypatch):
    _, prompt = built(monkeypatch, ["observe", "pivot", "explain", "hint"])
    assert "没测过" in prompt and "现在补" in prompt and "换个方向" in prompt
    assert "没做过、没参与、不想聊" not in prompt


def test_open_guiding_is_offered_only_when_allowed(monkeypatch):
    _, prompt = built(monkeypatch, ["observe", "pivot", "explain", "hint"])
    assert "candidate_asks.explain" in prompt and "unknown.hint" in prompt
    assert "candidate_asks.explain" not in built(monkeypatch, ["observe", "pivot"])[1]


def test_guiding_uses_the_stronger_model(monkeypatch):
    monkeypatch.setenv("MODEL", "small")
    monkeypatch.setenv("STUDIO_PROBE_MODEL", "strong")
    assert generation_model(request(["hint"])) == "strong" and generation_model(request(["ask"])) == "small"
    assert generation_model(request(["next"], listen=True)) == generation_model(request(["next"], aside="这样说对吗")) == "strong"


def test_the_aside_travels_with_the_request():
    assert workflow_inputs(request(["ask"], aside="这样说对吗"))["aside"] == "这样说对吗"
    assert "aside" not in workflow_inputs(request(["ask"]))
