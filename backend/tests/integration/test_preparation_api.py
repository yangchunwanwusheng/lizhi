"""面试前准备接口经真实 HTTP 与临时数据库验证：材料上传、项目仓库登记、要求对照与确认定稿。"""

from __future__ import annotations

import uuid

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers.preparation import UPLOAD_BODY_LIMIT
from proofpilot.core.db import db_manager
from proofpilot.domain.material_adapters import MAX_BYTES

pytestmark = pytest.mark.integration

RESUME = "参与搭建检索系统，负责相关文档整理。\n\n我在工单Agent里实现了工具调用重试，避免重复建单。"
# 招聘说明按一行一条粘贴、行间不空行；第二条与简历第二条都提到“工具调用”。
JD_LINES = ["岗位职责：", "处理工具调用失败", "熟悉常用数据结构与算法"]


@pytest.fixture
async def client(tmp_path):
    """临时 SQLite 加真实应用；每个用例独立数据库，客户端默认不带登录信息。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'preparation.db').as_posix()}")
    await db_manager.create_tables()
    try:
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as session:
            yield session
    finally:
        await db_manager.close()


async def register(client, name: str) -> dict[str, str]:
    """注册一个独立用户并返回其登录请求头。"""
    response = await client.post("/api/auth/register", json={"username": name, "password": "only-a-test-1130"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def create_mission(client, headers: dict[str, str], title: str = "面试准备") -> str:
    response = await client.post(
        "/api/proofpilot/missions", json={"title": title, "role_id": "agent-app-dev"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def upload(
    client, headers, mission_id: str, text: str, name: str = "简历.txt", category: str = "resume", request_id: str = ""
):
    return await client.post(
        f"/api/preparation/{mission_id}/materials",
        params={"category": category, "request_id": request_id or uuid.uuid4().hex},
        files={"file": (name, text.encode("utf-8"), "text/plain")},
        headers=headers,
    )


async def get_pack(client, headers: dict[str, str], mission_id: str) -> dict:
    response = await client.get(f"/api/preparation/{mission_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def confirm(client, headers: dict[str, str], mission_id: str):
    return await client.post(
        f"/api/preparation/{mission_id}/confirm", json={"request_id": uuid.uuid4().hex}, headers=headers
    )


async def prepared(client, name: str) -> tuple[dict, str, dict]:
    """注册用户、建任务并上传样例简历，返回登录请求头、任务编号和上传后的交接包。"""
    headers = await register(client, name)
    mission_id = await create_mission(client, headers)
    response = await upload(client, headers, mission_id, RESUME, "简历.txt")
    assert response.status_code == 200, response.text
    return headers, mission_id, response.json()


async def test_uploaded_materials_carry_category_text_and_empty_evidence(client):
    headers, mission_id, pack = await prepared(client, "prep-materials")
    uploaded = await upload(client, headers, mission_id, "\n".join(JD_LINES), "招聘说明.txt", "jd")
    assert uploaded.status_code == 200, uploaded.text

    pack = await get_pack(client, headers, mission_id)

    assert pack["schema_version"] == "preparation-v2"
    assert [item["category"] for item in pack["materials"]] == ["resume", "jd"]
    (resume, jd) = pack["materials"]
    for item in (resume, jd):
        assert set(item) == {
            "id",
            "category",
            "name",
            "sha256",
            "size_bytes",
            "parser",
            "warnings",
            "links",
            "text",
            "repo_url",
            "evidence",
            "evidence_state",
        }
        assert item["links"] == [] and item["repo_url"] is None and item["evidence"] == [] and item["evidence_state"] == "self_only"
    assert resume["text"] == RESUME and jd["text"] == "\n".join(JD_LINES)


async def test_unusable_uploads_are_rejected_and_leave_nothing_behind(client):
    headers, mission_id, _ = await prepared(client, "prep-unusable")

    empty = await upload(client, headers, mission_id, "", "空文件.txt")
    scanned = await upload(client, headers, mission_id, "扫描件内容", "扫描件.pdf", category="jd")
    binary = await upload(client, headers, mission_id, "text\x00tail", "乱码.txt")

    for response in (empty, scanned, binary):
        assert response.status_code == 422, response.text
    # 失败的上传不留痕迹：材料清单里仍然只有最初那份简历。
    assert len((await get_pack(client, headers, mission_id))["materials"]) == 1


async def test_repeated_upload_writes_once_and_a_conflicting_retry_is_rejected(client):
    headers, mission_id, _ = await prepared(client, "prep-idempotent")

    first = await upload(client, headers, mission_id, RESUME, "简历.txt", request_id="same-request-0001")
    second = await upload(client, headers, mission_id, RESUME, "简历.txt", request_id="same-request-0001")
    conflicting = await upload(client, headers, mission_id, "别的正文", "简历.txt", request_id="same-request-0001")

    assert first.status_code == 200 and second.status_code == 200, first.text + second.text
    assert conflicting.status_code == 409, conflicting.text
    assert len((await get_pack(client, headers, mission_id))["materials"]) == 2


async def test_oversized_upload_body_is_refused_before_login_is_checked(client):
    """请求体超过接口上限时，在读登录信息之前就被拒绝：未登录的大请求不会被整个读完。"""
    headers = await register(client, "prep-body-limit")
    mission_id = await create_mission(client, headers)
    route = f"/api/preparation/{mission_id}/materials"
    params = {"category": "resume", "request_id": uuid.uuid4().hex}

    anonymous = await client.post(route, params=params, files={"file": ("大文件.txt", b"x" * (UPLOAD_BODY_LIMIT + 1))})

    assert anonymous.status_code == 413, anonymous.text
    # 文件超过大小上限但请求体没超过上限：由业务校验给出用户看得懂的提示。
    oversized = await client.post(
        route, params=params, files={"file": ("大文件.txt", b"x" * (MAX_BYTES + 1))}, headers=headers
    )
    assert oversized.status_code == 422, oversized.text
    assert f"{MAX_BYTES // (1024 * 1024)} MB" in oversized.json()["message"]
    assert (await get_pack(client, headers, mission_id))["materials"] == []


async def test_changes_are_rejected_while_the_mission_is_paused(client):
    headers, mission_id, _ = await prepared(client, "prep-paused")
    paused = await client.post(
        f"/api/proofpilot/missions/{mission_id}/commands",
        json={"request_id": uuid.uuid4().hex, "action": "pause", "payload": {}},
        headers=headers,
    )
    assert paused.status_code == 200, paused.text

    blocked_upload = await upload(client, headers, mission_id, "补充材料")
    blocked_confirm = await confirm(client, headers, mission_id)

    assert blocked_upload.status_code == 409 and blocked_confirm.status_code == 409
    assert blocked_upload.json()["code"] == "proofpilot.mission.not_active"

    resumed = await client.post(
        f"/api/proofpilot/missions/{mission_id}/commands",
        json={"request_id": uuid.uuid4().hex, "action": "resume", "payload": {}},
        headers=headers,
    )
    assert resumed.status_code == 200, resumed.text
    assert (await upload(client, headers, mission_id, "补充材料")).status_code == 200


async def test_project_material_registers_a_public_repository(client):
    headers, mission_id, pack = await prepared(client, "prep-repo")
    project = await upload(client, headers, mission_id, "项目说明正文，足够长以便解析。", "项目说明.txt", "project")
    assert project.status_code == 200, project.text
    project_id = project.json()["materials"][1]["id"]
    resume_id = pack["materials"][0]["id"]

    saved = await client.post(
        f"/api/preparation/{mission_id}/materials/{project_id}/repo",
        json={"request_id": uuid.uuid4().hex, "url": "https://github.com/fw1111/PentAgentX"},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text

    (project_view,) = [item for item in saved.json()["materials"] if item["id"] == project_id]
    assert project_view["repo_url"] == "https://github.com/fw1111/PentAgentX"
    # 仓库地址属于确认过的材料：修改它会让已确认的交接包过期。
    assert saved.json()["confirmed"] is None or saved.json()["confirmed"]["current"] is False

    # 同一个地址重复登记不推进版本号。
    before = saved.json()["mission"]["material_revision"]
    again = await client.post(
        f"/api/preparation/{mission_id}/materials/{project_id}/repo",
        json={"request_id": uuid.uuid4().hex, "url": "https://github.com/fw1111/PentAgentX"},
        headers=headers,
    )
    assert again.status_code == 200, again.text
    assert again.json()["mission"]["material_revision"] == before

    # 简历不能登记仓库；坏地址与非本任务的材料同样拒绝。
    resume_repo = await client.post(
        f"/api/preparation/{mission_id}/materials/{resume_id}/repo",
        json={"request_id": uuid.uuid4().hex, "url": "https://github.com/fw1111/PentAgentX"},
        headers=headers,
    )
    assert resume_repo.status_code == 422, resume_repo.text
    bad_url = await client.post(
        f"/api/preparation/{mission_id}/materials/{project_id}/repo",
        json={"request_id": uuid.uuid4().hex, "url": "http://example.com/repo"},
        headers=headers,
    )
    assert bad_url.status_code == 422, bad_url.text
    missing = await client.post(
        f"/api/preparation/{mission_id}/materials/missing/repo",
        json={"request_id": uuid.uuid4().hex, "url": "https://github.com/fw1111/PentAgentX"},
        headers=headers,
    )
    assert missing.status_code == 404, missing.text


async def test_requirements_are_listed_from_the_job_description_with_skills(client):
    headers, mission_id, _ = await prepared(client, "prep-requirements")
    uploaded = await upload(client, headers, mission_id, "\n".join(JD_LINES), "招聘说明.txt", "jd")
    assert uploaded.status_code == 200, uploaded.text

    pack = await get_pack(client, headers, mission_id)

    # 简历材料不产生要求；招聘说明逐行成条，技能词带位置标注。
    assert [item["quote"] for item in pack["requirements"]] == JD_LINES
    assert pack["requirements"][1]["skills"] == [
        {"skill_id": "tool-calling", "name": "工具调用与函数编排", "quote": "工具调用", "start": 2, "end": 6}
    ]
    assert pack["requirements"][0]["skills"] == [] and pack["omitted"] == {"requirements": 0}
    # 没有关联的概念：要求条目上没有经历侧字段，交接包里也没有经历与建议。
    assert all("experience_ids" not in item for item in pack["requirements"])
    assert "experiences" not in pack and "suggestions" not in pack and "open_items" not in pack


async def test_a_confirmation_survives_until_materials_change(client):
    headers, mission_id, _ = await prepared(client, "prep-confirm")

    first = await confirm(client, headers, mission_id)
    assert first.status_code == 200, first.text
    assert first.json()["confirmed"]["current"] is True

    # 重复确认不产生新事实，只登记回执。
    repeated = await confirm(client, headers, mission_id)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["confirmed"]["current"] is True

    changed = await upload(client, headers, mission_id, "补充材料", "补充材料.txt", "project")
    assert changed.status_code == 200, changed.text
    assert changed.json()["confirmed"]["current"] is False

    reconfirmed = await confirm(client, headers, mission_id)
    assert reconfirmed.status_code == 200, reconfirmed.text
    assert reconfirmed.json()["confirmed"]["current"] is True


async def test_another_user_cannot_read_or_change_someone_elses_preparation(client):
    headers, mission_id, _ = await prepared(client, "prep-private")

    stranger = await register(client, "prep-private-other")
    foreign_read = await client.get(f"/api/preparation/{mission_id}", headers=stranger)
    foreign_upload = await upload(client, stranger, mission_id, "偷传材料")

    assert foreign_read.status_code == 404, foreign_read.text
    assert foreign_upload.status_code == 404, foreign_upload.text
    assert (await get_pack(client, headers, mission_id))["materials"] != []
