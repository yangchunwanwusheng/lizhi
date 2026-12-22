"""联网搜索兜底的搜索词提取、响应解析与失败回落。"""

import httpx

from proofpilot.domain import web_search

OUTPUT = {
    "choices": [{"message": {"content": "职责包括智能体编排与工具调用。任职要求包括熟悉大模型应用开发。" * 2}}],
    "search_info": {
        "search_results": [
            {"index": 1, "title": "Agent开发工程师招聘", "url": "https://www.zhipin.com/job_detail/1.html"},
            {"index": 2, "title": "另一条来源", "url": "http://insecure.example.com/x"},
            {"index": 3, "title": "缺链接的条目", "url": ""},
        ]
    },
}


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_derive_query_never_forwards_url_parameters():
    url = "https://www.zhipin.com/web/geek/jobs?city=101050100&query=agent%E5%BC%80%E5%8F%91%E5%B7%A5%E7%A8%8B%E5%B8%88"
    assert web_search.derive_query(url, "后端工程师") == "后端工程师"


def test_derive_query_falls_back_to_hint():
    assert web_search.derive_query("https://www.gitlink.org.cn/project/page", " 测试开发 ") == "测试开发"


def test_derive_query_stays_empty_without_any_hint():
    assert web_search.derive_query("https://example.com/a/b", "") == ""


def test_parse_returns_search_material_with_https_sources():
    result = web_search.parse(OUTPUT, "agent开发")
    assert result["kind"] == "search"
    assert result["query"] == "agent开发"
    assert result["links"] == [{"title": "Agent开发工程师招聘", "url": "https://www.zhipin.com/job_detail/1.html"}]


def test_parse_joins_parted_content_and_requires_sources():
    parted = {
        "choices": [
            {
                "message": {
                    "content": [
                        {
                            "type": "text",
                            "text": "负责智能体核心链路的设计与实现，覆盖任务规划、记忆管理与工具调用等模块。",
                        },
                        {
                            "type": "text",
                            "text": "任职要求：熟悉大模型应用开发，具备检索增强或多智能体协作经验者优先。",
                        },
                    ]
                }
            }
        ]
    }
    result = web_search.parse(parted, "岗位")
    assert result is None
    parted["search_info"] = OUTPUT["search_info"]
    result = web_search.parse(parted, "岗位")
    assert result["text"].startswith("负责智能体核心链路") and len(result["links"]) == 1


def test_parse_rejects_short_answers():
    assert web_search.parse({"choices": [{"message": {"content": "未能核实。"}}]}, "岗位") is None


def test_fetch_returns_none_on_network_or_shape_failure(monkeypatch):
    def boom(*_args, **_kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(web_search.httpx, "post", boom)
    assert web_search.fetch("岗位") is None
    monkeypatch.setattr(web_search.httpx, "post", lambda *_args, **_kwargs: _Response({"error": {"code": "x"}}))
    assert web_search.fetch("岗位") is None


def test_provider_switch_follows_environment(monkeypatch):
    monkeypatch.delenv("STUDIO_WEB_SEARCH_PROVIDER", raising=False)
    assert web_search.provider() == "dashscope"
    monkeypatch.setenv("STUDIO_WEB_SEARCH_PROVIDER", " tavily ")
    assert web_search.provider() == "tavily"


def test_configured_checks_key_for_selected_provider(monkeypatch):
    monkeypatch.setenv("STUDIO_WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    assert web_search.configured() is False
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    assert not web_search.configured()
    monkeypatch.setenv("STUDIO_WEB_SEARCH", "1")
    assert not web_search.configured()
    monkeypatch.setenv("STUDIO_WEB_SEARCH_LIMIT", "3")
    assert web_search.configured() is True


TAVILY_OUTPUT = {
    "results": [
        {
            "title": "Agent开发工程师招聘",
            "url": "https://www.zhipin.com/job_detail/1.html",
            "content": "职责：负责智能体编排与工具调用。任职要求：熟悉大模型应用开发。",
        },
        {
            "title": "非https来源",
            "url": "http://insecure.example.com/x",
            "content": "没有证书的来源只进正文不进链接清单。" * 3,
        },
        {"title": "空内容条目", "url": "https://empty.example.com/", "content": ""},
    ]
}


def test_tavily_branch_returns_raw_material_with_https_sources(monkeypatch):
    monkeypatch.setenv("STUDIO_WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.setattr(web_search.httpx, "post", lambda *_args, **_kwargs: _Response(TAVILY_OUTPUT))
    result = web_search.fetch("agent开发")
    assert result["kind"] == "search"
    assert result["links"] == [{"title": "Agent开发工程师招聘", "url": "https://www.zhipin.com/job_detail/1.html"}]
    assert "来源：https://www.zhipin.com/job_detail/1.html" in result["text"]
    assert "空内容条目" not in result["text"]
    assert "没有证书" not in result["text"]
    monkeypatch.setattr(web_search.httpx, "post", lambda *_args, **_kwargs: _Response({"results": None}))
    assert web_search.fetch("岗位") is None


def test_tavily_branch_rejects_empty_results(monkeypatch):
    monkeypatch.setenv("STUDIO_WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.setattr(web_search.httpx, "post", lambda *_args, **_kwargs: _Response({"results": []}))
    assert web_search.fetch("岗位") is None
