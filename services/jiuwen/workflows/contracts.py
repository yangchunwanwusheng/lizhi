"""PP-B02 执行链契约：请求输入与结构化输出模型。

向后兼容约束：question/assessment 的请求字段与输出字段必须保持与 PP-B01 时期
一致（后端 jobs.py 直接透传本服务响应）；新增字段一律可选并提供默认值。
授权与结构校验由图内 validate 节点承担（workflows/graphs.py），本模块只做序列化。
"""

import os
import time
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictBool, StringConstraints, field_validator

PROMPT_VERSION = "b02-34"
SCHEMA_VERSION = "b02-6"
ENGINE_NAME = "openjiuwen"
Uncertainty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class EvidenceInput(BaseModel):
    """单条授权证据；excerpt 来自后端授权快照，不可信内容不进入指令。

    path 上限与后端快照的仓库相对路径兼容（Record.id 为 uuid4 hex=32 字符）。
    """

    id: str = Field(min_length=1, max_length=64)
    path: str = Field(min_length=1, max_length=500)
    excerpt: str = Field(max_length=3000)
    source_type: Literal["self_declared", "repository", "unknown", "question_rubric", "workbench_run"] = "unknown"
    repository_role: Literal["user_project", "reference_project"] | None = None


class Budget(BaseModel):
    """单次执行预算；上限防止模型经多次工具调用绕过约束。"""

    max_tool_calls: int = Field(default=8, ge=1, le=16)
    total_timeout_s: int = Field(default=150, ge=10, le=300)


class CandidateAction(BaseModel):
    """策略侧提供的候选行动；本服务只提案，不执行。"""

    action: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=1000)
    track: str = Field(default="", max_length=64)
    eligible: StrictBool = False
    estimated_cost: dict[str, int | None] = Field(default_factory=dict)


class Request(BaseModel):
    """openJiuwen 服务请求。mission/session/revision/trace_id 由 D03 起由后端填充。"""

    request_id: str = Field(default="", max_length=64)
    purpose: Literal["question", "assessment", "interview_turn", "action"] = "question"
    mode: Literal["interview", "training"] = "interview"
    answer: str = Field(default="", max_length=10000)
    question: str = Field(default="", max_length=1500)
    claim: str = Field(max_length=5000)
    evidence: list[EvidenceInput] = Field(min_length=1, max_length=8)
    history: list[str] = Field(default_factory=list, max_length=12)
    prior_verdict: Literal["supported", "contradicted", "insufficient"] | None = None
    prior_snapshot: str = Field(default="", max_length=160)
    run_snapshot: str = Field(default="", max_length=160)
    mission_id: str = Field(default="", max_length=64)
    session_id: str = Field(default="", max_length=64)
    revision: str = Field(default="", max_length=64)
    trace_id: str = Field(default="", max_length=64)
    budget: Budget = Field(default_factory=Budget)
    candidates: list[CandidateAction] = Field(default_factory=list, max_length=8)


class Question(BaseModel):
    """提问输出；引用必须是检索子任务实际读取过的授权证据。"""

    question: str = Field(min_length=5, max_length=1500)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)
    uncertainty: Uncertainty


class Assessment(BaseModel):
    """评估输出；仅输出可追溯的模型判断，不生成能力总分。"""

    summary: str = Field(min_length=5, max_length=2000)
    verdict: Literal["supported", "contradicted", "insufficient"]
    evidence_ids: list[str] = Field(min_length=1, max_length=8)
    strengths: list[str] = Field(max_length=10)
    gaps: list[str] = Field(max_length=10)
    next_step: str = Field(max_length=1000)
    uncertainty: Uncertainty

    @field_validator("next_step")
    @classmethod
    def validate_next_step(cls, value: str) -> str:
        """允许明确空建议；非空建议仍须是有内容的完整文本。"""
        if value and (not value.strip() or len(value) < 5):
            raise ValueError("next_step 必须为空字符串或至少五字符的有效建议")
        return value


class TurnDecision(BaseModel):
    retained_quote: str = Field(max_length=2000, description="候选人仍坚持的技术原话；撤回或无技术断言时留空")
    next_action: Literal["wait", "clarify", "challenge", "advance"]
    previous_change: Literal["none", "retract", "confirm", "unresolved"]
    change_reason: str = Field(max_length=1000, description="对照原判、版本和实战观察给出理由")


class InterviewTurn(Assessment, TurnDecision):
    """在同一次生成中记录动作与回场复核。"""


class SpokenClaim(BaseModel):
    retained_quote: str = Field(max_length=2000, description="当前仍主张的那一句，忽略紧随其后的反问、否认和他人引文")


class InterviewOpening(Assessment):
    retained_quote: str = SpokenClaim.model_fields["retained_quote"]
    readiness: Literal["speaking", "oral_only", "practice_permitted", "unspecified"]
    feasible_outputs: list[str] = Field(max_length=2, description="只列当前入口与给定输入仍可能产生的不同可观察结果，结果唯一列一项，没有具体预测则留空")
    evidence_state: Literal["target_unclear", "resolved", "runnable_gap", "needs_explanation"]
    change_reason: str = Field(max_length=1000)


class SpokenOpening(InterviewOpening, SpokenClaim):
    """Extract the final spoken referent before drafting a follow-up."""
    model_config = {"title": "InterviewOpening"}


class InterviewObservation(Assessment):
    retained_quote: str = Field(max_length=2000)
    next_action: Literal["wait", "clarify", "challenge", "advance"]
    change_reason: str = Field(max_length=1000, description="写旧主张的条件、候选人预期与回执实得结果；此字段先于比较")
    prior_claim_test: Literal["no_receipt", "supports_claim", "refutes_claim", "inconclusive"] = Field(description="比较候选人的预期与实得，不比较面试官的原判：符合为supports_claim，不符为refutes_claim，无法区分为inconclusive")


class ActionProposal(BaseModel):
    """下一行动提案；无证据或无候选时必须显式给 stop 并说明理由。"""

    action: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=5, max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=8)
    uncertainty: Uncertainty = "需要更多材料才能给出确定建议"


def workflow_inputs(request: Request) -> dict[str, Any]:
    """请求序列化为图输入（扁平 state 键）；校验在图内 validate 节点执行。"""

    return {
        "request_id": request.request_id,
        "purpose": request.purpose,
        "mode": request.mode,
        "claim": request.claim,
        "answer": request.answer,
        "question": request.question,
        "evidence": [item.model_dump() for item in request.evidence],
        "history": request.history,
        "prior_verdict": request.prior_verdict or "",
        "prior_snapshot": request.prior_snapshot,
        "run_snapshot": request.run_snapshot,
        "candidates": [item.model_dump() for item in request.candidates],
        "max_tool_calls": request.budget.max_tool_calls,
    }


def response_envelope(request: Request, started_at: float) -> dict[str, Any]:
    """输出信封：版本与用量可观测字段；status 沿用历史枚举。"""

    return {
        "engine": ENGINE_NAME,
        "sdk_version": _sdk_version(),
        "model": os.getenv("MODEL", "test"),
        "status": "generated_unverified",
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "trace_id": request.trace_id,
        "request_id": request.request_id,
        "usage": {"elapsed_ms": int((time.monotonic() - started_at) * 1000)},
    }


def _sdk_version() -> str:
    """SDK 导入伴随大量日志注册，延迟到响应装配时执行并静默。"""

    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        from openjiuwen import __version__

        return __version__
