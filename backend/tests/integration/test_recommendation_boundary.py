"""面试计划的实战题推荐通过真实HTTP入口验证。"""

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers.studio import _all_studio_labs
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_plan as plan


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,claim",
    [
        ("运营工程师", "我负责订单和活动运营。"),
        ("后端开发", "项目尚在规划。"),
        ("人力资源工程师", "负责员工评价和评估。"),
    ],
)
async def test_unmatched_auto_practice_does_not_offer_a_random_task(tmp_path, monkeypatch, role, claim):
    monkeypatch.setenv("JIUWEN_URL", "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'recommend.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            token = (await client.post("/api/auth/demo")).json()["access_token"]
            client.headers["Authorization"] = f"Bearer {token}"
            mission = (
                await client.post(
                    "/api/proofpilot/missions",
                    json={
                        "title": "练习",
                        "role_id": "agent-app-dev",
                        "daily_minutes": 45,
                    },
                )
            ).json()["id"]
            response = await client.post(
                f"/api/studio/interview-plan/{mission}",
                json={
                    "profile": {"role": role, "contribution": claim},
                    "minutes": 45,
                    "live": {"kind": "full", "practice": "auto"},
                },
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert not {"code", "vibe"} & {item["id"] for item in body["options"]}
            assert not {"code", "vibe"} & {item["id"] for item in body["stages"]}
            request = {
                "profile": {"role": role, "contribution": claim},
                "minutes": 45,
                "live": {"kind": "full", "practice": "code"},
            }
            explicit = await client.post(f"/api/studio/interview-plan/{mission}", json=request)
            assert explicit.status_code == 200, explicit.text
            data = explicit.json()
            choice = next(item for item in data["options"] if item["id"] == "code")
            assert choice["lab_title"] in choice["reason"]
            stages = data["stages"]
            assert "code" in {item["id"] for item in stages}
            start = await client.post(
                f"/api/studio/interview-session/{mission}",
                json={
                    "operation": "start",
                    "duration_minutes": 45,
                    "expected_revision": 0,
                    "plan": {**request, "stages": stages},
                },
            )
            assert start.status_code == 200, start.text
            active = start.json()["agenda"]["plan"]["stages"]
            assert next(item for item in active if item["id"] == "code")["lab_id"] == choice["lab_id"]
    finally:
        await db_manager.close()


@pytest.mark.parametrize("practice", ["code", "vibe"])
def test_unmatched_explicit_practice_shows_actual_task_and_builds(practice):

    labs = _all_studio_labs()
    request = plan.PlanningInput(
        profile={"role": "运营工程师", "contribution": "负责订单运营。"},
        minutes=45,
        live={"kind": "full", "practice": practice},
    )
    source = plan.planning_material(request, None, [])
    options = plan.plan_catalog(request, source, None, labs)
    selected = next(item for item in options if item["id"] == practice)
    assert selected["lab_id"] in labs
    assert labs[selected["lab_id"]]["title"] in selected["reason"]
    assert practice in {item["id"] for item in plan.recommend(request, source, options)}
    confirmed = plan.ConfirmedPlan(**request.model_dump(), stages=[{"id": practice, "minutes": 45}])
    assert plan.build_plan(confirmed, None, labs, [])["stages"][0]["lab_id"] == selected["lab_id"]
    oral = request.model_copy(update={"live": request.live.model_copy(update={"practice": "oral"})})
    assert not {"code", "vibe"} & {item["id"] for item in plan.plan_catalog(oral, source, None, labs)}


def test_provided_probe_domain_keeps_project_and_matching_task():
    labs = {
        "a": {"title": "恢复", "skill_id": "permissions-recovery", "kind": "python", "split": "train"},
        "b": {"title": "检索", "skill_id": "rag", "kind": "python", "split": "train"},
    }
    scan = {
        "scan_id": "s",
        "repository": "example",
        "evidence_origin": "upload",
        "counterfactual_probes": [{"question": "何时重试？", "skill_domain": "permissions-recovery"}],
    }
    request = plan.PlanningInput(profile={"role": "工程师"}, minutes=45, live={"kind": "full", "practice": "auto"})
    source = plan.material(request.profile, scan, [])
    options = plan.plan_catalog(request, source, scan, labs)
    assert next(x for x in options if x["id"] == "code")["lab_id"] == "a"
    assert "project" in {item["id"] for item in options}


def test_unknown_probe_domain_does_not_bind_unrelated_task():
    labs = {"a": {"title": "恢复", "skill_id": "permissions-recovery", "kind": "python", "split": "train"}}
    scan = {
        "scan_id": "s",
        "repository": "example",
        "evidence_origin": "upload",
        "counterfactual_probes": [{"question": "如何划分？", "skill_domain": "other"}],
    }
    request = plan.PlanningInput(profile={"role": "设计师"}, minutes=45, live={"kind": "full", "practice": "auto"})
    source = plan.material(request.profile, scan, [])
    options = plan.plan_catalog(request, source, scan, labs)
    assert "project" in {item["id"] for item in options}
    assert not {"code", "vibe"} & {item["id"] for item in options}


@pytest.mark.asyncio
async def test_real_demo_preview_keeps_project_and_relevant_practice(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'demo.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            token = (await client.post("/api/auth/demo")).json()["access_token"]
            client.headers["Authorization"] = f"Bearer {token}"
            mission = (
                await client.post(
                    "/api/proofpilot/missions",
                    json={
                        "title": "练习",
                        "role_id": "agent-app-dev",
                        "daily_minutes": 45,
                    },
                )
            ).json()["id"]
            scan_response = await client.post(
                "/api/studio/quickscan",
                json={
                    "mission_id": mission,
                    "demo_preset": "demo-agent-platform",
                    "resume_text": "我负责入队与幂等重试。",
                },
            )
            assert scan_response.status_code == 200, scan_response.text
            scan = scan_response.json()
            response = await client.post(
                f"/api/studio/interview-plan/{mission}",
                json={
                    "profile": {"role": "后端开发", "contribution": "我负责入队与幂等重试。"},
                    "scan_id": scan["scan_id"],
                    "minutes": 45,
                    "live": {"kind": "full", "practice": "auto"},
                },
            )
            assert response.status_code == 200, response.text
            body = response.json()
            options = {item["id"]: item for item in body["options"]}
            assert {"project", "code"} <= options.keys()
            assert "code" in {item["id"] for item in body["stages"]}
            assert (
                _all_studio_labs()[options["code"]["lab_id"]]["skill_id"]
                == scan["counterfactual_probes"][0]["skill_domain"]
            )
    finally:
        await db_manager.close()


def test_explicit_coding_prefers_minimal_prerequisites_and_respects_oral_plan():
    """无题域时先用通用编程题，不能以题库顺序推断会某个框架。"""
    labs = {
        "special": dict(title="专用", skill_id="special", kind="python", split="train", prerequisite=["framework"]),
        "neutral": dict(title="常规", skill_id="general", kind="python", split="train", prerequisite=[]),
    }
    request = plan.ConfirmedPlan(profile={"role": "运营"}, minutes=45, live={}, stages=[{"id": "code", "minutes": 45}])
    source = plan.planning_material(request, None, [])
    modes = {s["id"]: s for s in plan.plan_catalog(request, source, None, labs)}
    assert modes["code"]["lab_id"] == "neutral" and "vibe" not in modes
    verbal = request.model_copy(update={"live": request.live.model_copy(update={"practice": "oral"})})
    assert not any(s["id"] in plan.PRACTICAL for s in plan.plan_catalog(verbal, source, None, labs))


def test_later_matching_probe_is_available_without_changing_the_first_source_question():
    """首个源码问题无训练题时，后面有依据的题域仍可用于独立实战。"""
    labs = {"a": dict(title="状态回放", kind="python", split="train", skill_id="state")}
    scan = dict(
        scan_id="s",
        repository="test",
        evidence_origin="upload",
        counterfactual_probes=[
            dict(question="第一题", skill_domain="other"),
            dict(question="第二题", skill_domain="state"),
        ],
    )
    request = plan.PlanningInput(profile={"role": "开发"}, minutes=45, live={})
    source = plan.material(request.profile, scan, [])
    options = {item["id"]: item for item in plan.plan_catalog(request, source, scan, labs)}
    assert options["project"]["opening"] == "第一题"
    assert options["code"]["lab_id"] == "a"
