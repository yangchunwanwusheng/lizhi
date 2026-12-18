"""面试前准备接口：带类别的材料上传、项目仓库登记、确认与交接包读取。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.core.errors import InvalidInputError
from proofpilot.domain import preparation, service
from proofpilot.domain.material_adapters import MAX_BYTES

router = APIRouter(prefix="/preparation", tags=["ProofPilot 面试前准备"])

# 单个文件上限跟随 MAX_BYTES，再留 1 MB 给 multipart 表单开销。请求体超过上限时，在读登录信息之前就会被拒绝，
# 未登录的超大请求不会被整个读完；这个限制只作用于本路由，不影响其他接口。
UPLOAD_BODY_LIMIT = MAX_BYTES + 1024 * 1024


class RepoInput(BaseModel):
    """项目材料登记公开仓库地址的请求；地址在领域层再做格式校验。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(min_length=8, max_length=64)
    url: str = Field(min_length=1, max_length=300)


class RequestInput(BaseModel):
    """只带幂等请求号的请求。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(min_length=8, max_length=64)


@router.get("/{mission_id}")
async def get_preparation(mission_id: str, user: User = Depends(get_required_user), db=Depends(get_db)):
    return await preparation.pack(db, await service.owned(db, mission_id, user.id))


@router.post("/{mission_id}/materials", max_body_size=UPLOAD_BODY_LIMIT)
async def upload_material(
    mission_id: str,
    file: UploadFile,
    category: str = Query(...),
    request_id: str = Query(..., min_length=8, max_length=64),
    user: User = Depends(get_required_user),
    db=Depends(get_db),
):
    """先核对任务归属，再读取和解析文件；未登录或他人的任务在读取文件前就被拒绝。"""
    await service.owned(db, mission_id, user.id)
    if category not in preparation.MATERIAL_CATEGORIES:
        raise InvalidInputError("材料类别无效")
    return await preparation.add_material(
        db, mission_id, user.id, file.filename or "", await file.read(MAX_BYTES + 1), category, request_id
    )


@router.post("/{mission_id}/materials/{record_id}/repo")
async def set_material_repo(
    mission_id: str, record_id: str, body: RepoInput, user: User = Depends(get_required_user), db=Depends(get_db)
):
    return await preparation.set_material_repo(db, mission_id, user.id, record_id, body.url, body.request_id)


@router.post("/{mission_id}/confirm")
async def confirm_preparation(
    mission_id: str, body: RequestInput, user: User = Depends(get_required_user), db=Depends(get_db)
):
    return await preparation.confirm_preparation(db, mission_id, user.id, body.request_id)
