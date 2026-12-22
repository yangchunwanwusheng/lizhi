"""示例单独存放、默认计划带项目追问、面试里更正的分工能带回档案。"""

from test_product_flow import client as client  # noqa: F401
from test_product_flow import target


def session_body(profile, version, stages):
    return {
        "operation": "start",
        "duration_minutes": 15,
        "expected_revision": 0,
        "plan": {"minutes": 15, "dossier_id": version, "profile": profile, "stages": stages,
                 "live": {"kind": "sprint"}},
    }


async def preview(client, mid, profile, version, live, minutes, **extra):
    body = {"profile": profile, "dossier_id": version, "minutes": minutes, "live": live, **extra}
    response = await client.post(f"studio/interview-plan/{mid}", json=body)
    response.raise_for_status()
    return response.json()


async def test_example_and_personal_materials_never_share_a_target(client):
    mid, _, data, version = await target(client)
    mixed = await client.put(f"studio/dossiers/{mid}", json={**data, "example": True, "base_id": version})
    assert mixed.status_code == 200, "还没面试过的投递可以核对示例"
    practiced, profile, payload, saved_id = await target(client)
    start = session_body(profile, saved_id, [{"id": "intro", "minutes": 15}])
    (await client.post(f"studio/interview-session/{practiced}", json=start)).raise_for_status()
    mixed = await client.put(
        f"studio/dossiers/{practiced}", json={**payload, "example": True, "base_id": saved_id}
    )
    assert mixed.status_code == 409 and "新建" in mixed.json()["detail"]
    other = (await client.post("proofpilot/missions", json={"title": "示例", "role": "后端开发"})).json()["id"]
    saved = await client.put(f"studio/dossiers/{other}", json={**data, "example": True})
    saved.raise_for_status()
    back = await client.put(f"studio/dossiers/{other}", json={**data, "base_id": saved.json()["id"]})
    assert back.status_code == 409


async def test_short_plans_keep_a_project_question(client):
    mid, profile, data, version = await target(client)
    duty = data["projects"][0]["contribution"]
    profile = {**profile, "contribution": duty, "track": "rounds", "interviewer": "panel"}
    for live, minutes in (({"kind": "sprint"}, 15), ({"kind": "full"}, 45), ({"kind": "challenge"}, 3)):
        plan = await preview(client, mid, profile, version, live, minutes)
        assert "resume" in [s["id"] for s in plan["stages"]], live
    opening = next(o["opening"] for o in plan["options"] if o["id"] == "resume")  # 最后一轮是快问
    assert duty in opening and "队列" in opening


async def test_example_quick_question_is_about_the_example_persons_own_part(client):
    mid = (await client.post("proofpilot/missions", json={"title": "示例", "role": "后端开发"})).json()["id"]
    scan = await client.post("studio/quickscan", json={
        "mission_id": mid, "demo_preset": "demo-agent-platform", "model_terms": False,
        "resume_text": "我负责订单工具的超时重试和幂等处理，避免重复创建订单。",
    })
    scan.raise_for_status()
    assert scan.json()["counterfactual_probes"][0]["path"] == "src/agent/worker_commit.py"


async def test_interview_correction_can_be_carried_back(client):
    mid, profile, data, version = await target(client)
    url = f"studio/interview-session/{mid}"
    started = await client.post(url, json=session_body(profile, version, [{"id": "resume", "minutes": 15}]))
    started.raise_for_status()
    session = started.json()
    path = f"studio/dossier-corrections/{mid}"
    assert (await client.get(path)).json() == []
    done = await client.post(url + "/control", json={
        "session_id": session["session_id"], "expected_revision": session["revision"],
        "action": "correct_role", "client_submission_id": "a" * 32, "ownership": "teammate",
    })
    assert done.is_success, done.text
    [item] = (await client.get(path)).json()
    assert item["name"] == "队列" and item["ownership"] == "teammate"
    project = (await client.get("studio/dossiers")).json()["items"][0]["profile"]["projects"][0]
    assert project["id"] == item["id"]
    applied = {**project, "contribution": item["duty"], "exclusions": project["contribution"]}
    response = await client.put(f"studio/dossiers/{mid}", json={**data, "projects": [applied], "base_id": version})
    response.raise_for_status()
    assert (await client.get(path)).json() == []
