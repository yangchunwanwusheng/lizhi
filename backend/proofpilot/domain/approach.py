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
    literal,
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
        from proofpilot.domain.approach_rules import words

        # 旧计划里存过当时的字数，短问统一按现场的上限。
        lines = [words("form", "short")[1] if (row["knob"], row["value"]) == ("form", "short") else row["say"]
                 for row in self.rows if row.get("say")]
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


def scoped(model, user_id, mission_id=None, *, material=None):
    """本人投递之间共享。示例只在自己那份投递中学、用和管理。"""
    data = Record.data
    demo = select(Record.mission_id).join(Mission).where(Mission.user_id == user_id, (
        (Record.kind == "dossier") & data["example"].as_boolean().is_(True)
        | (Record.kind == "interview_plan") & ((data["material"]["origin"].as_string() == "example")
                                               | data["material"]["dossier"]["example"].as_boolean().is_(True))))
    query = select(model).where(model.user_id == user_id)
    if material and (material.get("origin") == "example" or (material.get("dossier") or {}).get("example")):
        return query.where(model.mission_id == mission_id)
    if not mission_id:
        return query.where(model.mission_id.not_in(demo))
    return query.where((model.mission_id == mission_id) | (literal(mission_id).not_in(demo) & model.mission_id.not_in(demo)))


async def bind(db, user_id: int, plan: dict, *, mission_id=None, material=None) -> None:
    """开场时冻结。之后再停用或新增，都从下一场算起。"""
    if mode() == "off":
        return
    rows = await visible(db, list(await db.scalars(
        scoped(Approach, user_id, mission_id, material=material or plan.get("material")).where(Approach.state != "rejected").order_by(Approach.created_at))))
    found = [_frozen(r) for r in rows if r.state == "on"]
    # 一场只试一条，等他点头的不算。试过一场的先试完，再挑每一问都看得出来的，等他卡住才用得上的往后放。
    if waiting := sorted((r for r in rows if r.state == "trying" and not (r.effect or {}).get("ask")),
                         key=lambda r: (-len((r.effect or {}).get("tries") or ()), r.knob in WHOLE, r.knob in {"hint", "offer"})):
        row = waiting[0]
        again = sum(bool(t.get("counts")) for t in (row.effect or {}).get("tries") or ())
        # 第二场从“不用”开始，免得新问法总占着第一问。
        order = [] if row.knob in WHOLE else [(n + again) % 2 == 0 for n in range(ORDER)]
        plan["tryout"] = {**_frozen(row), "order": order, "notice": notice(row, last=row.latest, again=bool(again))}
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
    from proofpilot.domain.approach_rules import ASKED, describe

    trial = row.trial or {}
    if not asking(row) or not (seen := trial.get("counted")):
        return None
    return {"when": "上一场" if getattr(row, "latest", False) else "前面有一场",
            "saw": describe(seen, again=trial.get("again"), asking=True), "rank": ASKED.index((row.knob, row.value))}


def effective_turns(records, choices):
    """学习、试用和复盘只读本人还认的版本。更正后的话没有当时那份判断。"""
    from proofpilot.api.routers.studio import _interview_turns
    from proofpilot.domain import casefile

    for turn in casefile.spoken(_interview_turns(records), choices):
        if turn.get("retracted") or turn.get("corrected_by"):
            continue
        if turn.get("muted") or casefile.ruling(choices, turn["turn_id"], ahead=True)[0] != "on":
            # 留下空位，免得把后面一道同题的回答接到这一问上。
            yield {"turn_id": turn["turn_id"], "session_id": turn.get("session_id"), "muted": True}
            continue
        if turn.get("revised_at"):
            decision = turn.get("decision") or {}
            turn = {**turn, "control_text": "", "decision": {k: decision[k] for k in ("tryout", "reply") if k in decision}}
        yield turn


@dataclass
class History:
    choices: dict
    sessions: dict
    removed: set
    masked: frozenset = frozenset()


async def history(db, user_id, *, recent=(), removed=frozenset()) -> History:
    """批量读最近两场和有改动的场次。答题编号全局唯一，投递仍按本人隔离。"""
    from proofpilot.domain import casefile

    choice = casefile.CaseChoice
    rows = list(await db.scalars(select(choice).where(
        choice.user_id == user_id, choice.item_id.startswith("past:") | choice.item_id.startswith("live:") | (choice.state == "withdrawn"))))
    choices = {c.item_id: c for c in rows if c.item_id.startswith(("past:", "live:"))}
    refs = {k.split(":", 1)[1] for k, c in choices.items() if c.text or c.state != "on"} | set(removed)
    sessions = {sid: [] for sid in recent}
    if refs:
        sessions.update({sid: [] for sid in await db.scalars(select(Record.data["session_id"].as_string()).join(Mission).where(
            Mission.user_id == user_id, Record.id.in_(refs))) if sid})
    if sessions:
        records = list(await db.scalars(select(Record).join(Mission).where(
            Mission.user_id == user_id, Record.kind == "counterfactual_turn", Record.data["session_id"].as_string().in_(sessions),
        ).order_by(Record.created_at, Record.id)))
        for t in effective_turns([r for r in records if r.id not in removed], choices):
            sessions[t["session_id"]].append(t)
    return History(choices, sessions, set(removed), frozenset(c.mission_id for c in rows if c.state == "withdrawn"))


def _borne_out(row, past: History) -> bool:
    """去掉失效的原话和排练，再按还算数的轮次生成依据。"""
    from proofpilot.domain import casefile
    from proofpilot.domain.approach_rules import GATHERED, Facts, counted, describe, enough, signs_in, spoken

    def stands(turn_id):
        return turn_id not in past.removed and casefile.basis(past.choices, [turn_id], made=row.created_at) == "on"

    def remaining(seen):
        return {s: live for s, turns in seen.items() if (live := [t for t in turns if stands(t)])}

    def together(seen, earlier):
        return {s: [*seen.get(s, ()), *earlier.get(s, ())] for s in seen.keys() | earlier.keys()}

    left = [e for e in row.evidence or () if stands(e["turn_id"])]
    if row.evidence and not left:
        return False
    trial = dict(row.trial or {})
    was = trial.get("counted") or {}
    earlier = trial.get("earlier") or {}
    if row.session_id in past.sessions and row.knob != "minutes" and trial.get("mode") in {"blind", "ungated", "untried"}:
        # 前一答去掉以后，紧接着的那答也可能不再是“提示后答出”。
        turns = [t for t in past.sessions[row.session_id] if spoken(t) and t.get("stage_id") != "questions"]
        signals = signs_in(turns)
        for mark in ("best", "awkward"):
            for turn in was.get(mark, ()):
                if turn in signals:
                    signals[turn] |= {mark}
        if row.knob == "level" and row.value == 2:
            # 回到中档可能是升也可能是降，只核对原来有依据的那一边。
            current = {s: [t for t in turns if s in signals.get(t, ())] for s, turns in was.items()}
        else:
            current = counted(signals, row.knob, row.value, Facts({}, signals))
    else:
        current = was
    if was or current or trial.get("mode") == "blind" and row.session_id in past.sessions:
        trial["counted"], trial["earlier"] = remaining(current), remaining(earlier)
        trial["again"] = bool(trial["earlier"])
        seen = describe(trial["counted"], again=trial["again"])
        trial["reason"] = f"这一场{seen}。" if seen else ""
    if pairs := trial.get("pairs"):
        kept = [(p, t) for p, t in zip(pairs, trial.get("turns") or (), strict=False) if stands(t)]
        trial["pairs"], trial["turns"] = [p for p, _ in kept], [t for _, t in kept]
        trial = {k: v for k, v in trial.items() if k not in {"before", "after"}} | ({k: trial["pairs"][0][k] for k in ("before", "after")} if trial["pairs"] else {})
        if len(kept) < len(pairs) and "changed" in trial:
            results = [p["result"] for p, _ in kept if p.get("result")]
            trial.update(tried=len(kept), changed=len(results), wins=results.count("win"), losses=results.count("loss"), ties=results.count("tie"), why="")
    row.trial, row.evidence = trial, left
    if asking(row) or row.state == "trying" and was and row.knob in GATHERED:
        return bool(left and trial.get("counted")) and enough(
            row.knob, row.value, together(was, earlier), together(trial["counted"], trial["earlier"]))
    return True


def recount(row, past: History, gone=frozenset()):
    """删场、改口和撤回都用原来的结算规则。"""
    from proofpilot.domain import approach_study, tryout

    effect = row.effect or {}
    tries = effect.get("tries") or ()
    if (effect.get("by") == "tryout" and not tries) or any(t["session_id"] in past.sessions or t["session_id"] in gone for t in tries):
        fresh, said = [], ""
        for t in tries:
            sid = t["session_id"]
            if sid in gone:
                continue
            if sid in past.sessions:
                pairs = tryout.pairs({"session_id": sid, "tryout": {"id": row.id}}, past.sessions[sid])
                t = tryout.result(sid, pairs)
                said = said or tryout.complaint(pairs)
            fresh.append(t)
        tryout.decide(row, fresh, said)
    if row.session_id in past.sessions and effect.get("base"):
        row.effect = {**row.effect, "base": approach_study.measure(past.sessions[row.session_id])}
    if used := effect.get("used"):
        seen = []
        for u in used:
            sid = u["session_id"]
            if sid in gone:
                continue
            if sid in past.sessions:
                u = {"session_id": sid, **approach_study.measure(past.sessions[sid])}
            if u["answers"] >= 2:
                seen.append(u)
        approach_study.review(row, seen)


def _frozen(row) -> dict:
    return {k: getattr(row, k) for k in ("id", "knob", "value", "line", "say")}


async def visible(db, rows, *, past=None) -> list:
    """开场、学习和管理共用的有效面法。读时不动原记录。"""
    from proofpilot.domain import casefile

    if not rows:
        return []
    past = past or await history(db, rows[0].user_id)
    out, known, latest = [], {}, None
    if waiting := next((r for r in rows if r.state == "trying" or (r.effect or {}).get("by") == "tryout"), None):
        latest = await db.scalar(scoped(Study, waiting.user_id, waiting.mission_id).with_only_columns(Study.session_id).order_by(Study.created_at.desc()).limit(1))
    for row in rows:
        kept = SimpleNamespace(**{c.key: getattr(row, c.key) for c in Approach.__table__.columns})
        kept.latest = row.session_id == latest
        recount(kept, past)
        if not _borne_out(kept, past):
            continue
        if row.mission_id in past.masked:
            if row.mission_id not in known:
                _, known[row.mission_id] = await casefile.withdrawn(db, row.mission_id)
            veil = known[row.mission_id]
            kept.trial, kept.effect = veil(kept.trial), veil(kept.effect or {})
        out.append(kept)
    reconcile(out, {r.id for r in rows} - {r.id for r in out})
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
    owner = await db.scalar(select(Mission.user_id).where(Mission.id == mission_id))
    over = set(await db.scalars(select(Record.data["session_id"].as_string()).where(
        Record.mission_id == mission_id, Record.kind == "interview_plan", Record.id.in_(refs))))
    past = await history(db, owner, removed=refs)
    gone, remaining = [], []
    deleted = History({}, past.sessions, refs)
    for row in await db.scalars(scoped(Approach, owner, mission_id).with_for_update()):
        previous = (row.trial or {}).get("earlier") or {}
        affected = row.mission_id == mission_id or any(refs.intersection(ids) for ids in previous.values())
        if row.session_id in over or affected and not _borne_out(row, deleted):
            gone.append(row.id)
            continue
        recount(row, past, over)
        remaining.append(row)
    if gone:
        await db.execute(delete(Approach).where(Approach.id.in_(gone)))
    reconcile(remaining, gone)
    studies = await db.scalars(select(Study).where(Study.mission_id == mission_id).with_for_update())
    if finished := [s.id for s in studies if s.session_id in over or set(s.refs or ()) & refs]:
        await db.execute(delete(Study).where(Study.id.in_(finished)))
    return len(gone)


def retire(row, line: str, *, by: str) -> None:
    """本人拒绝、换下和自动停用分开记。重算同一次停用不延后重试时间。"""
    from proofpilot.domain.casefile import stamped

    effect = row.effect or {}
    stopped = (effect.get("stopped_at") or stamped(utc_now())) if by in {"tryout", "review"} else ""
    row.state = "off"
    row.effect = {**{k: v for k, v in effect.items() if k not in {"ask", "stopped_at", "restored_for", "replaced_by"}},
                  "line": line, "by": by, **({"stopped_at": stopped} if stopped else {})}


def blocked(rows, plan):
    """本人停掉的等本人开口。自动停用后，只能凭后来场次的新依据再提。"""
    from proofpilot.domain.approach_rules import same
    from proofpilot.domain.casefile import stamped

    stopped, tried = set(), set()
    for row in rows:
        if row.state != "off":
            continue
        key = row.knob, same(row.value)
        if row.effect.get("by") == "self":
            stopped.add(key)
        elif row.effect.get("stopped_at", "") >= stamped(plan.created_at):
            tried.add(key)
    return frozenset(stopped), frozenset(tried)


def siblings(row):
    """同一方向不能既多问又少问。"""
    return Approach.knob.in_(("focus", "avoid")) if row.knob in {"focus", "avoid"} else Approach.knob == row.knob


def conflicts(knob, value, other_knob, other_value):
    return knob == other_knob or {knob, other_knob} == {"focus", "avoid"} and value == other_value


def replace(row, others):
    """保存真正用过的上一版。候选和试用不进回退链。"""
    previous = None
    for old in others:
        if old.id == row.id or old.state not in {"on", "trying"} or not conflicts(row.knob, row.value, old.knob, old.value):
            continue
        if old.state == "on":
            previous = old.id
        retire(old, f"换成了“{row.line}”。", by="replaced")
        if old.id == previous:
            old.effect = {**old.effect, "replaced_by": row.id}
    row.effect = {k: v for k, v in (row.effect or {}).items() if k not in {"line", "ask", "stopped_at", "restored_for", "replaced_by", "previous"}}
    if previous:
        row.effect = {**row.effect, "previous": previous}
    row.state = "on"


def reconcile(rows, gone=()):
    """新版本停用就恢复它换下的那一条。停用依据消失时一起复原。"""
    by_id = {r.id: r for r in rows}
    for row in rows:
        if row.state != "on":
            continue
        old = by_id.get(row.effect.get("previous"))
        if old and old.state == "on" and old.effect.get("restored_for") == row.id:
            retire(old, f"换成了“{row.line}”。", by="replaced")
            old.effect = {**old.effect, "replaced_by": row.id}
    for old in rows:
        if old.state != "off" or not (key := old.effect.get("replaced_by")):
            continue
        newer = by_id.get(key)
        if key not in gone and (not newer or newer.state == "on" or newer.effect.get("by") == "replaced"):
            continue
        if any(r.state == "on" and conflicts(r.knob, r.value, old.knob, old.value) for r in rows):
            continue
        old.state = "on"
        old.effect = {**{k: v for k, v in old.effect.items() if k not in {"line", "by", "replaced_by"}}, "restored_for": key}


async def choose(db, user_id: int, approach_id: str, action: str, *, related=None) -> Approach | None:
    """本人说了算：停用、重新用上，或者忘掉。都从下一场算起。"""
    row = await db.scalar(select(Approach).where(Approach.id == approach_id, Approach.user_id == user_id).with_for_update())
    if row is None:
        raise ResourceNotFoundError("找不到这一条。")
    others = list(await db.scalars(scoped(Approach, user_id, row.mission_id).where(
        siblings(row), Approach.id != row.id).with_for_update()))
    if action in {"off", "drop", "forget"}:
        retire(row, "你说不用，照旧。" if asking(row) else "你停用了这一条。" if action == "off" else "你说不要这一条。", by="self")
        reconcile([row, *others])
    elif (row.trial or {}).get("breach"):
        raise StateConflictError(f"这一条排练时{row.trial['breach']}，不能打开。")
    elif row.state != "on":
        replace(row, others)
        row.effect = {**{k: v for k, v in row.effect.items() if k != "used"}, "by": "self"}
    if related is not None:
        related.extend(r for r in others if db.is_modified(r))
    if action == "forget":
        await db.delete(row)
        return None
    return row


def public(row: Approach) -> dict:
    trial, effect = row.trial or {}, row.effect or {}
    return {
        "id": row.id, "knob": row.knob, "value": row.value, "line": row.line,
        "why": trial.get("why", "") if row.state == "rejected" else trial.get("reason", ""),
        "quotes": quoted(row),
        "state": row.state, "trial": {k: trial.get(k) for k in ("mode", "tried", "changed", "wins", "ties", "losses", "before", "after", "pairs", "why") if k in trial},
        "tryout": {"notice": "" if asking(row) else notice(row, last=getattr(row, "latest", None), again=any(t.get("counts") for t in effect.get("tries") or ())), "ask": bool(effect.get("ask")), "question": _question(row),
                   "tries": [{k: t[k] for k in ("session_id", "used", "plain")} for t in effect.get("tries") or ()]} if row.state == "trying" else None,
        "effect": {k: v for k, v in effect.items() if k in {"by", "line", "used", "base"}}, "session_id": row.session_id, "mission_id": row.mission_id,
        "created_at": format_utc_datetime(row.created_at),
    }
