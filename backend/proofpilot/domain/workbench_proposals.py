"""编码提案的执行权、用量结算和服务端源码。"""

import asyncio
import json
from datetime import datetime, timedelta
from uuid import uuid4

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now
from proofpilot.core.errors import StateConflictError
from proofpilot.domain import workbench
from proofpilot.domain import workbench_repository as store
from proofpilot.domain.budget import ledger
from proofpilot.domain.llm_client import call_llm_json
from proofpilot.domain.models import Receipt, Record
from proofpilot.domain.repository import owned
from proofpilot.domain.sandbox_runner import SAFE_ATTR_METHODS, SAFE_BUILTINS, validate_function, wrong_arity
from proofpilot.domain.studio_budget import reported_tokens
from proofpilot.domain.workbench_tasks import public_task

MAX_OUTPUT_TOKENS = 2048
MODEL_TIMEOUT = 45
PROPOSAL_LEASE = timedelta(seconds=60)


async def recover_expired(db, user_id: int, mission_id: str) -> None:
    """在任务读取或新提案时结算过期租约，按原回执保存未知用量。"""
    await owned(db, mission_id, user_id)
    if not await store.unsettled_proposals(db, mission_id, utc_now().isoformat()):
        return
    await store.lock_mission_write(db, mission_id, user_id)
    for row in await store.unsettled_proposals(db, mission_id, utc_now().isoformat(), refresh=True):
        request_id = row.request_id.removeprefix("wb:prop_req:")
        await _complete(db, row, row.data["challenge_id"], f"wb:propose:{request_id}:tokens", _interrupted())
    await db.commit()


async def propose(
    db,
    user_id: int,
    *,
    mission_id: str,
    challenge_id: str,
    request_id: str,
    source: str,
    instruction: str,
    history: list[dict],
    allow_offline_demo: bool,
    last_run_result: dict | None,
) -> dict:
    """同一请求只有首次登记者调用模型，超时遗留请求只结算未知用量。"""
    await recover_expired(db, user_id, mission_id)
    record_key = f"wb:prop_req:{request_id}"
    receipt_key = f"wb:req:{request_id}"
    budget_key = f"wb:propose:{request_id}:tokens"
    fingerprint = workbench.digest(
        {
            "challenge_id": challenge_id,
            "source": source,
            "instruction": instruction,
            "history": history,
            "allow_offline_demo": allow_offline_demo,
            "last_run_result": last_run_result,
        }
    )
    mission = await store.lock_mission_write(db, mission_id, user_id)
    row = await workbench.load_challenge(db, mission_id, challenge_id)
    workbench.effective_mode(row, "vibe")

    receipt = await store.receipt(db, mission_id, receipt_key)
    if receipt is not None:
        pending = await store.by_request(db, mission_id, record_key)
        if receipt.fingerprint != fingerprint or pending is None:
            raise StateConflictError("请求编号已用于不同内容")
        saved = pending.data
        if saved["status"] != "in_progress":
            return saved["result"]
        if utc_now() < datetime.fromisoformat(saved["lease_expires_at"]):
            return {"status": "in_progress", "provider_status": "llm_live"}
        result = _interrupted()
        await _complete(db, pending, challenge_id, budget_key, result)
        await db.commit()
        return result

    await workbench.require_open(db, mission, row)
    task = workbench.challenge_task(row)
    pending = Record(mission_id=mission_id, request_id=record_key, kind="event", data={})
    db.add_all([pending, Receipt(mission_id=mission_id, request_id=receipt_key, fingerprint=fingerprint)])

    if allow_offline_demo or not get_settings().llm_configured:
        if allow_offline_demo:
            demo_source = task.get("demo_source")
            if demo_source is None:
                result = _offline_result("offline_demo", "demo_unavailable", "此题暂无离线演示提案。")
            else:
                result = {
                    **_offline_result("offline_demo", "proposed", "离线演示示例"),
                    **_validate_proposal(task, source, {"source": demo_source, "summary": "离线演示示例"}),
                }
        else:
            result = _offline_result("unconfigured", "unconfigured", "模型服务尚未配置。可配置 .env 后重新发起。")
        await _complete(db, pending, challenge_id, budget_key, result)
        await db.commit()
        return result

    system_prompt, user_prompt = _prompts(task, source, instruction, history, last_run_result)
    # 以请求字节数保守预留输入，加上输出上限。实际账本以供应商回执为准。
    estimated_tokens = len((system_prompt + user_prompt).encode("utf-8", errors="replace")) + MAX_OUTPUT_TOKENS
    pending.data = {
        "action": "workbench_proposal_request",
        "challenge_id": challenge_id,
        "fingerprint": fingerprint,
        "status": "in_progress",
        "lease_expires_at": (utc_now() + PROPOSAL_LEASE).isoformat(),
        "estimated_tokens": estimated_tokens,
    }
    await ledger.reserve(
        db,
        mission_id,
        account="tokens",
        amount=estimated_tokens,
        key=budget_key,
        detail={"source": "workbench_vibe", "challenge_id": challenge_id},
    )
    await db.commit()

    try:
        async with asyncio.timeout(MODEL_TIMEOUT):
            parsed, usage = await call_llm_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=MAX_OUTPUT_TOKENS,
                timeout=MODEL_TIMEOUT,
            )
    except TimeoutError:
        result = _interrupted()
    else:
        if usage.get("mode") == "llm_fallback" and parsed is None:
            result = {**_interrupted(), "usage": usage}
        else:
            result = {"provider_status": "llm_live", "usage": usage, **_validate_proposal(task, source, parsed)}

    await store.lock_mission_write(db, mission_id, user_id)
    # 同一 ORM session 在 commit 后还持有原事件，需要强制读回其他请求可能写下的终态。
    await db.refresh(pending)
    if pending.data["status"] != "in_progress":
        return pending.data["result"]
    await _complete(db, pending, challenge_id, budget_key, result)
    await db.commit()
    return result


def _prompts(task: dict, source: str, instruction: str, history: list[dict], last_run_result: dict | None):
    """只把公开题目和候选人可见的摘要交给编码助手。"""
    public = public_task("", task)
    signature = task["starter"].splitlines()[0]
    system = (
        '为指定 Python 函数给出可审查改动。只返回 JSON 对象 {"source": "完整源码", "summary": "改动说明"}。'
        f"函数签名为 {signature}。题目：{task['prompt']}。"
        f"允许的内建函数：{', '.join(sorted(SAFE_BUILTINS))}。"
        f"允许的方法：{', '.join(sorted(SAFE_ATTR_METHODS))}。禁止 import、装饰器、魔术属性及顶层执行。"
    )
    return system, json.dumps(
        {
            "current_source": source,
            "instruction": instruction,
            "previous_exchanges": history,
            "last_visible_run": last_run_result,
            "public_examples": [*public.get("practice_examples",[]),*public["examples"]],
        },
        ensure_ascii=False,
    )


def _validate_proposal(task: dict, previous_source: str, parsed) -> dict:
    """解析受限函数并生成可审查的代码差异。"""
    if not isinstance(parsed, dict) or not isinstance(parsed.get("source"), str) or len(parsed["source"]) > 12000:
        return {"status": "invalid_proposal", "ast_valid": False, "message": "模型未返回可用的函数提案。"}
    source = parsed["source"]
    try:
        fn=validate_function(source, task["function"])
        if wrong_arity(task,fn) is not None:
            return {"status":"ast_rejected","ast_valid":False,"message":"提案参数与题目要求不一致。"}
    except (SyntaxError, ValueError, RecursionError):
        return {"status": "ast_rejected", "ast_valid": False, "message": "提案未通过沙盒语法校验。"}
    diff = workbench.code_diff(previous_source, source)
    if not diff:
        return {"status": "no_change", "ast_valid": True, "message": "提案没有改动当前代码。"}
    summary = parsed.get("summary")
    return {
        "status": "proposed",
        "ast_valid": True,
        "proposal_id": uuid4().hex,
        "source": source,
        "base_source": previous_source,
        "unified_diff": diff,
        "summary": summary[:1000] if isinstance(summary, str) else "",
    }


def _offline_result(provider: str, status: str, message: str) -> dict:
    """标记无外部消耗的提案结果。"""
    return {
        "provider_status": provider,
        "status": status,
        "message": message,
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "usage_complete": True},
    }


async def _complete(db, row, challenge_id: str, budget_key: str, result: dict) -> None:
    """在同一事务保存结论、有效提案和用量结算。"""
    if result["provider_status"] == "llm_live":
        amount = reported_tokens(result["usage"])
        await ledger.settle(
            db,
            row.mission_id,
            account="tokens",
            key=budget_key,
            amount=amount,
            amount_floor=row.data["estimated_tokens"],
            detail={"usage_status": "missing", "amount_status": "unknown"}
            if amount is None
            else {"usage_status": "reported"},
        )
    if result["status"] == "proposed":
        db.add(
            Record(
                mission_id=row.mission_id,
                kind="event",
                request_id=f"wb:prop:{result['proposal_id']}",
                data={
                    "action": "workbench_proposal",
                    "challenge_id": challenge_id,
                    "proposal": result,
                },
            )
        )
    row.data = {
        **row.data,
        "action": "workbench_proposal_request",
        "challenge_id": challenge_id,
        "status": result["status"],
        "result": result,
    }


def _interrupted() -> dict:
    """生成模型失联且用量待确认的持久结论。"""
    return {
        "status": "interrupted_unknown",
        "provider_status": "llm_live",
        "message": "模型调用中断，用量待确认。请用新请求生成提案。",
        "usage": {"usage_complete": False},
    }
