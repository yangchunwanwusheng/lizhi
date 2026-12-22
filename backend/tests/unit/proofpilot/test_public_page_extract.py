"""网页提取对反爬壳页的识别：短正文像加载/验证页时按失败处理，不污染档案。"""

import pytest

from proofpilot.domain.public_page import extract

SHELL = """<html><head><title>请稍候 - BOSS直聘</title></head><body>
<div>请稍候 - BOSS直聘</div><div>B</div><div>O</div><div>S</div><div>S</div>
<div>正在加载中...</div><div>© copyright BOSS直聘 京ICP备14013441号-5</div></body></html>"""


def test_shell_interstitial_is_rejected_instead_of_stored():
    with pytest.raises(ValueError):
        extract(SHELL)


def test_english_challenge_page_is_rejected():
    challenge = (
        "<html><head><title>Just a moment...</title></head>"
        "<body><div>Checking your browser before accessing the site.</div></body></html>"
    )
    with pytest.raises(ValueError):
        extract(challenge)


def test_short_legit_page_without_markers_still_extracts():
    page = (
        "<html><head><title>团队主页</title></head><body><main>"
        "<p>我们是一支五人团队，负责砺知面试平台的后端与前端开发。</p>"
        "<p>团队每周复盘一次，持续改进面试题库与判题质量，帮助候选人用自己的项目准备技术面试。</p>"
        "<p>平台支持文字、语音和视频三种面试形态，并提供代码判题与复盘对照。</p>"
        "</main></body></html>"
    )
    result = extract(page)
    assert result["kind"] == "page"
    assert "砺知" in result["text"]


def test_long_jd_page_with_loading_word_still_extracts_as_jd():
    body = (
        "岗位职责：负责智能体平台开发。任职要求：熟悉大模型应用开发。"
        + "负责工具链建设与稳定性保障，参与需求评审和技术方案设计。" * 30
    )
    page = (
        f"<html><head><title>Agent开发工程师</title></head><body><main>"
        f"<h1>Agent开发工程师</h1><p>{body}</p><span>正在加载评论</span></main></body></html>"
    )
    result = extract(page)
    assert result["kind"] == "jd"
    assert result["role"] == "Agent开发工程师"
