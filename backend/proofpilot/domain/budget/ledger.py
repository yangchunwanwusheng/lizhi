"""预算账本：预留在前，结算或释放之后；同一任务当天不允许透支。

并发安全靠任务行锁：所有预算变更先对 ``proofpilot_missions`` 取行锁，再读当天条目
汇总，因此在真实 PostgreSQL 上，两个并发预留必然串行，第二个能看到第一个的结果。
"""

from __future__ import annotations

import hashlib
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from proofpilot.domain.models import (
    BUDGET_ACCOUNTS,
    BUDGET_QUOTA_ACCOUNTS,
    BudgetEntry,
    Mission,
)
from proofpilot.core.errors import ResourceNotFoundError, StateConflictError

CODE_BUDGET_EXCEEDED = "proofpilot.budget.exceeded"
CODE_BUDGET_KEY_CONFLICT = "proofpilot.budget.key_conflict"
# 与 service.CODE_MISSION_NOT_FOUND 同值；测试断言两者一致，避免各写一份后漂移。
CODE_MISSION_MISSING = "proofpilot.mission.not_found"

BUSINESS_TZ = ZoneInfo("Asia/Shanghai")

# 部署侧默认上限；分钟上限取 mission.daily_minutes，不在此重复定义。
DEFAULT_DAILY_LIMITS = {"tokens": 120_000, "cost_micros": 2_000_000, "executions": 20}
LIMIT_ENV = {
    "tokens": "PROOFPILOT_DAILY_TOKEN_LIMIT",
    "cost_micros": "PROOFPILOT_DAILY_COST_MICROS",
    "executions": "PROOFPILOT_DAILY_EXECUTIONS",
}
LABELS = {
    "minutes": "准备时间",
    "elapsed_ms": "实测时长",
    "tokens": "模型用量",
    "cost_micros": "模型费用",
    "executions": "执行次数",
}
UNITS = {"minutes": "分钟", "elapsed_ms": "毫秒", "tokens": "token", "cost_micros": "微元", "executions": "次"}

VIEW_ENTRY_LIMIT = 20

METHOD = "分钟按预留加结算合计判定剩余；token 与费用分开记账；实测时长只记录不限额；用量不完整时保留预留估算占额，估算不代表实际账单。"


def local_day(now: datetime | None = None) -> date:
    """按用户时区划分账期，跨天提交仍落在预留当天。"""
    current = now or datetime.now(BUSINESS_TZ)
    return current.astimezone(BUSINESS_TZ).date()


def daily_limits(mission) -> dict:
    """分钟上限来自任务设置，其余来自部署配置或默认值。"""
    limits: dict[str, int | None] = {"minutes": mission.daily_minutes, "elapsed_ms": None}
    for account, default in DEFAULT_DAILY_LIMITS.items():
        raw = os.getenv(LIMIT_ENV[account], "").strip()
        limits[account] = int(raw) if raw.isdigit() else default
    return limits


def _digest(key: str) -> str:
    """幂等键折成定长摘要，避免外部 request_id 过长撞列宽。"""
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def _require_account(account: str) -> None:
    if account not in BUDGET_ACCOUNTS:
        raise ValueError(f"未知预算账户：{account}")


def _require_amount(amount: int) -> None:
    if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
        raise ValueError("预算金额必须是非负整数")


async def _lock_mission(session, mission_id: str) -> Mission:
    """预算变更一律先锁任务行，串行化同一任务的并发预留与结算。"""
    mission = await session.scalar(select(Mission).where(Mission.id == mission_id).with_for_update())
    if mission is None:
        raise ResourceNotFoundError("任务不存在或你没有访问权限", code=CODE_MISSION_MISSING)
    return mission


async def _entry(session, mission_id: str, key: str) -> BudgetEntry | None:
    return await session.scalar(
        select(BudgetEntry).where(BudgetEntry.mission_id == mission_id, BudgetEntry.idempotency_key == _digest(key))
    )


async def _day_entries(session, mission_id: str, day: date) -> list[BudgetEntry]:
    query = (
        select(BudgetEntry)
        .where(BudgetEntry.mission_id == mission_id, BudgetEntry.day == day)
        .order_by(BudgetEntry.created_at, BudgetEntry.id)
    )
    return list((await session.scalars(query)).all())


def _totals(entries) -> dict[str, dict[str, int]]:
    totals = {account: {"reserved": 0, "committed": 0} for account in BUDGET_ACCOUNTS}
    for row in entries:
        bucket = totals.setdefault(row.account, {"reserved": 0, "committed": 0})
        if row.state in {"reserved", "committed"}:
            bucket[row.state] += row.amount
    return totals


def _check_limit(account: str, amount: int, totals: dict, limits: dict) -> None:
    """只有配额账户受上限约束；实测时长不做拦截。"""
    limit = limits.get(account)
    if account not in BUDGET_QUOTA_ACCOUNTS or limit is None:
        return
    used = totals[account]["reserved"] + totals[account]["committed"]
    if used + amount > limit:
        label, unit = LABELS[account], UNITS[account]
        raise StateConflictError(
            f"今天的{label}不足：上限 {limit} {unit}，已用 {used} {unit}",
            code=CODE_BUDGET_EXCEEDED,
        )


def _new_entry(mission_id: str, *, day: date, account: str, amount: int, state: str, key: str, detail: dict) -> BudgetEntry:
    return BudgetEntry(
        mission_id=mission_id,
        day=day,
        account=account,
        amount=amount,
        state=state,
        idempotency_key=_digest(key),
        detail={**detail, "key": key[:120]},
    )


async def require_remaining(session, mission_id: str, *, account: str) -> None:
    """准入检查：配额账户当日额度已用尽时拒绝新动作，而不是只留告警投影。

    与 reserve/charge 共用同一套「预留 + 已结算」口径，但服务于没有估算可预留的
    情形——费用价格未知时无法预留金额，至少不能再放行一次注定超限的模型调用。
    """
    _require_account(account)
    mission = await _lock_mission(session, mission_id)
    limit = daily_limits(mission).get(account)
    if account not in BUDGET_QUOTA_ACCOUNTS or limit is None:
        return
    totals = _totals(await _day_entries(session, mission_id, local_day()))
    used = totals[account]["reserved"] + totals[account]["committed"]
    if used >= limit:
        label, unit = LABELS[account], UNITS[account]
        raise StateConflictError(
            f"今天的{label}已用尽：上限 {limit} {unit}，已用 {used} {unit}",
            code=CODE_BUDGET_EXCEEDED,
        )


# 与 budget.action_key 的派发预留键对应：{request_id 或 job_id}:{账户}。
RESERVATION_ACCOUNTS = ("minutes", "tokens", "cost_micros", "executions")


async def reserved_day(session, mission_id: str, base: str) -> date | None:
    """返回这次作业预留条目所在账期；无预留时为 None，由调用方按当天缺省。

    作业的账期在派发预留时固定：跨天完成的作业，所有账户（含没有预留行的
    费用与实测时长）结算时都复用这个日期，不拆到两天。
    """
    for account in RESERVATION_ACCOUNTS:
        row = await _entry(session, mission_id, f"{base}:{account}")
        if row is not None:
            return row.day
    return None


async def reserve(session, mission_id: str, *, account: str, amount: int, key: str, day: date | None = None, detail: dict | None = None):
    """占用额度但不结算；同一 key 重复预留返回原行，内容不同则视为冲突。"""
    _require_account(account)
    _require_amount(amount)
    mission = await _lock_mission(session, mission_id)
    day = day or local_day()
    existing = await _entry(session, mission_id, key)
    if existing is not None:
        if existing.account != account or existing.amount != amount or existing.state != "reserved":
            raise StateConflictError("同一请求的预算预留内容不一致", code=CODE_BUDGET_KEY_CONFLICT)
        return existing
    entries = await _day_entries(session, mission_id, day)
    _check_limit(account, amount, _totals(entries), daily_limits(mission))
    entry = _new_entry(mission_id, day=day, account=account, amount=amount, state="reserved", key=key, detail=dict(detail or {}))
    session.add(entry)
    await session.flush()
    return entry


async def charge(session, mission_id: str, *, account: str, amount: int, key: str, day: date | None = None, detail: dict | None = None):
    """立即发生的消耗：限额检查与入账在同一临界区，没有预留窗口。"""
    _require_account(account)
    _require_amount(amount)
    mission = await _lock_mission(session, mission_id)
    existing = await _entry(session, mission_id, key)
    if existing is not None:
        if existing.account != account or existing.amount != amount or existing.state != "committed":
            raise StateConflictError("同一请求的预算消耗内容不一致", code=CODE_BUDGET_KEY_CONFLICT)
        return existing
    day = day or local_day()
    entries = await _day_entries(session, mission_id, day)
    _check_limit(account, amount, _totals(entries), daily_limits(mission))
    entry = _new_entry(mission_id, day=day, account=account, amount=amount, state="committed", key=key, detail=dict(detail or {}))
    session.add(entry)
    await session.flush()
    return entry


async def settle(
    session,
    mission_id: str,
    *,
    account: str,
    key: str,
    amount: int | None = None,
    amount_floor: int = 0,
    day: date | None = None,
    detail: dict | None = None,
):
    """把预留转成实际消耗；重复回调只结算一次。

    三种边界：
    - 没有预留也要入账：外部调用可能已经产生费用，不能因为缺预留就当作没发生；
    - 已结算再回调：直接返回原行，不写第二条；
    - 已释放后才发现消耗：追加一条 late 结算，不把已释放的预留改回占用。
    """
    _require_account(account)
    _require_amount(amount_floor)
    if amount is not None:
        _require_amount(amount)
    await _lock_mission(session, mission_id)
    entry = await _entry(session, mission_id, key)
    if entry is not None and entry.state == "committed":
        return entry
    if entry is None:
        return await _append_settled(
            session,
            mission_id,
            account=account,
            amount=amount if amount is not None else amount_floor,
            key=key,
            day=day or local_day(),
            detail={
                **(detail or {}),
                "reservation": "absent",
                **({"amount_status": "unknown"} if amount is None else {}),
            },
        )
    if entry.state == "released":
        late_key = f"{key}:late"
        late = await _entry(session, mission_id, late_key)
        if late is not None:
            return late
        return await _append_settled(
            session,
            mission_id,
            account=account,
            amount=amount if amount is not None else max(entry.amount, amount_floor),
            key=late_key,
            day=day or entry.day,
            detail={**(detail or {}), "reservation": "released_then_consumed"},
        )
    entry.state = "committed"
    if amount is not None:
        entry.amount = amount
    else:
        entry.amount = max(entry.amount, amount_floor)
    entry.detail = {**entry.detail, **(detail or {})}
    await session.flush()
    return entry


async def _append_settled(session, mission_id: str, *, account: str, amount: int, key: str, day: date, detail: dict):
    entry = _new_entry(mission_id, day=day, account=account, amount=amount, state="committed", key=key, detail=detail)
    session.add(entry)
    await session.flush()
    return entry


async def release(session, mission_id: str, *, key: str, detail: dict | None = None):
    """撤销未结算的预留；已结算的消耗不退，删除记录也不退。"""
    await _lock_mission(session, mission_id)
    entry = await _entry(session, mission_id, key)
    if entry is None:
        return None
    if entry.state != "reserved":
        return entry
    entry.state = "released"
    entry.detail = {**entry.detail, "released_reason": (detail or {}).get("reason", "")}
    await session.flush()
    return entry


async def view(session, mission, day: date | None = None) -> dict:
    """当天账本投影：分账户余额、异常标记与最近条目。"""
    day = day or local_day()
    entries = await _day_entries(session, mission.id, day)
    totals = _totals(entries)
    limits = daily_limits(mission)
    accounts = {}
    for account in BUDGET_ACCOUNTS:
        stats = totals.get(account, {"reserved": 0, "committed": 0})
        limit = limits.get(account)
        item = {"reserved": stats["reserved"], "committed": stats["committed"], "limit": limit}
        item["measurement_complete"] = not any(
            row.account == account
            and row.state == "committed"
            and (
                row.detail.get("amount_status") in {"estimated", "unknown"}
                or (account == "tokens" and row.detail.get("usage_status") in {"missing", "partial"})
            )
            for row in entries
        )
        if limit is not None:
            item["remaining"] = max(0, limit - stats["reserved"] - stats["committed"])
            item["over_limit"] = stats["committed"] > limit
        accounts[account] = item
    committed = [row for row in entries if row.state == "committed"]
    return {
        "day": day.isoformat(),
        "accounts": accounts,
        "flags": {
            "unknown_price": any(row.account == "tokens" and row.detail.get("price_status") == "unknown" for row in committed),
            "missing_usage": any(row.account == "tokens" and row.detail.get("usage_status") in {"missing", "partial"} for row in committed),
            "over_limit": sorted({row.account for row in committed if accounts[row.account].get("over_limit")}),
        },
        "entries": [
            {
                "account": row.account,
                "amount": row.amount,
                "state": row.state,
                "detail": row.detail,
                "created_at": row.created_at.isoformat(),
            }
            for row in entries[-VIEW_ENTRY_LIMIT:]
        ],
        "method": METHOD,
    }
