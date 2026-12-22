"""岗位材料与个人主张分开，不能由排列位置决定是否读取。"""
from proofpilot.domain.interview_objectives import bind, plan_objectives


def test_long_posting_and_role_contrast():
    prefix = ("本岗位参与系统建设与协作。" * 70)[:699]
    prompts = []
    for clause in ("检索评测是岗位重点", "工具可靠性是岗位重点"):
        profile = {"role": "应用工程师", "jd": prefix + clause + "。"}
        goals = plan_objectives(profile, {}, 3)
        assert len(goals) == 1
        goal = goals[0]
        assert clause in goal["quote"] and profile["jd"][goal["start"]:].startswith(goal["quote"])
        stages = [{"id": "resume", "project_name": "星河", "opening": "原问"}]
        bind(stages, goals)
        prompts.append(stages[0]["opening"])
        assert "星河" in prompts[-1]
    assert "正确依据" in prompts[0] and "超时" in prompts[1]


def test_explicit_focus_wins_and_does_not_rewrite_a_rehearsal():
    profile = {"role": "检索评测工程师", "jd": "要求工具调用、队列和性能优化。"}
    goals = plan_objectives(profile, {"dossier": {"priority": "权限隔离"}}, 15)
    assert len(goals) == 2
    assert goals[0]["source"] == "priority" and goals[1]["source"] == "role"
    stages = [{"id": "knowledge", "opening": "只重放原问题。"}]
    bind(stages, goals, preserve_opening=True)
    assert stages[0]["opening"] == "只重放原问题。"
