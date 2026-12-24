"""接手验收。替身只控制模型输出，保留真实候选、投影和契约。"""
from types import SimpleNamespace

import pytest

from proofpilot.domain import interview_plan
from proofpilot.domain import live_dialogue as live


def scenario(monkeypatch, stage_id="knowledge", jd="需要处理高并发请求、上线监测和故障定位"):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    stage = {"id": stage_id, "title": "岗位基础", "minutes": 8, "host": "技术面试官"}
    plan = dict(session_id="s", live={"kind": "full"}, stages=[stage],
                profile=dict(role="开发", company="", jd=jd, goal="", difficulty="adaptive"),
                material={"claim": "本人开发报表"})
    pace = dict(index=0, elapsed=98, budget_seconds=480, spent_seconds=98)
    body = SimpleNamespace(answer="我先查原订单的执行结果。", oral_only=False,
                           correction_of=None, interaction_mode="text")
    return plan, stage, pace, body


async def one(ctx, rows, action, line, signal="evidence", question="你会查什么？"):
    plan, stage, pace, body = ctx
    async def generate(*args, **kw):
        assert len(kw["candidates"]) <= 8
        assert len(args[3]) <= 8
        return dict(action=action, line=line, evidence_ids=["reply"], answer_signal=signal, engine="test")
    return await live.respond("m", plan, stage, rows, question, body, pace, rows[-1] if rows else None, generate)


@pytest.mark.parametrize("line", ["你会查什么呢？", "你怎么看？", "你会查什么？！"])
async def test_echo_and_vague_prompt_do_not_consume_another_probe(monkeypatch, line):
    r = await one(scenario(monkeypatch), [], "observe", line)
    assert r["followup_question"] != line
    assert r["decision"]["wording_reason"] == "repeated_question"


async def test_three_probes_including_new_evidence_cannot_restart_same_gap(monkeypatch):
    c = scenario(monkeypatch)
    rows = []
    for i, action in enumerate(["observe", "observe", "new_evidence"]):
        q = rows[-1]["followup_question"] if rows else "用户看到什么？"
        r = await one(c, rows, action, ["具体哪个入口？", "如何判断写入结果？", "重启后怎样接续？"][i], question=q)
        rows.append(dict(r, session_id="s", turn_id=str(i)))
    plan, stage, pace, body = c
    async def gen(purpose, mid, instruction, evidence, **kw):
        actions = {o["action"] for o in kw["candidates"]}
        assert "observe" not in actions and "new_evidence" not in actions
        assert {"pivot", "wait", "rephrase"} <= actions
        return dict(action="pivot", line="怎么知道实现没问题？", evidence_ids=["reply"], engine="test")
    result = await live.respond("m", plan, stage, rows, "重启后怎样接续？", body, pace, rows[-1], gen)
    d = result["decision"]
    assert d["asked_target"] != d["next_target"]
    assert d["depth"] == 3 and d["topic"] == d["next_target"]
    assert d["covered_targets"] and d["reason"]


async def test_branch_difficulty_and_coverage_only_for_substantive_answers(monkeypatch):
    c = scenario(monkeypatch)
    difficult = await one(c, [], "counterexample", "如果回包晚到呢？", "claim")
    unknown = await one(c, [], "pivot", "你会怎么定位延迟？", "unknown")
    assert difficult["decision"]["difficulty"] > unknown["decision"]["difficulty"]
    assert "opening" in difficult["decision"]["covered_targets"]
    assert unknown["decision"]["next_target"] not in unknown["decision"]["covered_targets"]
    c[3].answer = "能换个说法吗？"
    repeat = await one(c, [], "rephrase", "我是问确认结果的步骤。", "clarification")
    assert not repeat["decision"].get("covered_targets")


def test_preview_does_not_invent_personal_work_from_scan():
    request = interview_plan.PlanningInput(
        profile={"role": "开发"}, minutes=45, live={"kind": "full"})
    scan = dict(scan_id="s", evidence_origin="file", repository="a.py",
                audits=[{"claim":"assert demo() == 42"}])
    material = interview_plan.planning_material(request, scan, [])
    assert material["claim"] == ""

async def test_a_loose_request_to_move_early_needs_confirmation_and_is_not_an_answer(monkeypatch):
    """话说得不死、由模型听出来的，留给本人点一下再走。说得明明白白的直接走，见试用面试的回归。"""
    ctx = scenario(monkeypatch)
    ctx[0]["stages"].append(dict(id="design", host="技术负责人", minutes=6, title="系统设计"))
    ctx[3].answer = "下一个环节我更想早点聊，这题先放着。"
    result = await one(ctx, [], "suggest_next", "进入下一环节。", "clarification")
    assert result["control"] and not result["answer"] and not result.get("move_to")
    assert "系统设计" in result["next_step"] and "确认" in result["next_step"]


async def test_unseen_problem_statement_gets_no_authority(monkeypatch):
    result = await one(scenario(monkeypatch), [], "observe", "题意里写了同任务去重，如何实现？")
    assert "题意" not in result["next_step"]
    assert result["decision"]["wording_reason"] == "unverified_reference"


async def test_parameterless_probe_does_not_invent_inputs_or_names(monkeypatch):
    plan, stage, pace, body = scenario(monkeypatch, "project")
    plan["material"]["scan_id"] = "v1"
    stage["probe"] = dict(probe_id="p", mutation_type="project_example", path="demo.py",
                          before_code="def demo():\n    return 'ok'")
    async def g(_p, _mid, instruction, *args, **kw):
        assert "无参数" in instruction and "说明输入" not in instruction
        return dict(action="observe", line="find_receipt 如何去重？", evidence_ids=["src"])
    result = await live.respond("m", plan, stage, [], "如何理解这段代码？", body, pace, None, g)
    assert "find_receipt" not in result["next_step"]
    assert result["decision"]["wording_reason"] == "unverified_reference"


def test_role_changes_ranked_topics_and_replay_preserves_evidence():
    from proofpilot.domain.interview_agenda import restore
    stage = {"id":"knowledge"}
    assert restore(stage, [], {"jd":"并发事务"}).next_option[0] == "concurrency"
    assert restore(stage, [], {"jd":"检索评测"}).next_option[0] == "testing"
    rows = [{"turn_id":"a", "session_id":"s","stage_id":"knowledge","answer":"答",
             "decision":{"intent":"ask", "probe":"observe"}}]
    for i in range(2):
        rows.append(dict(rows[0], turn_id=str(i), control=True, next_action="control", answer=""))
    view = restore(stage,live.active_records(rows+rows,"s"),{})
    assert view.depth == 1 and view.coverage == ("opening",)


def test_team_size_not_hiring():
    from proofpilot.domain.interview_dialogue import _employer_answer, _wrap_questions
    result=dict(next_action="answer",employer_topic="team_size",employer_quote="",intent="ask_employer")
    _employer_answer(result,"负责工程开发",False)
    _wrap_questions(result,{"profile":{}},{"spent_seconds":2,"budget_seconds":90},[])
    assert result["followup_topic"]=="team_size" and "人数" in result["next_step"]
    assert "这两点" not in result["next_step"] and result["reply_source"]=="unknown"
