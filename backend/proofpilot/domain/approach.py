"""面法：从面完的场次里学到的、怎样面这个人更合适。

一条面法只能拧预先开放的旋钮，碰不到评分、事实、授权和预算。每条都带本人的原话或操作作依据，
开场时冻结进本场计划，本人随时可以停用。他明说的整场都用；从记录里看出来的先试用，隔一问用一次，留不留由他定；
光看表现拿不准的先问他一句，点了头才用。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from types import SimpleNamespace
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
from proofpilot.domain.models import Mission, Record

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
STATES = ("on", "trying", "off", "rejected")
WHOLE = {"level", "patience", "minutes", "avoid"}  # 难度管的是从哪一档起步，另外几项不在问句里起作用，都没法隔一问比，试用时整场都用
ORDER = 24  # 一场最多排这么多个算数的问题，再多就从头轮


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
    tryout: dict | None = None  # 这一问轮到用还是不用：{"id", "used", "n"}
    trying: str = ""  # 正在试哪一项

    def value(self, knob, default=None):
        return next((row["value"] for row in self.rows if row["knob"] == knob), default)

    def guidance(self, stage) -> str:
        """拼进面试官本轮要求的一段话。没有就是空串。"""
        lines = [row["say"] for row in self.rows if row.get("say")]
        return f"面他时记得：{'；'.join(lines)}。" if lines else ""


def bound(plan) -> Approaches:
    return Approaches(tuple(plan.get("approaches") or ()))


def at(plan, turns) -> Approaches:
    """接下来这一问该怎么面。轮到用还是不用，由开场时定死的顺序和前面已经问过几个算数的问题推出来，重算一遍还是一样。"""
    from proofpilot.domain import tryout

    rows, tried = tuple(plan.get("approaches") or ()), plan.get("tryout")
    if not tried or not tried["order"] or tryout.complaint(tryout.pairs(plan, turns)):  # 他对着新问法说没听懂、太长、太绕，这一场就不再用
        return Approaches(rows)
    n = sum(((t.get("decision") or {}).get("tryout") or {}).get("id") == tried["id"] for t in turns if t.get("session_id") == plan.get("session_id"))
    used = tried["order"][n % len(tried["order"])]
    if used:
        rows = (*(r for r in rows if r["knob"] != tried["knob"]), {k: tried[k] for k in ("id", "knob", "value", "line", "say")})
    return Approaches(rows, {"id": tried["id"], "used": used, "n": n + 1}, tried["knob"])


async def bind(db, user_id: int, plan: dict) -> None:
    """开场时冻结。之后再停用或新增，都从下一场算起。"""
    if mode() == "off":
        return
    rows = await visible(db, list(await db.scalars(
        select(Approach).where(Approach.user_id == user_id, Approach.state.in_(("on", "trying"))).order_by(Approach.created_at))), muted=True)
    found = [_frozen(r) for r in rows if r.state == "on"]
    # 一场只试一条，等他点头的不算。试过一场的先试完，再挑每一问都看得出来的，等他卡住才用得上的往后放。
    if waiting := sorted((r for r in rows if r.state == "trying" and not (r.effect or {}).get("ask")),
                         key=lambda r: (-len((r.effect or {}).get("tries") or ()), r.knob in WHOLE, r.knob in {"hint", "offer"})):
        row = waiting[0]
        latest = await db.scalar(select(Study.session_id).where(Study.user_id == user_id).order_by(Study.created_at.desc()).limit(1))
        again = sum(bool(t.get("counts")) for t in (row.effect or {}).get("tries") or ())
        # 第二场从“不用”开始，免得新问法总占着第一问。
        order = [] if row.knob in WHOLE else [(n + again) % 2 == 0 for n in range(ORDER)]
        plan["tryout"] = {**_frozen(row), "order": order, "notice": notice(row, last=row.session_id == latest, again=bool(again))}
        if row.knob in WHOLE:
            found = [*(r for r in found if r["knob"] != row.knob), _frozen(row)]
    if found:
        plan["approaches"] = found


def asking(row) -> bool:
    """光看表现拿不准、先问他一句的那一条。他没点头就不用，也不占试用的名额。"""
    from proofpilot.domain.approach_rules import ASKED

    return row.state == "trying" and bool((row.effect or {}).get("ask")) and (row.knob, row.value) in ASKED


def _question(row) -> dict | None:
    """问他的那句话里，看到了什么。只报他记录里数得出来的，不替他说喜欢什么。"""
    from proofpilot.domain.approach_rules import ASKED, COUNTED

    trial = row.trial or {}
    if not asking(row) or not (seen := trial.get("counted")):
        return None
    parts = [COUNTED[s].format(len(turns)) for s, turns in sorted(seen.items(), key=lambda x: -len(x[1]))]
    return {"when": "上一场" if getattr(row, "latest", False) else "前面有一场",
            "saw": f"你有{'，'.join(parts)}{'，更早的场次里也有过' if trial.get('again') else ''}", "rank": ASKED.index((row.knob, row.value))}


def _borne_out(row, choices) -> bool:
    """问他之前再对一遍：撤回、停用、后来又更正过的那几答不算数，也不拿给他看。剩下的还撑得起来才问。"""
    from proofpilot.domain import casefile
    from proofpilot.domain.approach_rules import enough

    def stands(turn_id):
        return casefile.basis(choices, [turn_id], made=row.created_at) == "on"

    trial = dict(row.trial)
    was = trial.get("counted") or {}
    trial["counted"] = {s: left for s, turns in was.items() if (left := [t for t in turns if stands(t)])}
    if pairs := trial.get("pairs"):
        trial["pairs"] = [p for p, turn_id in zip(pairs, trial.get("turns") or (), strict=False) if stands(turn_id)]
        trial = {k: v for k, v in trial.items() if k not in {"before", "after"}} | ({k: trial["pairs"][0][k] for k in ("before", "after")} if trial["pairs"] else {})
    row.trial, row.evidence = trial, [e for e in row.evidence if stands(e["turn_id"])]
    return bool(row.evidence) and enough(row.knob, row.value, was, trial["counted"])


def _frozen(row) -> dict:
    return {k: getattr(row, k) for k in ("id", "knob", "value", "line", "say")}


async def visible(db, rows, *, muted: bool = False) -> list:
    """还能给他看、还能接着用的面法。依据里他撤回的话先拿掉，拿掉就一句不剩的整条不要。muted为真时停用的也算。库里的记录不动。"""
    from proofpilot.domain import casefile

    out, known, latest = [], {}, None
    if waiting := next((r for r in rows if asking(r)), None):
        latest = await db.scalar(select(Study.session_id).where(Study.user_id == waiting.user_id).order_by(Study.created_at.desc()).limit(1))
    for row in rows:
        if row.mission_id not in known:
            known[row.mission_id] = (await casefile.choices_for(db, row.mission_id), *await casefile.withdrawn(db, row.mission_id))
        choices, _, veil = known[row.mission_id]
        left = [e for e in row.evidence or () if casefile.ruling(choices, e.get("turn_id") or "")[0] not in ({"withdrawn", "muted"} if muted else {"withdrawn"})]
        if row.evidence and not left:
            continue
        kept = SimpleNamespace(**{c.key: getattr(row, c.key) for c in Approach.__table__.columns})
        kept.evidence, kept.trial, kept.effect = left, veil(row.trial or {}), veil(row.effect or {})
        kept.latest = row.session_id == latest
        if asking(kept) and not _borne_out(kept, choices):
            continue
        out.append(kept)
    return out


def notice(row, *, last=None, again=False) -> str:
    """开场前告诉他要试什么、为什么、怎么试。依据只用他的原话和按过的按钮。"""
    share = ("这一场都会这样，面完你来定留不留。" if row.knob in WHOLE else "你卡住的时候，大约一半会这样帮你，面完你来定留不留。" if row.knob in {"hint", "offer"}
             else "大约一半的问题会这样问，面完你来定留不留。")
    if again:
        return f"上次试了一半的问题，还看不出差别，这一场再试一次：{row.line}。{share}"
    said = "、".join(f"按了“{e['quote']}”" if e.get("did") else f"“{_telling(e['quote'])}”" for e in [e for e in row.evidence or () if e.get("quote")][:2])
    found = str((row.trial or {}).get("reason") or "").removeprefix("这一场").rstrip("。")
    when = {True: "上一场", False: "前面有一场"}.get(last, "")
    why = f"因为{when}{found}，比如{said}。" if found and said else f"因为{when}你说过{said}。" if said else ""
    return f"这一场会试一个新{'办法' if row.knob in WHOLE | {'hint', 'offer'} else '问法'}：{row.line}。{why}{share}"


def _telling(quote: str) -> str:
    """长长一段里，只念说明问题的那一句。"""
    from proofpilot.domain import guide

    parts = [p.strip(" ，,") for p in re.split(r"[。！？!?\n]+", quote) if p.strip(" ，,")] or [quote]
    line = next((p for p in parts if guide.wants(p) or guide.at_a_loss(p, "")), parts[0])
    return line if len(line) <= 30 else line[:30] + "……"


def quoted(row) -> list[str]:
    """卡片上的依据：说过的话和按过的按钮，长的只留说明问题的那一句。"""
    return list(dict.fromkeys(f"按了“{e['quote']}”" if e.get("did") else _telling(e["quote"]) for e in row.evidence or () if e.get("quote")))


def announced(plan) -> dict:
    """开场前和面试中给他看的那一条，没有要试的就是空的。"""
    return {"tryout": {k: tried[k] for k in ("id", "line", "notice")}} if (tried := (plan or {}).get("tryout")) else {}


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
    # 用过它的那几场删了，数出来的次数也一起去掉。面法跟着人走，别的投递里学来的也要查。
    owner = select(Mission.user_id).where(Mission.id == mission_id).scalar_subquery()
    plans = await db.scalars(select(Record).where(Record.mission_id == mission_id, Record.kind == "interview_plan"))
    over = {r.data.get("session_id") for r in plans if r.id in refs}
    for row in await db.scalars(select(Approach).where(Approach.user_id == owner).with_for_update()):
        counted = {k: v for k in ("tries", "used") if (v := (row.effect or {}).get(k)) and any(t["session_id"] in over for t in v)}
        if row.id not in gone and counted:
            row.effect = {**{k: v for k, v in row.effect.items() if k != "line" or row.effect.get("by") == "self"}, **{k: [t for t in v if t["session_id"] not in over] for k, v in counted.items()}}
    for row in rows:
        # 等他点头的那条，问他的话里也不再数删掉的那几答。
        if row.id not in gone and (seen := (row.trial or {}).get("counted")) and any(set(turns) & refs for turns in seen.values()):
            row.trial = {**row.trial, "counted": {s: left for s, turns in seen.items() if (left := [t for t in turns if t not in refs])}}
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
    if action in {"off", "drop"}:
        retire(row, "你说不用，照旧。" if asking(row) else "你停用了这一条。" if action == "off" else "你说不要这一条。")
        row.effect = {**{k: v for k, v in row.effect.items() if k != "ask"}, "by": "self"}
        return row
    if (row.trial or {}).get("breach"):
        raise StateConflictError(f"这一条排练时{row.trial['breach']}，不能打开。")
    others = await db.scalars(select(Approach).where(
        Approach.user_id == user_id, Approach.knob == row.knob, Approach.state.in_(("on", "trying")), Approach.id != row.id).with_for_update())
    for other in others:
        retire(other, f"你换成了“{row.line}”。")
    row.state, row.effect = "on", {**{k: v for k, v in (row.effect or {}).items() if k not in {"line", "ask"}}, "by": "self"}
    return row


def public(row: Approach) -> dict:
    trial, effect = row.trial or {}, row.effect or {}
    return {
        "id": row.id, "knob": row.knob, "value": row.value, "line": row.line,
        "why": trial.get("why", "") if row.state == "rejected" else trial.get("reason", ""),
        "quotes": quoted(row),
        "state": row.state, "trial": {k: trial.get(k) for k in ("mode", "tried", "changed", "wins", "ties", "losses", "before", "after", "pairs", "why") if k in trial},
        "tryout": {"notice": "" if asking(row) else notice(row, again=any(t.get("counts") for t in effect.get("tries") or ())), "ask": bool(effect.get("ask")), "question": _question(row),
                   "tries": [{k: t[k] for k in ("session_id", "used", "plain")} for t in effect.get("tries") or ()]} if row.state == "trying" else None,
        "effect": {k: v for k, v in effect.items() if k not in {"tries", "ask"}}, "session_id": row.session_id, "mission_id": row.mission_id,
        "created_at": format_utc_datetime(row.created_at),
    }
