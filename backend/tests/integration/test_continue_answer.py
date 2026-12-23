"""交卷之后本人又接着说：后面的话并进同一答，按说完整的话重新决定怎么接。"""
import json

from sqlalchemy import select

from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain import interview_plan
from proofpilot.domain.models import Record
from tests.integration.test_interview_control_http import QUESTION, client, started, state  # noqa: F401
from tests.integration.test_interview_probes import Run
from tests.integration.test_interview_probes import client as probe_client  # noqa: F401

HALF = "我负责订单提交页面，"
WHOLE = HALF + "超时后会保留用户填的内容，再提示重试。"


def speaker(client, mid, sid):  # noqa: F811
    async def answer(revision, text, submission="1" * 32, **extra):
        return await client.post(f"studio/interview-session/{mid}/answer", json={
            "session_id": sid, "expected_revision": revision, "answer": text, "interaction_mode": "voice",
            "client_submission_id": submission, **extra})

    return answer


async def test_words_said_after_submitting_join_the_same_answer(client, monkeypatch):  # noqa: F811
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    answer = speaker(client, mid, session["session_id"])

    first = (await answer(1, HALF)).json()
    assert first["followup_question"] != QUESTION
    done = await answer(2, WHOLE, continues=first["turn_id"])
    assert done.status_code == 200, done.text
    turn = done.json()
    # 回答的仍是原来那一问，一个字没少。
    assert turn["answer"] == WHOLE and turn["question"] == QUESTION
    assert turn["question_id"] == first["question_id"] and turn["next_question_id"] == turn["turn_id"]
    # 重新决定怎么接时，不能再把前半句当成单独答过的一问。
    assert captured[-1]["question"] == QUESTION and captured[-1]["answer"] == WHOLE and not captured[-1]["history"]
    assert json.dumps(captured[-1]["evidence"], ensure_ascii=False).count(HALF) == 1
    fresh = await state(client, mid)
    assert [t["turn_id"] for t in fresh["counterfactual_turns"]] == [turn["turn_id"]]
    assert fresh["interview_session"]["revision"] == 3

    # 断线重发只回读，不再生成。
    calls = len(captured)
    again = await answer(2, WHOLE, continues=first["turn_id"])
    assert again.json()["turn_id"] == turn["turn_id"] and len(captured) == calls

    # 可以再接一次，仍只留最后一条。
    more = await answer(3, WHOLE + "这个提示是我写的。", continues=turn["turn_id"])
    assert more.status_code == 200, more.text
    await client.post(f"studio/interview-session/{mid}", json={"operation": "finish", "expected_revision": 4})
    report = (await client.get(f"studio/report/{mid}")).json()
    assert [t["answer"] for t in report["turns"]] == [WHOLE + "这个提示是我写的。"]
    assert not any(t.get("retracted") for t in report["turns"])
    exported = await client.get(f"studio/report/{mid}/export", params={"session_id": session["session_id"]})
    if exported.status_code == 200:
        assert exported.text.count(HALF) == 1 and "已撤回" not in exported.text
    async with db_manager.get_async_session_context() as db:
        kept = [r.data["answer"] for r in await db.scalars(select(Record).where(Record.kind == "counterfactual_turn"))]
    assert HALF in kept, "原始记录仍留在库里"


async def test_continuing_goes_back_to_the_stage_it_left_too_early(client, monkeypatch):  # noqa: F811
    mid, session = await started(client, monkeypatch, [], stages=[
        {"id": "resume", "minutes": 5}, {"id": "match", "minutes": 5}, {"id": "questions", "minutes": 5}])
    answer = speaker(client, mid, session["session_id"])
    moves = []

    async def generate(purpose, mission, instruction, evidence, **extra):
        actions = {c["action"] for c in extra["candidates"]}
        wanted = moves.pop(0) if moves else "observe"
        return {"action": wanted if wanted in actions else "pivot", "line": "这一步你怎么确认它真的生效了？",
                "evidence_ids": ["reply"], "engine": "openjiuwen", "sdk_version": "stub", "workflow_trace": [],
                "usage": {"elapsed_ms": 1}}

    monkeypatch.setattr(dialogue, "_generate", generate)
    first = (await answer(1, "我负责订单提交页面和错误提示。")).json()
    before = (await state(client, mid))["interview_session"]["agenda"]
    # 让这一答刚好到点转场。
    real = interview_plan.stage_progress
    monkeypatch.setattr(interview_plan, "stage_progress",
                        lambda *a, **k: {**real(*a, **k), "spent_seconds": 10**6})
    moves.append("next")
    left = (await answer(2, "超时的时候，", "2" * 32)).json()
    assert left["move_to"] == "match"
    monkeypatch.setattr(interview_plan, "stage_progress", real)
    moved = (await state(client, mid))["interview_session"]
    assert moved["agenda"]["index"] == 1 and moved["revision"] == 4

    done = await answer(4, "超时的时候，我会先把用户填的内容存下来。", "2" * 32, continues=left["turn_id"])
    assert done.status_code == 200, done.text
    turn = done.json()
    assert "move_to" not in turn and turn["stage_id"] == "resume" and turn["question"] == first["followup_question"]
    back = (await state(client, mid))["interview_session"]
    assert back["agenda"]["index"] == 0 and back["agenda"]["history"] == before["history"] == []
    assert back["agenda"]["plan"]["stages"][1]["opening"] != left["followup_question"]
    assert back["revision"] == 6 and back["status"] == "running"
    following = await answer(6, "提示文案是我和设计一起定的。", "3" * 32)
    assert following.status_code == 200, following.text
    assert following.json()["question"] == turn["followup_question"]

    # 说完之后仍决定转场，就照常进入下一环节，介绍过的轮次只算一次。
    monkeypatch.setattr(interview_plan, "stage_progress",
                        lambda *a, **k: {**real(*a, **k), "spent_seconds": 10**6})
    moves.extend(["next", "next"])
    left = (await answer(7, "后来还加了", "4" * 32)).json()
    assert left["move_to"] == "match"
    again = (await answer(9, "后来还加了离线草稿。", "4" * 32, continues=left["turn_id"])).json()
    assert again["move_to"] == "match"
    agenda = (await state(client, mid))["interview_session"]["agenda"]
    assert agenda["index"] == 1 and [(h["id"], h["turns"]) for h in agenda["history"]] == [("resume", 4)]

    # 停一下说一句，每停一次都到了该转场的时候：退回的始终是原来的环节，不是刚转过去的那个。
    moves.append("next")
    third = await answer(11, "后来还加了离线草稿。断网也能接着填。", "4" * 32, continues=again["turn_id"])
    assert third.status_code == 200, third.text
    assert third.json()["stage_id"] == "resume" and third.json()["move_to"] == "match"
    monkeypatch.setattr(interview_plan, "stage_progress", real)
    last = await answer(13, "后来还加了离线草稿。断网也能接着填。这部分是我写的。", "4" * 32, continues=third.json()["turn_id"])
    assert last.status_code == 200, last.text
    agenda = (await state(client, mid))["interview_session"]["agenda"]
    assert last.json()["stage_id"] == "resume" and agenda["index"] == 0 and agenda["history"] == []


async def test_half_a_sentence_taken_as_a_command_becomes_an_answer_again(client, monkeypatch):  # noqa: F811
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    answer = speaker(client, mid, session["session_id"])
    misread = (await answer(1, "换个方向")).json()
    assert misread["control"] and not captured
    whole = "换个方向是我提的，原来用轮询取结果，后来我改成了服务端推送，页面刷新也少了很多。"
    done = await answer(2, whole, continues=misread["turn_id"])
    assert done.status_code == 200, done.text
    turn = done.json()
    assert not turn.get("control") and turn["answer"] == whole and turn["question"] == QUESTION
    assert [t["turn_id"] for t in (await state(client, mid))["counterfactual_turns"]] == [turn["turn_id"]]


async def test_only_the_latest_answer_can_be_continued(client, monkeypatch):  # noqa: F811
    mid, session = await started(client, monkeypatch, [])
    answer = speaker(client, mid, session["session_id"])
    first = (await answer(1, HALF)).json()
    for text, extra in ((WHOLE, {"continues": "0" * 32}), ("换了一段别的话", {"continues": first["turn_id"]}),
                        (HALF, {"continues": first["turn_id"]}),
                        (WHOLE, {"continues": first["turn_id"], "correction_of": first["turn_id"]})):
        assert (await answer(2, text, **extra)).status_code == 409, text
    # 本人在转写里改过前半句，说明是改过的就收。
    edited = await answer(2, "我负责下单页面，超时后会保留用户填的内容。", continues=first["turn_id"], revised=True)
    assert edited.status_code == 200, edited.text
    second = (await answer(3, "我还写了错误提示。", "2" * 32)).json()
    assert (await answer(4, WHOLE, continues=first["turn_id"])).status_code == 409
    paused = await client.post(f"studio/interview-session/{mid}", json={"operation": "pause", "expected_revision": 4})
    assert paused.status_code == 200
    late = await answer(5, "我还写了错误提示。以及重试按钮。", continues=second["turn_id"])
    assert late.status_code == 409


async def test_correction_continued_still_replaces_the_original(client, monkeypatch):  # noqa: F811
    mid, session = await started(client, monkeypatch, [])
    answer = speaker(client, mid, session["session_id"])
    wrong = (await answer(1, "我负责订单去重。")).json()
    fixed = (await answer(2, "说错了，我负责的是", "2" * 32, correction_of=wrong["turn_id"])).json()
    done = await answer(3, "说错了，我负责的是提交页面。", "2" * 32, continues=fixed["turn_id"])
    assert done.status_code == 200, done.text
    turns = (await state(client, mid))["counterfactual_turns"]
    assert [t["turn_id"] for t in turns] == [wrong["turn_id"], done.json()["turn_id"]]
    assert turns[0]["corrected_by"] == done.json()["turn_id"] and done.json()["question"] == QUESTION


async def test_judgement_on_half_an_answer_is_taken_back(probe_client):  # noqa: F811
    """特殊提问只听了半句就判错，会把错位条目打回重来；接着说完后按完整的话重判。"""
    run = Run(probe_client)
    await run.setup(code=False)
    await run.start(revisit=run.gaps)
    asked = await run.answer("我负责超时重试，提交前先查缓存。")
    assert asked["followup_question"].startswith("回到「")
    before = await run.gap()
    probe_client.verdicts.append({"verdict": "wrong", "quote": "返回空"})
    half = await run.answer("超时了一开始是返回空，")
    assert (await run.gap()).history[-1]["event"] == "slipped"

    probe_client.verdicts.append({"verdict": "right", "quote": "抛给调用方"})
    whole = await run.post(f"studio/interview-session/{run.mid}/answer", {
        "session_id": run.sid, "expected_revision": run.revision, "client_submission_id": "e" * 32,
        "answer": "超时了一开始是返回空，后来改成重试一次再抛给调用方。", "continues": half["turn_id"]})
    after = await run.gap()
    assert [h["event"] for h in after.history] == [*(h["event"] for h in before.history), "interview_right"]
    assert (after.state, after.step, after.due_at) == (before.state, before.step, before.due_at)
    item = (await run.row()).data["revisit"][0]
    assert item["answer_turn"] == whole["turn_id"] and item["verdict"] == "right" and item["question_id"] == asked["turn_id"]


async def test_special_question_not_heard_yet_can_be_asked_again(probe_client):  # noqa: F811
    run = Run(probe_client)
    await run.setup(code=False)
    await run.start(revisit=run.gaps)
    half = await run.answer("我负责超时重试，")
    assert half["followup_question"].startswith("回到「")
    whole = await run.post(f"studio/interview-session/{run.mid}/answer", {
        "session_id": run.sid, "expected_revision": run.revision, "client_submission_id": "e" * 32,
        "answer": "我负责超时重试，提交前先查缓存。", "continues": half["turn_id"]})
    # 面试官还没开口就收回，不算问过。
    assert whole["followup_question"] == half["followup_question"]
    assert (await run.row()).data["revisit"][0]["question_id"] == whole["turn_id"]
