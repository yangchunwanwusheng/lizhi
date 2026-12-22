"""教学与用户评价分开，原话只能指向本场未被替代的作答。"""
from proofpilot.domain.reporting.reading import reading_for

SESSION = {"session_id": "s", "finished_at": "2026-01-01", "plan": {
    "session_id": "s", "profile": {"role": "工程师"}, "material": {"dossier": {
        "projects": [{"id": "a", "name": "订单", "contribution": "我负责后端服务"},
                     {"id": "b", "name": "订单", "contribution": "我负责页面"}]}}, "stages": [],
}}


def row(key, answer, project="p-a", **more):
    """构造同名项目的合成口述。"""
    return {"turn_id": key, "session_id": "s", "stage_id": "resume", "answer": answer,
            "decision": {"project_id": project}, **more}


def test_no_answer_teaches_without_impersonation():
    view = reading_for(SESSION, [row("ctrl", "请等等", control=True), row("q", "人数？", stage_id="questions")])
    assert view["sessions_answered"] == 0 and view["controls"] == view["questions"] == 1
    assert "quote" not in view["cards"][0] and view["cards"][0]["solution"]
    assert "暂无有效作答" in view["markdown"] and "请等等" not in view["markdown"]


def test_bound_role_only_replaces_its_project():
    first = row("first", "超时就说明一定回滚。")
    later = row("second", "我纠正一下，结果未知，要先查状态。", "p-b")
    before = reading_for(SESSION, [first, later])
    assert before["cards"][0]["topic"] == "server" and not before["cards"][0]["amendment"]
    correction = row("role", "", control=True)
    correction["decision"]["project_switch"] = {"project_id": "p-a", "ownership": "confirmed", "responsibility": "前端确认"}
    later["decision"]["project_id"] = "p-a"
    view = reading_for(SESSION, [first, correction, later])
    assert view["cards"][0]["topic"] == "page"
    assert view["cards"][0]["amendment"]["quote"] == later["answer"]
    assert "后来已更正" in view["markdown"] and "我负责后端服务" not in view["markdown"]


def test_reading_never_quotes_replaced_or_retracted_words():
    turns = [row("a", "旧话"), row("b", "新回答", correction_of="a"), row("c", "已撤回", retracted=True)]
    view = reading_for(SESSION, turns)
    assert view["sessions_answered"] == 1 and view["cards"][0]["position"] == 1
    assert "旧话" not in view["markdown"] and "已撤回" not in view["markdown"]


def test_team_page_does_not_override_scheduler_role():
    from types import SimpleNamespace

    from proofpilot.domain.interview_control import revised_question

    for duty in ["我只负责队列调度，页面展示由同伴负责。", "前端不是我做的，我负责调度", "我只做调度，不负责前端"]:
        question = revised_question(SimpleNamespace(name="报表"), duty)
        assert "任务" in question and "页面" not in question
    frontend = revised_question(SimpleNamespace(name="订单"), "后端由队友做，我只负责页面确认。")
    assert "页面" in frontend and "后端" not in frontend
    view = reading_for(SESSION, [row("role", "我负责前端结果确认，后端由队友负责", stage_id="project")])
    assert view["cards"][0]["topic"] == "scope"
