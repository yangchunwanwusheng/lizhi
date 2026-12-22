"""纯控制与实质补充的边界，以及撤回时的预备任务隔离。"""
import asyncio

import pytest

from proofpilot.domain.answer_preparation import PreparedAnswers, Submission
from proofpilot.domain.interview_control import duty_only, user_change_only


@pytest.mark.parametrize("text,expected", [
    ("请换个方向。", True),
    ("这题先跳过。", True),
    ("我想聊别的。", True),
    ("我先换个请求编号，再查询原记录。", False),
    ("你刚才说换个方向，我当时先核对了回执。", False),
    ("换个方向不是我的意思，我负责页面展示。", False),
    ("换个方向吧。我负责的部分会先检查状态。", False),
])
def test_change_requires_whole_control(text, expected):
    assert user_change_only(text) is expected


@pytest.mark.parametrize("text,quote,expected", [
    ("更正一下，我负责页面展示。", "我负责页面展示", True),
    ("后端由同事负责，我负责页面展示。", "我负责页面展示", True),
    ("我负责页面展示。我先核对请求号，再显示结果。", "我负责页面展示", False),
    ("更正一下，我负责页面展示。如果回包超时，我会保留待确认。", "我负责页面展示", False),
    ("我负责页面展示。", "我负责后端调度", False),
    ("我负责页面展示和回执核对。", "我负责页面展示", False),
])
def test_duty_quote_does_not_erase_substantive_answer(text, quote, expected):
    assert duty_only(text, quote) is expected


@pytest.mark.asyncio
async def test_withdraw_cancels_only_selected_session():
    pool = PreparedAnswers(ttl=60)
    gate = asyncio.Event()
    cancelled = []

    async def work(name):
        try:
            await gate.wait()
            return {"name": name}
        except asyncio.CancelledError:
            cancelled.append(name)
            raise

    first = Submission(1, "m1", "s1", 1, "a")
    other = Submission(2, "m2", "s2", 1, "b")
    assert pool.start(first, "a", lambda: work("first"))
    assert pool.start(other, "b", lambda: work("other"))
    await asyncio.sleep(0)
    pool.withdraw(1, "m1", ["s1"])
    await asyncio.sleep(0)
    assert cancelled == ["first"]
    assert not pool.waiting(first) and pool.waiting(other)
    assert not pool.start(first, "a", lambda: work("late"))
    gate.set()
    assert await pool.claim(other, "b") == {"name": "other"}
    await pool.release()


@pytest.mark.asyncio
@pytest.mark.parametrize("text,control", [
    ("更正，我负责页面展示。", True),
    ("我负责页面展示。我先核对请求号，再展示结果。", False),
])
async def test_live_v4_preserves_mixed_role_answer(monkeypatch, text, control):
    from types import SimpleNamespace

    from proofpilot.api.routers.studio import StageAnswer
    from proofpilot.domain import interview_catalog, live_dialogue
    from proofpilot.domain.interview_timeline import answer_positions

    monkeypatch.setattr(live_dialogue, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    monkeypatch.setenv("STUDIO_EVIDENCE_SELECTION", "0")
    stage = {"id": "design", "title": "设计", "minutes": 8, "host": "技术负责人"}
    plan = {"session_id": "s", "stages": [stage], "live": {"kind": "full"},
            "interaction_policy": "host-v4", "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
            "material": {"origin": "file", "claim": "我负责页面展示",
                         "dossier": {"projects": [{"id": "p1", "name": "订单台",
                                                  "contribution": "我负责页面展示。"}]}}}
    stage["project_id"] = interview_catalog.catalog_for(plan).projects[0].project_id
    body = StageAnswer(session_id="s" * 32, expected_revision=1, answer=text, interaction_mode="text")

    async def generate(*args, **kwargs):
        actions = {item["action"] for item in kwargs["candidates"]}
        action = next(a for a in ("ask", "observe", "pivot", "next") if a in actions)
        return {"action": action, "line": "页面依据什么显示状态？", "evidence_ids": ["reply"],
                "interaction": "role_answer", "duty_quote": "我负责页面展示", "engine": "synthetic"}

    out = await live_dialogue.respond("m", plan, stage, [], "页面如何确认？", body,
                                      {"index": 0, "elapsed": 30, "spent_seconds": 30, "budget_seconds": 480},
                                      None, generate)
    assert bool(out.get("control")) is control
    assert bool(answer_positions([{**out, "turn_id": "t", "session_id": "s"}])) is not control


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_runtime_selection_uses_reservation_and_respects_disable(monkeypatch, enabled):
    from types import SimpleNamespace

    from proofpilot.api.routers.studio import StageAnswer
    from proofpilot.domain import interview_catalog, live_dialogue

    monkeypatch.setenv("STUDIO_EVIDENCE_SELECTION", "1" if enabled else "0")
    monkeypatch.setattr(live_dialogue, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    duty = "我负责订单提交页面的请求处理和状态展示。"
    stage = {"id": "design", "title": "设计", "minutes": 8, "host": "技术负责人"}
    plan = {"session_id": "s" * 32, "stages": [stage], "live": {"kind": "full"},
            "interaction_policy": "host-v4", "evidence_mode": "bounded",
            "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
            "material": {"origin": "repository", "commit": "abc123456789", "claim": duty,
                         "dossier": {"projects": [{"name": "订单台", "contribution": duty,
                                                  "ownership": "confirmed"}]},
                         "code_audits": [{"claim": duty, "evidence": [
                             {"path": "src/submit.py", "line": 10, "excerpt": "def submit(): return 1"},
                             {"path": "src/status.py", "line": 20, "excerpt": "def status(): return 2"}]}]}}
    stage["project_id"] = interview_catalog.catalog_for(plan).projects[0].project_id
    reservations = []

    async def reserve():
        reservations.append(True)
        return len(reservations) <= 2

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        ids = [e["id"] for e in evidence]
        if "code_alt1" in ids:
            return {"action": "observe", "line": "你如何核对提交状态？", "evidence_ids": ["reply"],
                    "retrieval_used_ids": [x for x in ids if x != "code"],
                    "retrieval_tool_calls": len(ids) - 1}
        return {"action": "observe", "line": "你如何核对提交状态？", "evidence_ids": ["reply"]}

    modes = []
    for _ in range(3):
        body = StageAnswer(session_id="s" * 32, expected_revision=1,
                           answer="我处理提交状态。", interaction_mode="text")
        out = await live_dialogue.respond("m", plan, stage, [], "提交怎么处理？", body,
            {"index": 0, "elapsed": 98, "budget_seconds": 480, "spent_seconds": 98,
             "reserve_selection": reserve}, None, generate)
        modes.append(out["decision"]["context_summary"])
    assert len(reservations) == (3 if enabled else 0)
    assert [m["mode"] for m in modes] == (["delegated", "delegated", "direct"] if enabled else ["direct"] * 3)
    if enabled:
        assert modes[-1]["stop_reason"] == "session_limit"
