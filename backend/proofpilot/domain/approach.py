"""面法：从面完的场次里学到的、怎样面这个人更合适。

一条面法只能拧预先开放的旋钮，碰不到评分、事实、授权和预算。每条都带本人的原话或操作作依据，
开场时冻结进本场计划，本人随时可以停用。
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, String, Text, delete, select

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base

# 取值为None的旋钮按本场计划核对：focus、avoid是方向编号，minutes是{环节: 加减几分钟}。
KNOBS = {
    "level": (1, 2, 3),
    "hint": ("narrow", "clue", "example"),
    "offer": ("auto", "ask"),
    "patience": ("normal", "long"),
    "form": ("short", "scene", "plain"),
    "tone": ("easy", "direct"),
    "focus": None,
    "avoid": None,
    "minutes": None,
}
STATES = ("on", "off", "rejected")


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
    rows = await db.scalars(select(Approach).where(Approach.user_id == user_id, Approach.state == "on").order_by(Approach.created_at))
    if found := [{"id": r.id, "knob": r.knob, "value": r.value, "line": r.line, "say": r.say} for r in rows]:
        plan["approaches"] = found


def learn_later(user_id: int, mission_id: str, session_id: str) -> None:
    """一场结束后在后台学习。面试已经保存，学不成也不影响复盘。"""


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """原记录删除或材料撤回后，依据里引用过它的面法一并删去。"""
    rows = list(await db.scalars(select(Approach).where(Approach.mission_id == mission_id).with_for_update()))
    gone = [r.id for r in rows if r.session_id in refs or any(e.get("turn_id") in refs for e in r.evidence or ())]
    if gone:
        await db.execute(delete(Approach).where(Approach.id.in_(gone)))
    return len(gone)


def public(row: Approach) -> dict:
    return {
        "id": row.id, "knob": row.knob, "value": row.value, "line": row.line, "quotes": [e["quote"] for e in row.evidence or () if e.get("quote")],
        "state": row.state, "trial": row.trial, "effect": row.effect, "session_id": row.session_id, "mission_id": row.mission_id,
        "created_at": format_utc_datetime(row.created_at),
    }
