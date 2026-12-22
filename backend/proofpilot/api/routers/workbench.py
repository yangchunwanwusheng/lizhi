"""独立版实战工作台的认证 HTTP 入口。"""

import json
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.config import get_settings
from proofpilot.core.db import User, get_db
from proofpilot.core.errors import InvalidOperationError
from proofpilot.domain import workbench, workbench_proposals
from proofpilot.domain.workbench_tasks import TICKET_TASK

router = APIRouter(prefix="/workbench", tags=["实战工作台"])

Actor = Annotated[User, Depends(get_required_user)]
Database = Annotated[AsyncSession, Depends(get_db)]
Key = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-zA-Z0-9_.:-]+$")]
Mode = Literal["code", "vibe"]


class Registration(BaseModel):
    """接收公开挑战登记所需字段，锁定策略由服务端决定。"""

    mission_id: Key
    challenge_id: Key
    task_id: Key
    entry_source: Literal["home", "interview", "report"]
    mode: Mode
    mode_locked: bool = False
    parent_attempt_id: Key | None = None
    source_turn_id: Key | None = None
    source_report_id: Key | None = None
    source_feedback_id: Key | None = None


class DemoInterviewChallenge(BaseModel):
    """在显式启用的联调环境中向已有场次登记一道挑战。"""

    mission_id: Key
    interview_session_id: Key
    mode: Mode
    challenge_id: Key = Field(default_factory=lambda: uuid4().hex)
    task_id: Key = TICKET_TASK
    stage_id: Key = "workbench-demo"
    challenge_brief: str | None = Field(default=None, max_length=1000)


class Operation(BaseModel):
    """引用已登记挑战，只提交本次操作允许的模式。"""

    mission_id: Key
    challenge_id: Key
    mode: Mode | None = None


class CodeOperation(Operation):
    """携带编辑器中的 Python 源码。"""

    source: str = Field(max_length=12000)


class CustomCase(BaseModel):
    """可选期望值的自定义位置参数样例。"""

    name: str = Field(default="自定义样例", min_length=1, max_length=60)
    input: list[Any]
    expected: Any = None


class Run(CodeOperation):
    """运行官方测试或本次提交的自定义样例。"""

    custom_cases: list[CustomCase] | None = Field(default=None, min_length=1, max_length=5)

    @field_validator("custom_cases", mode="before")
    @classmethod
    def limit_custom_cases(cls, cases: Any) -> Any:
        """限制有效 JSON 数据的序列化体积。"""
        if cases is None:
            return None
        try:
            packed = json.dumps(
                cases,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (ValueError, RecursionError) as exc:
            raise InvalidOperationError("自定义样例须包含有效 JSON 值") from exc
        if len(packed) > 8192:
            raise InvalidOperationError("自定义样例总大小不能超过 8192 字节")
        return cases


class Submit(CodeOperation):
    """正式提交采用有序的提案采纳记录。"""

    request_id: Key
    accepted_proposal_ids: list[Key] = Field(default_factory=list, max_length=32)


class Skip(Operation):
    """终结挑战并允许附上简短原因。"""

    request_id: Key
    reason: str | None = Field(default=None, max_length=500)


class Exchange(BaseModel):
    """本次挑战的有限编码协作历史。"""

    instruction: str = Field(max_length=1500)
    summary: str = Field(max_length=1000)


class DebugSummary(BaseModel):
    """仅回喂候选人可见的调试摘要。"""

    feedback: str = Field(max_length=300)
    diagnostic: str | None = Field(default=None, max_length=120)
    failed_public_tests: list[Annotated[str, Field(max_length=120)]] = Field(default_factory=list, max_length=12)


class Propose(CodeOperation):
    """请求一次可回放的编码提案或纯文字建议。"""

    request_id: Key
    instruction: str = Field(min_length=1, max_length=1500)
    intent: Literal["code", "advice"] = "code"
    history: list[Exchange] = Field(default_factory=list, max_length=12)
    allow_offline_demo: bool = False
    last_run_result: DebugSummary | None = None

    @field_validator("instruction")
    @classmethod
    def reject_blank_instruction(cls, value: str) -> str:
        """拒绝仅含空白字符的提示。"""
        if not value.strip():
            raise ValueError("请填写改动需求")
        return value


class SubmissionFilters(BaseModel):
    """限制查找历史结果时可使用的索引字段。"""

    status: Literal["submitted", "skipped"] | None = None
    entry_source: Literal["home", "interview", "report"] | None = None

    challenge_id: Key | None = None
    interview_session_id: Key | None = None
    parent_attempt_id: Key | None = None
    source_report_id: Key | None = None
    source_feedback_id: Key | None = None
    source_turn_id: Key | None = None
    task_id: Key | None = None


@router.get("/library")
async def library(user: Actor,db: Database):
    return await workbench.library(db,user.id)


@router.get("/tasks")
async def list_tasks(_user: Actor):
    """显示候选人可选普通题。"""
    return {"tasks": workbench.tasks()}


@router.post("/challenges")
async def register(body: Registration, user: Actor, db: Database):
    """登记自主或反馈复练挑战。"""
    return await workbench.register(db, user.id, body.mission_id, body.model_dump(exclude={"mission_id"}))


def require_workbench_demo():
    """关闭时在认证与入参处理之前隐藏联调入口。"""
    if not get_settings().workbench_demo_enabled:
        raise HTTPException(status_code=404, detail="接口不存在")


@router.post("/demo/interview-challenge", dependencies=[Depends(require_workbench_demo)])
async def issue_demo_interview_challenge(body: DemoInterviewChallenge, user: Actor, db: Database):
    """通过面试登记服务保存并返回锁定挑战。"""
    return await workbench.register_interview_challenge(db, user_id=user.id, **body.model_dump())


@router.get("/challenges")
async def list_challenges(mission_id: Key, user: Actor, db: Database, interview_session_id: Key | None = None):
    """恢复未完成的自主练习，或恢复指定场次的挑战卡。"""
    await workbench_proposals.recover_expired(db, user.id, mission_id)
    return {"challenges": await workbench.list_challenges(db, user.id, mission_id, interview_session_id)}


@router.get("/challenges/{challenge_id}")
async def get_challenge(challenge_id: Key, mission_id: Key, user: Actor, db: Database):
    """回查挑战和最新结果。"""
    await workbench_proposals.recover_expired(db, user.id, mission_id)
    return await workbench.challenge(db, user.id, mission_id, challenge_id)


@router.post("/run")
async def run(body: Run, user: Actor, db: Database):
    """运行候选人可见的调试结果。"""
    cases = None
    if body.custom_cases is not None:
        cases = [
            {
                "name": case.name,
                "input": case.input,
                **({"expected": case.expected} if "expected" in case.model_fields_set else {}),
            }
            for case in body.custom_cases
        ]
    result = await workbench.run(db, user.id, custom_cases=cases, **body.model_dump(exclude={"custom_cases"}))
    if cases is not None:
        # 原生 JSON 直接编码，避免框架对深层列表进行第二次递归转换。
        try:
            return JSONResponse(result)
        except (RecursionError, ValueError):
            return JSONResponse(workbench.custom_output_failure(result))
    return result


@router.post("/vibe/propose")
async def propose(body: Propose, user: Actor, db: Database):
    """按请求键生成、回查或重放编码提案。"""
    payload = body.model_dump(exclude={"mode", "last_run_result"})
    payload["last_run_result"] = body.last_run_result.model_dump(exclude_none=True) if body.last_run_result else None
    result = await workbench_proposals.propose(db, user.id, **payload)
    if result["status"] == "vibe_prompt_limit":
        return JSONResponse(status_code=429, content={**result, "code": result["status"]})
    # 旧回执不存额度快照，回查时也展示最新余量。
    return {**result, "vibe_quota": await workbench.vibe_quota(db, body.mission_id, body.challenge_id)}


@router.post("/submit")
async def submit(body: Submit, user: Actor, db: Database):
    """用最终源码判分并保存回场结果。"""
    return await workbench.finish(db, user.id, **body.model_dump())


@router.post("/skip")
async def skip(body: Skip, user: Actor, db: Database):
    """按挑战保存跳过终态。"""
    return await workbench.finish(db, user.id, **body.model_dump())


@router.get("/submissions")
async def list_submissions(
    mission_id: Key, user: Actor, db: Database, filters: Annotated[SubmissionFilters, Depends()]
):
    """恢复历史实战、回场和复练结果。"""
    return {"submissions": await workbench.list_submissions(db, user.id, mission_id, **filters.model_dump())}


@router.get("/submissions/{record_id}")
async def get_submission(record_id: Key, mission_id: Key, user: Actor, db: Database):
    """读取指定实战结果。"""
    return await workbench.submission(db, user.id, mission_id, record_id)
