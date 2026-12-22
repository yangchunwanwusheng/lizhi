"""通过真实HTTP核对控制、恢复和只读题目依据。"""

from test_interview_control_http import client as client
from test_interview_control_http import ctl, started, state


async def test_basis_tracks_project_and_role_without_recording_answers(client, monkeypatch):
    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    base = f"studio/interview-session/{mid}"
    async def basis(revision):
        return await client.get(base + "/basis", params={"session_id": sid, "expected_revision": revision})

    initial = await basis(1)
    assert initial.status_code == 200, initial.text
    data = initial.json()
    assert data["project"]["name"] == "订单台" and data["question_id"] == "opening:resume"
    assert data["project"]["contribution"] and data["scope"] and data["goal"] and data["policy"]
    assert (await state(client, mid))["interview_session"]["revision"] == 1
    switched = await client.post(base + "/control", json=ctl(sid, 1, "switch_project", "a" * 32, project_index=1))
    assert switched.status_code == 200, switched.text
    assert (await basis(1)).status_code == 409
    second = await basis(2)
    assert second.status_code == 200, second.text
    assert second.json()["project"]["name"] == "报表助手"
    corrected = await client.post(base + "/control", json=ctl(sid, 2, "correct_role", "b" * 32, ownership="teammate"))
    assert corrected.status_code == 200, corrected.text
    third = await basis(3)
    assert third.status_code == 200, third.text
    assert third.json()["project"]["ownership"] == "teammate"
    assert (await state(client, mid))["interview_session"]["revision"] == 3
    assert captured == []

    other = await client.post("auth/demo")
    token = other.json()["access_token"]
    denied = await client.get(base + "/basis", params={"session_id": sid, "expected_revision": 3},
                              headers={"Authorization": "Bearer " + token})
    assert denied.status_code in (403, 404), denied.text


async def test_switch_refresh_then_answer_uses_new_question(client, monkeypatch):
    """切项目保留题号，刷新后题面与后续作答均指向新项目。"""
    from proofpilot.domain.reporting.interview_notes import select_answers

    captured = []
    mid, session = await started(client, monkeypatch, captured)
    sid = session["session_id"]
    base = f"studio/interview-session/{mid}"
    switched = await client.post(base + "/control", json=ctl(sid, 1, "switch_project", "c" * 32, project_index=1))
    assert switched.status_code == 200, switched.text
    turn = switched.json()
    assert turn["question_id"] == "opening:resume"
    assert "报表助手" in turn["followup_question"] and "订单台" not in turn["followup_question"]
    fresh = await state(client, mid)
    assert select_answers(fresh["counterfactual_turns"], sid) == []
    basis = await client.get(base + "/basis", params={"session_id": sid, "expected_revision": 2})
    assert basis.status_code == 200 and basis.json()["project"]["name"] == "报表助手"
    answer = await client.post(base + "/answer", json={
        "session_id": sid, "expected_revision": 2, "answer": "我负责调度并检查文件是否生成。"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["question"] == turn["followup_question"]
    assert answer.json()["question_id"] == turn["question_id"]
    fresh = await state(client, mid)
    assert [t["answer"] for t in select_answers(fresh["counterfactual_turns"], sid)] == ["我负责调度并检查文件是否生成。"]
