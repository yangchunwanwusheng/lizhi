"""面试里特殊提问的判断接口：只给判断和原话，失败时不回传正文。模型调用用替身。"""

import asyncio

from fastapi.testclient import TestClient
from openjiuwen.core.foundation.llm import Model

import server

BODY = {"rules": "只判断。", "facts": "实际会抛异常。", "answer": "不对，应该抛异常。"}


def scripted(monkeypatch, *replies):
    seen = []

    async def invoke(self, messages, **_):
        await asyncio.sleep(0)
        seen.append(messages)
        reply = replies[min(len(seen), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return type("Reply", (), {"content": reply})()

    monkeypatch.setattr(Model, "invoke", invoke)
    monkeypatch.setattr(server, "authenticate", lambda _header: None)
    for name, value in {"API_KEY": "test", "BASE_URL": "http://127.0.0.1:9/v1", "MODEL": "test"}.items():
        monkeypatch.setenv(name, value)
    return seen


def test_returns_verdict_and_quote(monkeypatch):
    seen = scripted(monkeypatch, '{"verdict":"right","quote":"应该抛异常"}')
    out = TestClient(server.app).post("/probe-check", json=BODY)
    assert out.status_code == 200 and out.json() == {"verdict": "right", "quote": "应该抛异常"}
    assert BODY["answer"] in seen[0][-1]["content"]


def test_short_is_only_a_choice_when_he_asks_whether_he_was_right(monkeypatch):
    scripted(monkeypatch, '{"verdict":"short","quote":"应该抛异常"}')
    web = TestClient(server.app)
    assert web.post("/probe-check", json={**BODY, "short": True}).json()["verdict"] == "short"
    assert web.post("/probe-check", json=BODY).status_code == 502


def test_the_careful_look_uses_the_review_model_and_weighs_both_sides(monkeypatch):
    seen = scripted(monkeypatch, '{"holds":"单号唯一时","fails":"没有","verdict":"right","quote":"应该抛异常","because":""}')
    monkeypatch.setenv("STUDIO_REVIEW_MODEL", "careful-model")
    used, build = [], Model.__init__
    monkeypatch.setattr(Model, "__init__", lambda self, client, config, *a, **k: (used.append(config.model_name), build(self, client, config, *a, **k))[1])
    web = TestClient(server.app)
    out = web.post("/probe-check", json={**BODY, "short": True, "careful": True})
    assert out.json() == {"verdict": "right", "quote": "应该抛异常", "because": ""} and "fails" in seen[0][0]["content"]
    scripted(monkeypatch, '{"verdict":"right","quote":"应该抛异常"}')
    web.post("/probe-check", json=BODY)
    assert used == ["careful-model", "test"]


def test_unusable_or_failed_model_is_a_502_without_text(monkeypatch):
    for reply in ('{"verdict":"maybe","quote":""}', RuntimeError("secret provider detail")):
        scripted(monkeypatch, reply)
        out = TestClient(server.app).post("/probe-check", json=BODY)
        assert out.status_code == 502 and "secret" not in out.text and BODY["answer"] not in out.text
