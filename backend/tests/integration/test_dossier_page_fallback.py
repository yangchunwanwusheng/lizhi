"""招聘链接直读失败时的搜索兜底：只在开关与搜索词齐备时生效，关闭时维持原有无法读取提示。"""

from __future__ import annotations

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import public_page, web_search

pytestmark = pytest.mark.integration

LISTING = "https://www.zhipin.com/web/geek/jobs?city=101050100&query=agent%E5%BC%80%E5%8F%91%E5%B7%A5%E7%A8%8B%E5%B8%88"


@pytest.fixture
async def client(tmp_path):
    """临时 SQLite 加真实应用；每个用例独立数据库。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'fallback.db').as_posix()}")
    await db_manager.create_tables()
    try:
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as session:
            yield session
    finally:
        await db_manager.close()


async def register(client, name: str) -> dict[str, str]:
    """注册一个独立用户并返回其登录请求头。"""
    response = await client.post("/api/auth/register", json={"username": name, "password": "only-a-test-1130"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def block_direct_read(monkeypatch):
    """让直读路径稳定失败，测试不依赖真实外网。"""

    def fail(_url):
        raise public_page.UnreadablePage("此页没有可用正文。")

    monkeypatch.setattr(public_page, "fetch", fail)


async def test_page_falls_back_to_search_material(client, monkeypatch):
    headers = await register(client, "search-user")
    block_direct_read(monkeypatch)
    monkeypatch.setattr(web_search, "configured", lambda: True)
    monkeypatch.setattr(
        web_search,
        "fetch",
        lambda query: {
            "title": f"联网搜索：{query}",
            "role": "",
            "company": "",
            "kind": "search",
            "text": "职责与任职要求的整理正文。",
            "links": [{"title": "合成岗位", "url": "https://example.org/jobs/1"}],
            "query": query,
        },
    )

    monkeypatch.setenv("STUDIO_WEB_SEARCH_LIMIT", "1")
    mid = (await client.post("/api/proofpilot/missions", headers=headers, json={"title": "练习", "role": "测试"})).json()["id"]
    payload = {"url": LISTING, "hint": "agent开发工程师", "purpose": "job", "allow_search": True,
               "mission_id": mid, "request_id": "a" * 32}
    response = await client.post("/api/studio/dossiers/page", json=payload, headers=headers)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["kind"] == "search"
    assert result["query"] == "agent开发工程师"
    monkeypatch.setattr(web_search, "fetch", lambda _: pytest.fail("重复调用"))
    assert (await client.post("/api/studio/dossiers/page", json=payload, headers=headers)).json() == result
    for key, value, status in [("request_id", "b"*32, 429), ("allow_search", False, 422), ("purpose", "page", 422),
                               ("url", "https://127.0.0.1/", 422)]:
        assert (await client.post("/api/studio/dossiers/page", json={**payload, key: value}, headers=headers)).status_code == status


async def test_page_keeps_unreadable_error_when_search_disabled(client, monkeypatch):
    headers = await register(client, "nosearch-user")
    block_direct_read(monkeypatch)
    monkeypatch.setattr(web_search, "configured", lambda: False)

    response = await client.post(
        "/api/studio/dossiers/page", json={"url": LISTING, "hint": "agent开发工程师"}, headers=headers
    )

    assert response.status_code == 422, response.text
    assert "无法读取" in response.json()["detail"]


async def test_page_reports_search_miss_when_enabled_but_empty(client, monkeypatch):
    """开关开启但搜索没有可用结果时，回落到明确的搜索失败提示而不是伪装成功。"""
    headers = await register(client, "search-miss-user")
    block_direct_read(monkeypatch)
    monkeypatch.setattr(web_search, "configured", lambda: True)
    monkeypatch.setattr(web_search, "fetch", lambda _query: None)

    monkeypatch.setenv("STUDIO_WEB_SEARCH_LIMIT", "1")
    mid = (await client.post("/api/proofpilot/missions", headers=headers, json={"title": "练习", "role": "测试"})).json()["id"]
    payload = {"url": LISTING, "hint": "agent开发工程师", "purpose": "job", "allow_search": True,
               "mission_id": mid, "request_id": "a" * 32}
    response = await client.post("/api/studio/dossiers/page", json=payload, headers=headers)

    assert response.status_code == 422, response.text
    assert "联网搜索也未取得" in response.json()["detail"]


async def test_page_tells_user_to_fill_role_when_no_search_term(client, monkeypatch):
    """链接直读失败且没有可搜索的岗位词时，明确引导填写目标岗位。"""
    headers = await register(client, "no-term-user")
    block_direct_read(monkeypatch)
    monkeypatch.setattr(web_search, "configured", lambda: True)

    response = await client.post(
        "/api/studio/dossiers/page",
        json={"url": "https://www.zhipin.com/job_detail/8515765880efcdf10nN-2N25EVVZ.html", "hint": "", "purpose": "job", "allow_search": True},
        headers=headers,
    )

    assert response.status_code == 422, response.text
    assert "目标岗位" in response.json()["detail"]


async def test_page_requires_login(client):
    response = await client.post("/api/studio/dossiers/page", json={"url": LISTING, "hint": ""})
    assert response.status_code in (401, 403)
