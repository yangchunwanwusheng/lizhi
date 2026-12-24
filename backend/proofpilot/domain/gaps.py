"""错位清单：收下每一次“我以为”和“实际”对不上的地方，并安排换一道题再验。

三个来源写进同一张表：脑内代码（code）、当场对质（claim）、你走之后（retell）。
同一处错位再次出现只更新原记录。隔天再验通过才往前走一步，当天重做只算练习。
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
    select,
)
from sqlalchemy.exc import IntegrityError

from proofpilot.core.datetime import SHANGHAI_TZ, UTC, format_utc_datetime, utc_now
from proofpilot.core.db import Base
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError

KINDS = ("code", "claim", "retell")
STATES = ("open", "practising", "held", "archived")
STEPS = (1, 3, 7)
HISTORY_LIMIT = 24


class Gap(Base):
    """一处被证据指出的错位。结论来自执行、本人确认或逐字稿，不来自模型打分。"""

    __tablename__ = "proofpilot_gaps"
    __table_args__ = (
        UniqueConstraint("user_id", "key", name="uq_pp_gap_key"),
        Index("ix_pp_gap_due", "user_id", "state", "due_at"),
    )
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=True, index=True)
    kind = Column(String(16), nullable=False)
    key = Column(String(64), nullable=False)
    family = Column(String(48), nullable=False, default="")
    thought = Column(Text, nullable=False)
    actual = Column(Text, nullable=False)
    source = Column(JSON, nullable=False, default=dict)
    evidence = Column(JSON, nullable=False, default=list)
    state = Column(String(16), nullable=False, default="open")
    step = Column(Integer, nullable=False, default=0)
    seen = Column(Integer, nullable=False, default=1)
    due_at = Column(DateTime(timezone=True), nullable=True)
    history = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def due_after(days: int, now: datetime | None = None) -> datetime:
    """按自然日安排。今晚发现的错位，明早就能再验。"""
    local = (now or utc_now()).astimezone(SHANGHAI_TZ)
    return datetime.combine(local.date() + timedelta(days=days), time(), SHANGHAI_TZ).astimezone(UTC)


def is_due(row: Gap, now: datetime | None = None) -> bool:
    return row.state in {"open", "practising"} and row.due_at is not None and _aware(row.due_at) <= (now or utc_now())


def _log(row: Gap, event: str, now: datetime, ref: str = "") -> None:
    row.history = [*(row.history or []), {"at": format_utc_datetime(now), "event": event, **({"ref": ref} if ref else {})}][-HISTORY_LIMIT:]


def digest(kind: str, mission_id: str | None, key: str) -> str:
    """同一处错位的记号。"""
    return sha256(f"{kind}:{mission_id or ''}:{key}".encode()).hexdigest()


async def record(
    db, *, user_id: int, kind: str, thought: str, actual: str, key: str, mission_id: str | None = None, family: str = "",
    source: dict | None = None, evidence=(), now: datetime | None = None,
) -> Gap:
    """登记一处错位，由调用方提交事务。同一处再次出现时重新排期，不产生第二条。"""
    if kind not in KINDS or not thought.strip() or not actual.strip() or not key:
        raise InvalidInputError("错位记录缺少说法、实际结果或来源。")
    now = now or utc_now()
    mark = digest(kind, mission_id, key)
    find = select(Gap).where(Gap.user_id == user_id, Gap.key == mark).with_for_update()
    row = await db.scalar(find)
    if row is None:
        fresh = Gap(user_id=user_id, key=mark, mission_id=mission_id, kind=kind, thought=thought, actual=actual, seen=0, history=[])
        try:
            async with db.begin_nested():
                db.add(fresh)
            row = fresh
        except IntegrityError:
            row = await db.scalar(find)
    row.thought, row.actual, row.family = thought.strip()[:600], actual.strip()[:600], family[:48]
    row.source, row.evidence = dict(source or {}), list(evidence)[:6]
    row.seen = (row.seen or 0) + 1
    row.state, row.step, row.due_at = "open", 0, due_after(STEPS[0], now)
    _log(row, "found" if row.seen == 1 else "again", now, (source or {}).get("id", ""))
    await db.flush()
    return row


def settle(row: Gap, passed: bool, ref: str = "", now: datetime | None = None) -> str:
    """记下一次再验。到期后通过才前进一步，提前重做只记为练习。"""
    now = now or utc_now()
    if not passed:
        row.state, row.step, row.due_at = "open", 0, due_after(STEPS[0], now)
        _log(row, "slipped", now, ref)
        return "slipped"
    if not is_due(row, now):
        _log(row, "practised", now, ref)
        return "practised"
    row.step += 1
    if row.step >= len(STEPS):
        row.state, row.due_at = "held", None
    else:
        row.state, row.due_at = "practising", due_after(STEPS[row.step], now)
    _log(row, "held", now, ref)
    return "held"


def noted(row: Gap, ref: str, now: datetime | None = None) -> None:
    """面试里听着说对了。这不是执行出来的，只记一次，不往前走。"""
    if not any(h.get("event") == "interview_right" for h in row.history or ()):
        _log(row, "interview_right", now or utc_now(), ref)


def snapshot(row: Gap) -> dict:
    """记下再验前的安排。面试里只听了半句就判的，要能原样退回。"""
    return {"state": row.state, "step": row.step, "due_at": format_utc_datetime(_aware(row.due_at)) if row.due_at else None,
            "history": list(row.history or [])}


def restore(row: Gap, before: dict) -> None:
    """退回刚记下的那一次。这期间又有别的进展时不动。"""
    if list(row.history or [])[:-1] != before["history"][-(HISTORY_LIMIT - 1):]:
        return
    row.state, row.step, row.history = before["state"], before["step"], before["history"]
    row.due_at = datetime.fromisoformat(before["due_at"]) if before["due_at"] else None


async def owned_gap(db, gap_id: str, user_id: int, *, lock: bool = False) -> Gap:
    query = select(Gap).where(Gap.id == gap_id, Gap.user_id == user_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("找不到这条错位记录。")
    return row


async def listing(db, user_id: int, *, mission_id: str | None = None, archived: bool = False) -> list[Gap]:
    query = select(Gap).where(Gap.user_id == user_id)
    if mission_id:
        query = query.where(Gap.mission_id == mission_id)
    if not archived:
        query = query.where(Gap.state != "archived")
    rows = list(await db.scalars(query.order_by(Gap.updated_at.desc()).limit(200)))
    now = utc_now()
    rows.sort(key=lambda r: (not is_due(r, now), r.state == "held", _aware(r.due_at) or now))
    return rows


async def tendencies(db, user_id: int) -> dict[str, float]:
    """本人在哪几类地方反复看错。只用于安排先问什么，不参与判定对错。"""
    out: dict[str, float] = {}
    rows = await db.execute(select(Gap.family, Gap.state, Gap.seen).where(Gap.user_id == user_id, Gap.kind == "code", Gap.family != ""))
    for family, state, seen in rows:
        out[family] = out.get(family, 0.0) + {"open": 1.5, "practising": 0.8, "held": -0.2, "archived": 0.0}[state] * min(seen, 3)
    return {family: round(min(4.0, max(0.7, 1 + value)), 2) for family, value in out.items() if value}


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """材料撤回后，一并删去引用它的错位记录。"""
    rows = list(await db.scalars(select(Gap).where(Gap.mission_id == mission_id).with_for_update()))
    gone = [row.id for row in rows if set((row.source or {}).get("refs", ())) & refs]
    if gone:
        await db.execute(delete(Gap).where(Gap.id.in_(gone)))
    return len(gone)


def public(row: Gap) -> dict:
    return {
        "id": row.id, "kind": row.kind, "family": row.family, "thought": row.thought, "actual": row.actual, "state": row.state,
        "step": row.step, "steps": len(STEPS), "seen": row.seen, "due": is_due(row), "due_at": format_utc_datetime(_aware(row.due_at)),
        "source": {k: v for k, v in (row.source or {}).items() if k not in {"refs", "rule"}}, "evidence": row.evidence, "history": row.history,
        "learned": bool((row.source or {}).get("rule")), "mission_id": row.mission_id, "created_at": format_utc_datetime(_aware(row.created_at)),
    }
