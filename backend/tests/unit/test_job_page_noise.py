"""Issue #104/#105/#75：岗位要求里不混页脚、广告和认证；读不到时说明原因和去路。离线夹具。"""
from pathlib import Path

import pytest

from proofpilot.domain import public_page

PAGES = Path(__file__).parents[1] / "fixtures" / "job_pages"


def test_requirements_exclude_footer_ads_certification_and_other_jobs():
    found = public_page.extract((PAGES / "noisy_posting.html").read_text("utf-8"))
    assert found["kind"] == "jd" and found["role"] == "AI应用开发工程师"
    for wanted in ("开发智能体工作流", "维护评测集", "熟悉Python", "向量检索"):
        assert wanted in found["text"]
    for noise in ("广告", "VIP", "认证", "营业执照", "ICP", "版权", "扫码", "销售", "注册资本", "首页", "星海科技成立"):
        assert noise not in found["text"], noise
    assert "专注教育行业" in found["company_context"] and "注册资本" not in found["company_context"]


def test_plain_posting_keeps_single_line_sections():
    found = public_page.extract("岗位职责：参与安全验证与系统测试。任职要求：熟悉Python。")
    assert found["kind"] == "jd" and "熟悉Python" in found["text"]


@pytest.mark.parametrize("url, word", [
    ("https://www.zhipin.com/job_detail/abc.html", "BOSS直聘"),
    ("https://gitlink.org.cn/a/b", "GitLink"),
    ("https://jobs.example.org/1", "这个网页"),
])
def test_unreadable_pages_say_why_and_how_to_paste(url, word):
    message = public_page.explain(url)
    assert word in message and "粘贴" in message
