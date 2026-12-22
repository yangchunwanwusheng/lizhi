"""切换项目、重复控制与身份隔离的交付反例。"""
from test_interview_control_http import client as client
from test_interview_control_http import ctl, started, state


async def test_switch_replay_cannot_revert_current_project(client, monkeypatch):
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    base = f"studio/interview-session/{mid}"
    first = ctl(sid, 1, "switch_project", "d" * 32, project_index=1)
    r = await client.post(base + "/control", json=first)
    assert r.status_code == 200, r.text
    back = await client.post(base + "/control", json=ctl(sid, 2, "switch_project", "e" * 32, project_index=0))
    assert back.status_code == 200, back.text
    replay = await client.post(base + "/control", json=first)
    assert replay.status_code in (200, 409), replay.text
    current = await client.get(base + "/basis", params={"session_id": sid, "expected_revision": 3})
    assert current.status_code == 200, current.text
    assert current.json()["project"]["name"] == "订单台"
    assert (await state(client, mid))["interview_session"]["revision"] == 3


async def test_control_and_basis_reject_another_account(client, monkeypatch):
    mid, session = await started(client, monkeypatch, [])
    sid = session["session_id"]
    base = f"studio/interview-session/{mid}"
    other = (await client.post("auth/demo")).json()["access_token"]
    headers = {"Authorization": "Bearer " + other}
    assert (await client.get(base + "/basis", params={"session_id": sid, "expected_revision": 1}, headers=headers)).status_code in (403, 404)
    assert (await client.post(base + "/control", json=ctl(sid, 1, "switch_project", "f" * 32, project_index=1), headers=headers)).status_code in (403, 404)
    assert (await state(client, mid))["interview_session"]["revision"] == 1
