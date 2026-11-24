"""复用 Yuxi 持久 worker 和租约，外部调用不持有任务行锁。"""

import asyncio
import logging
import os
import time
from contextlib import suppress

import httpx
from sqlalchemy import select

from proofpilot.domain import budget as budget_ledger
from proofpilot.domain import sources
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.contracts import attempt_outcome, disputed_question_ids, validate_result
from proofpilot.domain.errors import (
    CODE_ACTION_FAILED,
    CODE_JOB_CANCELLED,
    CODE_MODEL_BUSY,
    CODE_MODEL_INVALID_RESULT,
    CODE_MODEL_TIMEOUT,
    CODE_MODEL_UNAVAILABLE,
    CODE_SANDBOX_UNAVAILABLE,
)
from proofpilot.domain.evidence import snapshot
from proofpilot.domain.model_context import build_context, citations_verdict
from proofpilot.domain.projections import record_dict
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.repository import records_for
from proofpilot.domain.repository_adapters import ActionFailureError, parse_controlled_job_error
from proofpilot.core.errors import ResourceNotFoundError, StateConflictError

_logger = logging.getLogger(__name__)


async def run_action(ctx):
    """先读取授权快照，完成外部操作后由上游终态事务提交结果。"""
    async with _pg_manager().get_async_session_context() as db:
        mission = await db.scalar(select(Mission).where(Mission.id == ctx.payload["mission_id"], Mission.user_id == ctx.payload["user_id"]))
        if mission is None:
            raise ValueError("任务已删除")
        records = await records_for(db, mission.id)
        action = next((r for r in records if r.kind == "action" and r.data.get("job_id") == ctx.job_id), None)
        if action is None:
            raise ValueError("操作授权已撤销")
        if mission.material_revision != ctx.payload["material_revision"]:
            raise ValueError("材料已变更，请重新发起操作")
        action_input = action.data["input"]
        action_name = ctx.payload["action"]
        if action_name == "repository":
            url = action_input.get("url", "")
        target = next((r for r in records if r.id == action_input.get("target_id")), None)
        purpose = "assessment" if action_name == "assess" else "question"
        context = (
            build_context(records, action=action_name, target_id=action_input.get("target_id"), mode=ctx.payload["mode"])
            if action_name in {"interview", "assess"}
            else None
        )
    await ctx.raise_if_cancelled()
    if ctx.payload["action"] == "execute":
        await ctx.set_progress(30, "正在无网络的隔离环境运行测试")
        task = TASKS[action_input["task_id"]]
        submission = {key: action_input[key] for key in ("task_id", "source")}
        submission["grade_version"] = action_input["issued_grade_version"] if task.get("requires_issue") else task["grade_version"]
        started = time.monotonic()
        runner_url = os.environ.get("CHALLENGE_RUNNER_URL", "").strip()
        runner_token = os.environ.get("CHALLENGE_RUNNER_TOKEN", "").strip()
        sandbox_mode = os.environ.get("SANDBOX_MODE", "local").lower()
        try:
            if sandbox_mode == "docker" and runner_url and runner_token:
                async with httpx.AsyncClient(timeout=40, trust_env=False) as client:
                    response = await client.post(
                        runner_url.rstrip("/") + "/evaluate",
                        headers={"Authorization": f"Bearer {runner_token}"},
                        json=submission,
                    )
                    response.raise_for_status()
                    evaluated = response.json()
            else:
                from proofpilot.domain.sandbox_runner import execute as execute_local

                evaluated = {**await execute_local(task, action_input["source"]), "grade_version": task["grade_version"]}
        except Exception as exc:
            _raise_sandbox_failure(exc, job_id=ctx.job_id, task_id=action_input["task_id"])
        elapsed_ms = int((time.monotonic() - started) * 1000)
        # 实测执行时长进账本；分钟是产品规划值，两者不混用。
        metrics = {"elapsed_ms": elapsed_ms, "scope": "sandbox"}
        # 隔离执行已实际发生：执行消耗先于取消检查点落账，随后取消只释放未发生额度。
        await settle_incurred_usage(ctx.payload["mission_id"], _action_base(ctx), "attempt", metrics)
        if evaluated.get("grade_version") != task["grade_version"]:
            raise ActionFailureError("题目判分版本不一致，未生成测试成绩", code=CODE_SANDBOX_UNAVAILABLE)
        await ctx.raise_if_cancelled()
        return {
            "type": "attempt",
            "value": {
                **evaluated,
                **action_input,
                "skill": task["skill"],
                "phase": task["phase"],
                "minutes": 8,
                "scope": "固定题库在受限容器中的实际测试结果；不代表任意仓库执行安全或完整工程能力",
            },
            "metrics": metrics,
        }
    if ctx.payload["action"] == "repository":
        await ctx.set_progress(15, "正在固定仓库版本并读取有限范围源码")
        selected_claims = [r.data["text"] for r in records if r.id in action_input["claim_ids"]]
        started = time.monotonic()
        value = await snapshot(url, "\n".join(selected_claims))
        elapsed_ms = int((time.monotonic() - started) * 1000)
        value["claim_ids"] = action_input["claim_ids"]
        metrics = {"elapsed_ms": elapsed_ms, "scope": "repository"}
        # 仓库快照读取已实际发生：实测耗时先落账，结果被拒或取消也不丢。
        await settle_incurred_usage(ctx.payload["mission_id"], _action_base(ctx), "repository", metrics)
        return {"type": "repository", "value": value, "metrics": metrics}
    await ctx.set_progress(20, "正在生成回答反馈" if purpose == "assessment" else "正在准备下一道面试题")
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=155, trust_env=False) as client:
            base = os.environ.get("JIUWEN_URL", "http://jiuwen:8091")
            headers = {"Authorization": f"Bearer {os.environ['JIUWEN_SERVICE_TOKEN']}"}
            pending = asyncio.create_task(
                client.post(
                    base + "/interview",
                    headers=headers,
                    json={
                        "request_id": ctx.job_id,
                        "purpose": purpose,
                        "answer": context["answer"],
                        "claim": context["claim"],
                        "question": context["question"],
                        "mode": "interview" if ctx.payload["mode"] == "practice" else "training",
                        "evidence": context["evidence"],
                        "history": context["history"],
                    },
                )
            )
            try:
                while not pending.done():
                    await asyncio.wait({pending}, timeout=1)
                    if pending.done():
                        # 响应已经到达：先读完并保全可用回执，再裁决取消与材料撤销。
                        # 若在这里继续走取消检查，已计费的用量会随 CancelledError 整条丢失。
                        break
                    await ctx.raise_if_cancelled()
                    async with _pg_manager().get_async_session_context() as db:
                        revision = await db.scalar(select(Mission.material_revision).where(Mission.id == ctx.payload["mission_id"]))
                        if revision != ctx.payload["material_revision"]:
                            raise asyncio.CancelledError()
                response = await pending
            except asyncio.CancelledError:
                try:
                    receipt = None
                    with suppress(httpx.HTTPError):
                        stopped = await client.delete(base + f"/requests/{ctx.job_id}", headers=headers, timeout=10)
                        if stopped.is_success:
                            receipt = _model_response_body(stopped)
                    if receipt and isinstance(receipt.get("usage"), dict):
                        await _settle_model_receipt(ctx, purpose, started, receipt)
                    else:
                        # 停止到达前工作流可能已经完成。留出时间读取原 POST 回执。
                        done, _ = await asyncio.wait({pending}, timeout=1)
                        if done and not pending.cancelled():
                            body = None
                            with suppress(httpx.HTTPError, ValueError):
                                received = pending.result()
                                body = _model_response_body(received)
                            if body is not None:
                                await _settle_model_receipt(ctx, purpose, started, body, completed=received.is_success)
                finally:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                raise
            value = _model_response_body(response)
    except Exception as exc:
        _raise_model_failure(exc, job_id=ctx.job_id, purpose=purpose)
    metrics = await _settle_model_receipt(ctx, purpose, started, value, completed=response.is_success)
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        _raise_model_failure(exc, job_id=ctx.job_id, purpose=purpose)
    await ctx.raise_if_cancelled()
    rubric = next((item for item in context["evidence"] if item["source_type"] == "question_rubric"), None)
    return {
        "type": purpose,
        "value": {
            **value,
            "context_ids": context["context_ids"],
            "target_id": target.id if target else None,
            "answer_id": target.id if target and target.kind == "answer" else None,
            "claim_id": target.id if target and target.kind == "claim" else None,
        },
        "metrics": metrics,
        "question_rubric": {
            "record_id": rubric["id"],
            "question_bank_id": rubric["question_bank_id"],
            "content_pack_version": rubric["content_pack_version"],
            "text": rubric["excerpt"],
        }
        if rubric
        else None,
    }


def _model_response_body(response: httpx.Response) -> dict:
    """内部失败回执可选，非 JSON 错误仍由其 HTTP 状态分类。"""
    try:
        value = response.json()
    except ValueError:
        if response.is_success:
            raise
        return {}
    if isinstance(value, dict):
        return value
    if response.is_success:
        raise ValueError("模型服务回执应为对象")
    return {}


async def _settle_model_receipt(ctx, purpose: str, started: float, value: dict, *, completed: bool = False) -> dict:
    """收到账本回执即结算，同时从领域结果摘出用量。"""
    usage = value.pop("usage", None)
    metrics = {
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "scope": "model",
        "model": value.pop("model", "") or os.environ.get("MODEL", ""),
        "usage": usage if isinstance(usage, dict) else None,
    }
    if completed or metrics["usage"]:
        await settle_incurred_usage(ctx.payload["mission_id"], _action_base(ctx), purpose, metrics)
    return metrics


def _raise_sandbox_failure(exc: Exception, *, job_id: str, task_id: str) -> None:
    """将隔离执行器异常转为脱敏可诊断失败，只记录运行标识而不记录用户代码。"""
    if isinstance(exc, httpx.TimeoutException):
        _logger.warning("proofpilot execute timed out: job_id=%s, task_id=%s", job_id, task_id)
        raise ActionFailureError(
            "隔离执行服务响应超时，本次代码未完成评测。原有记录与草稿仍保留，请稍后重试。",
            code=CODE_SANDBOX_UNAVAILABLE,
        ) from None
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        _logger.warning("proofpilot execute failed: job_id=%s, task_id=%s, status=%s", job_id, task_id, status_code)
        raise ActionFailureError(
            f"隔离执行服务暂不可用（{status_code}），本次代码未完成评测。原有记录与草稿仍保留，请稍后重试。",
            code=CODE_SANDBOX_UNAVAILABLE,
        ) from None
    _logger.warning("proofpilot execute transport error: job_id=%s, task_id=%s, error=%s", job_id, task_id, type(exc).__name__)
    raise ActionFailureError(
        "隔离执行服务连接失败，本次代码未完成评测。原有记录与草稿仍保留，请稍后重试。",
        code=CODE_SANDBOX_UNAVAILABLE,
    ) from None


def _raise_model_failure(exc: Exception, *, job_id: str, purpose: str) -> None:
    """将上游 jiuwen 异常归类为可诊断的脱敏受控错误，严禁将响应正文或凭据带入消息。"""
    action_label = "核对回答与证据" if purpose == "assessment" else "完成提问"
    if isinstance(exc, httpx.TimeoutException) or (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 504):
        _logger.warning("proofpilot model request timed out: job_id=%s, purpose=%s", job_id, purpose)
        raise ActionFailureError(
            f"模型服务响应超时，面试官暂时未能{action_label}。原有记录仍保留，可重试这一步，或先进行不依赖模型的专项训练。",
            code=CODE_MODEL_TIMEOUT,
        ) from None
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        _logger.warning("proofpilot model request failed: job_id=%s, purpose=%s, status=%s", job_id, purpose, status_code)
        if status_code == 429:
            raise ActionFailureError(
                f"面试官正在处理其他任务（429），暂时未能{action_label}。原有记录仍保留，请稍后重试。",
                code=CODE_MODEL_BUSY,
            ) from None
        if status_code == 502:
            raise ActionFailureError(
                f"模型结果没有通过证据或格式校验，暂时未能{action_label}。原有记录仍保留，可重试这一步。",
                code=CODE_MODEL_INVALID_RESULT,
            ) from None
        if status_code == 503:
            raise ActionFailureError(
                f"模型服务暂不可用（503），面试官暂时未能{action_label}。原有记录仍保留，请确认模型服务配置后重试，或先进行专项训练。",
                code=CODE_MODEL_UNAVAILABLE,
            ) from None
        raise ActionFailureError(
            f"模型服务返回异常状态（{status_code}），面试官暂时未能{action_label}。原有记录仍保留，请稍后重试或先进行专项训练。",
            code=CODE_MODEL_UNAVAILABLE,
        ) from None
    if isinstance(exc, httpx.HTTPError):
        _logger.warning("proofpilot model transport failed: job_id=%s, purpose=%s, error=%s", job_id, purpose, type(exc).__name__)
        raise ActionFailureError(
            f"模型服务连接失败，面试官暂时未能{action_label}。原有记录仍保留，请检查模型服务状态后重试，或先进行专项训练。",
            code=CODE_MODEL_UNAVAILABLE,
        ) from None
    _logger.warning("proofpilot model action failed: job_id=%s, purpose=%s, error=%s", job_id, purpose, type(exc).__name__)
    raise ActionFailureError(
        f"面试官暂时未能{action_label}，请稍后重试；原有材料与回答已保存。",
        code=CODE_MODEL_UNAVAILABLE,
    ) from None


def require_result(result_type: str, value: dict) -> dict:
    """在发布边界复核外部结果，不允许真假字符串等畸形结果成为事实。"""
    return validate_result(result_type, value)


def _pg_manager():
    """按需读取数据库连接管理器，避免纯错误分类与单元测试在导入阶段绑定 psycopg_pool。"""
    from proofpilot.core.db import db_manager as pg_manager

    return pg_manager


def _action_base(ctx) -> str:
    """结算幂等键的基值，与 service 派发时的 request_id 对齐。"""
    return ctx.payload.get("request_id") or ctx.job_id


def _usage_writes(result_type: str, metrics: dict) -> list[dict]:
    """从回执推导已发生的消耗：token、费用、实测时长与执行次数。

    计划值（分钟）不在此列：它属于业务结果的承诺口径，由结果路径结算或
    失败路径释放；这里只认外部已经花掉、事后无法追回的部分。
    """
    writes = []
    if result_type in {"question", "assessment"}:
        quote = budget_ledger.pricing.quote(metrics.get("model"), metrics.get("usage"))
        for account, amount in (("tokens", quote["tokens_total"]), ("cost_micros", quote["cost_micros"])):
            detail = {
                "usage_status": quote["usage_status"],
                "price_status": quote["price_status"],
                "model": quote["model"],
                "amount_status": "reported" if amount is not None else "estimated",
                "reported_lower_bound": quote["tokens_lower_bound"] if account == "tokens" else quote["cost_lower_bound_micros"],
            }
            if account == "tokens":
                detail.update(tokens_input=quote["tokens_input"], tokens_output=quote["tokens_output"])
            writes.append(
                {
                    "account": account,
                    "amount": amount,
                    "amount_floor": quote["tokens_lower_bound"] if account == "tokens" else quote["cost_lower_bound_micros"],
                    "detail": detail,
                }
            )
    if result_type == "attempt":
        # 沙箱执行已经真实发生，执行次数不再随结果裁决回退。
        writes.append({"account": "executions", "amount": 1, "detail": {"result": result_type}})
    elapsed = metrics.get("elapsed_ms")
    if isinstance(elapsed, int) and not isinstance(elapsed, bool) and elapsed >= 0:
        detail = {"scope": metrics.get("scope", "")}
        usage = metrics.get("usage") or {}
        for field in ("model_calls", "model_elapsed_ms"):
            value = usage.get(field)
            if type(value) is int and value >= 0:
                detail[field] = value
        writes.append({"account": "elapsed_ms", "amount": elapsed, "detail": detail})
    return writes


async def settle_incurred_usage(mission_id: str, base: str, result_type: str, metrics: dict, *, session_source=None) -> None:
    """用量回执一到就落账：已发生的消耗先于结果裁决提交。

    业务结果是否允许写回与资源是否已经消耗是两件事：材料撤销、取消或校验
    失败会让终态事务回滚，但供应商已经计费的用量不能当作没发生。因此这里
    用独立事务按派发账期幂等结算（同一幂等键，重复投递只落一条）；任务已
    删除时账本随级联删除消失，回执无处落账，跳过即可。缺失用量或价格时保留
    已占用的估算额度并标记不完整，不把未知消耗当作免费。
    """
    writes = _usage_writes(result_type, metrics)
    if not writes:
        return
    source = session_source or _pg_manager().get_async_session_context
    async with source() as db:
        try:
            day = await budget_ledger.reserved_day(db, mission_id, base)
            for item in writes:
                await budget_ledger.settle(db, mission_id, key=budget_ledger.action_key(base, item["account"]), day=day, **item)
            await db.commit()
        except ResourceNotFoundError:
            await db.rollback()


async def _settle_budget(session, mission, job, result_type: str, metrics: dict) -> None:
    """把这次作业的消耗并入账本：计划值（分钟、执行次数）与实测消耗一起结算。

    用量回执通常已由 run_action 在独立事务落账，这里按同一幂等键重放，重复
    结算只返回原行；直接走终态路径时也能在此补齐。费用只在价格表覆盖该模型
    时作为实测费用入账；缺失的回执保留估算额度和未知标记。
    """
    base = job.payload.get("request_id") or job.id
    # 账期以派发时的预留为准：跨天完成的作业，所有账户落在同一天，不拆账。
    day = await budget_ledger.reserved_day(session, mission.id, base)
    writes = []
    if result_type == "attempt":
        writes.append({"account": "minutes", "amount": 8, "detail": {"result": result_type}})
    elif result_type == "question":
        writes.append({"account": "minutes", "amount": 3, "detail": {"result": result_type}})
    writes.extend(_usage_writes(result_type, metrics))
    for item in writes:
        await budget_ledger.settle(session, mission.id, key=budget_ledger.action_key(base, item["account"]), day=day, **item)


async def finish_action(session, job, result):
    """上游 lease 终态事务与领域事实原子提交。"""
    result_type = result["type"]
    metrics = result.pop("metrics", None) or {}
    rubric = result.pop("question_rubric", None)
    value = result.pop("value")
    # 上游持久化这个同一 dict；仅保留非敏感标识，材料只归领域表拥有。
    result.clear()
    result.update({"type": result_type, "mission_id": job.payload["mission_id"]})
    if job.cancel_requested:
        # 取消先于终态提交时结果作废：两种结局只能发生一次，避免与取消竞争产生双结果。
        raise StateConflictError("操作已请求取消，结果未保存", code=CODE_JOB_CANCELLED)
    value = require_result(result_type, value)
    mission = await session.scalar(select(Mission).where(Mission.id == job.payload["mission_id"]).with_for_update())
    action = await session.scalar(
        select(Record).where(Record.mission_id == job.payload["mission_id"], Record.request_id == job.payload["request_id"])
    )
    if (
        mission is None
        or action is None
        or mission.status != "active"
        or action.data.get("job_id") != job.id
        or mission.material_revision != job.payload["material_revision"]
    ):
        raise StateConflictError("操作授权或材料已变更，结果未保存，请重新发起操作")
    if action.data.get("result_record_id"):
        # 重复投递同一作业：结果已提交，直接结束，不再写入第二条事实。
        return
    expected_type = {"interview": "question", "assess": "assessment", "execute": "attempt", "repository": "repository"}.get(
        job.payload.get("action")
    )
    if expected_type != result_type:
        raise ValueError("作业结果与授权操作类型不一致")
    if result_type in {"question", "assessment"}:
        current_records = await records_for(session, mission.id)
        if result_type == "assessment":
            target = next((row for row in current_records if row.id == action.data["input"].get("target_id")), None)
            if (
                target
                and target.kind == "answer"
                and target.data.get("question_id") in disputed_question_ids([record_dict(row) for row in current_records])
            ):
                raise StateConflictError("题目已被质疑，自动核对结果不再发布")
        context = build_context(
            current_records,
            action=job.payload["action"],
            target_id=action.data["input"].get("target_id"),
            mode=job.payload["mode"],
        )
        value = validate_result(result_type, value, allowed_ids={item["id"] for item in context["evidence"]})
        if result_type == "assessment":
            value.pop("assessment_scope", None)
            value["claim_id"] = target.id if target and target.kind == "claim" else None
            value["answer_id"] = target.id if target and target.kind == "answer" else None
        if result_type == "assessment" and context.get("comparison_ids"):
            # 对照题可以评价用户对双方差异的解释。单侧引用不足以裁决双侧比较。
            if set(value["evidence_ids"]) != set(context["comparison_ids"]) or not context["comparison_reviewed"]:
                value.update(
                    verdict="insufficient",
                    summary="这次反馈缺少双侧依据，暂时无法判断你的对照解释。",
                    uncertainty="需要原题两份已确认且可核对的材料，并在同一次反馈中引用双方。",
                    strengths=[],
                    gaps=[],
                    next_step="",
                )
            value["assessment_scope"] = "reference_compare"
        elif result_type == "assessment" and value["verdict"] != "insufficient":
            cited = set(value["evidence_ids"])
            cited_items = [item for item in context["evidence"] if item["id"] in cited]
            # 来源审核状态在这里生效：**每一条**被引用的证据都要准入，不能靠一条
            # reviewed 引用来为同一裁决里混入的 draft / rejected / background 背书。
            # 背景来源仍可经 context_ids 进入上下文，只是不参与裁决引用。
            verdict = citations_verdict(cited_items)
            if verdict == "no_repository":
                raise ValueError("用户自述不能作为支持或反驳声明的独立证据")
            if verdict == "inadmissible":
                raise ValueError("引用的仓库证据尚未通过来源审核，不能支撑支持或反驳结论")
        value = {**value, "context_ids": context["context_ids"]}
        if result_type == "question":
            # 模型结果不拥有策略身份，不能通过伪造字段刷题库或对照覆盖。
            for field in ("track", "question_bank_id", "skill_id"):
                value.pop(field, None)
            value["claim_ids"] = context["claim_ids"]
            if action.data["input"].get("track") == "project_deep_dive":
                value["track"] = "project_deep_dive"
        if result_type == "assessment":
            value["target_id"] = action.data["input"]["target_id"]
            value.pop("question_rubric", None)
            if rubric and rubric["record_id"] in value["evidence_ids"]:
                value["question_rubric"] = rubric
    if result_type in {"question", "assessment", "attempt"}:
        if result_type == "attempt":
            # 发布边界补齐题族契约：执行结果只有 passed/tests，与选择题共用同一组字段。
            task = TASKS.get(value.get("task_id") or "")
            if task is None:
                raise ValueError("作答不属于当前题库")
            if task.get("requires_issue") and value.get("issued_grade_version") != task["grade_version"]:
                raise ValueError("诊断题版本与发放时的版本不同")
            value = {**value, **attempt_outcome(task, value)}
        record = Record(mission_id=mission.id, kind=result_type, data={**value, "mode": job.payload["mode"]})
        session.add(record)
        await session.flush()
        if result_type == "attempt":
            session.add(Record(mission_id=mission.id, kind="cost", data={"minutes": 8}))
    else:
        value = dict(value)
        evidence = value.pop("evidence")
        # 历史已派发作业保留当时的登记口径，新请求在派发时显式记录用途。
        selected_kind = action.data["input"].get("source_kind")
        purpose = "background" if selected_kind == "reference_project" else "claim_evidence"
        data = {**value, **sources.normalise(selected_kind or "reference_project", purpose)}
        record = Record(mission_id=mission.id, kind="source", data=data)
        session.add(record)
        await session.flush()
        for item in evidence:
            session.add(
                Record(mission_id=mission.id, kind="evidence", data={**item, "source_id": record.id, "claim_ids": value["claim_ids"]})
            )
    # 在同一事务登记消费事实：重复投递与删除后的迟到结果都不能再写第二条。
    action.data = {**action.data, "result_record_id": record.id}
    await _settle_budget(session, mission, job, result_type, metrics)
    mission.version += 1


async def fail_action(session, job, error):
    """持久化可恢复的失败，不输出供应商或材料原文。

    同一作业的重试与租约恢复只能留下一条失败提示；结果已提交的作业不再写提示，
    避免失败回调覆盖已经成立的终态。
    """
    mission = await session.scalar(select(Mission).where(Mission.id == job.payload["mission_id"]).with_for_update())
    if mission is None:
        return
    base = job.payload.get("request_id") or job.id
    # 失败与取消都释放未结算的预留；已经结算的消耗不退，删除记录也不退。
    # 回执已在 run_action 落账的账户（tokens/费用/执行次数）在这里是已结算
    # 状态，release 对它们是空操作，只归还真正未发生的额度。
    for account in ("minutes", "tokens", "cost_micros", "executions"):
        await budget_ledger.release(session, mission.id, key=budget_ledger.action_key(base, account), detail={"reason": "job_failed"})
    noticed = await session.scalar(
        select(Record.id).where(
            Record.mission_id == mission.id,
            Record.kind == "notice",
            Record.data["job_id"].as_string() == job.id,
        )
    )
    if noticed:
        return
    action = await session.scalar(select(Record).where(Record.mission_id == mission.id, Record.request_id == job.payload.get("request_id")))
    if action is not None and action.data.get("result_record_id"):
        return
    # 平台适配器与受控执行异常是面向用户的可诊断事实（限流/模型 503/超时等），
    # 沿错误码与脱敏文案保留；其余异常维持通用脱敏文案，不公开内部细节。
    controlled = parse_controlled_job_error(error)
    if controlled is not None:
        error_code, text = controlled
    else:
        error_code = CODE_ACTION_FAILED
        text = "操作未完成。原有记录仍保留，可重试或取消。"
    session.add(Record(mission_id=mission.id, kind="notice", data={"job_id": job.id, "error_code": error_code, "text": text}))
