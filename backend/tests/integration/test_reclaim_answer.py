"""被当成现场操作的话，本人一键改回作答：原记录作废，按原题重新处理。"""
from tests.integration.test_interview_control_http import QUESTION, client, started, state  # noqa: F401


async def test_control_line_can_be_taken_back_as_an_answer(client, monkeypatch):  # noqa: F811
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]

    async def answer(revision, text, submission, **extra):
        return await client.post(f"studio/interview-session/{mid}/answer", json={
            "session_id": sid, "expected_revision": revision, "answer": text,
            "client_submission_id": submission, **extra})

    misread = (await answer(1, "换一题", "1" * 32)).json()
    assert misread["control"] and misread["control_text"] == "换一题" and not captured
    other = await answer(2, "不是那句话", "2" * 32, reclaim_of=misread["turn_id"])
    assert other.status_code == 409

    done = await answer(2, "换一题", "3" * 32, reclaim_of=misread["turn_id"])
    assert done.status_code == 200, done.text
    turn = done.json()
    assert not turn.get("control") and turn["answer"] == "换一题" and turn["question"] == QUESTION
    assert captured[-1]["question"] == QUESTION and "interpret_exchange" not in captured[-1]
    rows = (await state(client, mid))["counterfactual_turns"]
    assert [r["turn_id"] for r in rows if not r.get("retracted")] == [turn["turn_id"]]
