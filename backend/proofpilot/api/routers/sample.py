"""回放页的HTTP入口。看录像不用登录，亲手再跑一遍也不用。"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from proofpilot.domain import sample_rerun

router = APIRouter(prefix="/sample", tags=["sample"])


class Rerun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: Literal["refused", "timeout", "recovers"] = "refused"


@router.post("/rerun")
async def rerun(body: Rerun):
    """把录像里核对过的那段函数真跑一遍。只能选情形，不收代码，也不用模型。"""
    return await sample_rerun.run(body.case)
