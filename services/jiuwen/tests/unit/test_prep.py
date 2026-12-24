"""备课员：材料和环节原样交给模型，重写时带上原因；出错只说没备好，不带正文。"""

import asyncio

import pytest
from fastapi.testclient import TestClient

import server
from agents import prep

MATERIALS = [{"id": "m1", "title": "招聘信息", "text": "能处理资料更新后答案过期的问题。"}, {"id": "m2", "title": "你的项目「知识库」", "text": "错误引用率从18%降到5%"}]
STAGES = [
    {"id": "project", "title": "源码推演", "minutes": 8, "use": ["m1", "m2"], "fixed": True, "hint": ""},
    {"id": "resume", "title": "项目经历", "minutes": 6, "use": ["m2"], "fixed": False, "hint": "这里问代码以外的事"},
]
NOTE = prep.Note(stage="resume", source="m2", quote="错误引用率从18%降到5%", question="这个数怎么量的？", reason="看站不站得住", aims=["谁出的题"])


@pytest.fixture
def seen(monkeypatch):
    calls = []

    async def ask(system, user, shape, **options):
        calls.append((user, options))
        return shape(notes=[NOTE])

    monkeypatch.setattr(prep, "ask", ask)
    return calls


def test_every_stage_is_told_which_materials_it_may_use(seen):
    assert asyncio.run(prep.write(MATERIALS, STAGES, []))["notes"][0]["quote"] == NOTE.quote
    text = seen[0][0]
    assert "- project 源码推演，8分钟，可用：m1、m2，题面固定" in text and "- resume 项目经历，6分钟，可用：m2。这里问代码以外的事" in text
    assert "【m2】你的项目「知识库」\n错误引用率从18%降到5%" in text and "上一稿" not in text


def test_a_rewrite_says_what_was_wrong_and_uses_the_review_model(seen, monkeypatch):
    monkeypatch.setenv("STUDIO_REVIEW_MODEL", "careful")
    asyncio.run(prep.write(MATERIALS, STAGES[1:], [{"stage": "resume", "question": "你怎么压测的？", "why": "材料里没写过"}]))
    assert "你怎么压测的？" in seen[0][0] and "材料里没写过" in seen[0][0] and seen[0][1]["model"] == "careful"


def test_the_route_checks_the_caller_and_hides_failures(seen, monkeypatch):
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "t" * 40)
    client, body = TestClient(server.app), {"materials": MATERIALS, "stages": STAGES}
    assert client.post("/prep-notes", json=body).status_code == 401
    good = {"Authorization": "Bearer " + "t" * 40}
    assert client.post("/prep-notes", json=body, headers=good).json()["notes"][0]["stage"] == "resume"
    assert client.post("/prep-notes", json={**body, "materials": []}, headers=good).status_code == 422

    async def broken(*args, **options):
        raise RuntimeError("供应商原话")

    monkeypatch.setattr(prep, "ask", broken)
    failed = client.post("/prep-notes", json=body, headers=good)
    assert failed.status_code == 502 and "供应商" not in failed.text
