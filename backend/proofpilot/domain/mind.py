"""脑内代码：问几道预测题，定位“你以为的代码”和实际代码差在哪一行。

题目、选项和结论都来自真实执行，模型只负责把题目说成人话（见mind_words）。这里负责归属、保存、幂等、撤回，以及发现差异之后的两条出路：
本人记错了就安排换个函数再验，代码写错了就给出按本人理解修改的补丁。
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException
from mindiff import (
    VERSION,
    Deck,
    Diagnosis,
    build_deck,
    coverage,
    difference,
    family_name,
    history,
    list_functions,
    next_question,
    recheck,
    replay,
    submit,
    verdict,
)
from mindiff.messages import Explained
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, delete, func, select
from sqlalchemy.exc import IntegrityError

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import UTC, format_utc_datetime, utc_now
from proofpilot.core.db import Base
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import beliefs, gaps, mind_sources, mind_words
from proofpilot.domain.mind_sandbox import Slot
from proofpilot.domain.models import Record
from proofpilot.domain.repository import owned

KEEP = 300
building: set[int] = set()


class MindSession(Base):
    """一次预测。deck是当时的代码与全部执行结果，之后仓库再变也能复核当时的结论。"""

    __tablename__ = "proofpilot_mind_sessions"
    __table_args__ = (UniqueConstraint("user_id", "request_id", name="uq_pp_mind_request"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=True, index=True)
    gap_id = Column(String(32), ForeignKey("proofpilot_gaps.id", ondelete="SET NULL"), nullable=True)
    request_id = Column(String(32), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    entry = Column(String(200), nullable=False)
    title = Column(String(200), nullable=False)
    lang = Column(String(8), nullable=False, default="zh")
    mode = Column(String(8), nullable=False, default="closed")
    origin = Column(JSON, nullable=False, default=dict)
    focus = Column(JSON, nullable=False, default=dict)
    deck = Column(JSON, nullable=False)
    answers = Column(JSON, nullable=False, default=list)
    state = Column(String(16), nullable=False, default="asking")
    result = Column(JSON, nullable=True)
    resolution = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


def refuse(error: Explained, lang: str) -> HTTPException:
    """问不了就说清楚哪里问不了，不给一个凑数的题目。"""
    return HTTPException(422, {"message": error.text(lang), "code": error.key})


def samples(lang: str = "zh") -> list[dict]:
    return [{"name": row["name"], "entry": row["entry"], "topic": row["topic"], "title": row.get("title_" + lang) or row["title_en"],
             "lines": row["source"].count("\n")} for row in mind_sources.samples().values()]


async def _usable(db, mission_id: str, functions: list[dict]) -> list[dict]:
    """本人在案卷里停用、撤回的代码不拿来出题。"""
    from proofpilot.domain import casefile  # 案卷要读对质记录，对质又用到这里

    return await casefile.usable(db, mission_id, functions)


async def project_functions(db, mission_id: str, user_id: int) -> list[dict]:
    """列出这份投递已读过的源码里可以问的函数。只用固定版本，不再联网。"""
    await owned(db, mission_id, user_id)
    scans = await db.scalars(select(Record).filter_by(mission_id=mission_id, kind="studio_scan").order_by(Record.created_at.desc()).limit(8))
    rows, seen, scans = [], set(), list(scans)
    found = await _usable(db, mission_id, [{**item, "scan_id": scan.id} for scan in scans for item in mind_sources.from_scan(scan.data)])
    for scan in scans:
        for item in (f for f in found if f["scan_id"] == scan.id):
            key = item["path"], item["entry"], item["source"]
            if key in seen:
                continue
            seen.add(key)
            rows.append({**{k: v for k, v in item.items() if k != "source"}, "scan_id": scan.id,
                         "repository": scan.data.get("repository", ""), "commit": (scan.data.get("commit") or "")[:8],
                         "example": scan.data.get("evidence_origin") == "example"})
    rows.sort(key=lambda r: (not r["cited"], -r["weight"]))
    return rows[:24]


async def resolve_source(db, body, user_id: int) -> tuple[str, dict, int | None]:
    """把请求里的来源换成源码、公开的来源说明和原文件行号。"""
    if body.sample:
        row = mind_sources.samples().get(body.sample)
        if row is None:
            raise ResourceNotFoundError("找不到这个示例。")
        return row["source"], {"kind": "sample", "name": body.sample, "path": row["file"]}, None
    if body.scan_id:
        if not body.mission_id:
            raise InvalidInputError("请先选择投递。")
        await owned(db, body.mission_id, user_id)
        scan = await db.scalar(select(Record).filter_by(id=body.scan_id, mission_id=body.mission_id, kind="studio_scan"))
        if scan is None:
            raise ResourceNotFoundError("这份源码已撤回或不属于当前投递。")
        item = next((f for f in mind_sources.from_scan(scan.data) if f["entry"] == body.entry and f["path"] == body.path), None)
        if item is None:
            raise ResourceNotFoundError("这份源码里没有保存这个函数，请粘贴代码试试。")
        if not await _usable(db, body.mission_id, [{**item, "scan_id": scan.id}]):
            raise ResourceNotFoundError("这段代码在“面试官知道什么”里停用或撤回了，这里也不再用。")
        refs = [scan.id, *(scan.data.get("scan_sources") or {}).get("material_ids", ())]
        return item["source"], {"kind": "scan", "path": item["path"], "repository": scan.data.get("repository", ""),
                                "commit": (scan.data.get("commit") or "")[:8], "refs": refs}, item["line"]
    if not body.source.strip():
        raise InvalidInputError("请先放入一段Python代码。")
    if body.mission_id:
        await owned(db, body.mission_id, user_id)
    return body.source.removeprefix(mind_sources.BOM), {"kind": "paste", "path": body.path or "snippet.py"}, None


def _weigh(deck: Deck, factors: dict[str, float]) -> dict:
    """把先验往本人常出错的类别上挪。只改变先问什么，判定标准不变。"""
    used = {}
    for item in deck.variants:
        factor = factors.get(item["family"], 1.0)
        if factor != 1.0:
            item["weight"] = round(item["weight"] * factor, 4)
            used[item["family"]] = factor
    return used


async def start(db, user_id: int, body, *, gap: gaps.Gap | None = None) -> MindSession:
    """执行一次探查并保存。相同请求编号回读原记录，不重复执行。"""
    source, origin, line = await resolve_source(db, body, user_id)
    focus, gap_id = (gap.family, gap.id) if gap else ("", None)
    fingerprint = hashlib.sha256(json.dumps([source, body.entry, body.mission_id, gap_id]).encode()).hexdigest()
    again = select(MindSession).where(MindSession.user_id == user_id, MindSession.request_id == body.request_id)
    prior = await db.scalar(again)
    if prior is not None:
        if prior.fingerprint != fingerprint:
            raise StateConflictError("这个请求编号已经用于另一段代码。")
        return prior
    count = await db.scalar(select(func.count()).select_from(MindSession).where(MindSession.user_id == user_id))
    if count >= KEEP:
        raise HTTPException(429, "保存的预测已达上限，请先删除一些旧记录。")
    factors, noted = await gaps.tendencies(db, user_id), await beliefs.noted(db, user_id)
    if user_id in building:
        raise HTTPException(429, "上一段代码还在执行，请稍等。")
    building.add(user_id)
    try:
        await db.rollback()  # 执行期间不占用数据库连接
        async with Slot():
            deck = await build_deck(source, body.entry, body.lang, rules=beliefs.rules(noted))
    except Explained as error:
        raise refuse(error, body.lang) from None
    finally:
        building.discard(user_id)
    if line is not None:
        deck.origin_line = line
    used = _weigh(deck, {} if focus else factors)
    if next_question(deck, Diagnosis(focus=focus)) is None:
        raise HTTPException(422, {"message": "这个函数的行为太简单，问不出有用的差别。换一个有分支、重试或外部调用的函数试试。", "code": "flat"})
    if origin.get("refs"):
        # 执行期间材料可能已被撤回，保存前再核对一次来源仍在。
        still = await db.scalar(select(Record.id).filter_by(id=origin["refs"][0], mission_id=body.mission_id))
        if still is None:
            raise StateConflictError("这份源码刚刚被撤回，没有保存。")
    row = MindSession(
        user_id=user_id, mission_id=body.mission_id, gap_id=gap_id, request_id=body.request_id, fingerprint=fingerprint, entry=deck.entry[:200],
        title=(body.title or deck.entry)[:200], lang=body.lang, mode=body.mode, origin=origin,
        focus={"family": focus, "factors": used, "plain": body.plain, "own": {f: r["title"] for f, r in noted.items() if any(v["family"] == f for v in deck.variants)}},
        deck=deck.dump(), answers=[], state="asking",
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        prior = await db.scalar(again)
        if prior is None or prior.fingerprint != fingerprint:
            raise StateConflictError("这个请求编号已经用于另一段代码。") from None
        return prior
    return row


def _piece(row: MindSession) -> dict:
    """这次预测用的是哪份扫描里的哪一段。本人贴进来的没有扫描编号。"""
    text = row.deck["function_text"]
    return {"scan_id": (row.origin.get("refs") or [None])[0], "path": row.origin.get("path", ""), "line": row.deck.get("origin_line"), "lines": text.count("\n") + 1, "source": text}


async def again(db, row: MindSession, request_id: str, mode: str) -> MindSession:
    """同一份代码再猜一次。执行结果可以沿用，作答从头开始，原来那次保留。"""
    _deck(row)
    prior = await db.scalar(select(MindSession).filter_by(user_id=row.user_id, request_id=request_id))
    if prior is not None:
        if prior.fingerprint != row.fingerprint:
            raise StateConflictError("这个请求编号已经用于另一段代码。")
        return prior
    from proofpilot.domain import casefile

    await casefile.require_code(db, row.mission_id, _piece(row))
    fresh = MindSession(
        user_id=row.user_id, mission_id=row.mission_id, request_id=request_id, fingerprint=row.fingerprint, entry=row.entry, title=row.title,
        lang=row.lang, mode=mode, origin=row.origin, focus={"family": "", "factors": {}, "plain": _plain(row), "own": _own(row)}, deck=row.deck, answers=[], state="asking",
    )
    db.add(fresh)
    await db.flush()
    return fresh


async def find(db, session_id: str, user_id: int, *, lock: bool = False) -> MindSession:
    query = select(MindSession).where(MindSession.id == session_id, MindSession.user_id == user_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("找不到这次预测。")
    return row


def _deck(row: MindSession) -> Deck:
    if row.deck.get("version") != VERSION:
        raise StateConflictError("这是旧版留下的记录，已经打不开了。重新选一次这个函数就好。")
    return Deck.load(row.deck)


def _state(row: MindSession) -> Diagnosis:
    return Diagnosis(answers=[dict(a) for a in row.answers], focus=(row.focus or {}).get("family", ""))


def _own(row: MindSession) -> dict[str, str]:
    """题目里有哪几种是本人在对质时说错、点过头的，连同它们的名字。"""
    return (row.focus or {}).get("own") or {}


def _named(row: MindSession, family: str) -> str:
    return _own(row).get(family) or family_name(family, row.lang)


def _plain(row: MindSession) -> bool:
    return bool((row.focus or {}).get("plain")) and row.lang == "zh"


async def words(row: MindSession, number: int) -> dict | None:
    """当前这道题的口语版。本人没同意发给模型、来不及或对不上时返回None。"""
    if not _plain(row) or row.state != "asking" or number != len(row.answers) + 1:
        return None
    deck, state = _deck(row), _state(row)
    question = next_question(deck, state)
    return await mind_words.wording(deck, state, question) if question else None


async def answer(db, row: MindSession, body) -> MindSession:
    """登记一次押注。同一题重复提交相同答案直接回读，内容不同则拒绝。"""
    if body.number <= len(row.answers):
        past = row.answers[body.number - 1]
        if past["scenario"] == body.scenario and past["choice"] == body.choice:
            return row
        raise StateConflictError("这道题已经答过了。")
    if row.state != "asking" or body.number != len(row.answers) + 1:
        raise StateConflictError("这次预测已经结束，或题目已在其他页面更新。")
    deck = _deck(row)
    state = _state(row)
    current = next_question(deck, state)
    if current is None or current["scenario"] != body.scenario:
        raise StateConflictError("题目已在其他页面更新，请刷新。")
    try:
        submit(deck, state, body.scenario, body.choice, body.sure)
    except Explained as error:
        raise refuse(error, row.lang) from None
    state.answers[-1].update(peeked=bool(body.peeked), ms=body.ms)
    if body.plain and (say := mind_words.known(mind_words.brief(deck, current))):
        state.answers[-1]["say"] = say  # 留下本人当时看到的那句话，复盘时用同一句
    row.answers = state.answers
    if next_question(deck, state) is None:
        await finish(db, row, deck)
    return row


async def finish(db, row: MindSession, deck: Deck | None = None) -> MindSession:
    """给出结论。没有答题就结束，不产生结论。"""
    if row.state != "asking":
        return row
    if not row.answers:
        raise StateConflictError("还没有作答，可以直接离开。")
    deck = deck or _deck(row)
    result = verdict(deck, row.answers, final=True)
    family = (row.focus or {}).get("family")
    if family and row.gap_id:
        gap = await db.scalar(select(gaps.Gap).where(gaps.Gap.id == row.gap_id, gaps.Gap.user_id == row.user_id).with_for_update())
        passed = recheck(deck, row.answers, family)
        if gap is not None:
            result["retest"] = gaps.settle(gap, passed, row.id) if passed is not None else "undecided"
    row.result, row.state = result, "done"
    return row


def _absolute(deck: Deck, line: int) -> int:
    """引擎给的行号从函数第一行数起，换算回原文件。"""
    return deck.origin_line + line - 1


def patch(deck: Deck, vid: str, path: str) -> str:
    """按本人的理解改代码。行号换算回原文件，可直接用git apply。"""
    before, after = deck.body().split("\n"), deck.body(vid).split("\n")
    shift = deck.origin_line - 1

    def moved(part: str) -> str:
        start, _, size = part[1:].partition(",")
        return f"{part[0]}{int(start) + shift}" + ("," + size if size else "")

    out = []
    for text in difflib.unified_diff(before, after, f"a/{path}", f"b/{path}", lineterm="", n=3):
        if text.startswith("@@"):
            old, new = text.split(" ")[1:3]
            text = f"@@ {moved(old)} {moved(new)} @@"
        out.append(text)
    return "\n".join(out) + "\n"


def _said(deck: Deck, item: dict, raw: dict) -> dict | None:
    """这道题当时的口语说法：情形、本人选的那句、真实结果那句。"""
    if not (say := raw.get("say")):
        return None
    lines = dict(zip(raw["options"], say["options"], strict=True))
    real = lines.get(deck.scenarios[raw["scenario"]]["base"], item["real_text"])
    return {"scene": say["scene"], "said": lines.get(raw["choice"], item["said_text"]), "real": real}


def _told(deck: Deck, row: MindSession) -> list[dict]:
    """逐题对照。有口语说法的优先用口语。"""
    rows = history(deck, row.answers)
    for item, raw in zip(rows, row.answers, strict=True):
        item["peeked"], item["say"] = raw.get("peeked", False), _said(deck, item, raw)
    return rows


def _shown(item: dict) -> dict:
    say = item["say"]
    return {"when": [say["scene"]], "said": say["said"], "real": say["real"]} if say else {"when": item["conditions"], "said": item["said_text"], "real": item["real_text"]}


async def resolve(db, row: MindSession, choice: str, note: str) -> MindSession:
    """差异不一定是人的错。三条出路都由本人选，系统不替他认错。"""
    if row.state != "done" or not row.result:
        raise StateConflictError("请先答完这几道题。")
    if row.resolution:
        if row.resolution["choice"] == choice:
            return row
        if row.resolution["choice"] == "memory":
            raise StateConflictError("已经记进错位清单了。想改主意，可以先从清单里删掉那一条。")
    if row.result["kind"] != "gap" and choice != "other":
        raise InvalidInputError("这次没有找到确定的差异。")
    if choice == "other":
        if len(note.strip()) < 4:
            raise InvalidInputError("请用一句话写下你当时是怎么想的。")
        row.resolution = {"choice": choice, "note": note.strip()[:600]}
        return row
    deck = _deck(row)
    item = deck.variant(row.result["variant"])
    shown = [_shown(h) for n, h in enumerate(_told(deck, row)) if n in row.result["evidence"]]
    if choice == "code":
        row.resolution = {
            "choice": choice, "patch": patch(deck, item["id"], row.origin.get("path") or "snippet.py"),
            "expect": [{"when": h["when"], "then": h["said"], "now": h["real"]} for h in shown],
        }
        return row
    rule = (await beliefs.noted(db, row.user_id)).get(item["family"])
    gap = await gaps.record(
        db, user_id=row.user_id, mission_id=row.mission_id, kind="code", thought=item["belief"], actual=item["fact"], family=item["family"],
        key=f"{item['family']}:{deck.source_hash}:{item['line']}",
        source={"type": "mind", "id": row.id, "title": row.title, "path": row.origin.get("path", ""), "line": _absolute(deck, item["line"]),
                "refs": row.origin.get("refs", []), **({"rule": rule} if rule else {})},
        evidence=shown,
    )
    row.resolution = {"choice": choice, "gap_id": gap.id}
    return row


async def run_again(row: MindSession, scenario: int, version: str) -> dict:
    """现场重跑一遍，返回走过的行。可以跑实际代码，也可以跑本人心里的那一版。"""
    if row.state != "done":
        raise StateConflictError("答完之后才能看执行过程。")
    deck = _deck(row)
    if not 0 <= scenario < len(deck.scenarios):
        raise InvalidInputError("没有这个场景。")
    knobs = deck.scenarios[scenario]["knobs"]
    if version == "mine":
        if (row.result or {}).get("kind") != "gap":
            raise InvalidInputError("这次没有找到确定的差异。")
        text = deck.variant(row.result["variant"])["text"]
        grown = len(text.split("\n")) - len(deck.text.split("\n"))
        deck = dataclasses.replace(deck, text=text, last_line=deck.last_line + grown)
    try:
        async with Slot():
            done = await replay(deck, knobs)
    except Explained as error:
        raise refuse(error, row.lang) from None
    return {"scenario": scenario, "version": version, "lines": done["lines"],
            "code": "\n".join(deck.text.split("\n")[deck.first_line - 1 : deck.last_line])}


def _when(value) -> str:
    return format_utc_datetime(value.replace(tzinfo=UTC) if value.tzinfo is None else value)


def _origin(value: dict) -> dict:
    return {k: v for k, v in (value or {}).items() if k != "refs"}


def view(row: MindSession) -> dict:
    deck = _deck(row)
    body = deck.body()
    out = {
        "id": row.id, "state": row.state, "title": row.title, "entry": row.entry, "lang": row.lang, "mode": row.mode, "mission_id": row.mission_id,
        "origin": _origin(row.origin), "code": {"text": body, "line": deck.origin_line}, "explored": deck.explored,
        "versions": len(deck.variants), "skipped": deck.skipped, "answered": len(row.answers),
        "focus": [_named(row, f) for f in (row.focus or {}).get("factors", {})][:3],
        "retest_of": row.gap_id, "created_at": _when(row.created_at),
    }
    if row.state == "asking":
        out["question"] = next_question(deck, _state(row))
        out["words"] = _plain(row) and (row.origin["kind"] == "sample" or get_settings().jiuwen_configured)
        return out
    marks = coverage(deck, row.answers)
    for mark in marks["rows"]:
        mark["line"], mark["family_name"] = _absolute(deck, mark["line"]), _named(row, mark["family"])
        mark.pop("id")
    result = dict(row.result or {})
    if result.get("kind") == "gap":
        item = deck.variant(result.pop("variant"))
        result.update(belief=item["belief"], fact=item["fact"], family=item["family"], family_name=_named(row, item["family"]), own=item["family"] in _own(row),
                      line=_absolute(deck, item["line"]), diff=difference(body, deck.body(item["id"])))
    result["rivals"] = [{"belief": v["belief"], "fact": v["fact"], "line": _absolute(deck, v["line"])}
                        for v in (deck.variant(k) for k in result.get("rivals", ()))]
    out.update(verdict=result, history=_told(deck, row), coverage=marks, resolution=row.resolution)
    return out


async def listing(db, user_id: int, mission_id: str | None = None) -> list[dict]:
    """列表不读deck，它可能有上百KB。"""
    s = MindSession
    query = select(s.id, s.title, s.entry, s.state, s.result, s.mission_id, s.origin, s.answers, s.resolution, s.created_at).where(s.user_id == user_id)
    if mission_id:
        query = query.where(s.mission_id == mission_id)
    return [{
        "id": row.id, "title": row.title, "entry": row.entry, "state": row.state, "kind": (row.result or {}).get("kind"),
        "mission_id": row.mission_id, "origin": _origin(row.origin), "answered": len(row.answers), "resolved": bool(row.resolution),
        "created_at": _when(row.created_at),
    } for row in await db.execute(query.order_by(s.created_at.desc()).limit(60))]


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """材料撤回后，删去引用它的预测和错位记录。"""
    rows = await db.execute(select(MindSession.id, MindSession.origin).where(MindSession.mission_id == mission_id))
    gone = [key for key, origin in rows if set((origin or {}).get("refs", ())) & refs]
    if gone:
        await db.execute(delete(MindSession).where(MindSession.id.in_(gone)))
    return len(gone) + await gaps.forget(db, mission_id=mission_id, refs=refs)


async def retest_sample(db, gap: gaps.Gap) -> str | None:
    """换一个没做过的函数，考同一类误解。都做过就从头轮换。"""
    names = beliefs.elsewhere(gap.family, (gap.source or {}).get("rule"))
    origins = await db.scalars(select(MindSession.origin).where(MindSession.user_id == gap.user_id))
    used = {o["name"] for o in origins if o.get("kind") == "sample"}
    pool = [name for name in names if name not in used] or names
    return pool[len(gap.history or ()) % len(pool)] if pool else None


def sample_entry(name: str) -> str:
    return mind_sources.samples()[name]["entry"]


def describe_functions(source: str, lang: str) -> list[dict]:
    try:
        return list_functions(source.removeprefix(mind_sources.BOM))
    except Explained as error:
        raise refuse(error, lang) from None
