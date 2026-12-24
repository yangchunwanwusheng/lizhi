"""现场取材、角色转场及工作流实读边界。所有生成结果均为离线脚本。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from proofpilot.domain import live_dialogue as live
from proofpilot.domain.live_context import select_context


def sample(n):
    """构造不含真实资料的长场次。"""
    return [
        {
            "turn_id": f"t{i}",
            "session_id": "s",
            "stage_id": "intro" if i < 3 else "resume",
            "question": f"问题{i}",
            "answer": f"回答{i}",
        }
        for i in range(1, n + 1)
    ]


@pytest.fixture
def session(monkeypatch):
    """只替换生成器，取材、动作与证据映射走实际后端。"""
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    stage = {"id": "resume", "title": "项目经历", "minutes": 8, "host": "技术负责人"}
    plan = {
        "session_id": "s",
        "stages": [stage],
        "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
        "material": {"claim": "参与本地验证"},
    }
    pace = dict(index=0, elapsed=98, budget_seconds=480, spent_seconds=98)
    body = SimpleNamespace(
        answer="担心性能，我做了数据库的本地重放。", oral_only=False, correction_of=None, interaction_mode="voice"
    )
    return plan, stage, pace, body


async def test_recalled_history_is_actually_read_and_resolved_to_authorized_turn(session, monkeypatch):
    """通过工作流真实输入、检索和校验节点验证短标签，不访问外部服务。"""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "services" / "jiuwen"))
    from agents.retrieval import bounded_retrieval
    from workflows.contracts import Request
    from workflows.nodes import check_output_node, validate_request_node

    plan, stage, pace, body = session
    rows = sample(43)
    rows[18]["answer"] = "数据库选型，减少服务数量。"
    rows[21]["answer"] = "测的是全量回放；数据量没有到生产规模。"
    rows[42]["answer"] = "同事想先看全量回放。"
    rows[16]["challenge_receipt"] = {"question": "返回结果和预期一致"}
    rows[17]["return_receipt_id"] = "a"
    rows[5].update(question="越权原答", answer="数据库", session_id="other")
    rows[6].update(question="撤回原答", answer="数据库", retracted=True)
    rows[7].update(question="失效原答", answer="数据库")
    rows[8].update(correction_of="t8", answer="更正后的原话")
    rows[9].update(question="候选人反问", answer="数据库", stage_id="questions")
    rows[10].update(question="等待原答", answer="数据库", next_action="wait")
    rows[11].update(question="请求重述", answer="数据库", decision={"intent": "rephrase"})
    rows[12].update(question="私有上下文", answer="数据库")
    body.correction_of = "t13"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        req = Request(purpose=purpose, mission_id=mid, claim=instruction, evidence=evidence, **kwargs)
        for forbidden in ("越权原答", "撤回原答", "失效原答", "候选人反问", "等待原答", "请求重述", "私有上下文"):
            assert forbidden not in str([req.history, req.evidence])
        assert "更正后的原话" in str(req.history)
        assert "返回结果和预期一致" in str(req.history)
        assert "数据库选型" not in str(req.history)
        assert len(req.history) + sum(item.id.startswith("h") for item in req.evidence) == 12
        val = validate_request_node(**req.model_dump())
        read = await bounded_retrieval(val["evidence"], req.claim, req.budget.max_tool_calls, "offline")
        assert "数据库选型" in read["digest"] and "生产规模" in read["digest"]
        ref = next(item.id for item in req.evidence if "数据库选型" in item.excerpt)
        inputs = {
            "purpose": purpose,
            "draft_action": "ask",
            "draft_line": "减少服务和性能之间，当时怎么权衡？",
            "draft_evidence_ids": [ref],
            "authorized_ids": val["ids"],
            "allowed_actions": val["allowed_actions"],
        }
        assert check_output_node(**inputs, used_ids=["job"])["reason"] == "unread_citation"
        checked = check_output_node(**inputs, used_ids=read["used_ids"])
        assert checked["ok"]
        return {**checked["payload"], "engine": "test"}

    decision = (await live.respond("m", plan, stage, rows, "你做了什么？", body, pace, rows[-1], generate))["decision"]
    assert decision["source_turn_ids"] == ["t19"]
    assert decision["context_version"]


async def test_current_answer_is_citable_without_linking_an_unrelated_recall(session):
    """同名项目未必相关，引用当前原答不应产生旧轮次关联。"""
    plan, stage, pace, body = session
    rows = sample(30)
    rows[10]["answer"] = "手册问答要核对课程号。"
    body.answer = "这次课程号出错是教务导出，跟手册问答没关系。"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        by_id = {item["id"]: item for item in evidence}
        assert body.answer in by_id["reply"]["excerpt"]
        assert rows[10]["answer"] in by_id["h1"]["excerpt"]
        assert len(evidence) <= 8
        return {"action": "observe", "line": "教务导出这边你负责什么？", "evidence_ids": ["reply"]}

    result = await live.respond("m", plan, stage, rows, "还是课程号吗？", body, pace, rows[-1], generate)
    assert result["decision"]["source_turn_ids"] == []


@pytest.mark.parametrize("own", [True, False])
async def test_example_claim_is_not_a_personal_statement_without_explicit_contribution(session, own):
    """示例仓库允许附加本人的贡献自述，默认示例材料不能变成本人经历。"""
    plan, stage, pace, body = session
    claim = "我维护了前端" if own else "订单服务实现了幂等"
    plan["material"].update(origin="example", claim=claim)
    plan["profile"]["contribution"] = claim if own else ""

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        by_id = {item["id"]: item for item in evidence}
        assert ("cv" in by_id) is own
        assert claim in by_id["cv" if own else "example"]["excerpt"]
        if not own:
            assert "非本人经历" in by_id["example"]["path"]
        return {"action": "observe", "line": "你亲自做了什么核对？", "evidence_ids": ["job"]}

    await live.respond("m", plan, stage, [], "做过什么项目？", body, pace, None, generate)


def test_two_intro_exchanges_do_not_force_a_transition_when_scope_is_unclear(session):
    """澄清或普通短答都不能代替候选人真正完成自我介绍。"""
    plan, stage, pace, body = session
    intro = {"id": "intro", "minutes": 3}
    plan["stages"] = [intro, stage]
    rows = sample(2)
    rows[0]["decision"] = {"intent": "rephrase"}
    pace.update(spent_seconds=45, budget_seconds=180, elapsed=45)
    _, actions, _ = live.transition_options(plan, intro, rows, pace, None, body)
    assert {"ask", "next"} <= actions.keys()
    pace.update(spent_seconds=177, elapsed=177)
    _, actions, _ = live.transition_options(plan, intro, rows, pace, None, body)
    assert set(actions) == {"wait", "next"}


async def test_experience_checks_keep_selected_focus_without_importing_job_implementation(session):
    """项目经历按已确认的材料提问，岗位技术清单只在岗位环节展开。"""
    plan, stage, pace, body = session
    plan["profile"].update(jd="需要串口与DMA经验", goal="学习板级调试")
    plan["material"]["dossier"] = {"priority": "采样频率", "exclusions": "仅实验板测试，未量产。"}

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        job = json.loads(next(item["excerpt"] for item in evidence if item["id"] == "job"))
        assert next(item["excerpt"] for item in evidence if item["id"] == "scope") == "仅实验板测试，未量产。"
        assert "采样频率" in job.values()
        if stage["id"] == "resume":
            assert "DMA" not in str(job)
        else:
            assert job["JD"] == plan["profile"]["jd"]
        return {"action": "observe", "line": "你是怎么测采样间隔的？", "evidence_ids": ["reply"]}

    for key in ("resume", "knowledge"):
        stage["id"] = key
        await live.respond("m", plan, stage, [], "你负责哪部分？", body, pace, None, generate)


def test_capacity_zero_matches_no_second_selection_and_untrusted_text():
    """材料名额为零、无相关词和超长转义文本都不破坏原话或预算。"""
    rows = sample(29)
    rows[8].update(question="蓝鲸" + "\x00" * 2000, answer="浅滩" + '"' * 2000)
    rows[-1].update(question="还有呢", answer="接着说")
    assert not select_context(rows, question="蓝鲸", slots=0).evidence
    assert not select_context(rows, question="无交集", slots=3).evidence
    ctx = select_context(rows, question="蓝鲸", slots=1)
    assert len(ctx.history) == 11 and ctx.sources == {"h1": "t9"}
    excerpt = ctx.evidence[0]["excerpt"]
    assert len(excerpt) <= 3000
    assert json.loads(excerpt)["本人回答"].startswith("浅滩")
    assert "蓝鲸" not in str(ctx.history)
    for i in range(11):
        rows[i]["correction_of"] = f"old{i}"
    anchored = select_context(rows, question="蓝鲸", slots=3)
    assert len(anchored.history) == 12 and not anchored.evidence


@pytest.mark.parametrize("completed", [0, 2])
async def test_prefix_and_handoff_appear_only_as_background_with_partial_voice(session, completed):
    """已授权前文不会增加本场进度，未播出的题面不作为已听信息。"""
    plan, stage, pace, body = session
    prefix = sample(4)
    prefix[-1].update(
        question="过去未播出",
        answer="数据库前文",
        voice_playbacks=[{"completed_chars": 0}, {"completed_chars": 2}],
        challenge_receipt={"question": "旧回执"},
        decision={"intent": "ask", "topic": "decision"},
    )
    plan["context"] = {
        "prefix": prefix,
        "lens": "ownership",
        "private": "来自旧评价",
        "handoff": [{"question": "交接摘录", "answer": "数据库分工", "score": "私密评价"}],
    }
    question = "目前未播出"
    body.voice_playbacks = [SimpleNamespace(completed_chars=completed)]

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert "本人负责的行动" in instruction and "屏幕原题" in instruction
        assert kwargs["question"] == question[:completed]
        assert "过去" in str(kwargs["history"]) and "旧回执" in str(kwargs["history"])
        assert "交接摘录" in str(kwargs["history"])
        assert "数据库前文" in str(kwargs["history"])
        assert "数据库前文" not in str(evidence) and "数据库分工" not in str(evidence)
        for forbidden in ("未播出", "来自旧评价", "私密评价"):
            assert forbidden not in str([kwargs, instruction, evidence])
        choices = {item["action"] for item in kwargs["candidates"]}
        assert {"observe", "counterexample", "pivot"} <= choices
        assert "reconcile" not in choices
        return {"action": "observe", "line": "你亲手验证的是哪一步？", "engine": "test", "evidence_ids": ["cv"]}

    result = await live.respond("m", plan, stage, [], question, body, pace, None, generate)
    assert result["question"] == question
    assert result["decision"]["source_turn_ids"] == []
    assert result["decision"]["probe"] == "observe"
    assert "return_receipt_id" not in result


def test_unspoken_question_does_not_participate_in_retrieval():
    """部分播放只影响问题，原答仍可参与取材。"""
    rows = sample(18)
    rows[7].update(question="题面未播出", answer="数据库", voice_playbacks=[{"completed_chars": 0}])
    rows[-1].update(question="还有呢", answer="接着说")
    assert not select_context(rows, question="未播出", slots=3).evidence
    ctx = select_context(rows, question="数据库", slots=3)
    assert ctx.sources == {"h1": "t8"}
    assert "未播出" not in str(ctx.evidence) and "数据库" in str(ctx.evidence)


async def test_new_host_keeps_an_original_followup_and_near_time_limit_blocks_topics(session):
    """换人按实际面试官生成的第一问交接，截止后不重开话题。"""
    plan, stage, pace, body = session
    plan["stages"].append({"id": "match", "host": "招聘经理", "title": "协作", "minutes": 5, "opening": "原提纲"})
    pace.update(elapsed=479, spent_seconds=479)
    line = "和同事有分歧时，哪条建议让你改变了想法？"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert {x["action"] for x in kwargs["candidates"]} == {"wait", "next"}
        assert "招聘经理" in instruction
        assert "技术负责人" not in instruction
        return {"action": "next", "line": line, "evidence_ids": ["job"], "engine": "test"}

    result = await live.respond("m", plan, stage, [], "结果呢？", body, pace, None, generate)
    assert result["move_to"] == "match"
    assert result["next_step"] == result["followup_question"] == result["lead_in"] + line
    assert "我是招聘经理，" in result["lead_in"]
    assert result["decision"]["wording"] == "generated"


async def test_source_check_cannot_mix_another_source_or_old_goal(session):
    """验证原函数后不注入历史证据、教练目标或交接。"""
    plan, stage, pace, body = session
    plan["context"] = {"handoff": [{"question": "旧交接", "answer": "旧摘录"}], "lens": "ownership"}
    rows = sample(20)
    rows[5]["answer"] = "数据库"
    rows[-1].update(source_check={"tests": []}, summary="实际验证记录")

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert [x["id"] for x in evidence] == ["run"]
        assert "本人负责的行动" not in instruction
        assert "旧交接" not in str(kwargs)
        assert all(
            x["action"]
            not in {"topic_a", "topic_b", "observe", "tradeoff", "counterexample", "repair", "pivot", "reconcile"}
            for x in kwargs["candidates"]
        )
        return {"action": "ask", "line": "还需要验证哪个边界？", "evidence_ids": ["h1"], "engine": "test"}

    with pytest.raises(HTTPException, match="本轮实际提供"):
        await live.respond("m", plan, stage, rows, "结果呢？", body, pace, rows[-1], generate)


async def test_followup_tracks_the_original_answer_until_a_real_pivot(session):
    """换角度前保留起点，重复补问不挤占反例和澄清机会。控制轮次不改动原答。"""
    plan, stage, pace, body = session
    rows = []
    cases = [
        ("observe", "哪次数据让你有这个判断？"),
        ("observe", "那次重放，哪个记录最关键？"),
        ("counterexample", "如果另一台同时写，这个结论还成立吗？"),
        ("reconcile", "你说只在本地测过，两台机器是怎样模拟的？"),
        ("pivot", "换个话题，交接时你最担心什么？"),
        ("observe", "哪份操作记录最有用？"),
    ]
    question = "当时怎么验证的？"
    for index, (action, line) in enumerate(cases):

        async def generate(purpose, mid, instruction, evidence, *, index=index, action=action, line=line, **kwargs):
            actions = {c["action"] for c in kwargs["candidates"]}
            assert action in actions and {"pivot", "rephrase", "wait"} <= actions
            assert "ask" not in actions and len(actions) <= 8
            assert ("observe" not in actions) == (index == 2)
            assert ("counterexample" not in actions) == (index in {3, 5})
            assert ("tradeoff" in actions) == (index in {0, 2, 5})
            assert ("repair" in actions) == (index == 3)
            assert ("reconcile" in actions) == (index in {1, 2, 3})
            ids = ["reply"]
            if index in {1, 2, 3, 4}:
                start = next(e for e in evidence if e["id"] == "h1")
                assert json.loads(start["excerpt"])["本人回答"] == "初始判断"
                assert "初始判断" not in str(kwargs["history"])
                ids.append("h1")
            else:
                assert "追问起点" not in str(evidence)
            return {"action": action, "line": line, "evidence_ids": ids, "engine": "test"}

        body.answer = "初始判断" if index == 0 else f"补充回答{index}"
        result = await live.respond("m", plan, stage, rows, question, body, pace, rows[-1] if rows else None, generate)
        assert result["next_action"] == "clarify" and result["next_step"] == line
        assert result["decision"]["intent"] == "ask" and result["decision"]["probe"] == action
        assert result["decision"]["source_turn_ids"] == (["t0"] if index in {1, 2, 3, 4} else [])
        rows.append(dict(result, session_id="s", turn_id=f"t{index}"))
        question = line
        if index == 0:
            rows.append(dict(rows[0], turn_id="control", decision={"intent": "rephrase"}, answer="请说慢些。"))


def test_anchor_uses_one_shared_slot_and_must_be_an_active_candidate_statement():
    """已撤回、被更正、不同场次的原话均不能恢复为追问起点。"""
    rows = sample(38)
    rows[7]["answer"] = "起点内容"
    rows[8]["answer"] = "其他数据库内容"
    ctx = select_context(rows, answer="数据库", slots=2, anchor="t8")
    assert ctx.sources == {"h1": "t8", "h2": "t9"}
    assert len(ctx.history) + len(ctx.evidence) == 12
    assert "起点内容" not in str(ctx.history)
    assert not select_context(rows, answer="数据库", slots=0, anchor="t8").evidence
    rows[7]["retracted"] = True
    assert "起点内容" not in str(select_context(rows, slots=2, anchor="t8"))
    rows[7].update(retracted=False, session_id="elsewhere")
    assert "起点内容" not in str(select_context(live.active_records(rows, "s"), slots=2, anchor="t8"))
    rows[7].update(session_id="s")
    rows[10]["correction_of"] = "t8"
    assert "起点内容" not in str(select_context(live.active_records(rows, "s"), slots=2, anchor="t8"))


def test_a_counterexample_opens_a_repair_without_forcing_it():
    """反例后可收住、追问实际依据或补缺口。一次补救之后不立刻再加反例。"""
    stage = {"id": "resume"}
    rows = sample(4)[-2:]
    rows[0]["decision"] = dict(intent="ask", wording="generated", probe="counterexample")
    inquiry = live.active_inquiry(stage, rows[:1])
    assert set(inquiry.routes(stage)) == {"repair", "observe", "pivot", "reconcile", "restore"}
    rows[1]["decision"] = dict(intent="ask", wording="generated", probe="repair")
    after = live.active_inquiry(stage, rows)
    assert after.anchor == rows[0]["turn_id"]
    assert set(after.routes(stage)) == {"observe", "pivot", "reconcile"}
    rows[1]["decision"]["wording"] = "stage_prompt"
    assert live.active_inquiry(stage, rows).anchor is None


@pytest.mark.parametrize("previous", [None, "observe", "old", "topic"])
async def test_recruiter_can_deepen_each_event_once_and_respects_clarification(session, previous):
    plan, stage, pace, body = session
    stage.update(id="match", title="动机与协作", host="招聘经理")
    rows = sample(2) if previous else []
    if previous:
        rows[0].update(stage_id="match", decision={"intent": "ask", "wording": "generated"})
        if previous == "topic":
            rows[0]["decision"]["topic"] = "conflict"
        elif previous == "observe":
            rows[0]["decision"]["probe"] = previous
        rows[1].update(stage_id="match", decision={"intent": "rephrase"})

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        options = {c["action"]: c["detail"] for c in kwargs["candidates"]}
        assert "ask" not in options
        assert ("observe" in options) == (previous in {None, "topic"})
        assert ("团队分歧" in options["topic_a"]) == (previous != "topic")
        return dict(action="topic_a", line="你怎么看团队分工？", evidence_ids=["job"], engine="test")

    result = await live.respond("m", plan, stage, rows, "团队合作呢？", body, pace, None, generate)
    assert result["decision"]["topic"] == ("choice" if previous == "topic" else "conflict")


async def test_live_probe_options_fit_the_workflow_when_a_coding_invitation_is_open(session):
    """实战交接保留本人选择和控制动作，追问与开放邀请合计不超过真实工作流上限。"""
    plan, stage, pace, body = session
    plan["stages"].append(
        {"id": "code", "title": "编程", "minutes": 6, "host": "技术负责人", "task_summary": "用例验证"}
    )
    rows = sample(4)[-2:]
    for row in rows:
        row["decision"] = {"intent": "ask", "wording": "generated", "probe": "observe"}

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        choices = {option["action"] for option in kwargs["candidates"]}
        assert choices == {"wait", "rephrase", "invite", "oral", "tradeoff", "counterexample", "reconcile", "pivot"}
        return {"action": "tradeoff", "line": "那为什么选了本地重放？", "evidence_ids": ["reply"]}

    result = await live.respond("m", plan, stage, rows, "你怎么测的？", body, pace, rows[-1], generate)
    assert result["decision"]["probe"] == "tradeoff"
    assert result["decision"]["gate"] == "available"
    assert result["next_action"] == "clarify" and "move_to" not in result
    record = dict(result, turn_id="next", session_id="s")
    assert live.active_inquiry(stage, [*rows, record]).anchor == rows[0]["turn_id"]


@pytest.mark.parametrize("lens", ["verification", "failure", "transfer"])
def test_practice_lens_does_not_reopen_a_choice_question(lens):
    """仅给出本次目标允许的方向，刚转向的技术提问也不重复假设。"""
    stage = {"id": "resume"}
    opening = live.active_inquiry(stage, [])
    assert set(opening.routes(stage)) == {"tradeoff", "observe", "counterexample", "pivot"}
    assert set(opening.routes(stage, lens)) == {"observe", "counterexample", "pivot"}
    pivot = dict(stage_id="resume", decision={"intent": "ask", "wording": "generated", "probe": "pivot"})
    rephrased = dict(stage_id="resume", decision={"intent": "rephrase"})
    after = live.active_inquiry(stage, [pivot, rephrased])
    assert after.anchor is None and after.after_pivot
    assert set(after.routes(stage)) == {"observe", "tradeoff", "pivot"}
    assert set(after.routes(stage, lens)) == {"observe", "pivot"}


def test_source_versions_do_not_allow_contradiction_inferred_from_two_results():
    from proofpilot.domain.interview_topics import Inquiry

    active = Inquiry("origin", ("observe",), False)
    project = active.routes({"id": "project"})
    assert "reconcile" not in project and "observe" in project
    assert "reconcile" in active.routes({"id": "resume"})


async def test_post_counterexample_keeps_both_condition_check_and_user_controls(session):
    plan, stage, pace, body = session
    plan["stages"].append(
        {"id": "code", "title": "编程", "minutes": 6, "host": "技术负责人", "task_summary": "压力测试"}
    )
    rows = sample(4)[-2:]
    for row in rows:
        row["decision"] = {"intent": "ask", "wording": "generated", "probe": "counterexample"}

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        opts = {c["action"] for c in kwargs["candidates"]}
        assert opts == {"restore", "repair", "reconcile", "pivot", "wait", "rephrase", "oral", "invite"}
        return dict(action="restore", line="最后一次检查后才取消呢？", evidence_ids=["reply"], engine="test")

    result = await live.respond("m", plan, stage, rows, "取消后呢？", body, pace, rows[-1], generate)
    assert result["decision"]["probe"] == "restore" and result["decision"]["intent"] == "ask"
    current = dict(result, turn_id="current", session_id="s")
    follow = live.active_inquiry(stage, [*rows, current])
    assert "counterexample" not in follow.routes(stage)


async def test_offline_outline_does_not_resume_the_generic_four_question_loop(session, monkeypatch):
    from proofpilot.domain.interview_topics import TOPICS

    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=False))
    plan, stage, pace, body = session
    plan["stages"].append({
        "id": "questions", "title": "反问", "host": "招聘经理", "minutes": 1, "opening": "你还有什么想问的吗？",
    })
    rows = []
    current = "讲讲一次重要的决定。"
    for i in range(len(TOPICS["resume"])):
        result = await live.respond("m", plan, stage, rows, current, body, pace, rows[-1] if rows else None, None)
        assert result["decision"]["wording"] == "agenda"
        assert result["followup_question"] not in {r["question"] for r in rows}
        rows.append(dict(result, turn_id=f"r{i}", session_id="s"))
        current = result["followup_question"]
    assert len({r["decision"]["topic"] for r in rows}) == len(TOPICS["resume"])
    last = await live.respond("m", plan, stage, rows, current, body, pace, rows[-1], None)
    assert last["move_to"] == "questions" and last["next_action"] == "advance"


@pytest.mark.parametrize("cited", [["job"], ["reply"], ["h1"]])
async def test_reconciliation_must_cite_both_actual_statements(session, cited):
    plan, stage, pace, body = session
    rows = sample(4)[-1:]
    rows[0]["decision"] = {"intent": "ask", "wording": "generated", "probe": "observe"}

    async def generate(*args, **kw):
        assert "reconcile" in {c["action"] for c in kw["candidates"]}
        return dict(action="reconcile", line="两次操作的条件有什么差别？", evidence_ids=cited, engine="test")

    with pytest.raises(HTTPException, match="起点"):
        await live.respond("m", plan, stage, rows, "这是同一个环境吗？", body, pace, rows[0], generate)


def test_large_project_bundle_preserves_complete_qualifications_and_valid_json():
    projects = [
        dict(name="API项目" + str(i), contribution="我" + "查" * 349, result="结"*170, stack="栈"*120)
        for i in range(4)
    ]
    limited = "我负责上线是之前的计划，实际由队友负责，我只做回归测试。"
    projects.append(dict(name="课题五", contribution=limited, result="", stack=""))
    plan = dict(
        profile={"role": "工程师", "company": "", "jd": "", "goal": ""},
        material=dict(claim="", dossier={"projects": projects, "education": "课"*175}),
    )
    items = live._facts(plan, {"id": "resume"}, None, "做过回归测试")
    raw = next(item["excerpt"] for item in items if item["id"] == "cv")
    assert len(raw) <= 3000
    assert json.loads(raw)["其他项目"][-1]["本人陈述的分工"] == limited
    # 单条分工也不能按字截掉句尾的否定。
    long = "我当时" + "核" * 480 + "。真正实施的是队友，不是我。"
    projects[0]["contribution"] = long
    raw = next(item["excerpt"] for item in live._facts(plan, {"id": "intro"}, None, "你好") if item["id"] == "cv")
    assert json.loads(raw)["其他项目"][0]["本人陈述的分工"] == long


def test_an_acknowledgement_does_not_replace_the_question_or_consume_a_code_handback():
    from proofpilot.domain.interview_dialogue import last_live_turn

    owner = {
        "session_id": "s", "stage_id": "resume", "turn_id": "origin",
        "challenge_receipt": {"attempt_id": "a"}, "followup_question": "用例中哪一步失败了？",
    }
    stage = {"id": "code", "entry_turn_id": "origin"}
    pause = {"session_id": "s", "stage_id": "code", "turn_id": "p", "next_action": "wait",
             "followup_question": "好，你先想。"}
    assert last_live_turn([pause], "s", stage) is None
    assert last_live_turn([owner, pause], "s", stage) == owner
    newer = {**pause, "turn_id": "p2", "next_action": "clarify", "followup_question": "知道结果的依据呢？"}
    assert last_live_turn([owner, pause, newer], "s", stage) == newer
    assert last_live_turn([owner, pause, newer, {**pause, "turn_id": "p3", "correction_of": "p2"}], "s", stage) == owner


def test_pivot_is_bound_to_the_answered_question_and_does_not_resurrect_a_correction():
    """已收住的原问留在本场有界历史，纠正、撤回和跨场后不可继续传入。"""
    rows = sample(31)
    rows[6].update(
        question="旧问题的标记",
        answer="原答标记",
        next_step="新话题的标记",
        decision={"intent": "ask", "probe": "pivot", "wording": "generated"},
    )
    rows[9].update(question="撤回标记", retracted=True, decision=rows[6]["decision"])
    rows[10].update(question="跨场标记", session_id="outside", decision=rows[6]["decision"])
    ctx = select_context(live.active_records(rows, "s"), slots=3)
    assert len(ctx.history) + len(ctx.evidence) <= 12
    saved = [note for note in ctx.history if "已收住" in note]
    assert len(saved) == 1 and "旧问题的标记" in saved[0] and "原答标记" in saved[0]
    assert all(t not in str(ctx) for t in ("新话题的标记", "跨场标记", "撤回标记"))
    rows[-1]["correction_of"] = "t7"
    assert "原答标记" not in str(select_context(live.active_records(rows, "s"), slots=3))


async def test_pending_answer_cannot_be_replaced_by_a_question_during_wait(session):
    """等待的播报不由模型另出一道题，原题也不会变成新的回答证据。"""
    plan, stage, pace, body = session
    body.answer = "让我想一会。"

    async def generate(*args, **kwargs):
        return {"action": "wait", "line": "那最关键的是哪一步？", "evidence_ids": ["reply"], "engine": "test"}

    result = await live.respond("m", plan, stage, [], "原题", body, pace, None, generate)
    assert result["next_action"] == "wait"
    assert result["next_step"] == result["followup_question"] == "你慢慢想。"
    assert result["decision"]["wording"] == "stage_prompt"
    assert not live.active_records([dict(result, session_id="s", turn_id="t1")], "s")


def test_truncated_handoff_keeps_final_correction_separate_from_opening_claim():
    """明确的交接只作有界背景，不把末尾纠正截掉或拼成原句。"""
    transfer = {"question": "什么时间？", "answer": "当时理解是当日" + "补充材料" * 120 + "更正，是入库后第二天。"}
    ctx = select_context([], slots=3, handoff=[transfer])
    assert len(ctx.history) == 1 and not ctx.evidence and not ctx.sources
    note = ctx.history[0]
    assert "当时理解是当日" in note and "〔中段省略〕" in note and note.endswith("更正，是入库后第二天。")
    assert len(note) <= 305


@pytest.mark.parametrize("pad", ["口述", "\x00", "🤝🏻"])
def test_evidence_excerpt_retains_the_last_correction_and_marks_omissions(pad):
    """即使转义后需要再次缩短，也要保留回答末尾的否定和题面条件。"""
    row = sample(1)[0]
    row.update(
        question="当时怎么选" + pad * 500 + "只说你亲眼见过的部分。",
        answer="当时我们上线了" + pad * 3000 + "我更正一下，只在模拟环境试过。",
    )
    data = select_context([row], slots=1, anchor=row["turn_id"]).evidence[0]
    assert len(data["excerpt"]) <= 3000 and "节选" in data["path"]
    excerpt = json.loads(data["excerpt"])
    assert excerpt["问题"].endswith("只说你亲眼见过的部分。")
    assert excerpt["本人回答"].endswith("我更正一下，只在模拟环境试过。")
    assert excerpt["本人回答"].startswith("当时我们上线了")
    assert excerpt["本人回答"].count("〔中段省略〕") == 1


async def test_live_input_keeps_the_end_of_current_reply_in_both_channels(session):
    """最新回答既独立传入也可引用，两处不能给模型相反的前提。"""
    plan, stage, pace, body = session
    body.answer = "我负责过迁移。" + "过程" * 1900 + "更正一下，我只旁听过讨论。"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        reply = next(item for item in evidence if item["id"] == "reply")
        assert len(reply["excerpt"]) <= 3000
        assert reply["excerpt"].endswith("我只旁听过讨论。")
        assert "〔中段省略〕" in reply["excerpt"] and "节选" in reply["path"]
        assert kwargs["answer"] == body.answer
        return dict(action="pivot", line="那你后来参与了哪一步？", evidence_ids=["reply"], engine="test")

    await live.respond("m", plan, stage, [], "你参加过吗？", body, pace, None, generate)


async def test_latest_asr_final_controls_turn_taking_but_never_replaces_the_answer(session):
    """有过思考停顿后继续答题，应让工作流看见先后关系，不能吞掉第二句话。"""
    plan, stage, pace, body = session
    last = "我会查事务日志，确认订单有没有成功提交。"
    body.answer = "我想一下。" + last
    body.final_segment_chars = len(last)

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        reply = next(e for e in evidence if e["id"] == "reply")
        assert json.loads(reply["excerpt"]) == {"前段": "我想一下。", "末段": last}
        assert "末段" in instruction
        assert kwargs["answer"] == body.answer
        return dict(action="observe", line="你会核对哪一项记录？", evidence_ids=["reply"], engine="test")

    turn = await live.respond("m", plan, stage, [], "你怎么核对？", body, pace, None, generate)
    assert turn["answer"] == body.answer


def test_final_segment_must_be_part_of_a_voice_or_video_answer():
    """分段只能指向本次答案内部，不允许另传任意文本作为语音结论。"""
    from pydantic import ValidationError

    from proofpilot.api.routers.studio import StageAnswer

    base = dict(session_id="0" * 32, expected_revision=1, answer="🙂先等等。后来补上了。")
    for mode in ("voice", "video"):
        assert StageAnswer(**base, interaction_mode=mode, final_segment_chars=6).final_segment_chars == 6
    for mode, length in [("voice", -1), ("voice", 0), ("video", True), ("voice", len(base["answer"])), ("text", 2)]:
        with pytest.raises(ValidationError):
            StageAnswer(**base, interaction_mode=mode, final_segment_chars=length)


@pytest.mark.parametrize(
    "heard, replayed, expected", [(0, None, ""), (2, None, "你怎"), (2, 4, "你怎么验"), (5, 0, "你怎么验证")]
)
async def test_wait_preserves_question_progress_without_copying_audio_receipts(session, heard, replayed, expected):
    """思考不是下一题。服务端从原始时序继承本题播报边界，而不重复登记语音事件。"""
    plan, stage, pace, body = session
    question = "你怎么验证这一点？"
    wait = dict(
        session_id="s",
        turn_id="wait",
        stage_id="resume",
        question=question,
        answer="等一下。",
        next_action="wait",
        voice_playbacks=[{"completed_chars": heard, "outcome": "cancelled", "end_ms": 10}],
    )
    body.voice_playbacks = [] if replayed is None else [SimpleNamespace(completed_chars=replayed)]
    caught = []

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        caught.append(kwargs["question"])
        return dict(action="observe", line="看的是哪条日志？", evidence_ids=["reply"], engine="test")

    answer = await live.respond("m", plan, stage, [wait], question, body, pace, None, generate)
    # 头一句没过核对会请模型换一句，那一次也只能给他听到的部分。
    assert set(caught) == {expected}
    assert "voice_playbacks" not in answer
    row = dict(answer, turn_id="real", session_id="s")
    history = select_context([row]).history
    assert "这一点" not in str(history)
    for changed in ({"stage_id": "design"}, {"session_id": "other"}, {"retracted": True}, {"question": "另一道题"}):
        body.voice_playbacks = []
        await live.respond("m", plan, stage, [{**wait, **changed}], question, body, pace, None, generate)
        assert caught[-1] == question


@pytest.mark.parametrize("completed", [0, 3, None])
async def test_clarification_after_interruption_keeps_the_unheard_condition_local(session, completed):
    """被打断时不能让只收到前缀的生成器改掉题目条件。完整播完后仍可自然改述。"""
    plan, stage, pace, body = session
    question = "原版提交成功但入队失败，重试能读到什么？"
    body.answer = "您问的是怎么判断，还是怎么处理？"
    body.voice_playbacks = [SimpleNamespace(completed_chars=completed if completed is not None else len(question))]
    requests = []
    generated = "改版提交失败，消费者能读到什么？" if completed is not None else "重试时能读取哪些已提交的记录？"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        requests.append(kwargs["question"])
        if completed is not None:
            assert "入队失败" not in str([kwargs, instruction, evidence])
        assert kwargs.get("allow_question_replay", False) is (completed is not None)
        action = "repeat" if completed is not None else "rephrase"
        return dict(action=action, line=generated, evidence_ids=["reply"], engine="test")

    result = await live.respond("m", plan, stage, [], question, body, pace, None, generate)
    assert requests == [question[:completed]]
    assert result["decision"]["intent"] == "rephrase"
    assert not result["decision"]["source_turn_ids"]
    assert result["next_step"] == result["followup_question"] == (question if completed is not None else generated)
    if completed is not None:
        assert result["heard_chars"] == completed
        assert result["decision"]["wording_reason"] == "interrupted_question"
        assert result["decision"]["wording"] == "stage_prompt"
    else:
        assert "heard_chars" not in result and result["decision"]["wording"] == "generated"


async def test_interrupt_during_correction_does_not_repeat_the_invalid_premise(session):
    """更正时原问题的前提可能已被撤回，不能拿它覆盖针对更正的澄清。"""
    plan, stage, pace, body = session
    rows = sample(1)
    body.correction_of = rows[0]["turn_id"]
    body.voice_playbacks = [SimpleNamespace(completed_chars=0)]
    body.answer = "上线的是同事，我只改了测试。您想问我哪部分？"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert not kwargs["question"] and not kwargs.get("allow_question_replay")
        return dict(action="rephrase", line="你改的是哪部分测试？", evidence_ids=["reply"], engine="test")

    result = await live.respond("m", plan, stage, rows, "你上线后怎么回滚？", body, pace, None, generate)
    assert result["next_step"] == result["followup_question"] == "你改的是哪部分测试？"
    assert result["decision"]["wording"] == "generated"


async def test_refocus_follows_the_open_inquiry_through_controls_but_not_a_new_answer(session):
    """模型只能标识刚发出的动作，决定下一轮约束的是真实发出且仍可用的历史。"""
    plan, stage, pace, body = session
    rows = []
    replies = iter(
        [
            ("observe", True, "当时看的是哪一份对照？"),
            ("wait", False, "你慢慢想。"),
            ("rephrase", False, "我问的是对照组的来源。"),
            ("observe", False, "这两组的采样窗口分别是什么？"),
            ("pivot", False, "你自己负责哪一步？"),
        ]
    )
    flags = []

    async def generate(*args, **kw):
        flags.append(kw.get("prior_refocus", False))
        action, flag, line = next(replies)
        return {"action": action, "refocused": flag, "evidence_ids": ["reply"], "line": line, "engine": "test"}

    question = "你怎么验证的？"
    # 等待和换说法只认本人开口提过的那一轮。
    spoken = {1: "让我想一下", 2: "能换个说法吗？"}
    answered = body.answer
    for i in range(5):
        body.answer = spoken.get(i, answered)
        result = await live.respond("m", plan, stage, rows, question, body, pace, rows[-1] if rows else None, generate)
        assert "refocused" not in result
        assert bool(result["decision"].get("refocused")) == (i == 0)
        rows.append(dict(result, session_id="s", turn_id=str(i)))
        if result["next_action"] != "wait":
            question = result["next_step"]
    assert flags == [False, True, True, True, False]
    assert not live.active_inquiry(stage, rows).refocused
    assert not live.active_inquiry(stage, live.active_records([{**rows[0], "retracted": True}], "s")).refocused


@pytest.mark.parametrize(
    "answer,action,line",
    [
        ("我看到了题，调用方是什么意思？", "explain_term", "指发起这次调用的那段代码。"),
        ("上线的是同事，我只做了测试。", "observe", "你在测试里核对了什么？"),
        ("上线的是同事，您问的是谁的操作？", "rephrase", "你本人做了哪部分测试？"),
    ],
)
async def test_interruption_allows_explanations_and_spoken_corrections(session, answer, action, line):
    """只在选中重播时使用原题，保留屏幕读题后的具体澄清和口述更正。"""
    plan, stage, pace, body = session
    body.answer = answer
    body.voice_playbacks = [SimpleNamespace(completed_chars=0)]

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert not kwargs["question"] and kwargs["allow_question_replay"] is True
        return dict(action=action, line=line, evidence_ids=["reply"], engine="test")

    result = await live.respond("m", plan, stage, [], "你上线后怎么回滚？", body, pace, None, generate)
    assert result["next_step"] == result["followup_question"] == line
    assert result["decision"]["wording"] == "generated"
    assert result["decision"]["intent"] == ("ask" if action == "observe" else "rephrase")


@pytest.mark.parametrize("action", ["repeat", "explain_term"])
async def test_local_clarification_requires_incomplete_playback(session, action):
    """未提供重播许可时，即便下游错误返回重播指令也不能接受。"""
    plan, stage, pace, body = session

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert "allow_question_replay" not in kwargs
        return dict(action=action, line="再说一遍。", evidence_ids=["reply"], engine="test")

    with pytest.raises(HTTPException) as exc:
        await live.respond("m", plan, stage, [], "你上线后怎么回滚？", body, pace, None, generate)
    assert exc.value.status_code == 502


async def test_refusal_marker_survives_long_session_without_exposing_private_text(session):
    """现场拒谈产生控制标记，长场取材只保留阶段提醒而不回放敏感原文。"""
    plan, stage, pace, body = session
    body.answer = '不方便透露虚构客户隐私编号SECRET-42。'
    async def generate(purpose, mid, instruction, evidence, **kwargs):
        return {'action': 'pivot', 'line': '我们聊聊你做的记录。', 'evidence_ids': ['reply'], 'refusal_closed': True}
    result = await live.respond('m', plan, stage, [], '虚构秘密客户SECRET-42是谁？', body, pace, None, generate)
    assert result['decision']['refusal_closed'] is True
    assert 'refusal_closed' not in {k: v for k, v in result.items() if k != 'decision'}
    result.update(turn_id='t1', session_id='s')
    rows = [result, *sample(30)]
    for i, row in enumerate(rows[1:], 2):
        row.update(turn_id=f't{i}', session_id='s', stage_id='resume')
        if i in {7, 12}:
            row['decision'] = {'intent': 'ask', 'probe': 'pivot', 'wording': 'generated'}
    ctx = select_context(live.active_records(rows, 's'), question='问题7', answer='回答7', slots=3, anchor='t1')
    text = str([ctx.history, ctx.evidence, ctx.sources])
    assert 'SECRET-42' not in text
    assert '拒谈' in text and '项目经历' in text and '主动' in text
    assert 't1' not in ctx.sources.values()
    assert len(ctx.history) + len(ctx.evidence) <= 12


def test_refusal_control_does_not_cross_sessions_or_treat_all_pivots_as_refusals():
    rows = sample(3)
    rows[0].update(session_id='other', answer='其他人敏感内容', decision={'intent':'ask','wording':'generated','probe':'pivot','refusal_closed':True})
    rows[1]['decision'] = {'intent':'ask','wording':'generated','probe':'pivot'}
    ctx = select_context(live.active_records(rows, 's'), prefix=[rows[0]], slots=3)
    assert '拒谈' not in str(ctx.history)
    assert '其他人敏感内容' not in str([ctx.history, ctx.evidence])
    assert '回答2' in str(ctx.history)


def test_refusal_control_keeps_authorized_handoff_and_allows_reopening():
    """提醒是控制指令，不让历史拒谈限制已授权交接或本人主动重新开放。"""
    row = sample(1)[0]
    row.update(stage_id='resume', answer='不愿透露私密值XX', decision={'intent':'ask', 'probe':'pivot', 'wording':'generated', 'refusal_closed':True})
    handoff = [{'question':'授权的工作', 'answer':'本人确认的公开经历'}]
    ctx = select_context([row], handoff=handoff, question='我愿意重新讲这件事', slots=3)
    assert '本人确认的公开经历' in str(ctx.history)
    assert '私密值XX' not in str([ctx.history, ctx.evidence])
    assert '本人主动重新开放' in str(ctx.history)
    assert len(ctx.history) + len(ctx.evidence) <= 12
    # 后续显式更正原拒答时，原控制记录按已有替代规则退出。
    revised = {**row, 'turn_id':'new', 'correction_of':row['turn_id'], 'answer':'这次我愿意说公开部分', 'decision':{'intent':'ask'}}
    after = select_context(live.active_records([row, revised], 's'), slots=3)
    assert '拒谈' not in str(after.history)
    assert '这次我愿意说公开部分' in str(after.history)


async def test_only_actual_pivot_stores_refusal_and_fallback_retains_it(session):
    plan, stage, pace, body = session
    body.answer = '这个我不方便说。'
    async def make(action, line):
        async def generate(*args, **kwargs):
            return {'action':action, 'line':line, 'evidence_ids':['reply'], 'refusal_closed':True}
        return await live.respond('m', plan, stage, [], '之前问题？', body, pace, None, generate)
    nonpivot = await make('observe', '你当时看到了什么？')
    assert 'refusal_closed' not in nonpivot['decision']
    # 回声被本地去重改写，动作仍然是pivot，标记不能丢失。
    fallback = await make('pivot', '之前问题？')
    assert fallback['decision']['wording'] == 'stage_prompt'
    assert fallback['decision']['refusal_closed'] is True
    fallback.update(turn_id='t0', session_id='s')
    assert '拒谈' in str(select_context([fallback]).history)


async def test_declined_control_passes_real_workflow_check_into_later_request(session, monkeypatch):
    """不模拟控制标记，由真实校验节点产生并走两次实际后端入口。"""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / 'services' / 'jiuwen'))
    from workflows.contracts import Request
    from workflows.nodes import check_output_node, validate_request_node

    plan, stage, pace, body = session
    body.answer = '涉及私人信息，我不方便回答。'
    async def first(purpose, mid, instruction, evidence, **extra):
        req = Request(purpose=purpose, mission_id=mid, claim=instruction, evidence=evidence, **extra)
        checked = validate_request_node(**req.model_dump())
        verdict = check_output_node(
            purpose='live_turn', live_medium=req.live_medium, allowed_actions=checked['allowed_actions'],
            authorized_ids=checked['ids'], used_ids=checked['ids'], draft_move='declined.pivot',
            draft_observed='不愿讨论这件事', draft_line='聊聊你负责的记录。', draft_evidence_ids=['reply'],
        )
        assert verdict['ok'], verdict
        return {**verdict['payload'], 'engine':'test'}
    old = await live.respond('m', plan, stage, [], '你的私人资料是什么？', body, pace, None, first)
    assert old['decision']['refusal_closed'] is True
    old.update(session_id='s', turn_id='t1')
    body.answer = '我负责写入本地日志。'
    async def second(purpose, mid, instruction, evidence, **extra):
        content = str([evidence, extra['history']])
        assert '私人资料是什么' not in content and '涉及私人信息' not in content
        assert '本场控制提醒' in content and '项目经历' in content
        assert '本地日志' in content
        return {'action':'observe', 'line':'日志里记录了哪些字段？', 'evidence_ids':['reply']}
    await live.respond('m', plan, stage, [old], old['followup_question'], body, pace, old, second)


def test_long_refusal_does_not_evict_explicit_handoff():
    rows = sample(25)
    for i, row in enumerate(rows):
        row.update(stage_id='resume', source_check={'summary':'sample'})
        if i == 1:
            row['decision'] = {'intent':'ask', 'probe':'pivot', 'wording':'generated', 'refusal_closed':True}
            row['answer'] = '不可回放的秘密'
    handoff = [{'question':f'交接问题{i}', 'answer':f'已授权原话{i}'} for i in range(3)]
    ctx = select_context(rows, handoff=handoff, slots=3)
    assert all(f'已授权原话{i}' in str(ctx.history) for i in range(3))
    assert '不可回放的秘密' not in str([ctx.history,ctx.evidence])
    assert len(ctx.history) + len(ctx.evidence) <= 12


async def test_fresh_observation_after_two_questions_becomes_its_own_anchor(session):
    """新的可核验线索不必硬塞进取舍或矛盾，不得从档案凭空制造线索。"""
    plan, stage, pace, body = session
    rows = sample(4)[2:]
    for row in rows:
        row["decision"] = {"intent": "ask", "wording": "generated", "probe": "observe"}
    body.answer = "我刚补查到一次失败，只有更换账号后才恢复。"
    refs = ["cv"]

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        actions = {c["action"] for c in kwargs["candidates"]}
        assert "new_evidence" in actions and "observe" not in actions and len(actions) <= 8
        return dict(action="new_evidence", line="两次操作用的输入一样吗？", evidence_ids=refs, engine="test")

    with pytest.raises(HTTPException, match="本次回答"):
        await live.respond("m", plan, stage, rows, "还能补充吗？", body, pace, rows[-1], generate)
    refs[:] = ["reply"]
    result = await live.respond("m", plan, stage, rows, "还能补充吗？", body, pace, rows[-1], generate)
    assert result["decision"]["probe"] == "new_evidence"
    rows.append(dict(result, turn_id="latest", session_id="s"))
    assert live.active_inquiry(stage, rows).anchor == "latest"
