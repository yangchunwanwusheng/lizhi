"""G2 显式控制事件：B01–B08 真实 HTTP。合成身份、临时 SQLite、本机 ASGI，只替换模型调用。"""

import json
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_control as control
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain import live_dialogue as live

JD = "负责智能体工具调用与异常恢复。" * 20
PROJECTS = [
    {
        "name": "订单台",
        "contribution": "我负责订单提交页面和错误提示，后端去重由队友实现。",
        "stack": "Vue",
        "result": "",
        "quote": "",
    },
    {
        "name": "报表助手",
        "contribution": "我负责报表调度，dispatch 之后校验结果文件是否已经生成。",
        "stack": "ARQ",
        "result": "",
        "quote": "",
    },
]
QUESTION = "在订单台里，你做过哪项重要取舍？"  # live_catalog 对首个项目生成的真实开场


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "synthetic")
    for name in ("DASHSCOPE_API_KEY", "BASE_URL", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'g2.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/") as c:
            c.headers["Authorization"] = "Bearer " + (await c.post("auth/demo")).json()["access_token"]
            yield c
    finally:
        await db_manager.close()


async def started(client, monkeypatch, captured, stages=None):
    mid = (
        await client.post(
            "proofpilot/missions", json={"title": "G2 控制", "role_id": "agent-app-dev", "daily_minutes": 30}
        )
    ).json()["id"]
    dossier = {"role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD, "projects": PROJECTS}
    saved = await client.put(f"studio/dossiers/{mid}", json=dossier)
    assert saved.status_code == 200, saved.text
    body = {
        "profile": {"role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD},
        "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"},
        "dossier_id": saved.json()["id"],
        "minutes": 15,
        "stages": stages or [{"id": "resume", "minutes": 8}, {"id": "questions", "minutes": 7}],
    }
    res = await client.post(
        f"studio/interview-session/{mid}",
        json={"operation": "start", "duration_minutes": 15, "expected_revision": 0, "plan": body},
    )
    assert res.status_code == 200, res.text
    session = res.json()
    assert session["agenda"]["plan"]["stages"][0]["opening"] == QUESTION

    async def generate(purpose, mission, instruction, evidence, **extra):
        captured.append({"purpose": purpose, "instruction": instruction, "evidence": evidence, **extra})
        actions = [c["action"] for c in extra["candidates"] if c.get("eligible")]
        if "rephrase" in actions and extra["candidates"][0]["action"] == "rephrase":
            return {
                "action": "rephrase",
                "line": "页面超时后，用户再点一次提交，你的页面会怎么处理？",
                "evidence_ids": ["card"],
                "engine": "openjiuwen",
                "sdk_version": "stub",
                "workflow_trace": [],
                "usage": {"elapsed_ms": 1},
            }
        if "answer_employer" in [c["action"] for c in extra["candidates"]]:
            # 反问环节走 stage_dialogue 契约：next_action 由工作流在允许集合内选取。
            return {
                "intent": "ask_employer",
                "anchor": "",
                "need": "none",
                "link": "independent",
                "next_action": "answer",
                "next_step": "（由服务端按岗位原文改写）",
                "reason": "我想核实这项安排。",
                "summary": "反问。",
                "unresolved": "",
                "employer_topic": "pay",
                "employer_kind": "fact",
                "employer_quote": "",
                "evidence_ids": ["role"],
                "engine": "openjiuwen",
                "sdk_version": "stub",
                "workflow_trace": [],
                "usage": {"elapsed_ms": 1},
            }
        action = "observe" if "observe" in actions else actions[0]
        return {
            "action": action,
            "line": "页面没收到结果时，用户会看到什么提示？",
            "evidence_ids": ["reply"],
            "engine": "openjiuwen",
            "sdk_version": "stub",
            "workflow_trace": [],
            "usage": {"elapsed_ms": 1},
        }

    monkeypatch.setattr(dialogue, "_generate", generate)
    return mid, session


def ctl(sid, revision, action, submission, **extra):
    return {
        "session_id": sid,
        "expected_revision": revision,
        "client_submission_id": submission,
        "action": action,
        **extra,
    }


async def state(client, mid):
    return (await client.get(f"studio/state/{mid}")).json()


# ---------------------------------------------------------------- B01
@pytest.mark.asyncio
async def test_b01_scope_clarification_answers_scope_and_never_replays(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    res = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "clarify_scope", "a" * 32))
    assert res.status_code == 200, res.text
    turn = res.json()
    assert "「订单台」" in turn["followup_question"] and turn["followup_question"] != QUESTION
    assert turn["next_action"] == "control" and turn["control"] is True
    assert turn["answer"] == "" and turn["control_label"] == "指哪个项目？"
    assert turn["question"] == QUESTION and turn["question_id"] == "opening:resume"
    # 不调用模型：没有生成请求
    assert captured == []
    fresh = await state(client, mid)
    assert fresh["interview_session"]["revision"] == 2
    current = [t for t in fresh["counterfactual_turns"] if t["session_id"] == sid][-1]
    assert current["next_action"] == "control" and current["question"] == QUESTION


# ---------------------------------------------------------------- B02
@pytest.mark.parametrize("played", [0, 5])
@pytest.mark.asyncio
async def test_b02_scope_clarification_works_before_playback_finishes(client, monkeypatch, played):
    """播报 0 字或 5 字：都能说明范围；未播内容不能假称听完。"""
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    res = await client.post(
        f"studio/interview-session/{mid}/control",
        json={
            **ctl(sid, 1, "clarify_scope", "b" * 32, interaction_mode="voice"),
            "voice_playbacks": [{"completed_chars": played, "end_ms": 1200, "outcome": "cancelled"}],
        },
    )
    assert res.status_code == 200, res.text
    turn = res.json()
    assert "「订单台」" in turn["followup_question"]
    assert "题目还没念完" in turn["followup_question"]
    assert turn["followup_question"] != QUESTION and turn["heard_chars"] == played


# ---------------------------------------------------------------- B03
@pytest.mark.asyncio
async def test_b03_explicit_relisten_replays_original_and_is_not_an_answer(client, monkeypatch):
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    res = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "repeat", "c" * 32))
    assert res.status_code == 200, res.text
    turn = res.json()
    assert turn["followup_question"] == QUESTION and turn["decision"]["wording_reason"] == "interrupted_question"
    assert turn["next_action"] == "control"
    from proofpilot.domain.reporting.interview_notes import select_answers

    fresh = await state(client, mid)
    assert select_answers(fresh["counterfactual_turns"], sid) == []
    live_rows = live.active_records(fresh["counterfactual_turns"], sid)
    assert live_rows == [], "重听不是推理依据"


# ---------------------------------------------------------------- B04
@pytest.mark.asyncio
async def test_b04_restating_question_then_answering_keeps_whole_answer(client, monkeypatch):
    """复述题目后接着作答：全文作为回答提交，不被当成控制事件。"""
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    text = QUESTION + " 我会先保留请求编号，再查订单状态。"
    res = await client.post(
        f"studio/interview-session/{mid}/answer", json={"session_id": sid, "expected_revision": 1, "answer": text}
    )
    assert res.status_code == 200, res.text
    assert res.json()["answer"] == text and not res.json().get("control")
    assert captured[0]["answer"] == text


# ---------------------------------------------------------------- B05
@pytest.mark.asyncio
async def test_b05_role_correction_removes_backend_attribution_and_returns_to_frontend(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    res = await client.post(
        f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "correct_role", "d" * 32, ownership="teammate")
    )
    assert res.status_code == 200, res.text
    assert "队友负责" in res.json()["followup_question"]
    project_id = res.json()["decision"]["project_switch"]["project_id"]
    assert res.json()["decision"]["project_switch"]["ownership"] == "teammate"
    # 下一问回到本人可控部分：目录标记归属，指令要求只问本人部分
    answered = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": sid, "expected_revision": 2, "answer": "后端不是我做的，我只做页面。"},
    )
    assert answered.status_code == 200, answered.text
    cv = json.loads(next(i for i in captured[0]["evidence"] if i["id"] == "cv")["excerpt"])
    assert cv["本题项目"]["归属"] == "队友负责，不问本人实现"
    assert "code" not in {i["id"] for i in captured[0]["evidence"]}
    assert "本人已说明这部分由队友负责" in captured[0]["instruction"]
    assert answered.json()["decision"]["project_id"] == project_id


# ---------------------------------------------------------------- B06
@pytest.mark.asyncio
async def test_b06_double_click_and_refresh_do_not_duplicate_or_loop(client, monkeypatch):
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    body = ctl(sid, 1, "clarify_scope", "e" * 32)
    first = await client.post(f"studio/interview-session/{mid}/control", json=body)
    again = await client.post(f"studio/interview-session/{mid}/control", json=body)
    assert first.status_code == 200 and again.status_code == 200
    assert again.json()["turn_id"] == first.json()["turn_id"], "同一提交键必须回读同一回执"
    # 第二次点击若用了新的提交键：修订已前进，被拒绝
    other = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "clarify_scope", "f" * 32))
    assert other.status_code == 409
    fresh = await state(client, mid)
    mine = [t for t in fresh["counterfactual_turns"] if t["session_id"] == sid]
    assert len(mine) == 1 and mine[0]["next_action"] == "control"
    assert fresh["interview_session"]["revision"] == 2
    # 没有自动重播：题面未变，没有 repeat 轮次
    assert mine[0]["decision"]["intent"] == "clarify_scope"


# ---------------------------------------------------------------- B07
@pytest.mark.asyncio
async def test_b07_term_question_and_employer_question_are_separate_kinds(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    goal = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "clarify_goal", "1" * 32))
    assert goal.status_code == 200 and "这题想看" in goal.json()["followup_question"]
    assert goal.json()["next_action"] == "control"
    # 进入反问环节
    await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": sid, "expected_revision": 2, "answer": "页面会提示结果确认中。"},
    )
    await client.post(f"studio/interview-session/{mid}", json={"operation": "next", "expected_revision": 3})
    employer = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": sid, "expected_revision": 4, "answer": "公司有住房补贴吗？"},
    )
    assert employer.status_code == 200, employer.text
    assert employer.json()["stage_id"] == "questions"
    # 跟他说话的就是这位面试官，不能又让他去问同一个人。
    assert f"别让他去问{employer.json()['host']}" in captured[-1]["instruction"]
    fresh = await state(client, mid)
    mine = [t for t in fresh["counterfactual_turns"] if t["session_id"] == sid]
    kinds = [(t["stage_id"], t.get("next_action")) for t in mine]
    assert ("resume", "control") in kinds and ("resume", "clarify") in kinds and ("questions", "answer") in kinds, kinds


# ---------------------------------------------------------------- B08
@pytest.mark.asyncio
async def test_b08_stale_control_packet_for_previous_question_is_rejected(client, monkeypatch):
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    old_id = "opening:resume"
    # 用户先作答，题面变了
    await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": sid, "expected_revision": 1, "answer": "页面会提示结果确认中。"},
    )
    # 旧控制包晚到：带了旧 question_id
    stale = await client.post(
        f"studio/interview-session/{mid}/control", json=ctl(sid, 2, "clarify_scope", "2" * 32, question_id=old_id)
    )
    assert stale.status_code == 409
    fresh = await state(client, mid)
    mine = [t for t in fresh["counterfactual_turns"] if t["session_id"] == sid]
    assert len(mine) == 1 and mine[0]["question"] == QUESTION
    # 同一提交键重发回读原回执；带当前 question_id 则正常
    ok = await client.post(
        f"studio/interview-session/{mid}/control",
        json=ctl(sid, 2, "clarify_scope", "3" * 32, question_id=mine[0]["turn_id"]),
    )
    assert ok.status_code == 200 and ok.json()["question_id"] == mine[0]["turn_id"]


# ---------------------------------------------------------------- 其他
@pytest.mark.asyncio
async def test_switch_project_and_change_topic(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    switched = await client.post(
        f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "switch_project", "4" * 32, project_index=1)
    )
    assert switched.status_code == 200 and "「报表助手」" in switched.json()["followup_question"]
    answered = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": sid, "expected_revision": 2, "answer": "结果文件没生成我会先查任务状态。"},
    )
    cv = json.loads(next(i for i in captured[0]["evidence"] if i["id"] == "cv")["excerpt"])
    assert cv["本题项目"]["名称"] == "报表助手"
    assert answered.json()["decision"]["project_id"] == switched.json()["decision"]["project_switch"]["project_id"]
    bad = await client.post(
        f"studio/interview-session/{mid}/control", json=ctl(sid, 3, "switch_project", "5" * 32, project_index=9)
    )
    assert bad.status_code == 422  # 越界在请求模型层被拒
    topic = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 3, "change_topic", "6" * 32))
    assert topic.status_code == 200 and topic.json()["decision"]["intent"] == "pivot"
    assert topic.json()["question_id"] == topic.json()["turn_id"] and topic.json()["next_action"] == "clarify"


@pytest.mark.asyncio
async def test_moving_on_says_so_and_the_page_can_tell_the_lead_in_from_the_question(client, monkeypatch):
    """点“下一环节”或换到没题可换，都要应一声再问。引子单独给出，页面才能把真正的题目突出显示。"""
    captured = []
    stages = [{"id": "resume", "minutes": 5}, {"id": "match", "minutes": 5}, {"id": "questions", "minutes": 5}]
    mid, session = await started(client, monkeypatch, captured, stages=stages)
    sid, original = session["session_id"], [s["opening"] for s in session["agenda"]["plan"]["stages"]]
    assert "lead_in" not in session["agenda"]["plan"]["stages"][0]
    first = await client.post(f"studio/interview-session/{mid}/answer", json={
        "session_id": sid, "expected_revision": 1, "answer": "页面会提示结果确认中。"})
    assert "lead_in" not in first.json()
    moved = await client.post(f"studio/interview-session/{mid}", json={"operation": "next", "expected_revision": 2})
    stage = moved.json()["agenda"]["plan"]["stages"][1]
    assert stage["lead_in"].startswith("好，那往下聊。") and stage["opening"] == stage["lead_in"] + original[1]
    answered = await client.post(f"studio/interview-session/{mid}/answer", json={
        "session_id": sid, "expected_revision": 3, "answer": "上次和同事对提示文案有不同看法，我们各写一版比了比。"})
    # 他听到的是整段话，记录里的题面也是整段话。
    assert answered.status_code == 200 and answered.json()["question"] == stage["opening"]
    # 换到没有别的话题了，就带到下一环节。
    monkeypatch.setattr(live, "next_topic", lambda *args, **kwargs: (None, None))
    left = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 4, "change_topic", "8" * 32))
    assert left.status_code == 200 and left.json()["move_to"] == "questions"
    last = (await state(client, mid))["interview_session"]["agenda"]["plan"]["stages"][2]
    assert last["opening"] == left.json()["followup_question"] == last["lead_in"] + original[2]
    assert "lead_in" not in left.json()


@pytest.mark.asyncio
async def test_wait_control_matches_existing_wait_semantics(client, monkeypatch):
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    res = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "wait", "7" * 32))
    assert res.status_code == 200
    turn = res.json()
    assert turn["next_action"] == "wait" and turn["followup_question"] == "你慢慢想。"
    assert turn["question_id"] == "opening:resume"
    fresh = await state(client, mid)
    assert live.active_records(fresh["counterfactual_turns"], sid) == []


@pytest.mark.asyncio
async def test_rephrase_control_calls_model_with_single_candidate(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    res = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "rephrase", "8" * 32))
    assert res.status_code == 200, res.text
    assert "再点一次提交" in res.json()["followup_question"]
    assert res.json()["question_id"] == "opening:resume" and res.json()["next_action"] == "clarify"
    assert [c["action"] for c in captured[0]["candidates"]] == ["rephrase"]
    # 这次确实调用了模型：引擎与用量取自实际结果，不记成零成本的控制事件
    assert res.json()["engine"] == "openjiuwen" and res.json()["usage"] == {"elapsed_ms": 1}
    assert res.json()["answer"] == "" and res.json()["control_label"] == "请换个说法"
    assert captured[0]["evidence"][0]["id"] == "card" and QUESTION in captured[0]["evidence"][0]["excerpt"]


# ---------------------------------------------------------------- 单元：纯函数与连续重播
def test_scope_line_without_project_is_a_role_scenario():
    catalog = SimpleNamespace(same_names=False)
    assert "岗位情境题" in control.scope_line(catalog, None, {"id": "knowledge"}, False)


def test_goal_line_mentions_priority_and_never_the_answer():
    catalog = SimpleNamespace(priority="工具可靠性")
    line = control.goal_line({"id": "design"}, catalog)
    assert "这题想看" in line and "工具可靠性" in line and "不用猜" in line


def test_topic_line_uses_unused_outline_and_none_when_exhausted():
    stage = {"id": "design"}
    topic, prompt = control.topic_line(stage, [])
    assert topic == "limit" and prompt
    used = [{"stage_id": "design", "decision": {"intent": "ask", "topic": "limit"}}]
    topic2, _ = control.topic_line(stage, used)
    assert topic2 != "limit"
    assert control.topic_line({"id": "questions"}, []) == (None, None)


@pytest.mark.asyncio
async def test_model_replay_is_not_offered_twice_in_a_row(monkeypatch):
    """刚重播过一次：模型不再拿到重播许可，避免自动循环。"""
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    stage = {"id": "resume", "title": "项目经历", "minutes": 8, "host": "技术负责人"}
    plan = {
        "session_id": "s",
        "stages": [stage],
        "profile": {"role": "开发", "company": "", "jd": "", "goal": ""},
        "material": {"claim": "参与本地验证", "origin": "role"},
    }
    pace = dict(index=0, elapsed=98, budget_seconds=480, spent_seconds=98)
    question = "原版提交成功但入队失败，重试能读到什么？"
    last = {
        "turn_id": "t0",
        "session_id": "s",
        "stage_id": "resume",
        "question": question,
        "answer": "没听清",
        "followup_question": question,
        "next_action": "clarify",
        "heard_chars": 3,
        "voice_playbacks": [{"completed_chars": 3}],
        "decision": {"intent": "rephrase", "wording": "stage_prompt", "wording_reason": "interrupted_question"},
    }
    body = SimpleNamespace(
        answer="还是没听清",
        oral_only=False,
        correction_of=None,
        interaction_mode="voice",
        concise_questions=True,
        # 语音模式下每次作答都带本次播报轨迹：这次仍只播了 3 个字。
        voice_playbacks=[SimpleNamespace(completed_chars=3)],
        final_segment_chars=None,
    )
    seen = {}

    async def gen(purpose, mid, instruction, evidence, **kw):
        seen["replay"] = kw.get("allow_question_replay", False)
        seen["instruction"] = instruction
        seen["actions"] = [c["action"] for c in kw["candidates"]]
        return {
            "action": "observe",
            "line": "重试时你能看到哪些记录？",
            "evidence_ids": ["reply"],
            "engine": "t",
            "workflow_trace": [],
            "usage": {},
        }

    rows = [last]
    await live.respond("m", plan, stage, rows, question, body, pace, last, gen)
    assert seen["replay"] is False and "repeat" not in seen["actions"]
    assert "不要再重播原题" in seen["instruction"]


# ---------------------------------------------------------------- 真实链路：控制 → 作答 → 复盘
PLAYBACK = {"completed_chars": 3, "end_ms": 1200, "outcome": "cancelled"}


@pytest.mark.asyncio
async def test_relisten_then_answer_does_not_offer_replay_again(client, monkeypatch):
    """显式重听落库后，下一条回答的模型请求不再带重播许可。"""
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    again = await client.post(
        f"studio/interview-session/{mid}/control",
        json={**ctl(sid, 1, "repeat", "9" * 32, interaction_mode="voice"), "voice_playbacks": [PLAYBACK]},
    )
    assert again.status_code == 200, again.text
    assert again.json()["followup_question"] == QUESTION and again.json()["heard_chars"] == 3
    answered = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={
            "session_id": sid, "expected_revision": 2, "answer": "还是没听清",
            "interaction_mode": "voice", "voice_playbacks": [PLAYBACK],
        },
    )
    assert answered.status_code == 200, answered.text
    request = captured[-1]
    assert "allow_question_replay" not in request
    assert "刚重播过一次" in request["instruction"]


@pytest.mark.asyncio
async def test_change_topic_prompt_becomes_current_question_but_not_an_answer(client, monkeypatch):
    from proofpilot.domain.reporting.interview_notes import select_answers

    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    first = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "change_topic", "a" * 32))
    assert first.status_code == 200, first.text
    pivot = first.json()
    assert pivot["followup_question"] != QUESTION and pivot["control"] is True
    answered = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": sid, "expected_revision": 2, "answer": "我会先定一个可接受的失败率上限。"},
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["question"] == pivot["followup_question"]
    # 再次换方向：不重复刚才问出的方向，题号也是新的
    second = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 3, "change_topic", "b" * 32))
    assert second.status_code == 200, second.text
    assert second.json()["decision"]["topic"] != pivot["decision"]["topic"]
    assert second.json()["question_id"] != pivot["question_id"]
    fresh = await state(client, mid)
    mine = [t for t in fresh["counterfactual_turns"] if t["session_id"] == sid]
    assert [t["answer"] for t in select_answers(mine, sid)] == ["我会先定一个可接受的失败率上限。"]
    # 控制轮次不进历史槽位：历史里只有那句真实回答
    from proofpilot.domain.live_context import select_context

    context = select_context(mine, slots=8)
    joined = chr(10).join(context.history)
    assert "我会先定一个可接受的失败率上限。" in joined and "换个方向" not in joined
    assert {pivot["turn_id"], second.json()["turn_id"]}.isdisjoint(context.sources.values())


@pytest.mark.asyncio
async def test_control_only_session_is_recorded_as_unanswered(client, monkeypatch):
    """只按过按钮就结束：复盘、教练计划、时间线与环节统计都不得把这些操作当成回答。"""
    from proofpilot.core.db import db_manager
    from proofpilot.domain import coach
    from proofpilot.domain.interview_timeline import interview_timelines
    from proofpilot.domain.reporting.interview_notes import select_answers
    from proofpilot.domain.repository import records_for

    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    revision = 1
    for i, action in enumerate(["clarify_scope", "clarify_goal", "wait", "change_topic"]):
        res = await client.post(
            f"studio/interview-session/{mid}/control", json=ctl(sid, revision, action, chr(97 + i) * 32)
        )
        assert res.status_code == 200, res.text
        revision = res.json()["session_revision"]
    done = await client.post(
        f"studio/interview-session/{mid}", json={"operation": "finish", "expected_revision": revision}
    )
    assert done.status_code == 200, done.text
    notes = await client.post(f"studio/report/{mid}/sessions/{sid}/notes")
    assert notes.status_code == 422 and "还没有可评价的作答" in notes.text, notes.text
    async with db_manager.get_async_session_context() as db:
        records = await records_for(db, mid)
    turns = [{**r.data, "turn_id": r.id} for r in records if r.kind == "counterfactual_turn"]
    assert len(turns) == 4 and select_answers(turns, sid) == []
    assert coach.eligible_turns(records) == {}
    timeline = next(s for s in interview_timelines(records) if s["session_id"] == sid)
    kinds = [e["stage"] for e in timeline["events"]]
    assert kinds.count("control") == 4 and "answer" not in kinds, kinds
    report = await client.get(f"studio/report/{mid}")
    assert report.status_code == 200, report.text
    assert "- **面试作答**\u30000轮" in report.json()["markdown"], [
        line for line in report.json()["markdown"].splitlines() if "面试作答" in line
    ]
    history = report.json()["interview_timelines"][0]["stage_history"]
    assert history[0]["turns"] == 0 and history[0]["status"] == "skipped"


@pytest.mark.asyncio
async def test_control_turn_cannot_be_corrected(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    pivot = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 1, "change_topic", "c" * 32))
    assert pivot.status_code == 200, pivot.text
    bad = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={
            "session_id": sid, "expected_revision": 2, "answer": "补充说明。",
            "correction_of": pivot.json()["turn_id"],
        },
    )
    assert bad.status_code == 409, bad.text
    fresh = await state(client, mid)
    assert len([t for t in fresh["counterfactual_turns"] if t["session_id"] == sid]) == 1


@pytest.mark.asyncio
async def test_controls_other_than_wait_are_rejected_during_candidate_questions(client, monkeypatch):
    """反问环节没有题面可澄清或更换：除等待外的控制事件被拒，且不落库。"""
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": sid, "expected_revision": 1, "answer": "页面会提示结果确认中。"},
    )
    moved = await client.post(f"studio/interview-session/{mid}", json={"operation": "next", "expected_revision": 2})
    assert moved.status_code == 200, moved.text
    assert moved.json()["agenda"]["plan"]["stages"][moved.json()["agenda"]["index"]]["id"] == "questions"
    for action in ("clarify_scope", "clarify_goal", "repeat", "change_topic"):
        res = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 3, action, "d" * 32))
        assert res.status_code == 409, (action, res.text)
    ok = await client.post(f"studio/interview-session/{mid}/control", json=ctl(sid, 3, "wait", "e" * 32))
    assert ok.status_code == 200, ok.text
    fresh = await state(client, mid)
    mine = [t for t in fresh["counterfactual_turns"] if t["session_id"] == sid]
    assert [t["control_label"] for t in mine if t.get("control")] == ["让我想一下"]


@pytest.mark.asyncio
async def test_rephrase_offline_returns_the_whole_original_question(monkeypatch):
    """离线没有模型：换说法退回完整原题，不能把只播了几个字的前缀变成当前题。"""
    monkeypatch.setattr("proofpilot.core.config.get_settings", lambda: SimpleNamespace(jiuwen_configured=False))
    stage = {"id": "resume", "title": "项目经历"}
    line, trace = await control.rephrase_line(
        None, "m", {"session_id": "s"}, stage, "完整的一道原题，包含后半句的条件。", None, None,
    )
    assert line == "完整的一道原题，包含后半句的条件。"
    assert trace == {"wording": "stage_prompt", "reason": "offline_outline"}


# ---------------------------------------------------------------- 投影边界的直接核对
def _row(id_, kind, **data):
    return SimpleNamespace(id=id_, kind=kind, data={"session_id": "s" * 32, **data})


def test_control_turns_do_not_count_towards_stage_transition():
    """转场阈值按真实作答计数：只按过按钮不算“已答一轮”。"""
    from proofpilot.domain import live_dialogue as live_module

    plan = {
        "stages": [
            {"id": "resume", "minutes": 8, "host": "技术负责人", "opening": "题"},
            {"id": "design", "minutes": 8, "host": "技术负责人", "opening": "问"},
        ]
    }
    pace = {"index": 0, "elapsed": 400, "budget_seconds": 480, "spent_seconds": 400}
    body = SimpleNamespace(oral_only=False, correction_of=None)
    button = {"turn_id": "c", "session_id": "s" * 32, "stage_id": "resume", "control": True, "answer": ""}
    _, actions, _ = live_module.transition_options(plan, plan["stages"][0], [button], pace, None, body)
    assert "next" not in actions
    answered = {**button, "turn_id": "a", "control": False, "answer": "我负责页面。"}
    _, actions, _ = live_module.transition_options(plan, plan["stages"][0], [button, answered], pace, None, body)
    assert "next" in actions


def test_control_turns_do_not_enter_cross_session_prefix():
    """分支与续场只带父场的有效原答。"""
    from proofpilot.domain import interview_context

    sid = "s" * 32
    spoken = dict(stage_id="resume", stage_title="项目经历", question="原题")
    records = [
        _row("a0", "counterfactual_turn", session_revision=1, answer="我负责页面。", next_action="clarify", **spoken),
        _row("c1", "counterfactual_turn", session_revision=1, answer="", control=True, next_action="control", **spoken),
        _row("a1", "counterfactual_turn", session_revision=2, answer="后来改成异步。", next_action="clarify", **spoken),
    ]
    prefix = interview_context.prefix_for(records, sid, "a1")
    assert [row["turn_id"] for row in prefix] == ["a0"]


def test_control_turn_is_not_a_rehearsal_source():
    """“原题加练”只能从已结束场次的真实口头回答出发。"""
    from proofpilot.core.errors import StateConflictError
    from proofpilot.domain import interview_plan

    request = SimpleNamespace(
        profile=SimpleNamespace(contribution="我负责页面", use_history=False), dossier_id=None,
        live=SimpleNamespace(kind="challenge"), minutes=3,
    )
    finished = _row("done", "event", action="studio_interview", status="finished")
    button = _row("c1", "counterfactual_turn", stage_id="resume", question="原题", answer="", control=True,
                  next_action="control")
    with pytest.raises(StateConflictError, match="有效的口头问题"):
        interview_plan.planning_material(SimpleNamespace(**{**vars(request), "review_from": "c1"}), None, [button, finished])
    spoken = _row("a1", "counterfactual_turn", stage_id="resume", question="原题", answer="我负责页面。",
                  next_action="clarify")
    source = interview_plan.planning_material(
        SimpleNamespace(**{**vars(request), "review_from": "a1"}), None, [button, spoken, finished])
    assert source["rehearsal"]["turn_id"] == "a1"


@pytest.mark.asyncio
async def test_control_or_replay_cannot_reuse_replaced_dossier(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    url = f"studio/interview-session/{mid}/control"
    first = ctl(sid, 1, "clarify_scope", "1" * 32)
    assert (await client.post(url, json=first)).status_code == 200
    records = (await client.get("studio/dossiers")).json()["items"]
    dossier = next(t for t in records if t["mission"] == mid)
    res = await client.put(f"studio/dossiers/{mid}", json={**dossier["profile"], "base_id": dossier["id"], "company":"新公司"})
    assert res.status_code == 200
    for request in [first, ctl(sid, 2, "rephrase", "2" * 32)]:
        reply = await client.post(url, json=request)
        assert reply.status_code == 409 and "档案" in reply.json()["detail"]
    assert not captured


@pytest.mark.asyncio
@pytest.mark.parametrize("spoken", [False, True])
async def test_new_duty_replaces_bound_role_before_followup(client, monkeypatch, spoken):
    """口述和按钮都把同一份更正交给当前题、面试官和报告。"""
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    path = f"studio/interview-session/{mid}"
    correction = "我只负责前端结果确认"
    if spoken:
        result = await client.post(path + "/answer", json={"session_id": sid, "expected_revision": 1,
                                   "answer": "指哪个项目？后端不是我做的，" + correction + "。"})
    else:
        result = await client.post(path + "/control", json=ctl(sid, 1, "correct_role", "1" * 32,
                                   ownership="teammate", responsibility=correction))
    assert result.is_success, result.text
    turn = result.json()
    assert turn["control"] and not captured and "怎样确认结果" in turn["followup_question"]
    assert turn["question_id"] == "opening:resume"
    card = await client.get(path + "/basis", params={"session_id": sid, "expected_revision": 2})
    assert card.json()["project"]["contribution"] == correction
    result = await client.post(path + "/answer", json={"session_id": sid, "expected_revision": 2,
                               "answer": "页面超时就说明一定回滚了。"})
    assert result.is_success, result.text
    assert result.json()["question"] == turn["followup_question"]
    cv = json.loads(next(e for e in captured[0]["evidence"] if e["id"] == "cv")["excerpt"])
    assert cv["本题项目"]["本人陈述的分工"] == correction
    assert (await client.get(f"studio/report/{mid}")).json()["summary"]["counterfactual_rounds"] == 1


@pytest.mark.asyncio
async def test_scope_followed_by_actual_answer_is_kept(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    path = f"studio/interview-session/{mid}"
    utterance = "指哪个项目，我负责的是页面，提交超时后我会先查状态。"
    result = await client.post(path + "/answer", json={"session_id": session["session_id"],
                                "expected_revision": 1, "answer": utterance})
    assert result.is_success and result.json()["answer"] == utterance
    assert result.json()["decision"]["project_switch"]["responsibility"] == "我负责的是页面"
    assert (await client.get(f"studio/report/{mid}")).json()["summary"]["counterfactual_rounds"] == 1


@pytest.mark.asyncio
async def test_split_of_work_in_an_answer_does_not_discard_the_answer(client, monkeypatch):
    """介绍本人和同事分别做了什么是一条有效回答。"""
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    spoken = "我主要负责星河工单的前端和回放，服务器去重由同事负责。"
    result = await client.post(f"studio/interview-session/{mid}/answer", json={
        "session_id": session["session_id"], "expected_revision": 1, "answer": spoken,
    })
    assert result.status_code == 200 and result.json()["answer"] == spoken
    assert len(captured) == 1 and not result.json().get("control")
