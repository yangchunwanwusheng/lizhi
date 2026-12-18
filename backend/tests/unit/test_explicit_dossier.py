"""显式个人工作标签不应让本可进入的项目经历从面试安排消失。"""

import pytest

from proofpilot.domain.candidate_materials import Inputs, organize_sources


@pytest.mark.parametrize("label", ["我的工作：", "我的职责: ", "个人贡献：", "本人职责：", "主要职责:"])
def test_self_label_preserves_contribution_and_other_roles(label):
    text = f"项目名称：报表异步导出。{label}负责异步任务取消、进度更新和临时文件回收。接口由同事负责。"
    draft, _ = organize_sources(Inputs(text=text))
    assert draft["projects"][0]["contribution"] == "负责异步任务取消、进度更新和临时文件回收"
    assert "接口由同事负责" in draft["exclusions"]


@pytest.mark.parametrize("other", ["我没参与发布", "不负责订单接口", "未参与迁移", "主要由同事负责"])
def test_self_heading_cannot_turn_a_denial_into_a_personal_claim(other):
    draft, _ = organize_sources(Inputs(text=f"项目名称：预订工具。我的工作：{other}。"))
    assert draft["projects"][0]["contribution"] == ""
    assert other in draft["exclusions"]
