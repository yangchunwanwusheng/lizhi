"""材料导入保留来源边界和被省略的本人动作。"""
import json

import pytest

from proofpilot.domain import public_page, web_search
from proofpilot.domain.candidate_materials import Inputs, organize_sources


def test_role_boundary_and_quote():
    data, _ = organize_sources(Inputs(text="【虚构材料】\n项目名称：星湖。团队完成幂等处理，我负责页面，并编写了12条边界用例。"))
    project = data["projects"][0]
    assert project["contribution"] == "我负责页面，并编写了12条边界用例"
    assert "团队完成" in project["shared"] and not project["exclusions"]
    assert "【虚构材料】" in project["quote"] and "项目名称：星湖" in project["quote"]


def test_no_hidden_merge_or_first_role_wins():
    texts = [f"# 星湖\n## 目标岗位\n- {role}\n## 个人职责\n- 我负责页面\n## 技术栈\n- Vue" for role in ("开发", "测试")]
    data, _ = organize_sources(Inputs(materials=[{"kind": "resume", "text": value} for value in texts]))
    assert len(data["projects"]) == 2
    assert data["projects"][0]["name"] == "星湖"
    assert data["projects"][0]["stack"] == "Vue"
    assert data["conflicts"]["role"] == ["开发", "测试"]
    assert not data["role"]


def test_job_list_and_non_blocking_loading_message():
    jobs = [{"@type": "JobPosting", "title": name, "description": "岗位职责：开发服务"} for name in ("开发", "测试")]
    found = public_page.extract(f'<script type="application/ld+json">{json.dumps(jobs)}</script>')
    assert found["kind"] == "list" and len(found["candidates"]) == 2
    assert not found.get("role") and not found.get("text")
    assert public_page.extract("岗位职责：参与安全验证与系统测试。任职要求：熟悉Python。正在加载评论")["kind"] == "jd"


@pytest.mark.parametrize("address", ["https://127.0.0.1/x", "https://local.test/?api_key=secret", "https://localhost/x"])
def test_denied_address(address):
    with pytest.raises(ValueError):
        public_page.validate_address(address)


def test_search_opt_in_and_sources(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture")
    assert not web_search.configured()
    monkeypatch.setenv("STUDIO_WEB_SEARCH", "1")
    monkeypatch.setenv("STUDIO_WEB_SEARCH_PROVIDER", "other")
    assert not web_search.configured()
    assert web_search.derive_query("https://example.org/?q=opaque", "开发") == "开发"
    assert web_search.parse({"choices": [{"message": {"content": "a" * 70}}]}, "开发") is None
