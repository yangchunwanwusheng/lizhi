"""把题目说成人话。措辞只有认得回原来的结果才会被采用。"""

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import streams
from agents import plain
from agents.ask import Unusable

HEAD = "def read(cache, db, key)"
WHEN = ["`cache.get`返回`{}`", "`db.load`返回`row`"]
THEN = ["调用`cache.get`，然后返回`{}`", "调用`cache.get`，再调用`db.load`，然后返回`row`"]
GOOD = plain.Wording(scene="缓存里存着一个空字典，数据库里能查到。", options=["直接把空字典返回，不查库", "当作没缓存，去查库"])


def scripted(monkeypatch, drafts, read):
    """drafts依次给出每一稿，read(句子列表)给出核对结果。"""
    asked = {"write": [], "check": []}

    async def ask(system, user, shape, **options):
        await asyncio.sleep(0)
        if shape is plain.Wording:
            asked["write"].append(user)
            draft = drafts[min(len(asked["write"]), len(drafts)) - 1]
            if isinstance(draft, Exception):
                raise draft
            return draft
        asked["check"].append(user)
        lines = [line.split("：", 1)[1] for line in user.split("改写后的句子：\n")[1].splitlines()]
        return read(lines)

    monkeypatch.setattr(plain, "ask", ask)
    return asked


def honest(lines):
    return plain.Reading(wrong=[], added="", picks=[GOOD.options.index(t) + 1 if t in GOOD.options else 0 for t in lines])


def test_wording_is_used_only_when_it_reads_back(monkeypatch):
    asked = scripted(monkeypatch, [GOOD], honest)
    said = asyncio.run(plain.question(HEAD, WHEN, THEN))
    assert said == {"scene": GOOD.scene, "options": GOOD.options}
    assert all("真" not in text.split("结果：")[1] for text in asked["write"]), "不能告诉写的人哪个是真的"


def test_a_blurred_wording_is_rewritten_with_the_reason_then_dropped(monkeypatch):
    vague = GOOD.model_copy(update={"options": ["返回缓存的内容", "返回数据库的内容"]})
    asked = scripted(monkeypatch, [vague], honest)
    assert asyncio.run(plain.question(HEAD, WHEN, THEN)) is None
    assert len(asked["write"]) == 3 and "看不出说的是哪个结果" in asked["write"][-1]


def test_calling_an_empty_value_missing_is_caught_without_another_call(monkeypatch):
    wrong = GOOD.model_copy(update={"scene": "缓存里没查到，数据库里能查到。"})
    asked = scripted(monkeypatch, [wrong], honest)
    assert asyncio.run(plain.question(HEAD, WHEN, THEN)) is None
    assert not asked["check"] and "空的值" in asked["write"][-1]


def test_one_failed_draft_does_not_sink_the_other(monkeypatch):
    scripted(monkeypatch, [Unusable("坏了"), GOOD], honest)
    assert asyncio.run(plain.question(HEAD, WHEN, THEN))["scene"] == GOOD.scene
    scripted(monkeypatch, [Unusable("坏了")], honest)
    with pytest.raises(Unusable):
        asyncio.run(plain.question(HEAD, WHEN, THEN))


def test_endpoint_needs_the_service_token_and_reports_why_it_has_no_wording(monkeypatch):
    def authenticate(value):
        if value != "Bearer ok":
            raise streams.HTTPException(401)

    app = FastAPI()
    streams.mount(app, None, authenticate)
    body = {"request_id": "0" * 32, "head": HEAD, "conditions": WHEN, "options": THEN}
    with TestClient(app) as http:
        assert http.post("/plain", json=body).status_code == 401
        scripted(monkeypatch, [GOOD], honest)
        assert http.post("/plain", json=body, headers={"Authorization": "Bearer ok"}).json()["say"]["options"] == GOOD.options
        scripted(monkeypatch, [Unusable("供应商的原话")], honest)
        failed = http.post("/plain", json=body, headers={"Authorization": "Bearer ok"}).json()
        assert failed["say"] is None and failed["why"] == "failed" and "供应商" not in str(failed)
