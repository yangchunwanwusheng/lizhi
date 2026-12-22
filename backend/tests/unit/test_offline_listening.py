"""没有模型时面试官也要听得懂更正分工、质疑前提和跑题，且都不记为有效作答。"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from proofpilot.domain import live_dialogue as live
from proofpilot.domain.reporting.interview_notes import select_answers

STAGE = {"id": "knowledge", "title": "岗位基础", "minutes": 8, "host": "技术面试官"}
PLAN = {"session_id": "s", "stages": [STAGE], "material": {"claim": ""},
        "profile": {"role": "后端开发", "company": "", "jd": "", "goal": ""}}
QUESTION = "缓存和数据库写入不一致时，你会怎么处理？"


async def say(answer, *, online=False, monkeypatch, generate=None):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=online))
    body = SimpleNamespace(answer=answer, oral_only=False, correction_of=None, interaction_mode="text")
    pace = dict(index=0, elapsed=40, budget_seconds=480, spent_seconds=40)
    return await live.respond("m", PLAN, STAGE, [], QUESTION, body, pace, {}, generate)


@pytest.mark.parametrize("answer, intent", [
    ("这不是我写的。", "correct_role"),
    ("这部分是队友做的，我没参与", "correct_role"),
    ("我不同意这个前提。", "amend"),
    ("你问错了，实际没有写缓存", "amend"),
    ("今天天气不错，周末打算去看电影", "refocus"),
])
async def test_offline_hears_the_three_kinds_of_off_script_replies(answer, intent, monkeypatch):
    out = await say(answer, monkeypatch=monkeypatch)
    assert out["decision"]["intent"] == intent and out["control"] and out["answer"] == ""
    assert out["control_text"] == answer and out["followup_question"] != QUESTION
    assert not select_answers([{**out, "turn_id": "t", "session_id": "s"}], "s")
    if intent == "refocus":
        assert QUESTION in out["followup_question"]


@pytest.mark.parametrize("answer", [
    "我会先查数据库的最终状态，再决定是否删缓存。",
    "我不同意直接双写，因为失败窗口里会读到旧值，所以我先写库再删缓存。",
    "鉴权那块不是我写的，我负责缓存，写库后删缓存并重试。",
    "周末批任务会刷新缓存，我负责校验数据。",
    "我没有实现双写，而是写库后删缓存。",
])
async def test_real_answers_still_count(answer, monkeypatch):
    out = await say(answer, monkeypatch=monkeypatch)
    assert not out.get("control") and out["answer"] == answer


async def test_model_outage_still_routes_a_correction(monkeypatch):
    async def broken(*args, **kwargs):
        raise HTTPException(503, "模型暂不可用")

    out = await say("这不是我写的", online=True, monkeypatch=monkeypatch, generate=broken)
    assert out["decision"]["intent"] == "correct_role"
    with pytest.raises(HTTPException):
        await say("我会先查数据库状态。", online=True, monkeypatch=monkeypatch, generate=broken)
