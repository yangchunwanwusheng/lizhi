"""用户体验相关回归，面试中的退让、职责边界和时间分配。"""

from types import SimpleNamespace

import pytest

from proofpilot.domain import live_dialogue as live
from proofpilot.domain.reporting.interview_notes import select_answers


def turns():
    return [
        dict(turn_id=str(i), session_id="s", stage_id=str(i // 4), question=f"问题{i}", answer=f"回答{i}")
        for i in range(48)
    ]


def test_history_budget_preserves_first_statement_correction_and_execution():
    rows = turns()
    rows[5]["correction_of"] = "2"
    rows[15]["challenge_receipt"] = {"question": "边界条件未通过"}
    active = live.active_records(rows, "s")
    notes = live.history_for(active)
    assert len(notes) <= 12
    assert "回答0" in notes[0] and "回答47" in notes[-1]
    assert "更正｜问题5" in str(notes) and "边界条件未通过" in str(notes)
    assert all("问题2 →" not in n for n in notes)


def test_clarification_and_thinking_are_not_evaluated_as_answers():
    rows = turns()[:2]
    rows[0]["decision"] = {"intent": "rephrase"}
    rows[1]["next_action"] = "wait"
    assert not select_answers(rows, "s")


def test_move_past_intro_without_spending_three_minutes_on_technical_details():
    intro = {"id": "intro", "minutes": 3}
    follow = {"id": "resume", "minutes": 6}
    pace = dict(index=0, elapsed=80, budget_seconds=180, spent_seconds=80)
    rows = [{"stage_id": "intro"}] * 2
    _, actions, _ = live.transition_options(
        {"stages": [intro, follow]}, intro, rows, pace, None, SimpleNamespace(oral_only=False, correction_of=None)
    )
    assert "next" in actions and "rephrase" in actions
    assert "invite" not in actions


@pytest.mark.parametrize("action", ["observe", "counterexample", "pivot", "rephrase"])
async def test_exact_repetition_requires_explicit_replay_action(action, monkeypatch):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    prompt = "当时是怎么处理超时的？"
    stage = {"id": "knowledge", "title": "岗位基础", "minutes": 8, "host": "技术面试官"}
    plan = {
        "session_id": "s",
        "stages": [stage],
        "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
        "material": {"claim": ""},
    }
    pace = dict(index=0, elapsed=40, budget_seconds=480, spent_seconds=40)

    calls = []

    async def generate(*args, **kwargs):
        calls.append(kwargs["answer"])
        return {
            "action": action,
            "line": prompt,
            "evidence_ids": ["job"],
            "engine": "test",
            "usage": {"model_calls": 1},
        }

    answer = "请原样重复一次。" if action == "rephrase" else "超时后允许重试。"
    body = SimpleNamespace(answer=answer, oral_only=False, correction_of=None, interaction_mode="voice")
    result = await live.respond("m", plan, stage, [], prompt, body, pace, None, generate)
    # 原样念回上一问时请模型换一句，还是老样子才用提纲。多花的那次调用照实计数。
    asked_twice = action != "rephrase"
    assert result["answer"] == answer and calls == [answer] * (1 + asked_twice)
    assert result["usage"]["model_calls"] == 1 + asked_twice
    assert result["next_action"] == "clarify" and result["verdict"] == "ungraded"
    if action != "rephrase":
        assert result["followup_question"] == result["next_step"] != prompt
        assert result["decision"]["wording"] == "stage_prompt"
        assert result["decision"]["wording_reason"] == "repeated_question"
        assert "topic" not in result["decision"]
        return
    assert result["followup_question"] == prompt
    assert result["decision"]["wording"] == "generated"


def test_close_questions_respects_an_explicit_next_module():
    from proofpilot.domain.interview_dialogue import _wrap_questions

    result = {"next_action": "finish", "intent": "no_questions"}
    plan = {"stages": [{"id": "questions"}, {"id": "design", "opening": "如果流量突然翻倍呢？"}]}
    _wrap_questions(result, plan, {"index": 0}, [])
    assert result["move_to"] == "design"
    assert result["next_step"] == "好，接下来聊聊方案设计。如果流量突然翻倍呢？"
    result = {"next_action": "finish", "intent": "no_questions"}
    _wrap_questions(result, {"stages": [{"id": "questions"}]}, {"index": 0}, [])
    assert result["next_action"] == "finish" and "谢谢" in result["next_step"]
    thinking = {"next_action": "wait", "intent": "thinking"}
    _wrap_questions(thinking, plan, {"index": 0}, [])
    assert "move_to" not in thinking


def test_outline_replaces_only_exact_duplicates():
    original = "改版里先入队再提交，消费者查不到订单时，是重试还是丢弃？"
    near = "改版代码里先入队再提交，消费者查不到订单时，是重试还是丢弃？"
    assert live._distinct_prompt({"id": "project"}, [], original, original) != original
    assert live._distinct_prompt({"id": "project"}, [], original, near) == near
    different = "如果把消息改成批量发送，你先检查哪条日志？"
    assert live._distinct_prompt({"id": "project"}, [], original, different) == different


def test_plan_separates_technical_and_recruiter_agendas():
    roles = [{"stage_id": "match"}] * 5
    guidance = live._guidance(
        {"id": "match", "title": "动机与协作", "host": "招聘经理"}, None, {"ask": "继续"}, 140, roles
    )
    assert "工作习惯" in guidance or "职业选择" in guidance or "学习" in guidance
    assert "操作步骤" in guidance


@pytest.mark.parametrize("kind", ["questions", "project"])
async def test_transition_never_asks_previous_topic_when_turn_ownership_changes(kind, monkeypatch):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    current = {"id": "match", "host": "招聘经理", "title": "动机", "minutes": 6}
    following = {
        "id": kind,
        "host": "招聘经理",
        "title": "反问",
        "opening": "现在换你来提问，想了解什么？",
        "minutes": 3,
    }
    plan = {
        "session_id": "s",
        "stages": [current, following],
        "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
        "material": {"claim": ""},
    }
    pace = dict(index=0, elapsed=361, budget_seconds=360, spent_seconds=361)

    async def generate(*args, **kwargs):
        return {"action": "next", "line": "团队怎么沟通？", "evidence_ids": ["job"], "engine": "test"}

    body = SimpleNamespace(answer="已经做过沟通了。", oral_only=False, correction_of=None, interaction_mode="text")
    result = await live.respond("m", plan, current, [], "能举个例子吗？", body, pace, None, generate)
    assert result["move_to"] == kind and result["followup_question"] == result["lead_in"] + following["opening"]


async def test_missing_tasks_are_not_invented():
    stage = {"id": "code", "title": "独立编程", "opening": "我们一起看道编程题吧。", "host": "技术面试官", "minutes": 5}
    _, line = live.move_along({}, stage)
    assert "没有题面" in line
    body = SimpleNamespace(answer="题在哪儿？我没看到。", interaction_mode="text", oral_only=False, correction_of=None)
    result = await live.respond("m", {"live": {"kind": "full"}, "profile": {}}, stage, [], line, body, {}, None, None)
    assert result["control"] and "没有题面" in result["followup_question"]
    assert "能看到" not in result["followup_question"]


async def test_receipt_is_the_only_citable_fact_for_the_immediate_handback(monkeypatch):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    stage = {"id": "code", "host": "技术面试官", "title": "独立编程", "minutes": 8, "task_summary": "重复投递"}
    after = {
        "id": "resume",
        "host": "技术负责人",
        "title": "项目经历",
        "opening": "上个项目里你负责的决定有哪些？",
        "minutes": 8,
    }
    plan = {
        "session_id": "s",
        "stages": [stage, after],
        "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
        "material": {"claim": "自己处理重试"},
    }
    pace = dict(index=0, elapsed=122, budget_seconds=480, spent_seconds=122)
    receipt = {"question": "通过五项，还没测到什么？", "hinted": False, "attempt_id": "attempt", "verdict": "AC"}
    last = {
        "session_id": "s",
        "stage_id": "code",
        "turn_id": "k",
        "question": "写代码吗？",
        "answer": "可以。",
        "challenge_receipt": receipt,
    }

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert [x["id"] for x in evidence] == ["run"]
        assert evidence[0]["source_type"] == "workbench_run" and receipt["question"] in evidence[0]["excerpt"]
        assert "invite" not in {x["action"] for x in kwargs["candidates"]}
        return {
            "action": "next",
            "line": "这个项目中你最重要的一次决定是什么？",
            "evidence_ids": ["run"],
            "engine": "test",
        }

    body = SimpleNamespace(answer="多进程并发没有覆盖。", oral_only=False, correction_of=None, interaction_mode="voice")
    result = await live.respond("m", plan, stage, [last], receipt["question"], body, pace, last, generate)
    assert result["return_receipt_id"] == "attempt" and result["move_to"] == "resume"


def test_time_for_coding_offers_a_choice_and_does_not_require_the_user_to_ask_twice():
    stage = {"id": "knowledge", "minutes": 6}
    practice = {"id": "code", "title": "独立编程", "minutes": 8}
    pace = dict(index=0, elapsed=360, budget_seconds=360, spent_seconds=360)
    _, actions, _ = live.transition_options(
        {"stages": [stage, practice]}, stage, [], pace, None, SimpleNamespace(oral_only=False, correction_of=None)
    )
    assert {"invite", "oral"}.issubset(actions) and "next" not in actions


def test_opening_a_new_angle_uses_prior_unanswered_lenses_and_excludes_control_turns():
    stage = {"id": "design"}
    rows = [{"stage_id": "design", "decision": {"intent": "rephrase"}}]
    assert live.topic_choices(stage, rows) == live.topic_choices(stage, [])
    rows.append({"stage_id": "design", "decision": {"intent": "ask"}})
    options = live.topic_choices(stage, rows)
    assert set(options) == {"topic_a", "topic_b"}
    assert len({t[1] for t in options.values()}) == 2
    chosen = options["topic_a"]
    rows.append({"stage_id": "design", "decision": {"intent": "ask", "topic": chosen[0]}})
    assert live.topic_choices(stage, rows) and chosen not in live.topic_choices(stage, rows).values()
    rows.append({"stage_id": "design", "decision": {"intent": "ask"}})
    assert chosen not in live.topic_choices(stage, rows).values()


@pytest.mark.parametrize("selected", ["observe", "counterexample", "pivot"])
async def test_new_direction_keeps_the_actual_spoken_line_and_does_not_prescribe_an_incident(monkeypatch, selected):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    stage = {"id": "resume", "title": "项目经历", "minutes": 8, "host": "技术负责人"}
    plan = {
        "session_id": "s",
        "stages": [stage],
        "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
        "material": {"claim": "只做本地测试"},
    }
    pace = dict(index=0, elapsed=90, budget_seconds=480, spent_seconds=90)
    turns = [
        {
            "session_id": "s",
            "turn_id": "1",
            "question": "介绍一下这个项目。",
            "answer": "只在本机测过。",
            "stage_id": "resume",
        }
    ]

    line = "本机的哪个结果最影响你后来的选择？"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        choices = {c["action"] for c in kwargs["candidates"]}
        assert {"rephrase", "wait", "observe", "counterexample", "pivot"}.issubset(choices)
        assert all(
            "？" not in c["detail"]
            for c in kwargs["candidates"]
            if c["action"] in {"observe", "counterexample", "pivot"}
        )
        assert "没有明确上线时只能用假设情境" in instruction
        return {"action": selected, "line": line, "evidence_ids": ["cv"], "engine": "test"}

    body = SimpleNamespace(answer="没有部署过。", oral_only=False, correction_of=None, interaction_mode="voice")
    result = await live.respond("m", plan, stage, turns, "上线了吗？", body, pace, turns[-1], generate)
    assert result["decision"]["probe"] == selected and result["decision"]["intent"] == "ask"
    assert result["decision"]["wording"] == "generated"
    assert result["next_step"] == result["followup_question"] == line and result["next_action"] == "clarify"


def test_employer_answer_distinguishes_unknown_topics_without_claiming_company_facts():
    from proofpilot.domain.interview_dialogue import _employer_answer, _wrap_questions

    responses = []
    for topic in ("oncall", "collaboration", "mentoring", "hiring"):
        result = {
            "next_action": "answer",
            "intent": "ask_employer",
            "employer_topic": topic,
            "employer_kind": "fact",
            "evidence_ids": ["role"],
        }
        _employer_answer(result, "技术开发", False)
        _wrap_questions(
            result,
            {"stages": [{"id": "questions"}]},
            {"index": 0, "spent_seconds": 60, "budget_seconds": 180},
            responses,
        )
        assert result["reply_source"] == "unknown"
        assert result["next_action"] == "answer"
        assert result["followup_topic"] == topic
        responses.append(result)
    assert len({item["next_step"] for item in responses}) == 4
    assert "值班" in responses[0]["next_step"] and "协作" in responses[1]["next_step"]


@pytest.mark.parametrize("mode", ["code", "vibe"])
def test_after_handback_do_not_spend_unused_minutes_on_the_same_question(mode):
    stage = {"id": mode, "title": "代码", "minutes": 8}
    following = {"id": "design", "title": "设计", "minutes": 10}
    body = SimpleNamespace(oral_only=False, correction_of=None)
    pace = {"index": 0, "elapsed": 220, "budget_seconds": 480, "spent_seconds": 220}
    plan = {"stages": [stage, following]}
    receipt = {"attempt_id": "a", "verdict": "AC"}
    rows = [{"stage_id": mode, "turn_id": "x", "challenge_receipt": receipt}]
    _, choices, _ = live.transition_options(plan, stage, rows, pace, receipt, body)
    assert set(choices) == {"wait", "rephrase", "next"}
    rows.append({"stage_id": mode, "turn_id": "y", "return_receipt_id": "a", "next_action": "clarify"})
    _, choices, _ = live.transition_options(plan, stage, rows, pace, None, body)
    assert "ask" not in choices and "next" in choices
    _, choices, _ = live.transition_options({"stages": [stage]}, stage, rows, pace, None, body)
    assert "finish" in choices and "invite" not in choices


async def test_summary_uses_original_turn_labels_instead_of_model_ids():
    from proofpilot.domain.reporting.interview_notes import evaluate

    selected = [
        {**turns()[1], "display_position": 2, "stage_title": "介绍"},
        {**turns()[27], "display_position": 28, "stage_title": "项目经历"},
    ]

    async def coach(*args, **kwargs):
        assert args[0] == "episode_review"
        return {
            "strength": "你在t2中提到过R12和Redis。",
            "strength_at": "t2",
            "priority": "[t28] 还缺一个例子。",
            "priority_at": "t28",
            "related": [],
            "next_step": "对照T2与t28。",
            "example": "先用项目例子。",
            "evidence_ids": ["b1"],
            "retrieval_used_ids": ["b1"],
        }

    result = await evaluate("m", {"session_id": "s"}, selected, None, coach)
    assert result["strength"] == "你在第2问中提到过R12和Redis。"
    assert result["priority"] == "第28问 还缺一个例子。"
    assert result["strength_turn"] == "1" and result["priority_turn"] == "27"
    assert result["next_step"] == "对照第2问与第28问。"


def test_notes_quote_is_always_valid_even_at_limits():
    import json

    from proofpilot.domain.reporting.interview_notes import evidence_for

    selected = [{"question": "问题" * 225, "answer": '"' * 1300, "summary": "说明", "source_check": {"passed": True}}]
    retry = {"answer": "\n" * 1250, "question": "再次回答" * 70}
    raw = evidence_for(selected, retry)[0]["excerpt"]
    value = json.loads(raw)
    assert len(raw) <= 3000 and all(value[k] for k in ("面试官问题", "本人回答", "本人重答"))


def test_previous_clarification_does_not_overrule_the_current_answer():
    previous = [
        {"turn_id": "1", "stage_id": "project", "question": "怎么处理重试？", "answer": "按请求号去重。"},
        {
            "turn_id": "2",
            "stage_id": "project",
            "question": "边界呢？",
            "answer": "请把问题限定到一个场景。",
            "decision": {"intent": "rephrase"},
        },
    ]
    notes = live.history_for(previous)
    assert len(notes) == 1 and "按请求号去重" in notes[0]
    assert "请把问题" not in str(notes)


def test_hiring_questions_are_conversations_not_skill_evidence():
    rows = turns()[:5]
    rows[0].update(stage_id="knowledge")
    rows[1].update(stage_id="questions", reply_source="unknown", decision={"intent": "ask_employer"})
    rows[2].update(stage_id="questions", reply_source="posting", decision={"intent": "ask_employer"})
    rows[3].update(stage_id="questions", next_action="finish")
    rows[4].update(stage_id="questions", engine="local")
    assert select_answers(rows, "s") == [rows[0]]
    assert not select_answers(rows[1:], "s")
    assert all("问题" + str(n) not in str(live.history_for(rows)) for n in range(1, 5))


def test_followup_beyond_posting_keeps_a_useful_question_without_inventing_a_policy():
    from proofpilot.domain.interview_dialogue import _employer_answer, _wrap_questions

    past = []
    for topic in ["mentoring", "oncall", "hiring", "collaboration", "collaboration"]:
        result = {
            "next_action": "answer",
            "intent": "ask_employer",
            "employer_topic": topic,
            "employer_kind": "fact",
            "employer_quote": "固定每月值班一次",
            "evidence_ids": ["role"],
        }
        _employer_answer(result, "负责异步任务调度。", False, past=past)
        _wrap_questions(
            result,
            {"stages": [{"id": "questions"}]},
            {"index": 0, "spent_seconds": 20 * len(past), "budget_seconds": 180},
            past,
        )
        assert result["reply_source"] == "unknown" and "固定每月" not in result["next_step"]
        assert result["next_action"] == "answer"
        assert len(result["next_step"]) <= 60
        past.append(result)
    assert "首次" in past[0]["next_step"] or "第一" in past[0]["next_step"]
    assert "新人" in past[1]["next_step"]
    assert "反馈" in past[2]["next_step"]
    assert "协作" in past[3]["next_step"]
    assert past[4]["next_step"] != past[3]["next_step"] and "确认" not in past[4]["next_step"]


def test_live_employer_follows_requested_language_and_advances_without_repeating_a_farewell():
    from proofpilot.domain.interview_dialogue import _wrap_questions

    plan = {"stages": [{"id": "questions"}], "profile": {"language": "en"}}
    result = {
        "next_action": "answer",
        "intent": "ask_employer",
        "followup_topic": "pay",
        "reply_source": "unknown",
        "next_step": "I cannot confirm compensation.",
    }
    _wrap_questions(result, plan, {"index": 0, "spent_seconds": 179, "budget_seconds": 180}, [])
    assert result["next_action"] == "finish" and result["next_step"].isascii()
    assert "compensation" in result["next_step"] and "Thank" in result["next_step"]


def test_legacy_notes_excluding_employer_questions_are_reused_without_rewriting_history():
    from proofpilot.domain.reporting.interview_notes import reviewable_notes

    rows = turns()[:3]
    rows[1].update(stage_id="questions", reply_source="unknown")
    notes = [
        SimpleNamespace(kind="session_notes", data={"reviewed_turns": ["0", "1"], "priority_turn": "0"}),
        SimpleNamespace(kind="session_notes", data={"reviewed_turns": ["0", "2"], "priority_turn": "2"}),
        SimpleNamespace(kind="retry_notes", data={"priority_turn": "1"}),
        SimpleNamespace(kind="retry_notes", data={"priority_turn": "2"}),
    ]
    assert list(reviewable_notes(notes, rows, "session_notes")) == [notes[1]]
    assert list(reviewable_notes(notes, rows, "retry_notes")) == [notes[3]]
    assert notes[0].data["reviewed_turns"] == ["0", "1"]


COMPANY = "团队做企业知识库。研发团队80人，本次招聘计划招12人。"


def test_reverse_questions_get_company_background_under_its_own_id():
    from proofpilot.domain.interview_dialogue import _materials

    profile = {"role": "开发", "company": "星云", "jd": "负责后端服务。", "goal": "", "contribution": ""}
    source = {"claim": "", "previous": None, "dossier": {"company_context": COMPANY, "projects": [], "skills": [],
              "education": "", "jd": "负责后端服务。", "company": "星云"}, "dossier_id": "d", "code_evidence": []}
    ids = {item["id"]: item["excerpt"] for item in _materials(profile, source, "questions")}
    assert COMPANY in ids["company"]
    assert all(item["id"] != "company" for item in _materials(profile, source, "project"))


@pytest.mark.parametrize("quote,cited,source", [
    ("本次招聘计划招12人。", "company", "company"),
    ("研发团队80人", "role", "company"),
    ("研发团队500人", "company", "unknown"),
    ("", "company", "unknown"),
])
def test_employer_answer_quotes_company_background_only_verbatim(quote, cited, source):
    from proofpilot.domain.interview_dialogue import _employer_answer

    result = {"next_action": "answer", "evidence_ids": [cited], "employer_kind": "fact",
              "employer_topic": "team_size", "employer_quote": quote}
    _employer_answer(result, "负责后端服务。", False, "团队多大？", COMPANY)
    assert result["reply_source"] == source
    if source == "company":
        assert result["next_step"] == f"你提供的公司背景里写的是「{quote.rstrip('。')}」，具体以招聘方说法为准。"
    else:
        assert "500人" not in result["next_step"]


def test_long_company_background_is_cut_between_sentences():
    from proofpilot.domain.turn_rules import whole_sentences

    text = "我们做企业知识库服务。" * 300
    cut = whole_sentences(text, 2000)
    assert 1900 < len(cut) <= 2000 and cut.endswith("服务。")
    assert whole_sentences("一句话没有写完" * 2, 2000) == "一句话没有写完" * 2
