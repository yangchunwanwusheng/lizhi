"""ProofPilot 核心业务路由。"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import get_db
from proofpilot.core.errors import InvalidInputError
from proofpilot.domain import roles, service
from proofpilot.domain.challenges import catalog
from proofpilot.domain.material_adapters import MAX_BYTES_MB, MaterialParseError
from proofpilot.domain.materials import MAX_BYTES, parse_material

router = APIRouter(prefix="/proofpilot", tags=["ProofPilot"])


class MissionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=120)
    role: str | None = Field(default=None, max_length=40)
    role_id: str | None = Field(default=None, max_length=48)
    jd: str = Field(default="", max_length=20000)
    interview_date: str = ""
    daily_minutes: int = Field(default=30, ge=5, le=240)
    mode: Literal["training", "practice"] = "training"
    experience: str = Field(default="", max_length=60000)

    @field_validator("interview_date")
    @classmethod
    def valid_date(cls, value: str) -> str:
        if value:
            date.fromisoformat(value)
        return value


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=8, max_length=64)
    action: str = Field(max_length=40)
    payload: dict = Field(default_factory=dict)


@router.get("/roles")
async def role_catalog(user=Depends(get_required_user)):
    return roles.public_catalog()


@router.get("/missions")
async def list_missions(user=Depends(get_required_user), db=Depends(get_db)):
    return await service.list_missions(db, user.id)


@router.post("/missions", status_code=201)
async def create_mission(values: MissionInput, user=Depends(get_required_user), db=Depends(get_db)):
    return await service.create(db, user.id, values.model_dump())


@router.get("/missions/{mission_id}")
async def mission_detail(mission_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    return await service.detail(db, await service.owned(db, mission_id, user.id))


@router.put("/missions/{mission_id}")
async def update_mission(mission_id: str, values: MissionInput, user=Depends(get_required_user), db=Depends(get_db)):
    return await service.update(db, mission_id, user.id, values.model_dump(exclude={"experience"}))


@router.delete("/missions/{mission_id}", status_code=204)
async def delete_mission(mission_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    pending = await service.remove(db, mission_id, user.id)
    return Response(status_code=204, headers={"X-Memory-Cleanup-Pending": str(pending)})


@router.post("/missions/{mission_id}/commands")
async def run_command(mission_id: str, command: Command, request: Request, user=Depends(get_required_user), db=Depends(get_db)):
    result = await service.command(db, mission_id, user.id, command.action, command.payload, command.request_id)
    if command.action == "delete_record":
        for item in result.get("invalidated", []):
            request.app.state.prepared_answers.withdraw(user.id, item["mission"], item["sessions"])
    return result


@router.post("/missions/{mission_id}/materials")
async def upload_material(mission_id: str, file: UploadFile, user=Depends(get_required_user), db=Depends(get_db)):
    await service.owned(db, mission_id, user.id)
    name = file.filename or ""
    try:
        content = await file.read(MAX_BYTES + 1)
        if not content or len(content) > MAX_BYTES:
            raise MaterialParseError("size", f"请选择不超过 {MAX_BYTES_MB} MB 的非空文件", retryable=True)
        parsed = await asyncio.to_thread(parse_material, name, content)
    except MaterialParseError as exc:
        await service.save_material_failure(db, mission_id, user.id, name, exc)
        raise InvalidInputError(exc.message, code=exc.code) from None
    return await service.save_material(db, mission_id, user.id, parsed)


@router.post("/missions/{mission_id}/jobs/{job_id}/cancel")
async def cancel_job(mission_id: str, job_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    return await service.cancel(db, mission_id, user.id, job_id)


@router.get("/challenges")
async def challenges(user=Depends(get_required_user)):
    return catalog()


@router.get("/missions/{mission_id}/questions/{question_id}/learning-card")
async def learning_card(mission_id: str, question_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    """读取任务中已回答基础题关联的学习卡。"""
    return await service.learning_card(db, mission_id, user.id, question_id)


@router.get("/missions/{mission_id}/report")
async def report(mission_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    return await service.report(db, mission_id, user.id)
