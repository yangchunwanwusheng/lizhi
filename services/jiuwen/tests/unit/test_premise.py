"""开口之前核一遍前提的接口：只给认定了什么、凭哪一句、怎么改口。模型调用用替身。"""

import asyncio
import json

from fastapi.testclient import TestClient

import server
from agents import premise
from tests.unit.test_probe import scripted

BODY = {"material": "订单台：我负责订单提交。", "talk": "问（假设）：如果对方没响应呢？\n答：我会先查单号。",
        "speech": "先不急。你当时是怎么补单的？", "lines": ["你当时是怎么补单的？"]}
FOUND = {"n": 1, "premise": "他补过单", "quote": "", "ask": "你当时补过单吗？"}


def test_each_line_comes_back_with_what_it_assumes(monkeypatch):
    seen = scripted(monkeypatch, json.dumps({"items": [FOUND]}, ensure_ascii=False))
    out = TestClient(server.app).post("/premise-check", json=BODY)
    assert out.status_code == 200 and out.json() == {"items": [FOUND]}
    asked = seen[0][-1]["content"]
    assert all(part in asked for part in (BODY["material"], BODY["talk"], BODY["speech"], "1. 你当时是怎么补单的？"))


def test_the_reason_inside_a_question_is_pointed_out(monkeypatch):
    seen = scripted(monkeypatch, json.dumps({"items": [FOUND]}, ensure_ascii=False))
    TestClient(server.app).post("/premise-check", json={**BODY, "lines": ["有没有因为缓存过期，把好订单拦掉过？", "当时怎么补的？"]})
    asked = seen[0][-1]["content"]
    assert "（要核的是“缓存过期”里提到的那样东西，他用过没有）" in asked and asked.endswith("2. 当时怎么补的？")


def test_a_failure_gives_nothing_away(monkeypatch):
    for reply in ('{"items":[{"n":9}]}', RuntimeError("secret provider detail")):
        scripted(monkeypatch, reply)
        out = TestClient(server.app).post("/premise-check", json=BODY)
        assert out.status_code == 502 and "secret" not in out.text


def test_he_is_not_kept_waiting(monkeypatch):
    async def slow(**_):
        await asyncio.sleep(30)

    monkeypatch.setattr(server, "authenticate", lambda _header: None)
    monkeypatch.setattr(premise, "check", slow)
    waits = []
    real = asyncio.wait_for
    monkeypatch.setattr(server.asyncio, "wait_for", lambda job, limit: (waits.append(limit), real(job, 0.05))[1])
    assert TestClient(server.app).post("/premise-check", json=BODY).status_code == 502 and waits[-1] <= 2.5


def test_only_the_interviewer_may_ask(monkeypatch):
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "t" * 40)
    assert TestClient(server.app).post("/premise-check", json=BODY).status_code in {401, 403}
