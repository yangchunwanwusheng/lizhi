"""听众和拍板的人看不到要点、答案和彼此，单步失败只影响自己。"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from openjiuwen.core.runner.runner import Runner

from agents import echo
from server import app, runtime

TOKEN = "synthetic-jiuwen-test-credential-0000"
LINES = [{"who": "them", "text": "介绍一下项目"}, {"who": "me", "text": "我们组做了一个网关，限流用的令牌桶，每秒能扛五千个请求。"}]
POINTS = [{"id": "p1", "text": "限流是我一个人做的秘密要点"}, {"id": "p2", "text": "每秒能扛五千个请求"}]


def make(shape, user):
    name = shape.__name__
    if name == "Paper":
        return shape(items=[{"id": p["id"], "question": "谁做的？", "wrong": ["干扰甲", "干扰乙"]} for p in POINTS])
    if name == "Note":
        return shape(lines=[{"say": "他亲手做了网关限流。", "quote": "我们组做了一个网关"}], puzzled="")
    if name == "Sheet":
        return shape(answers=[{"id": p["id"], "choice": "A", "quote": "我们组做了一个网关"} for p in POINTS])
    if name == "Check":
        return shape(items=[{"id": "p1", "said": "no", "quote": ""}, {"id": "p2", "said": "full", "quote": "每秒能扛五千个请求"}])
    if name == "Taken":
        return shape(items=[{"id": "p1", "core": "", "quote": "亲手做了", "lost": "", "carried": "reversed"}, {"id": "p2", "core": "", "quote": "", "lost": "", "carried": "no"}])
    if name == "Overs":
        return shape(items=[{"say": "TA亲手做了网关限流", "claim": "TA独自做了限流", "quote": "我们组做了一个网关"}, {"say": "网关挺好用", "claim": "好用", "quote": ""}])
    return {"Opposite": {"belief": "", "opposite": False}, "Backed": {"basis": "", "fair": False, "believes": True},
            "Memory": {"remember": "他做了限流", "ask": "你做了哪部分？"}}[name]


async def relay(monkeypatch, broken=(), questions=None):
    calls = []

    async def ask(system, user, shape, **_):
        calls.append((shape.__name__, system, user))
        await asyncio.sleep(0)
        if shape.__name__ in broken and "技术负责人" in system:
            raise TimeoutError("PRIVATE")
        made = make(shape, user)
        return made if isinstance(made, shape) else shape(**made)

    monkeypatch.setattr(echo, "ask", ask)
    runner = Runner()
    assert await runner.start()
    try:
        events = [e async for e in echo.run(runner, lines=LINES, points=POINTS, questions=questions, seed="seed")]
    finally:
        await runner.stop()
    return calls, events


def pick(events, kind):
    return [e for e in events if e["event"] == kind]


def test_isolation_is_held_by_the_graph(monkeypatch):
    calls, events = asyncio.run(relay(monkeypatch))
    notes = [c for c in calls if c[0] == "Note"]
    assert len(notes) == 3
    for _, system, user in notes:
        assert "秘密要点" not in system + user and "谁做的？" not in system + user
    for _, system, user in (c for c in calls if c[0] == "Memory"):
        assert "秘密要点" not in system + user and "我们组做了一个网关" not in system + user
    sheets = [user for name, _, user in calls if name == "Sheet"]
    assert len(sheets) == 3 and not any("truth" in s or "正确" in s for s in sheets)
    key = pick(events, "quiz")[0]["key"]
    for who in echo.LISTENERS:
        assert sorted(key[who]["p1"].values()) == ["truth", "wrong0", "wrong1"]
    assert {e["listener"] for e in pick(events, "note")} == set(echo.LISTENERS)


def test_doubtful_accusations_are_dropped_and_names_stay_neutral(monkeypatch):
    _, events = asyncio.run(relay(monkeypatch))
    # 第二次核对不同意“说反了”，降为提到一部分
    assert {i["carried"] for e in pick(events, "carried") for i in e["items"]} == {"partly", "no"}
    added = pick(events, "added")
    assert len(added) == 3 and all([i["say"] for i in e["items"]] == ["TA亲手做了网关限流"] for e in added)
    assert pick(events, "note")[0]["lines"][0]["say"] == "TA亲手做了网关限流。"
    assert pick(events, "memory")[0]["remember"] == "TA做了限流"
    assert echo.neutral("其他人说他们看过，他没说") == "其他人说他们看过，TA没说"


def test_one_missing_listener_does_not_stop_the_others(monkeypatch):
    _, events = asyncio.run(relay(monkeypatch, broken=("Note",)))
    assert {e["listener"] for e in pick(events, "note")} == {"hr", "peer"}
    lost = pick(events, "lost")
    assert [(e["step"], e["why"]) for e in lost] == [("lead", "TimeoutError")] and "PRIVATE" not in json.dumps(events)
    assert pick(events, "memory") and len(pick(events, "carried")) == 2


def test_replay_reuses_the_same_questions(monkeypatch):
    kept = [{"id": p["id"], "question": "沿用的问题", "truth": p["text"], "wrong": ["甲", "乙"]} for p in POINTS]
    calls, events = asyncio.run(relay(monkeypatch, questions=kept))
    assert not [c for c in calls if c[0] == "Paper"] and pick(events, "quiz")[0]["questions"] == kept


@pytest.mark.parametrize(("say", "hit"), [("TA亲手写了限流", True), ("TA做了个网关", False), ("每秒五千个请求", False), ("每秒一万个请求", True), ("提升了17个点", True)])
def test_only_hard_signals_are_worth_a_second_look(say, hit):
    assert echo.loud(say, LINES[1]["text"]) is hit


def test_stream_route_checks_the_caller_and_reports_only_the_failure_class(monkeypatch):
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", TOKEN)
    body = {"request_id": "a" * 32, "lines": LINES, "points": POINTS}
    client = TestClient(app)
    assert client.post("/echo", json=body).status_code == 401
    head = {"Authorization": "Bearer " + TOKEN}
    assert client.post("/echo", json={**body, "resume": "x"}, headers=head).status_code == 422

    async def broken(_runner, **_):
        yield {"event": "note", "listener": "hr", "lines": [], "puzzled": ""}
        raise TimeoutError("PRIVATE_BODY")

    monkeypatch.setattr(echo, "run", broken)
    monkeypatch.setattr(runtime, "_runner", object())
    reply = client.post("/echo", json=body, headers=head)
    rows = [json.loads(line) for line in reply.text.splitlines()]
    assert [r["event"] for r in rows] == ["note", "failed"] and rows[1]["why"] == "timeout" and "PRIVATE" not in reply.text
