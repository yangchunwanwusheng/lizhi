"""材料上传经真实 HTTP 边界后只留下未确认的解析草稿；解析简历文件的接口必须登录。"""

from __future__ import annotations

import io
import uuid

import httpx
import pytest
from pypdf import PdfWriter

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager

pytestmark = pytest.mark.integration

TEXT = "负责数据平台建设，支撑日活百万查询。\n\n主导核算链路迁移，缩短月结两天。"


@pytest.fixture
async def client(tmp_path):
    """临时 SQLite 加真实应用；每个用例独立数据库，客户端默认不带登录信息。"""
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'materials.db').as_posix()}")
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


async def create_mission(client, headers: dict[str, str]) -> str:
    """创建任务，材料记录随后都挂在这个任务下。"""
    response = await client.post(
        "/api/proofpilot/missions", json={"title": "材料上传", "role_id": "agent-app-dev"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def upload(client, headers: dict[str, str] | None, mission_id: str, name: str, content: bytes):
    """按路由的 multipart 约定上传一份材料；headers 为空表示未登录。"""
    return await client.post(
        f"/api/proofpilot/missions/{mission_id}/materials",
        files={"file": (name, content, "application/octet-stream")},
        headers=headers,
    )


def records(payload: dict, kind: str) -> list[dict]:
    return [record["data"] for record in payload["records"] if record["kind"] == kind]


async def test_uploaded_text_material_is_stored_as_unconfirmed_draft(client):
    headers = await register(client, "material-owner")
    mission_id = await create_mission(client, headers)

    response = await upload(client, headers, mission_id, "简历.txt", TEXT.encode("utf-8"))

    assert response.status_code == 200, response.text
    material = records(response.json(), "material")[0]
    assert material["text"] == TEXT
    assert material["confirmed"] is False
    assert material["parser"]["version"]
    assert material["segments"]
    assert records(response.json(), "claim") == []

    detail = await client.get(f"/api/proofpilot/missions/{mission_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    stored = records(detail.json(), "material")[0]
    assert stored["sha256"] == material["sha256"]
    assert stored["confirmed"] is False
    assert stored["segments"] == material["segments"]
    assert records(detail.json(), "claim") == []


async def test_confirming_material_preserves_original_source_after_repeated_edits(client):
    """真实 HTTP 确认和重新确认后，偏移仍定位原始解析，修订正文独立持久化。"""
    headers = await register(client, "material-editor")
    mission_id = await create_mission(client, headers)
    response = await upload(client, headers, mission_id, "简历.txt", TEXT.encode())
    record = next(row for row in response.json()["records"] if row["kind"] == "material")
    original = record["data"]
    for revised in ("负责平台建设并提供验证证据。", "负责迁移平台并完成独立验证。"):
        response = await client.post(
            f"/api/proofpilot/missions/{mission_id}/commands",
            json={
                "action": "confirm_material",
                "payload": {"record_id": record["id"], "text": revised},
                "request_id": uuid.uuid4().hex,
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        detail = await client.get(f"/api/proofpilot/missions/{mission_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        stored = records(detail.json(), "material")[0]
        assert stored["text"] == revised
        assert stored["confirmed"] is True
        assert stored["source_text"] == TEXT
        for key in ("segments", "sha256", "size_bytes", "parser"):
            assert stored[key] == original[key]
        assert [stored["source_text"][s["start"] : s["end"]] for s in stored["segments"]] == TEXT.split("\n\n")


async def test_rejected_upload_leaves_no_material_or_claim(client):
    headers = await register(client, "material-rejected")
    mission_id = await create_mission(client, headers)

    response = await upload(client, headers, mission_id, "简历.exe", b"MZ\x00binary")

    assert response.status_code == 422, response.text
    assert response.json()["detail"]
    detail = await client.get(f"/api/proofpilot/missions/{mission_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert records(detail.json(), "material") == []
    assert records(detail.json(), "claim") == []


async def test_rejected_encrypted_pdf_leaves_no_material_or_claim(client):
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret")
    buffer = io.BytesIO()
    writer.write(buffer)
    headers = await register(client, "material-encrypted")
    mission_id = await create_mission(client, headers)

    response = await upload(client, headers, mission_id, "简历.pdf", buffer.getvalue())

    assert response.status_code == 422, response.text
    detail = await client.get(f"/api/proofpilot/missions/{mission_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert records(detail.json(), "material") == []
    assert records(detail.json(), "claim") == []


async def test_another_user_cannot_upload_into_mission(client):
    owner = await register(client, "material-owner-2")
    other = await register(client, "material-other")
    mission_id = await create_mission(client, owner)

    response = await upload(client, other, mission_id, "简历.txt", TEXT.encode("utf-8"))

    assert response.status_code == 404, response.text
    detail = await client.get(f"/api/proofpilot/missions/{mission_id}", headers=owner)
    assert records(detail.json(), "material") == []


async def test_resume_parse_for_quickscan_requires_login(client):
    """体检用的简历解析接口会启动解析子进程，未登录请求必须在解析前被拒绝。"""
    headers = await register(client, "resume-parser")

    anonymous = await client.post("/api/studio/upload-resume", files={"file": ("简历.txt", TEXT.encode("utf-8"))})
    assert anonymous.status_code == 401

    accepted = await client.post(
        "/api/studio/upload-resume", files={"file": ("简历.txt", TEXT.encode("utf-8"))}, headers=headers
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["text"] == TEXT
    assert accepted.json()["extracted_claims"]

    rejected = await client.post(
        "/api/studio/upload-resume", files={"file": ("简历.exe", b"MZ\x00binary")}, headers=headers
    )
    assert rejected.status_code == 422
