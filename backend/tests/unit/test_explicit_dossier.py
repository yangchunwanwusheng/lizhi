"""显式个人工作标签不应让本可进入的项目经历从面试安排消失。"""

import pytest

from proofpilot.domain.candidate_materials import Inputs, organize_sources


@pytest.mark.parametrize("label", ["我的工作：", "我的职责: ", "个人贡献：", "本人职责：", "主要职责:"])
def test_self_label_preserves_contribution_and_other_roles(label):
    text = f"项目名称：报表异步导出。{label}负责异步任务取消、进度更新和临时文件回收。接口由同事负责。"
    draft, _ = organize_sources(Inputs(text=text))
    assert draft["projects"][0]["contribution"] == "负责异步任务取消、进度更新和临时文件回收"
    assert "接口由同事负责" in draft["projects"][0]["exclusions"]


@pytest.mark.parametrize("other", ["我没参与发布", "不负责订单接口", "未参与迁移", "主要由同事负责"])
def test_self_heading_cannot_turn_a_denial_into_a_personal_claim(other):
    draft, _ = organize_sources(Inputs(text=f"项目名称：预订工具。我的工作：{other}。"))
    assert draft["projects"][0]["contribution"] == ""
    assert other in draft["projects"][0]["exclusions"]


@pytest.mark.parametrize(
    "description, mine, other",
    [
        ("我的职责：后端是队友做的，我只负责前端。", "我只负责前端", "后端是队友做的"),
        ("没有参与部署，只负责压测。", "只负责压测", "没有参与部署"),
        ("我的职责：没有参与部署，只负责压测。", "只负责压测", "没有参与部署"),
        ("我的职责：同事维护了接口，我负责上线验收。", "我负责上线验收", "同事维护了接口"),
        ("本人职责：接口由同事负责，我仅负责测试。", "我仅负责测试", "接口由同事负责"),
        ("我的工作：后端不是我负责的，我只做回归验证。", "我只做回归验证", "后端不是我负责的"),
    ],
)
def test_draft_keeps_the_self_restriction_separate_from_other_people(description, mine, other):
    data, _ = organize_sources(Inputs(text="项目名称：压测面板。" + description))
    assert data["projects"][0]["contribution"] == mine
    assert other in data["projects"][0]["exclusions"]


def test_unlabelled_team_responsibility_is_not_a_personal_claim():
    data, _ = organize_sources(Inputs(text="项目名称：压测面板。组员只负责前端。团队做了回归验证。"))
    assert data["projects"][0]["contribution"] == ""


def test_an_implicit_follow_up_cannot_take_ownership_from_a_teammate():
    data, _ = organize_sources(Inputs(text="项目名称：网关。队友没参与开发，只负责压测。"))
    assert data["projects"][0]["contribution"] == ""
