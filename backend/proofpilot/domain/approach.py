"""面法：从面完的场次里学到的、怎样面这个人更合适。

一条面法只能拧预先开放的旋钮，碰不到评分、事实、授权和预算。每条都带本人的原话或操作作依据，
开场时冻结进本场计划，本人随时可以停用。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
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

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base
from proofpilot.core.errors import ResourceNotFoundError, StateConflictError

# 取值为None的旋钮按本场计划核对：focus、avoid是方向编号，minutes是{环节: 加减几分钟}。
KNOBS = {
    "level": (1, 2, 3),
    "hint": ("narrow", "clue", "example"),
    "offer": ("auto", "ask"),
    "patience": ("normal", "long"),
    "form": ("short", "whole", "scene", "plain"),
    "tone": ("easy", "direct"),
    "focus": None,
    "avoid": None,
    "minutes": None,
}
STATES = ("on", "off", "rejected")


def mode() -> str:
    """评测对照用的开关。off是不学也不用，ungated是学到的不比胜负直接用，其余都照常。"""
    value = os.getenv("STUDIO_COACH_MODE", "").strip().lower()
    return value if value in {"off", "ungated"} else "on"


class Approach(Base):
    __tablename__ = "proofpilot_approaches"
    __table_args__ = (Index("ix_pp_approach_user", "user_id", "state"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(32), nullable=False)
    knob = Column(String(16), nullable=False)
    value = Column(JSON, nullable=False)
    line = Column(Text, nullable=False)  # 给本人看的一句话
    say = Column(Text, nullable=False)  # 给面试官的一句话
    evidence = Column(JSON, nullable=False, default=list)  # [{"turn_id", "quote"}]，原话能在记录里逐字找到
    trial = Column(JSON, nullable=False, default=dict)
    effect = Column(JSON, nullable=False, default=dict)
    state = Column(String(16), nullable=False, default="off")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


class Study(Base):
    """一场结束后的一次学习。log按步骤存候选、排练和判断，结论在收尾时按规则重算。"""

    __tablename__ = "proofpilot_approach_studies"
    __table_args__ = (UniqueConstraint("session_id", name="uq_pp_approach_study"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(32), nullable=False)
    refs = Column(JSON, nullable=False, default=list)  # 读过的记录编号，哪条删了这次学习就一起删
    feedback = Column(JSON, nullable=False, default=dict)
    log = Column(JSON, nullable=False, default=dict)
    state = Column(String(16), nullable=False, default="running")
    why = Column(String(32), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


@dataclass(frozen=True)
class Approaches:
    """一场面试里生效的面法。取自本场计划，不带数据库会话。"""

    rows: tuple[dict, ...] = ()

    def value(self, knob, default=None):
        return next((row["value"] for row in self.rows if row["knob"] == knob), default)

    def guidance(self, stage) -> str:
        """拼进面试官本轮要求的一段话。没有就是空串。"""
        lines = [row["say"] for row in self.rows if row.get("say")]
        return f"面他时记得：{'；'.join(lines)}。" if lines else ""


def bound(plan) -> Approaches:
    return Approaches(tuple(plan.get("approaches") or ()))


async def bind(db, user_id: int, plan: dict) -> None:
    """开场时冻结。之后再停用或新增，都从下一场算起。"""
    if mode() == "off":
        return
    rows = await db.scalars(select(Approach).where(Approach.user_id == user_id, Approach.state == "on").order_by(Approach.created_at))
    if found := [{"id": r.id, "knob": r.knob, "value": r.value, "line": r.line, "say": r.say} for r in rows]:
        plan["approaches"] = found


def learn_later(user_id: int, mission_id: str, session_id: str) -> None:
    """一场结束后在后台学习。面试已经保存，学不成也不影响复盘。"""
    from proofpilot.domain import approach_study

    if mode() == "off":
        return
    approach_study.later(user_id, mission_id, session_id)


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """原记录删除或材料撤回后，依据里引用过它的面法一并删去，还在学的那次也随之停下。"""
    rows = list(await db.scalars(select(Approach).where(Approach.mission_id == mission_id).with_for_update()))
    gone = [r.id for r in rows if r.session_id in refs or any(e.get("turn_id") in refs for e in r.evidence or ())]
    if gone:
        await db.execute(delete(Approach).where(Approach.id.in_(gone)))
    for row in rows:
        # 依据还在，只是排练用过的那一问删了：结论留着，前后两种问法的原文不留。
        if row.id not in gone and set((row.trial or {}).get("turns") or ()) & refs:
            row.trial = {k: v for k, v in row.trial.items() if k not in {"before", "after", "pairs", "turns"}}
    studies = await db.scalars(select(Study).where(Study.mission_id == mission_id).with_for_update())
    if over := [s.id for s in studies if set(s.refs or ()) & refs]:
        await db.execute(delete(Study).where(Study.id.in_(over)))
    return len(gone)


def retire(row: Approach, line: str) -> None:
    """停用并写明原因，本人还能再打开。"""
    row.state, row.effect = "off", {**(row.effect or {}), "line": line}


async def choose(db, user_id: int, approach_id: str, action: str) -> Approach | None:
    """本人说了算：停用、重新用上，或者忘掉。都从下一场算起。"""
    row = await db.scalar(select(Approach).where(Approach.id == approach_id, Approach.user_id == user_id).with_for_update())
    if row is None:
        raise ResourceNotFoundError("找不到这一条。")
    if action == "forget":
        await db.delete(row)
        return None
    if action == "off":
        retire(row, "你停用了这一条。")
        row.effect = {**row.effect, "by": "self"}
        return row
    if (row.trial or {}).get("breach"):
        raise StateConflictError(f"这一条排练时{row.trial['breach']}，不能打开。")
    others = await db.scalars(select(Approach).where(
        Approach.user_id == user_id, Approach.knob == row.knob, Approach.state == "on", Approach.id != row.id).with_for_update())
    for other in others:
        retire(other, f"你换成了“{row.line}”。")
    row.state, row.effect = "on", {**{k: v for k, v in (row.effect or {}).items() if k != "line"}, "by": "self"}
    return row


def public(row: Approach) -> dict:
    trial, effect = row.trial or {}, row.effect or {}
    return {
        "id": row.id, "knob": row.knob, "value": row.value, "line": row.line,
        "why": trial.get("why", "") if row.state == "rejected" else trial.get("reason", ""),
        "quotes": [f"按了“{e['quote']}”" if e.get("did") else e["quote"] for e in row.evidence or () if e.get("quote")],
        "state": row.state, "trial": {k: trial.get(k) for k in ("mode", "tried", "changed", "wins", "ties", "losses", "before", "after", "pairs", "why") if k in trial},
        "effect": effect, "session_id": row.session_id, "mission_id": row.mission_id,
        "created_at": format_utc_datetime(row.created_at),
    }
