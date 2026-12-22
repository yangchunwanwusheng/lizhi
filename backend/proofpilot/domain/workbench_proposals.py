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
    intent: str = "code",
) -> dict:
    """同一请求只有首次登记者调用模型，超时遗留请求只结算未知用量。"""
    await recover_expired(db, user_id, mission_id)
    record_key = f"wb:prop_req:{request_id}"
    receipt_key = f"wb:req:{request_id}"
    budget_key = f"wb:propose:{request_id}:tokens"
    fingerprint_payload = {
        "challenge_id": challenge_id,
        "source": source,
        "instruction": instruction,
        "history": history,
        "allow_offline_demo": allow_offline_demo,
        "last_run_result": last_run_result,
    }
    if intent != "code":
        fingerprint_payload["intent"] = intent
    fingerprint = workbench.digest(fingerprint_payload)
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
    offline = allow_offline_demo or not get_settings().llm_configured
    if not offline:
        # 已持有任务写锁。检查和登记在同一事务中，回查旧请求不受余量影响。
        quota = await workbench.vibe_quota(db, mission_id, challenge_id)
        if not quota["remaining"]:
            scope = "本次练习" if row.data["context"]["entry_source"] == "home" else "本题"
            await db.rollback()
            return {
                "status": "vibe_prompt_limit",
                "message": f"{scope} AI 提示次数已用完，可继续写码和提交。",
                "vibe_quota": quota,
            }
    pending = Record(mission_id=mission_id, request_id=record_key, kind="event", data={})
    db.add_all([pending, Receipt(mission_id=mission_id, request_id=receipt_key, fingerprint=fingerprint)])

    if offline:
        if allow_offline_demo:
            if intent == "advice":
                result = {
                    **_offline_result("offline_demo", "advised", "已提供离线文字建议，当前代码未改动。"),
                    "ast_valid": True,
                    "advice_id": uuid4().hex,
                    "summary": _offline_advice(task, instruction),
                }
            else:
                demo_source = task.get("demo_source")
                if demo_source is None:
                    result = _offline_result("offline_demo", "demo_unavailable", "此题暂无离线演示提案。")
                else:
                    result = {
                        **_offline_result("offline_demo", "proposed", "离线演示示例"),
                        **_validate_proposal(task, source, {"source": demo_source, "summary": "离线演示示例"}, intent=intent),
                    }
        else:
            result = _offline_result("unconfigured", "unconfigured", "模型服务尚未配置。可配置 .env 后重新发起。")
        await _complete(db, pending, challenge_id, budget_key, result)
        await db.commit()
        return result

    system_prompt, user_prompt = _prompts(task, source, instruction, history, last_run_result, intent=intent)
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
            result = {
                "provider_status": "llm_live",
                "usage": usage,
                **_validate_proposal(task, source, parsed, intent=intent),
            }

    await store.lock_mission_write(db, mission_id, user_id)
    # 同一 ORM session 在 commit 后还持有原事件，需要强制读回其他请求可能写下的终态。
    await db.refresh(pending)
    if pending.data["status"] != "in_progress":
        return pending.data["result"]
    await _complete(db, pending, challenge_id, budget_key, result)
    await db.commit()
    return result


def _prompts(task: dict, source: str, instruction: str, history: list[dict], last_run_result: dict | None, *, intent: str = "code"):
    """只把公开题目和候选人可见的摘要交给编码助手。"""
    public = public_task("", task)
    signature = task["starter"].splitlines()[0]
    if intent == "advice":
        system = (
            '为指定 Python 函数提供纯文字分析、边界提示或测试建议，不要修改或重写代码。'
            '只返回 JSON 对象 {"summary": "简洁可读的文字建议"}。'
            f"函数签名为 {signature}。题目：{task['prompt']}。"
        )
    else:
        system = (
            '为指定 Python 函数给出可审查改动；若用户明确只要求文字分析/边界/测试建议而不改代码，'
            '可只返回 JSON 对象 {"summary": "文字建议"}。'
            '否则只返回 JSON 对象 {"source": "完整源码", "summary": "改动说明"}。'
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


def _offline_advice(task: dict, instruction: str) -> str:
    """仅基于公开题面与公开样例生成离线文字建议，不引用隐藏测试。"""
    public = public_task("", task)
    examples = [*public.get("practice_examples", []), *public["examples"]]
    sample_hint = ""
    if examples:
        sample = examples[0]
        sample_hint = f"\n- 对照公开样例输入 {json.dumps(sample.get('input'), ensure_ascii=False)}，核对边界返回值是否与预期 {json.dumps(sample.get('expected'), ensure_ascii=False)} 一致。"
    if "测试" in instruction:
        return (
            f"离线演示 · 测试思路（{task.get('title', task['function'])}）：\n"
            "- 构造空输入、单元素及重复/冲突输入，验证结果顺序与状态码语义。\n"
            "- 核对连续异常后成功、以及边界阈值恰好相等时的行为。"
            + sample_hint
        )
    if "解释" in instruction:
        return (
            f"离线演示 · 代码检查思路（{task.get('title', task['function'])}）：\n"
            f"- 确认函数 {task['function']} 的循环状态推进与早退条件是否覆盖题目要求。\n"
            "- 重点排查返回值是否意外修改了入参或遗漏空输入/终态判断。"
            + sample_hint
        )
    return (
        f"离线演示 · 边界提醒（{task.get('title', task['function'])}）：\n"
        "- 检查空输入、极值以及重复请求/超时后的状态是否会产生重复副作用。\n"
        "- 逐条核对每个分支的返回值类型与顺序。"
        + sample_hint
    )


def _validate_proposal(task: dict, previous_source: str, parsed, *, intent: str = "code") -> dict:
    """解析受限函数或纯文字建议；纯咨询请求即使附带代码也不生成可应用改动。"""
    if not isinstance(parsed, dict):
        expected = "文字建议" if intent == "advice" else "函数提案"
        return {"status": "invalid_proposal", "ast_valid": False, "message": f"模型未返回可用的{expected}。"}
    raw_summary = parsed.get("summary")
    summary = raw_summary.strip()[:1000] if isinstance(raw_summary, str) else ""
    if intent == "advice":
        if summary:
            return {
                "status": "advised",
                "ast_valid": True,
                "advice_id": uuid4().hex,
                "summary": summary,
                "message": "已提供文字建议，当前代码未改动。",
            }
        return {"status": "no_change", "ast_valid": True, "message": "模型未返回可用的文字建议。"}

    raw_source = parsed.get("source")
    has_source = "source" in parsed and raw_source is not None and raw_source != ""
    if not has_source:
        if summary:
            return {
                "status": "advised",
                "ast_valid": True,
                "advice_id": uuid4().hex,
                "summary": summary,
                "message": "已提供文字建议，当前代码未改动。",
            }
        return {"status": "invalid_proposal", "ast_valid": False, "message": "模型未返回可用的函数提案。"}
    if not isinstance(raw_source, str) or len(raw_source) > 12000:
        return {"status": "invalid_proposal", "ast_valid": False, "message": "模型未返回可用的函数提案。"}
    source = raw_source
    diff = workbench.code_diff(previous_source, source)
    if not diff:
        if summary:
            return {
                "status": "advised",
                "ast_valid": True,
                "advice_id": uuid4().hex,
                "summary": summary,
                "message": "已提供文字建议，当前代码未改动。",
            }
        return {"status": "no_change", "ast_valid": True, "message": "提案没有改动当前代码，也没有补充说明。"}
    try:
        fn = validate_function(source, task["function"])
        if wrong_arity(task, fn) is not None:
            return {"status": "ast_rejected", "ast_valid": False, "message": "提案参数与题目要求不一致。"}
    except (SyntaxError, ValueError, RecursionError):
        return {"status": "ast_rejected", "ast_valid": False, "message": "提案未通过沙盒语法校验。"}
    return {
        "status": "proposed",
        "ast_valid": True,
        "proposal_id": uuid4().hex,
        "source": source,
        "base_source": previous_source,
        "unified_diff": diff,
        "summary": summary,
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
    elif result["status"] == "advised" and result.get("advice_id"):
        db.add(
            Record(
                mission_id=row.mission_id,
                kind="event",
                request_id=f"wb:adv:{result['advice_id']}",
                data={
                    "action": "workbench_advice",
                    "challenge_id": challenge_id,
                    "advice": result,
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
