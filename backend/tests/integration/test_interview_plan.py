"""计划、阶段、回场与历史使用的HTTP边界。"""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue, interview_plan


@pytest_asyncio.fixture
async def scenario(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'agenda.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            token = (await client.post("/api/auth/demo")).json()["access_token"]
            client.headers["Authorization"] = f"Bearer {token}"
            mission = (
                await client.post(
                    "/api/proofpilot/missions",
                    json={
                        "title": "面试阶段",
                        "role_id": "agent-app-dev",
                        "daily_minutes": 45,
                    },
                )
            ).json()["id"]
            yield client, mission
    finally:
        await db_manager.close()


def schedule(*keys, scan_id=None):
    return dict(
        profile={"role": "AI应用开发", "contribution": "只负责检索评估，不负责索引。"},
        scan_id=scan_id,
        minutes=5 * len(keys),
        stages=[dict(id=k, minutes=5) for k in keys],
    )


async def start(client, path, plan, revision=0):
    reply = await client.post(
        path,
        json={"operation": "start", "duration_minutes": plan["minutes"], "expected_revision": revision, "plan": plan},
    )
    assert reply.status_code == 200, reply.text
    return reply.json()


async def control(client, path, operation, rev):
    reply = await client.post(path, json={"operation": operation, "expected_revision": rev})
    assert reply.status_code == 200, reply.text
    return reply.json()


@pytest.mark.asyncio
async def test_role_only_resume_timing_and_cross_window(scenario, monkeypatch):
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    now = [datetime(2026, 12, 14, tzinfo=UTC)]
    monkeypatch.setattr(studio, "utc_now", lambda: now[0])
    plan = schedule("intro", "resume", "design")
    preview = await client.post(f"/api/studio/interview-plan/{mid}", json={"profile": plan["profile"], "minutes": 17})
    assert preview.status_code == 200
    assert sum(s["minutes"] for s in preview.json()["stages"]) == 17
    assert all(s["id"] != "project" for s in preview.json()["options"])
    session = await start(client, path, plan)
    sid = session["session_id"]
    assert session["agenda"]["index"] == 0
    now[0] += timedelta(seconds=40)
    payload = {"answer": "我做了索引", "session_id": sid, "expected_revision": 1}
    answer = (await client.post(path + "/answer", json=payload)).json()
    assert answer["answer_seconds"] == 40 and answer["verdict"] == "ungraded"
    assert (await client.post(path + "/answer", json=payload)).json()["turn_id"] == answer["turn_id"]
    assert (await client.post(path + "/answer", json={**payload, "answer": "另一份作答"})).status_code == 409
    await control(client, path, "pause", 2)
    now[0] += timedelta(hours=1)
    assert (await client.post(path, json={"operation": "next", "expected_revision": 3})).status_code == 409
    await control(client, path, "resume", 3)
    stage = (await control(client, path, "next", 4))["agenda"]
    assert stage["index"] == 1 and stage["history"][0]["seconds"] == 40
    assert "只负责检索评估" in stage["plan"]["stages"][1]["opening"]
    payload.update(answer="我更正，只负责评估。", expected_revision=5, correction_of=answer["turn_id"])
    assert (await client.post(path + "/answer", json={**payload, "correction_of": "x" * 32})).status_code == 409
    corrected = (await client.post(path + "/answer", json=payload)).json()
    assert corrected["correction_of"] == answer["turn_id"]
    await control(client, path, "next", 6)
    finished = await control(client, path, "finish", 7)
    assert finished["agenda"]["history"][2]["status"] == "skipped"
    report = (await client.get(f"/api/studio/report/{mid}")).json()
    timeline = report["interview_timelines"][0]
    assert [e["stage_id"] for e in timeline["events"]] == ["intro", "resume"]
    assert timeline["events"][1]["correction_of"] == answer["turn_id"]
    assert timeline["stage_history"] == finished["agenda"]["history"]
    assert timeline["plan"]["session_id"] == sid
    other = (await client.post("/api/auth/demo")).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {other}"
    assert (await client.get(f"/api/studio/state/{mid}")).status_code == 404
    assert (await client.post(path + "/answer", json=payload)).status_code == 404


@pytest.mark.asyncio
async def test_answer_identity_survives_lost_response_and_distinguishes_windows(scenario):
    """同文、不同提交标识不能误认成功。旧版本也不能借新标识再写一份记录。"""
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    scan = (await client.post("/api/studio/quickscan", json={
        "mission_id": mid, "demo_preset": "demo-agent-platform", "resume_text": "我负责入队与幂等重试。",
    })).json()
    session = await start(client, path, schedule("intro", "project", scan_id=scan["scan_id"]))
    first = dict(session_id=session["session_id"], answer="重试沿用原请求号。", expected_revision=1,
                 client_submission_id="a" * 32)
    invalid = await client.post(path + "/answer", json={**first, "client_submission_id": "invalid"})
    assert invalid.status_code == 422
    accepted = (await client.post(path + "/answer", json=first)).json()
    assert (await client.post(path + "/answer", json=first)).json()["turn_id"] == accepted["turn_id"]
    competing = await client.post(path + "/answer", json={**first, "client_submission_id": "b" * 32})
    assert competing.status_code == 409
    await control(client, path, "next", 2)
    probe = scan["counterfactual_probes"][0]
    second = dict(first, mission_id=mid, scan_id=scan["scan_id"], expected_revision=3,
                  client_submission_id="c" * 32, question=probe["question"], probe_index=0,
                  probe_id=probe["probe_id"], unified_diff=probe["unified_diff"])
    route = "/api/studio/counterfactual/evaluate"
    assert (await client.post(route, json=second)).status_code == 200
    assert (await client.post(route, json={**second, "client_submission_id": "d" * 32})).status_code == 409
    state = (await client.get(f"/api/studio/state/{mid}")).json()
    assert [(t["session_revision"], t["client_submission_id"]) for t in state["counterfactual_turns"]] == [
        (2, "a" * 32), (4, "c" * 32),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["pause", "finish", "challenge"])
async def test_media_cleanup_does_not_hold_committed_session(scenario, operation):
    """远端未结束关闭时，已经入库的业务状态应立即返回，旧连接不能移除新连接。"""
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    session = await start(client, path, schedule("code", "questions"))
    sid = session["session_id"]
    key = (mid, sid)
    entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class DelayedPeer:
        async def close(self):
            entered.set()
            await release.wait()
            closed.set()

    if operation == "challenge":
        turn = await client.post(path + "/answer", json={
            "session_id": sid, "answer": "我会先核对边界输入。", "expected_revision": 1,
        })
        path += "/challenge"
        payload = {"turn_id": turn.json()["turn_id"], "expected_revision": 2}
    else:
        payload = {"operation": operation, "expected_revision": 1}
    studio.interview_video.peers[key] = DelayedPeer()
    request = asyncio.create_task(client.post(path, json=payload))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        done, _ = await asyncio.wait([request], timeout=0.35)
        assert done, "已提交场次不应被对端关闭阻塞"
        response = request.result()
        assert response.status_code == 200
        assert response.json()["status"] == ("finished" if operation == "finish" else "paused")
        assert key not in studio.interview_video.peers
        replacement = DelayedPeer()
        studio.interview_video.peers[key] = replacement
        release.set()
        await asyncio.wait_for(closed.wait(), 1)
        assert studio.interview_video.peers[key] is replacement
    finally:
        release.set()
        await request
        studio.interview_video.peers.pop(key, None)


@pytest.mark.asyncio
async def test_stage_binding_blocks_removed_practice_and_new_scan(scenario):
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    scan = (
        await client.post(
            "/api/studio/quickscan",
            json={
                "mission_id": mid,
                "demo_preset": "demo-agent-platform",
                "resume_text": "我负责入队与幂等重试。",
            },
        )
    ).json()
    plan = schedule("intro", "project", scan_id=scan["scan_id"])
    session = await start(client, path, plan)
    probe = scan["counterfactual_probes"][0]
    payload = dict(
        session_id=session["session_id"],
        mission_id=mid,
        scan_id=scan["scan_id"],
        probe_index=0,
        probe_id=probe["probe_id"],
        question=probe["question"],
        unified_diff=probe["unified_diff"],
        answer="我认为这里有重复投递的可能。",
        expected_revision=1,
    )
    assert (await client.post("/api/studio/counterfactual/evaluate", json=payload)).status_code == 409
    await control(client, path, "next", 1)
    assert (
        await client.post(
            path + "/answer", json={"session_id": session["session_id"], "answer": "我认为", "expected_revision": 2}
        )
    ).status_code == 409
    payload.update(expected_revision=2)
    result = await client.post("/api/studio/counterfactual/evaluate", json=payload)
    assert result.status_code == 200, result.text
    assert (
        await client.post(path + "/challenge", json={"turn_id": result.json()["turn_id"], "expected_revision": 3})
    ).status_code == 409
    state = (await client.get(f"/api/studio/state/{mid}")).json()
    assert state["counterfactual_turns"][0]["stage_id"] == "project"
    assert state["interview_session"]["revision"] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["code", "vibe"])
async def test_opt_in_workbench_and_return(scenario, mode, monkeypatch):
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    session = await start(client, path, schedule(mode, "questions"))
    sid = session["session_id"]
    first = (
        await client.post(
            path + "/answer",
            json={
                "session_id": sid,
                "expected_revision": 1,
                "answer": "先测空输入，还有重试。",
            },
        )
    ).json()
    assert first["next_action"] == "challenge"
    choice = {"expected_revision": 2, "turn_id": first["turn_id"]}
    wrong = {**choice, "mode": "code" if mode == "vibe" else "vibe"}
    assert (await client.post(path + "/challenge", json=wrong)).status_code == 409
    opened = (await client.post(path + "/challenge", json=choice)).json()
    lab = opened["challenge"]
    assert lab["mode"] == mode and opened["status"] == "paused"
    task = studio._all_studio_labs()[lab["lab_id"]]
    source = task["starter"]

    async def help_reply(*_):
        return {"explanation": "建议检查首条记录。", "proposed_code": source, "model": "fixture"}

    monkeypatch.setattr(interview_dialogue, "coding_help", help_reply)
    help_call = await client.post(
        path + "/coding-help",
        json={"challenge_id": lab["id"], "source": source, "prompt": "解释边界", "expected_revision": 3},
    )
    assert help_call.status_code == (200 if mode == "vibe" else 409)
    submit = dict(lab_id=lab["lab_id"], mission_id=mid, challenge_id=lab["id"], source=source)
    run = await client.post("/api/studio/labs/run", json=submit)
    assert run.status_code == 200, run.text
    assert (await client.post("/api/studio/labs/run", json=submit)).status_code == 200
    data = (await client.get(f"/api/studio/state/{mid}")).json()
    assert len(data["lab_attempts"]) == 1
    receipt = data["counterfactual_turns"][0]["challenge_receipt"]
    assert bool(receipt["assistance"]) == (mode == "vibe")
    assert receipt["practice_seconds"] >= 0
    assert receipt["hinted"] == (mode == "vibe")
    assert data["interview_session"]["status"] == "running"
    answer = (
        await client.post(
            path + "/answer",
            json={
                "session_id": sid,
                "answer": "这次覆盖了题面给出的情况。",
                "expected_revision": data["interview_session"]["revision"],
            },
        )
    ).json()
    assert answer["question"] == receipt["question"] and answer["return_receipt_id"] == receipt["attempt_id"]
    assert answer["next_action"] != "challenge"


@pytest.mark.asyncio
async def test_validation_and_decline(scenario):
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    for plan, status in [(schedule("intro", "intro"), 422), (schedule("project"), 409), (schedule("alien"), 409)]:
        response = await client.post(
            path, json={"operation": "start", "duration_minutes": plan["minutes"], "expected_revision": 0, "plan": plan}
        )
        assert response.status_code == status
    session = await start(client, path, schedule("code"))
    first = (
        await client.post(
            path + "/answer", json={"answer": "只口头回答", "session_id": session["session_id"], "expected_revision": 1}
        )
    ).json()
    declined = (
        await client.post(
            path + "/challenge", json={"decision": "decline", "expected_revision": 2, "turn_id": first["turn_id"]}
        )
    ).json()
    assert declined["status"] == "running" and not declined["challenge"]
    state = (await client.get(f"/api/studio/state/{mid}")).json()
    assert state["counterfactual_turns"][0]["challenge_declined"] and not state["lab_attempts"]


def test_minute_allocation_and_recommendations():
    for track in interview_plan.TRACKS:
        for minutes in (1, 2, 5, 9, 10, 18, 25, 60, 300):
            profile = interview_plan.InterviewProfile(role="Agent", track=track)
            request = interview_plan.PlanningInput(profile=profile, minutes=minutes)
            material = interview_plan.material(profile, None, [])
            choices = interview_plan.catalog(profile, material, None, {})
            stages = interview_plan.recommend(request, material, choices)
            assert sum(s["minutes"] for s in stages) == minutes
            assert all(s["minutes"] >= 1 for s in stages)
            assert len({s["id"] for s in stages}) == len(stages)


@pytest.mark.asyncio
async def test_concurrent_turn_and_retry_execute_once(scenario, monkeypatch):
    """同进程双窗口不得在唯一落库之前重复调用模型或运行器。"""
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    session = await start(client, path, schedule("code"))
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    def delay(fn):
        async def controlled(*args, **kwargs):
            calls.append(fn.__name__)
            entered.set()
            await asyncio.wait_for(release.wait(), 4)
            return await fn(*args, **kwargs)

        return controlled

    async def race(url, payload):
        entered.clear()
        release.clear()
        first = asyncio.create_task(client.post(url, json=payload))
        await asyncio.wait_for(entered.wait(), 4)
        try:
            duplicate = await client.post(url, json=payload)
            assert duplicate.status_code == 409
        finally:
            release.set()
        result = await first
        assert result.status_code == 200, result.text
        assert (await client.post(url, json=payload)).status_code == 200
        return result.json()

    monkeypatch.setattr(interview_dialogue, "respond", delay(interview_dialogue.respond))
    turn = await race(
        path + "/answer", {"session_id": session["session_id"], "answer": "我会先测空输入。", "expected_revision": 1}
    )
    choice = {"expected_revision": 2, "turn_id": turn["turn_id"]}
    lab = (await client.post(path + "/challenge", json=choice)).json()["challenge"]
    task = studio._all_studio_labs()[lab["lab_id"]]
    monkeypatch.setattr(studio, "sandbox_execute", delay(studio.sandbox_execute))
    await race(
        "/api/studio/labs/run",
        dict(mission_id=mid, source=task["starter"], challenge_id=lab["id"], lab_id=lab["lab_id"]),
    )
    assert calls == ["respond", "execute"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [429, 504, 503, 502])
async def test_busy_keeps_position_and_releases_slot_for_manual_retry(scenario, monkeypatch, failure):
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    session = await start(client, path, schedule("intro"))
    answer = {"session_id": session["session_id"], "answer": "我要解释如何做盲测。", "expected_revision": 1}

    async def unavailable(*args, **kwargs):
        raise studio.HTTPException(failure, "本轮暂未完成")

    with monkeypatch.context() as m:
        m.setattr(interview_dialogue, "respond", unavailable)
        assert (await client.post(path + "/answer", json=answer)).status_code == failure
    state = (await client.get(f"/api/studio/state/{mid}")).json()
    assert not state["counterfactual_turns"] and state["interview_session"]["revision"] == 1
    assert (await client.post(path + "/answer", json=answer)).status_code == 200


def test_wait_never_scores_and_explicit_history_only():
    from types import SimpleNamespace

    from proofpilot.domain.counterfactual.feedback import review_view

    for verdict in ("supported", "insufficient", "contradicted"):
        original = {"verdict": verdict, "next_action": "wait", "gaps": ["等待用户补充"]}
        assert review_view(original)["verdict"] == "ungraded"
        assert original["verdict"] == verdict
    records = [
        SimpleNamespace(id="t", kind="counterfactual_turn", data={"session_id": "s", "gaps": ["首个请求超时仍需核实"]}),
        SimpleNamespace(
            id="end", kind="event", data={"session_id": "s", "action": "studio_interview", "status": "finished"}
        ),
    ]
    p = interview_plan.InterviewProfile(role="Agent")
    assert not interview_plan.material(p, None, records)["previous"]
    p.use_history = True
    assert interview_plan.material(p, None, records)["previous"]["turn_id"] == "t"


@pytest.mark.asyncio
async def test_suggestion_requires_proposal_snapshot_and_authorized_material(scenario, monkeypatch):
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    request = schedule("knowledge")

    async def plan_proposal(*args):
        return dict(
            focus="knowledge",
            opening="你会怎样核对召回率？",
            reason="核对评估口径。",
            workflow_trace=[],
            model="fixture",
            usage={},
        )

    monkeypatch.setattr(interview_dialogue, "propose", plan_proposal)
    key = f"/api/studio/interview-plan/{mid}?personalize=true"
    view = (await client.post(key, json={"profile": request["profile"], "minutes": 5})).json()
    request["proposal_id"] = view["proposal_id"]
    for changed in ({**request, "profile": {"role": "另一岗位"}}, {**request, "scan_id": "0" * 32}):
        assert (
            await client.post(
                path, json={"operation": "start", "expected_revision": 0, "duration_minutes": 5, "plan": changed}
            )
        ).status_code == 409
    accepted = await start(client, path, request)
    assert accepted["agenda"]["plan"]["stages"][0]["opening"] == "你会怎样核对召回率？"


@pytest.mark.asyncio
async def test_coding_advice_filters_unrunnable_snippets(monkeypatch):
    from types import SimpleNamespace

    seen = []

    async def generator(purpose, mid, instruction, evidence, **extras):
        seen.append((purpose, instruction, evidence))
        return {"proposed_code": "def solve(x):\n    return isinstance(x, int)"}

    monkeypatch.setattr(interview_dialogue, "_generate", generator)
    reply = await interview_dialogue.coding_help(
        "m",
        {"session_id": "s"},
        {"title": "示例", "prompt": "返回输入", "function": "solve", "tests": ["private"]},
        SimpleNamespace(source="def solve(x): return x", prompt="请检查"),
    )
    assert "isinstance" in reply["code_issue"] and "第2行" in reply["code_issue"]
    assert not reply["proposed_code"]
    assert "private" not in str(seen) and "solve" in seen[0][1]


def test_verified_receipt_cannot_be_overruled_by_an_oral_assessment():
    from proofpilot.domain.counterfactual.feedback import review_view
    from proofpilot.domain.studio_workflow import receipt_followup

    receipt = {
        "attempt_id": "resolved",
        "observations": [{"name": "项目样例1", "actual_preview": "19", "expected_preview": "20", "passed": False}],
    }
    for focus in ("trace", "scope", "boundary", "advance", "wait", "reproduce"):
        guided = receipt_followup({"focus": focus, "evidence_ids": ["resolved"]}, receipt)
        assert guided["verdict"] == "ungraded"
        assert not guided["gaps"] and "实测 19" in guided["summary"] and "预期 20" in guided["summary"]
        assert (guided["next_action"] == "wait") == (focus == "wait")
    with pytest.raises(studio.HTTPException) as exc:
        receipt_followup({"focus": "trace", "evidence_ids": ["other"]}, receipt)
    assert exc.value.status_code == 502
    historical = {
        "return_receipt_id": "r",
        "receipt_review": {"receipt_id": "r", "basis": "refuted", "change": "retract"},
        "verdict": "contradicted",
        "summary": "另一种推断",
        "gaps": ["推断"],
    }
    assert review_view(historical)["verdict"] == "ungraded"
    assert not review_view(historical)["gaps"]
    assert historical["verdict"] == "contradicted"
    row = studio.Record(kind="counterfactual_turn", mission_id="m", data=historical)
    assert studio._extract_observations_from_records([row]) == ([], set())


@pytest.mark.parametrize("passed", [True, False])
def test_return_when_only_the_check_status_is_public(passed):
    from proofpilot.domain.studio_workflow import receipt_followup

    check = {"name": "边界检查", "passed": passed}
    for field in ("observations", "focus_test"):
        receipt = {"attempt_id": "r", field: [check] if field == "observations" else check}
        guided = receipt_followup({"focus": "boundary", "evidence_ids": ["r"]}, receipt)
        expected = "通过" if passed else "未通过"
        assert guided["summary"].startswith(f"检查「边界检查」{expected}。")
        assert "实测" not in guided["summary"] and guided["verdict"] == "ungraded"


@pytest.mark.asyncio
async def test_oral_preference_survives_refresh_and_never_opens_lab(scenario):
    client, mid = scenario
    path = f"/api/studio/interview-session/{mid}"
    session = await start(client, path, schedule("code", "questions"))
    for index in range(2):
        turn = (
            await client.post(
                path + "/answer",
                json={
                    "session_id": session["session_id"],
                    "expected_revision": index + 1,
                    "oral_only": index == 0,
                    "answer": "先比较原始输入和第二次提交。",
                },
            )
        ).json()
        assert turn["next_action"] != "challenge"
        assert (
            await client.post(path + "/challenge", json={"turn_id": turn["turn_id"], "expected_revision": index + 2})
        ).status_code == 409
    assert (await client.get(f"/api/studio/state/{mid}")).json()["interview_session"]["status"] == "running"


def test_corrected_claims_not_reused_as_unanswered_prior_questions():
    from types import SimpleNamespace

    records = [
        SimpleNamespace(
            kind="counterfactual_turn", id="a", data={"session_id": "s", "stage_id": "intro", "gaps": ["职责"]}
        ),
        SimpleNamespace(
            kind="counterfactual_turn", id="b", data={"session_id": "s", "stage_id": "resume", "gaps": ["错误假设"]}
        ),
        SimpleNamespace(
            kind="counterfactual_turn",
            id="c",
            data={"session_id": "s", "stage_id": "resume", "correction_of": "b", "gaps": []},
        ),
        SimpleNamespace(
            kind="event", id="e", data={"session_id": "s", "status": "finished", "action": "studio_interview"}
        ),
    ]
    assert interview_plan.prior_context(records)["gap"] == "职责"


def test_ordered_rounds_and_role_specific_context():
    for track in interview_plan.TRACKS:
        for experience in ("campus", "senior"):
            profile = interview_plan.InterviewProfile(role="Agent", track=track, experience=experience)
            request = interview_plan.PlanningInput(profile=profile, minutes=45)
            source = interview_plan.material(profile, None, [])
            choices = interview_plan.catalog(profile, source, None, {})
            picked = interview_plan.recommend(request, source, choices, {"focus": "design"})
            ids = [s["id"] for s in picked]
            assert ids.count("design") == 1 and sum(s["minutes"] for s in picked) == 45
            if track == "rounds":
                menu = {item["id"]: item for item in choices}
                assert list(dict.fromkeys(menu[k]["round"] for k in ids)) == ["技术一面", "技术二面", "综合面"]
                assert len({menu[k]["host"] for k in ids}) == 3


def test_user_can_change_the_retry_condition_before_a_prediction_but_not_rewrite_a_receipt():
    from proofpilot.domain.counterfactual.retry_probe import TOPICS, revise_topic

    previous = {"turn_id": "old", "retry_topics": TOPICS, "next_action": "clarify"}
    corrected = revise_topic(previous, "global_id", "我讲的是换了任务，内容不变。", "p")
    assert corrected["verdict"] == "ungraded"
    assert corrected["correction_of"] == "old"
    decision = corrected["evidence_decision"]
    assert decision["origin"] == "candidate"
    assert decision["condition"] == "global_id"
    first, second = decision["deliveries"]
    assert first[0] != second[0] and first[1:] == second[1:]
    assert revise_topic(previous, "unknown", "x", "p") is None
    assert revise_topic({"turn_id": "other"}, "global_id", "x", "p") is None
    assert revise_topic({**previous, "challenge_receipt": {"attempt_id": "a"}}, "global_id", "x", "p") is None


@pytest.mark.asyncio
async def test_recommendation_quote_must_be_in_its_own_source(monkeypatch):
    request = interview_plan.PlanningInput(
        profile=interview_plan.InterviewProfile(role="应用开发", contribution="我只负责标注集构建。"), minutes=20
    )
    source = interview_plan.material(request.profile, None, [])
    options = interview_plan.catalog(request.profile, source, None, {})
    result = {"focus": "resume", "lens": "ownership", "anchor": "标注集", "evidence_ids": ["role"]}

    async def choose(*args, **kwargs):
        return dict(result)

    monkeypatch.setattr(interview_dialogue, "_generate", choose)
    with pytest.raises(studio.HTTPException) as exc:
        await interview_dialogue.propose("m", request, source, options)
    assert exc.value.status_code == 502
    result["evidence_ids"] = ["experience"]
    proposal = await interview_dialogue.propose("m", request, source, options)
    assert "标注集" in proposal["opening"] and proposal["opening"].count("？") == 1


@pytest.mark.asyncio
async def test_local_practice_has_no_input_pipe_from_the_host(monkeypatch):
    """使用真实子进程核对运行结果及其标准输入归属。"""
    start = asyncio.create_subprocess_exec
    observed = []

    async def record(*args, **kwargs):
        observed.append(kwargs.get("stdin"))
        return await start(*args, **kwargs)

    monkeypatch.setenv("SANDBOX_MODE", "local")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)
    result = await studio.sandbox_execute(
        {
            "kind": "python",
            "function": "discounted_cents",
            "family_id": "project-example",
            "tests": [{"name": "折扣取整", "input": [100, 80], "expected": 20}],
        },
        "def discounted_cents(price, percent):\n    return int(price * (1 - percent / 100))",
    )
    assert observed == [asyncio.subprocess.DEVNULL]
    assert result["execution"] == "completed"
    assert result["tests"][0]["actual_preview"] == "19" and not result["passed"]


@pytest.mark.parametrize(("jd", "need"), [
    ("砚池智能（虚构公司） 大模型应用开发工程师（校招）\n岗位职责：\n1. 开发合同问答智能体，负责检索。\n2. 搭建评测集。", "开发合同问答智能体，负责检索"),
    ("大模型应用开发工程师\n20-40K\n岗位职责：1、负责检索服务；2、负责评测\n公司介绍：成立四年", "负责检索服务"),
    ("负责智能体工具调用与失败恢复", "负责智能体工具调用与失败恢复"),
    ("砚池智能\n大模型应用开发工程师\n薪资面议", ""),
])
def test_template_question_quotes_one_real_requirement(jd, need):
    """只有岗位、没有项目时题面会引用招聘原文。引的是一条要求，不是公司名、岗位名和小标题。"""
    profile = interview_plan.InterviewProfile(role="大模型应用开发工程师", jd=jd)
    source = {"claim": "", "origin": "role", "previous": None}
    stages = {item["id"]: item["opening"] for item in interview_plan.catalog(profile, source, None, {})}

    assert interview_plan.one_need(jd) == need
    assert f"「{need or profile.role}」" in stages["match"] and f"「{need or profile.role}」" in stages["design"]
