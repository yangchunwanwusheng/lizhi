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
    # 没有题面时无法判断示范是否相关，只给下一步。
    assert "quote" not in view["cards"][0] and not view["cards"][0]["short"] and view["cards"][0]["next_step"]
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


def asked(key, question, answer, **more):
    return row(key, answer, question=question, **more)


def test_disowned_answer_gets_a_boundary_not_a_script_to_claim_it():
    view = reading_for(SESSION, [asked("a", "任务中断重启后怎么恢复？", "这段是队友写的。")])
    card = view["cards"][0]
    shown = card["short"] + card["detail"] + card["solution"]
    assert card["topic"] == "scope" and card["short"].startswith("这部分不是我做的")
    assert "我会给任务保留" not in view["markdown"] and "稳定编号" not in shown and not card["duty"]


def test_static_example_needs_both_question_and_answer_to_match():
    unrelated = reading_for(SESSION, [asked("a", "你们怎么做技术选型？", "超时以后我会查状态。")])["cards"][0]
    assert not unrelated["short"] and "下一步" in reading_for(
        SESSION, [asked("a", "你们怎么做技术选型？", "超时以后我会查状态。")])["markdown"]
    related = reading_for(SESSION, [asked("a", "进程重启后队列任务怎么恢复？", "我会在重启后查队列记录。")])["cards"][0]
    assert related["topic"] == "recovery" and "稳定编号" in related["short"]
    off = reading_for(SESSION, [asked("a", "进程重启后任务怎么恢复？", "今天天气不错。")])["cards"][0]
    assert not off["short"] and off["next_step"]


def test_model_teaching_is_dropped_for_disowned_answers():
    teaching = {"title": "认领示范", "short": "我实现了它", "full": "我实现了它的全部", "variant": "换场景", "solution": "我来做"}
    view = reading_for(SESSION, [asked("a", "怎么实现的？", "这部分是同事做的。")],
                       {"turns": [{"turn_id": "a", "teaching": teaching, "note": "略"}], "points": []})
    assert "我实现了它" not in view["markdown"]


def test_legacy_teaching_uses_only_distinct_same_turn_notes():
    """旧示范不能带出模板理由、其他题的讲评或重复的要点。"""
    events = [asked("a", "进程重启后队列任务怎么恢复？", "我会在重启后查队列记录。")]
    template = reading_for(SESSION, events)["cards"][0]["reason"]
    sample = {"title": "核对记录", "short": "我会先核对记录", "full": "我会先核对这次任务的执行记录。",
              "variant": "没有记录呢？", "solution": "核对日志"}
    point = {"turn_id": "a", "kind": "gap", "note": "没有说明记录来源", "practice": "指出具体字段", "teaching": sample}
    other = {"turn_id": "b", "note": "另一个问题"}
    for note in (None, point["note"], "需要说明如何定位这条记录"):
        turns = [other] if note is None else [other, {"turn_id": "a", "note": note}]
        view = reading_for(SESSION, events, {"points": [point], "turns": turns})
        card = view["cards"][0]
        assert card["reason"] == (note if note and note != point["note"] else "")
        assert template not in view["markdown"]
        assert view["markdown"].count(point["note"]) == 1
        assert "\n\n示范表达" not in view["markdown"]

    turn = {"turn_id": "a", "teaching": sample, "note": "本题单独讲评"}
    view = reading_for(SESSION, events, {"turns": [other, turn]})
    assert view["cards"][0]["reason"] == turn["note"]
    assert view["markdown"].count(turn["note"]) == 1
