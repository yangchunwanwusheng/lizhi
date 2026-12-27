"""独立 openJiuwen HTTP 入口，仅在内部网络接受带服务凭据的调用。

Runner 在 lifespan 中随服务启停；失败状态区分模型超时、繁忙、连接和结果拒绝。
"""

import asyncio
import hmac
import logging
import os
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from openai import APIConnectionError, APIStatusError, APITimeoutError
from pydantic import BaseModel, ConfigDict, Field

# Docker 的代理覆盖可能使用空字符串；SDK 不接受空代理 URL。
for proxy_name in (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
):
    if not os.environ.get(proxy_name):
        os.environ.pop(proxy_name, None)

from openjiuwen.core.common.exception.codes import StatusCode
from openjiuwen.core.runner.callback import LLMCallEvents, get_callback_framework

import coach.entry
import streams
from agents import premise, prep, probe, spot
from agents.retrieval import RetrievalBudgetExceeded, RetrievalViolationError
from workflows.contracts import Request, generation_model
from workflows.runtime import WorkflowRejectionError, WorkflowRuntime
from workflows.usage import ModelUsage, current_usage, model_input, model_output

runtime = WorkflowRuntime()
logger = logging.getLogger("proofpilot.jiuwen.http")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await runtime.start()
    callbacks = get_callback_framework()
    await callbacks.register(LLMCallEvents.LLM_INPUT, model_input)
    await callbacks.register(LLMCallEvents.LLM_OUTPUT, model_output)
    await callbacks.register(LLMCallEvents.LLM_CALL_ERROR, model_output)
    try:
        yield
    finally:
        await callbacks.unregister(LLMCallEvents.LLM_INPUT, model_input)
        await callbacks.unregister(LLMCallEvents.LLM_OUTPUT, model_output)
        await callbacks.unregister(LLMCallEvents.LLM_CALL_ERROR, model_output)
        await runtime.stop()


app = FastAPI(
    title="ProofPilot openJiuwen", docs_url=None, redoc_url=None, lifespan=lifespan
)
running: dict[str, tuple[asyncio.Task, ModelUsage]] = {}
capacity = asyncio.Semaphore(2)
# 逐题讲评与面试同场结束时并发。独立限制报告任务，避免占满实时通话的位置。
review_capacity = asyncio.Semaphore(2)
review_admission = asyncio.Semaphore(6)
# 逐题讲评一问一个请求、整场同时发出，单独排队，不和同场的教练总评抢位置。
feedback_capacity = asyncio.Semaphore(8)
feedback_admission = asyncio.Semaphore(32)
REVIEW_PURPOSES = {"session_feedback", "episode_review", "session_notes", "practice_compare"}


async def _execute_review(request):
    """排队与执行共用调用者时限。排队时取消不会进入模型。"""
    async with feedback_capacity if request.purpose == "session_feedback" else review_capacity:
        return await runtime.execute(request)


def authenticate(authorization: str):
    """内部服务认证不接受空配置。"""

    token = os.environ.get("JIUWEN_SERVICE_TOKEN", "")
    if len(token) < 32 or not hmac.compare_digest(authorization, f"Bearer {token}"):
        raise HTTPException(401, "Unauthorized")


streams.mount(app, runtime, authenticate)


class ObservationReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt_id: str = Field(pattern=r"^example-[0-9a-f]{32}$")
    prior_snapshot: Literal["shipping-v1", "stock-v1", "shipping-v2", "stock-v2"]
    run_snapshot: Literal["shipping-v1", "stock-v1", "shipping-v2", "stock-v2"]
    predicted: Literal["pass", "fail", "unknown"]
    observed: Literal["pass", "fail", "unknown"]


demo_capacity = asyncio.Semaphore(2)


@app.post("/observation-review")
async def review_observation(body: ObservationReview, authorization: str = Header("")):
    """只接受内部选例服务的二元判断。不能传入程序、提示词或个人资料。"""
    authenticate(authorization)
    if demo_capacity.locked():
        raise HTTPException(429, "Review busy")
    async with demo_capacity:
        return await runtime.review_observation({
            "checked": {"ok": True, "payload": {"evidence_ids": [body.receipt_id]}},
            "receipt_ids": [body.receipt_id],
            "comparison": body.model_dump(include={"receipt_id", "predicted", "observed"}),
            "prior_verdict": "supported",
            "prior_snapshot": body.prior_snapshot,
            "run_snapshot": body.run_snapshot,
        })


@app.get("/health")
async def health():
    """只报告服务可用，不声称模型供应商可用。"""

    return {"status": "ready", "engine": "openjiuwen"}


class ProbeCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: str = Field(min_length=1, max_length=1200)
    facts: str = Field(min_length=1, max_length=4000)
    answer: str = Field(min_length=1, max_length=4000)
    short: bool = False
    careful: bool = False


@app.post("/probe-check")
async def probe_check(body: ProbeCheck, authorization: str = Header("")):
    """面试里判断一句回答。careful给复盘用，多等一会儿。失败时调用方按没说清处理，不回传正文。"""
    authenticate(authorization)
    try:
        return await asyncio.wait_for(probe.judge(**body.model_dump()), 40 if body.careful else 12)
    except Exception as exc:  # noqa: BLE001 只记类型
        logger.warning("probe check failed: %s", type(exc).__name__)
        raise HTTPException(502, "这次没有判断出来") from None


class PremiseCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    material: str = Field(default="", max_length=4000)
    talk: str = Field(min_length=1, max_length=8000)
    speech: str = Field(min_length=1, max_length=1200)
    lines: list[str] = Field(min_length=1, max_length=4)


@app.post("/premise-check")
async def premise_check(body: PremiseCheck, authorization: str = Header("")):
    """面试官开口之前核一遍默认的前提。他在等着听，超过两秒半就算了，由调用方照原来的说。"""
    authenticate(authorization)
    try:
        return await asyncio.wait_for(premise.check(**body.model_dump()), 2.5)
    except Exception as exc:  # noqa: BLE001 只记类型
        logger.warning("premise check failed: %s", type(exc).__name__)
        raise HTTPException(502, "这次没有核成") from None


class LiveClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1200)
    answer: str = Field(min_length=1, max_length=4000)
    code: str = Field(min_length=1, max_length=6000)
    changed: str = Field(default="", max_length=3000)


@app.post("/live-claim")
async def live_claim(body: LiveClaim, authorization: str = Header("")):
    """面试里旁听一答，挑出一句能真跑来核对的话。没有就返回空串，失败时调用方当没听到。"""
    authenticate(authorization)
    try:
        return await asyncio.wait_for(spot.listen(**body.model_dump()), 18)
    except Exception as exc:  # noqa: BLE001 只记类型
        logger.warning("live claim failed: %s", type(exc).__name__)
        raise HTTPException(502, "这次没有听出来") from None


class LiveWhich(BaseModel):
    question: str = Field(max_length=1200)
    answer: str = Field(min_length=1, max_length=4000)
    functions: list[str] = Field(min_length=1, max_length=8)


@app.post("/live-which")
async def live_which(body: LiveWhich, authorization: str = Header("")):
    """他问自己说得对不对，又没点名是哪个函数。认不出来返回0，失败时调用方当没认出来。"""
    authenticate(authorization)
    try:
        return await asyncio.wait_for(spot.which(**body.model_dump()), 7)
    except Exception as exc:  # noqa: BLE001 只记类型
        logger.warning("live which failed: %s", type(exc).__name__)
        raise HTTPException(502, "这次没有认出来") from None


class LiveWords(BaseModel):
    claim: str = Field(min_length=1, max_length=300)
    head: str = Field(max_length=1600)
    conditions: list[str] = Field(max_length=20)
    observed: str = Field(min_length=1, max_length=3000)
    quote: str = Field(default="", max_length=300)
    question: str = Field(default="", max_length=600)
    code: str = Field(default="", max_length=8000)


@app.post("/live-words")
async def live_words(body: LiveWords, authorization: str = Header("")):
    """跑出来的和他说的不一样时，先看是不是抠字眼，再把情形和结果说成当面能听懂的话。写走了样返回空串，调用方照旧念执行记录。"""
    authenticate(authorization)
    try:
        return await asyncio.wait_for(spot.tell(**body.model_dump()), 75)
    except Exception as exc:  # noqa: BLE001 只记类型
        logger.warning("live words failed: %s", type(exc).__name__)
        raise HTTPException(502, "这次没有写出来") from None


class PrepMaterial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^m\d{1,2}$")
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=4000)


class PrepStage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=40)
    minutes: int = Field(ge=1, le=300)
    use: list[str] = Field(min_length=1, max_length=40)
    fixed: bool = False
    hint: str = Field(default="", max_length=300)


class PrepAgain(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: str = Field(max_length=32)
    question: str = Field(max_length=200)
    why: str = Field(max_length=200)


class PrepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    materials: list[PrepMaterial] = Field(min_length=1, max_length=40)
    stages: list[PrepStage] = Field(min_length=1, max_length=12)
    again: list[PrepAgain] = Field(default_factory=list, max_length=12)


@app.post("/prep-notes")
async def prep_notes(body: PrepRequest, authorization: str = Header("")):
    """开场后备一次课。只产草稿，由调用方逐条核对；失败时调用方照旧用原来的题面。"""
    authenticate(authorization)
    try:
        return await asyncio.wait_for(prep.write(**body.model_dump()), 55)
    except Exception as exc:  # noqa: BLE001 只记类型
        logger.warning("prep notes failed: %s", type(exc).__name__)
        raise HTTPException(502, "这次没有备好课") from None


def _model_failure(exc: Exception, request: Request) -> HTTPException:
    """沿 SDK 异常链区分失败，只记录类型和状态码。"""

    chain = []
    connecting = refused = False
    status = 500
    cause = exc
    while cause is not None:
        connecting |= isinstance(cause, (httpx.ConnectError, httpx.ConnectTimeout))
        provider_status = (
            cause.status_code if isinstance(cause, APIStatusError) else None
        )
        sdk_status = getattr(cause, "status", None)
        if isinstance(cause, WorkflowRejectionError):
            diagnostic = cause.reason
            refused |= cause.reason in {"action_not_allowed", "action_basis_mismatch"}
        else:
            diagnostic = (
                sdk_status.name
                if isinstance(sdk_status, StatusCode)
                else provider_status
            )
        chain.append((type(cause).__name__, diagnostic))
        if (
            isinstance(cause, (TimeoutError, APITimeoutError))
            or sdk_status is StatusCode.WORKFLOW_EXECUTION_TIMEOUT
        ):
            status = 504
        elif provider_status == 429:
            status = 429
        elif isinstance(cause, (APIConnectionError, APIStatusError)) and status == 500:
            status = 503
        elif status == 500 and (
            isinstance(
                cause,
                (
                    WorkflowRejectionError,
                    RetrievalBudgetExceeded,
                    RetrievalViolationError,
                ),
            )
            or sdk_status is StatusCode.SCHEMA_VALIDATE_INVALID
            or (
                sdk_status is StatusCode.COMPONENT_LLM_EXECUTION_PROCESS_ERROR
                and getattr(cause.__cause__, "status", None)
                is StatusCode.COMPONENT_LLM_CONFIG_INVALID
            )
        ):
            status = 502
        cause = cause.__cause__
    logger.warning(
        "proofpilot workflow failed: request_id=%r purpose=%s status=%d causes=%s",
        request.request_id,
        request.purpose,
        status,
        chain,
    )
    return HTTPException(
        status,
        {
            429: "模型服务繁忙",
            502: "模型结果未通过证据或格式校验",
            503: "模型服务暂不可用",
            504: "模型服务响应超时",
            500: "面试作业执行失败",
        }[status],
        headers={"X-Workflow-Failure": "connect"} if connecting and status in {503, 504}
        else {"X-Workflow-Failure": "action"} if refused and status == 502 else None,
    )


@app.post("/interview")
async def generate(request: Request, authorization: str = Header(default="")):
    """凭据校验后经 Workflow 编排执行有界证据检索与结构化生成。"""

    authenticate(authorization)
    if not request.request_id or request.request_id in running:
        raise HTTPException(409, "Invalid or active request")
    review = request.purpose in REVIEW_PURPOSES
    admission = (feedback_admission if request.purpose == "session_feedback"
                 else review_admission if review else capacity)
    if admission.locked():
        raise HTTPException(429, "复盘队列已满，请稍后再试" if review else "面试官正在处理其他任务，请稍后再试")
    meter = ModelUsage(model=generation_model(request))
    token = current_usage.set(meter)
    try:
        async with admission:
            task = asyncio.create_task(_execute_review(request) if review else _execute(request))
            running[request.request_id] = task, meter
            result = await asyncio.wait_for(task, timeout=request.budget.total_timeout_s)
            result["usage"].update(meter.snapshot())
            return result
    except asyncio.CancelledError:
        return JSONResponse(
            status_code=409,
            content={"detail": "本次提问已停止", **_usage_receipt(meter)},
        )
    except Exception as exc:  # noqa: BLE001 HTTP 边界不回传供应商正文或堆栈
        failure = _model_failure(exc, request)
        if meter.calls:
            return JSONResponse(
                status_code=failure.status_code,
                content={"detail": failure.detail, **_usage_receipt(meter)},
                headers=failure.headers,
            )
        raise failure from None
    finally:
        current_usage.reset(token)
        running.pop(request.request_id, None)


async def _execute(request: Request) -> dict:
    """面试官这一句没按约定的格式说出来，就在原来的时限里请它再说一遍，不让候选人把话重发一次。"""
    try:
        return await runtime.execute(request)
    except Exception as exc:  # 只重试格式问题，其余照原样抛出
        if request.purpose != "live_turn" or not _misshapen(exc):
            raise
        logger.warning("live turn misshapen, asking once more: request_id=%r", request.request_id)
        return await runtime.execute(request)


def _misshapen(exc) -> bool:
    """模型答了，但缺字段、超长或者不是约定的结构。"""
    while exc is not None:
        if isinstance(exc, WorkflowRejectionError) and exc.reason == "output_schema_invalid":
            return True
        if getattr(exc, "status", None) in {StatusCode.SCHEMA_VALIDATE_INVALID, StatusCode.COMPONENT_LLM_CONFIG_INVALID}:
            return True
        exc = exc.__cause__
    return False


def _usage_receipt(meter: ModelUsage) -> dict:
    """调用已发起时保留回执，缺失 token 的回执保持未知。"""
    if not meter.calls:
        return {}
    return {"usage": meter.snapshot(), "model": meter.model or os.getenv("MODEL", "")}


@app.delete("/requests/{request_id}")
async def cancel(request_id: str, authorization: str = Header(default="")):
    """取消本服务的执行；不承诺供应商撤销已接收请求的费用。"""

    authenticate(authorization)
    active = running.get(request_id)
    if active:
        task, meter = active
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return {"stopped": True, **_usage_receipt(meter)}
    return {"stopped": True}


coach.entry.mount(app, runtime, authenticate, _model_failure)
