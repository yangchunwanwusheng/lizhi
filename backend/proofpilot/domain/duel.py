"""当场对质：你说一句，代码来对。

一段话先拆成能单独核对的几句，检查员把每句写成检查，复核员只看程序的表现。这里不相信任何一方给出的结论：
检查重新核对一遍，反例、没说出口的前提、撑着这句话的行，都由执行记录算出；两人意见不合时交给本人定夺。
反过来，面试官也会说几句关于这段代码的话，真假由执行决定，看你会不会跟着点头。
"""

from __future__ import annotations

import asyncio
import json
from functools import partial
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from mindiff import Bench, build_bench, cases, check, difference, pick, propose, replay, ruling
from mindiff.messages import Explained
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, delete, func, select
from sqlalchemy.exc import IntegrityError

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base, db_manager
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import gaps, mind, relay
from proofpilot.domain.mind_sandbox import Slot
from proofpilot.domain.models import Record

KEEP, ROUND = 60, 5
WHY = {
    "timeout": "检查员想得太久，这次没有结论。原话还在，可以再来一次。",
    "busy": "检查员都在忙，请稍后再试。",
    "connect": "没连上模型服务，请稍后再试。",
    "offline": "还没有接上模型，暂时听不懂你自己说的话。可以先让面试官说，看你能不能挑出错来。",
    "failed": "这次没有核完。原话还在，可以再来一次。",
    "stopped": "这次没有核完。原话还在，可以再来一次。",
}


class Board(Base):
    """一个函数的执行记录。对着它说多少句话都不用重新执行。"""

    __tablename__ = "proofpilot_duel_boards"
    __table_args__ = (UniqueConstraint("user_id", "fingerprint", name="uq_pp_duel_board"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=True, index=True)
    fingerprint = Column(String(64), nullable=False)
    title = Column(String(200), nullable=False)
    origin = Column(JSON, nullable=False, default=dict)
    bench = Column(JSON, nullable=False)
    hints = Column(JSON, nullable=False, default=list)
    rounds = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


class Duel(Base):
    """对着代码说的一段话。log存智能体各步的原始产出，results由执行记录重新算出。"""

    __tablename__ = "proofpilot_duels"
    __table_args__ = (UniqueConstraint("user_id", "request_id", name="uq_pp_duel_request"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    board_id = Column(String(32), ForeignKey("proofpilot_duel_boards.id", ondelete="CASCADE"), nullable=False, index=True)
    previous_id = Column(String(32), ForeignKey("proofpilot_duels.id", ondelete="SET NULL"), nullable=True)
    request_id = Column(String(32), nullable=False)
    text = Column(Text, nullable=False)
    bet = Column(String(8), nullable=False, default="")
    log = Column(JSON, nullable=False, default=dict)
    scopes = Column(JSON, nullable=False, default=dict)
    state = Column(String(16), nullable=False, default="running")
    why = Column(String(32), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


async def open_board(db, user_id: int, body) -> Board:
    """执行一次函数，收下全部情形。同一段代码只执行一次。"""
    source, origin, line = await mind.resolve_source(db, body, user_id)
    fingerprint = sha256(json.dumps([source, body.entry, body.mission_id, body.lang]).encode()).hexdigest()
    prior = await db.scalar(select(Board).filter_by(user_id=user_id, fingerprint=fingerprint))
    if prior is not None:
        return prior
    if user_id in mind.building:
        raise HTTPException(429, "上一段代码还在执行，请稍等。")
    mind.building.add(user_id)
    try:
        await db.rollback()  # 执行期间不占用数据库连接
        async with Slot():
            bench = await build_bench(source, body.entry, body.lang)
        said = await asyncio.to_thread(propose, bench)
    except Explained as error:
        raise mind.refuse(error, body.lang) from None
    finally:
        mind.building.discard(user_id)
    if line is not None:
        bench.origin_line = line
    if origin.get("refs") and await db.scalar(select(Record.id).filter_by(id=origin["refs"][0], mission_id=body.mission_id)) is None:
        raise StateConflictError("这份源码刚刚被撤回，没有保存。")
    row = Board(user_id=user_id, mission_id=body.mission_id, fingerprint=fingerprint, title=(body.title or bench.entry)[:200], origin=origin,
                bench=bench.dump(), hints=[s["text"] for s in pick(said, 4, fingerprint)], rounds=[])
    try:
        async with db.begin_nested():
            db.add(row)
    except IntegrityError:
        return await db.scalar(select(Board).filter_by(user_id=user_id, fingerprint=fingerprint))
    old = list(await db.scalars(select(Board.id).where(Board.user_id == user_id).order_by(Board.updated_at.desc()).offset(KEEP)))
    if old:
        await db.execute(delete(Board).where(Board.id.in_(old)))
    return row


async def find_board(db, board_id: str, user_id: int, *, lock: bool = False) -> Board:
    query = select(Board).where(Board.id == board_id, Board.user_id == user_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("找不到这段代码的记录。")
    return row


async def find(db, duel_id: str, user_id: int, *, lock: bool = False) -> Duel:
    query = select(Duel).where(Duel.id == duel_id, Duel.user_id == user_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("找不到这次对质。")
    return row


async def say(db, board: Board, body) -> Duel:
    prior = await db.scalar(select(Duel).filter_by(user_id=board.user_id, request_id=body.request_id))
    if prior is not None:
        return prior
    relay.admit(WHY)
    if body.previous_id and (await find(db, body.previous_id, board.user_id)).board_id != board.id:
        raise InvalidInputError("上一次说的是另一段代码。")
    row = Duel(user_id=board.user_id, board_id=board.id, previous_id=body.previous_id, request_id=body.request_id, text=body.text.strip(), bet=body.bet)
    try:
        async with db.begin_nested():
            db.add(row)
    except IntegrityError:
        return await db.scalar(select(Duel).filter_by(user_id=board.user_id, request_id=body.request_id))
    board.updated_at = utc_now()
    return row


def launch(row: Duel, board: Board) -> None:
    payload = {"request_id": uuid4().hex, "claim": row.text, "bench": board.bench}
    relay.launch(Duel, row.id, row.log, "/duel", payload, partial(fold, Bench(**board.bench)), _finish)


def fold(bench: Bench, log: dict, item: dict) -> dict:
    """并入一条事件。一句话核完时立刻用执行记录重新裁定，不等其他句。"""
    log, kind = dict(log), item["event"]
    if kind == "parts":
        log["parts"] = item["items"]
        log["results"] = {p["id"]: judge(bench, p, ()) for p in item["items"] if not p["checkable"]}
    elif kind == "settled":
        part = next((p for p in log.get("parts", ()) if p["id"] == item["part"]), None)
        if part is not None:
            log["results"] = {**log.get("results", {}), part["id"]: judge(bench, part, log.get("steps", ()))}
    elif kind == "end":
        log.update(usage=item.get("usage"), model=item.get("model"))
    elif item.get("part"):
        log["steps"] = [*log.get("steps", ()), item]
    return log


async def _finish(duel_id: str, log: dict) -> None:
    if not log.get("parts") or all(r["kind"] == "lost" for r in log.get("results", {}).values()):
        raise relay.Lost("failed")
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(Duel).where(Duel.id == duel_id).with_for_update())
        if row is not None:
            row.log, row.state = log, "done"
            await db.commit()


def judge(bench: Bench, part: dict, steps, covers: bool | None = None) -> dict:
    """一句话站不站得住。covers是本人对范围的说明：有争议的那种情形算不算在这句话里。"""
    out = {"id": part["id"], "text": part["text"]}
    if not part["checkable"]:
        return {**out, "kind": "opinion", "about": part.get("about", "")}
    mine = [s for s in steps if s["part"] == part["id"]]
    tries = [{k: s.get(k, "") for k in ("n", "reading", "when", "expect", "status", "message", "matched", "broken")} for s in mine if s["event"] == "try"]
    out["tries"] = tries
    last = next((t for t in reversed(tries) if t["status"] in {"supported", "refuted"}), None)
    if last is None:
        if any(s["event"] == "lost" for s in mine):
            return {**out, "kind": "lost"}
        return {**out, "kind": "unchecked", "said": next((s.get("said", "") for s in mine if s["event"] == "unchecked"), "")}
    result = check(bench, last["when"], last["expect"])
    shown = cases(result)
    texts = {(s["n"], c["id"]): c["text"] for s in mine if s["event"] == "cases" for c in s["items"]}
    opinions = {texts.get((s["n"], x["id"])): x for s in mine if s["event"] == "review" for x in s["items"]}
    labels = {c["id"]: opinions[c["text"]]["label"] for c in shown if c["text"] in opinions}
    if covers is not None:
        labels.update({c["id"]: "breaks" if covers else "silent" for c in shown if c["role"] in {"counter", "outside"}})
    rule = ruling(result, shown, labels)
    kind, proof, limits = rule["kind"], rule.get("proof") or [], result.get("premises") or []
    if kind == "disputed":
        proof = rule["about"]
        if covers is None:
            kind = "ask" if rule["why"] in {"strict", "narrow"} else "unclear"
        elif covers:
            kind = "partial" if rule["why"] == "narrow" else "unclear"
        else:
            kind = "holds" if limits else "unclear"
    out.update(
        kind=kind, why=rule.get("why", ""), reading=last["reading"], when=last["when"], expect=last["expect"],
        matched=result["matched"], total=result["total"], broken=result["broken"], covers=covers,
        proof=[_case(c) for c in proof[:3]], limits=[p["without"] for p in limits],
        review=[{"text": c["text"], "label": labels.get(c["id"], ""), "because": (opinions.get(c["text"]) or {}).get("because", "")} for c in shown],
    )
    if result["status"] == "supported":
        out["unsaid"] = [_case(c) for c in (*rule.get("unsaid", ()), *(e for e in result["outside"] if e["view"]["kind"] == "hang"))][:2] if kind == "holds" else []
    if kind in {"holds", "partial"} and result.get("killed"):
        out["props"] = _props(bench, result["killed"])
    if kind in {"fails", "partial"} and result.get("mends"):
        near = result["mends"][0]
        body = next(v["text"] for v in bench.variants if v["id"] == near["id"])
        out["mend"] = {"line": bench.origin_line + near["line"] - 1, "belief": near["belief"], "fact": near["fact"], "family": near["family"],
                       "diff": difference(bench.function_text, _function(bench, body), context=1)}
    return out


def _function(bench: Bench, text: str) -> str:
    rows = text.split("\n")
    return "\n".join(rows[bench.first_line - 1: bench.last_line + len(rows) - len(bench.text.split("\n"))])


def _case(c: dict) -> dict:
    return {"conditions": c["conditions"], "view": c["view"], "remark": c.get("remark", ""), "scenario": c["scenario"], "text": c["text"]}


def _props(bench: Bench, killed: list[dict]) -> list[dict]:
    """撑着这句话的行：把它改掉，这句话就不成立了。"""
    rows: dict[int, dict] = {}
    for v in killed:
        row = rows.setdefault(v["line"], {"line": bench.origin_line + v["line"] - 1, "count": 0, "belief": v["belief"], "example": v["example"]["text"],
                                          "conditions": v["example"]["conditions"]})
        row["count"] += 1
    return sorted(sorted(rows.values(), key=lambda r: -r["count"])[:3], key=lambda r: r["line"])


async def settle_scope(db, row: Duel, part_id: str, covers: bool) -> None:
    """意思由本人说了算，事实由执行说了算。"""
    if row.state != "done" or part_id not in (row.log.get("results") or {}):
        raise StateConflictError("等这句核完再说明。")
    if row.log["results"][part_id]["kind"] not in {"ask", "partial", "holds", "fails", "unclear"}:
        raise InvalidInputError("这句不需要说明范围。")
    board = await find_board(db, row.board_id, row.user_id)
    part = next(p for p in row.log["parts"] if p["id"] == part_id)
    row.scopes = {**(row.scopes or {}), part_id: covers}
    row.log = {**row.log, "results": {**row.log["results"], part_id: judge(Bench(**board.bench), part, row.log.get("steps", ()), covers)}}


BETTER = {"holds": 3, "partial": 2, "ask": 1, "unclear": 1, "fails": 0}


async def view(db, row: Duel) -> dict:
    log = row.log or {}
    parts = [{"id": p["id"], "text": p["text"], **(log.get("results") or {}).get(p["id"], {"kind": "pending", "step": _step(log, p["id"])})}
             for p in log.get("parts", ())]
    out = {
        "id": row.id, "board_id": row.board_id, "state": row.state, "text": row.text, "bet": row.bet, "previous": row.previous_id, "parts": parts,
        "why": WHY.get(row.why, WHY["failed"]) if row.state == "failed" else "", "model": log.get("model"), "usage": log.get("usage"),
        "created_at": format_utc_datetime(relay.aware(row.created_at)),
    }
    if row.state == "done":
        checked = [p["kind"] for p in parts if p["kind"] in BETTER]
        out["score"] = {"holds": checked.count("holds"), "checked": len(checked)}
        out["kept"] = sorted(await _kept(db, row, parts))
        if row.previous_id and (before := await db.get(Duel, row.previous_id)) and before.state == "done":
            kinds = [r["kind"] for r in before.log["results"].values() if r["kind"] in BETTER]
            out["before"] = {"text": before.text, "holds": kinds.count("holds"), "checked": len(kinds)}
    return out


def _step(log: dict, part_id: str) -> str:
    """等待时告诉本人走到哪了。"""
    seen = [s for s in log.get("steps", ()) if s["part"] == part_id]
    if not seen:
        return "write"
    return {"try": "run", "cases": "review", "review": "review", "ruling": "rewrite"}.get(seen[-1]["event"], "write")


def _key(board: Board, text: str) -> str:
    return f"{board.fingerprint}:{text}"


async def _kept(db, row: Duel, parts: list[dict]) -> set[str]:
    board = await db.get(Board, row.board_id)
    keys = {sha256(f"claim:{board.mission_id or ''}:{_key(board, p['text'])}".encode()).hexdigest(): p["id"] for p in parts}
    found = await db.scalars(select(gaps.Gap.key).where(gaps.Gap.user_id == row.user_id, gaps.Gap.key.in_(list(keys)), gaps.Gap.state != "archived"))
    return {keys[k] for k in found}


async def keep(db, row: Duel, part_id: str) -> gaps.Gap:
    """说错的那句记进错位清单，到期换几句同一处的话再考。"""
    found = (row.log.get("results") or {}).get(part_id)
    if row.state != "done" or found is None:
        raise StateConflictError("等这句核完再记。")
    if found["kind"] not in {"fails", "partial"}:
        raise InvalidInputError("这句没有站不住的地方，不用记。")
    board = await find_board(db, row.board_id, row.user_id)
    proof = found["proof"][0] if found["proof"] else {"conditions": [], "text": ""}
    mend = found.get("mend") or {}
    return await _record(db, board, found["text"], proof["text"].split(" → ", 1)[-1] or "实际不是这样", mend.get("family", ""), mend.get("line"),
                         [{"when": proof["conditions"], "said": found["text"], "real": proof["text"].split(" → ", 1)[-1]}], row.id)


async def _record(db, board: Board, thought, actual, family, line, evidence, ref) -> gaps.Gap:
    return await gaps.record(
        db, user_id=board.user_id, mission_id=board.mission_id, kind="claim", thought=thought, actual=actual, family=family, key=_key(board, thought), evidence=evidence,
        source={"type": "duel", "id": ref, "board": board.id, "title": board.title, "path": board.origin.get("path", ""), "line": line, "refs": board.origin.get("refs", [])})


async def new_round(db, board: Board, gap: gaps.Gap | None = None) -> dict:
    """面试官说几句关于这段代码的话，有真有假。复验时只围着上次说错的地方出。"""
    current = board.rounds[-1] if board.rounds else None
    if current and any("stance" not in x for x in current["items"]) and current.get("gap_id") == (gap.id if gap else None):
        return current
    bench = Bench(**board.bench)
    said = await asyncio.to_thread(propose, bench)
    used = {x["text"] for r in board.rounds for x in r["items"]}
    if gap is not None:
        line = (gap.source or {}).get("line")
        close = [s for s in said if (line and bench.origin_line + s["line"] - 1 == line) or (gap.family and s["family"] == gap.family)]
        said = close if {s["truth"] for s in close} == {True, False} else said
    chosen = pick(said, 2 if gap else ROUND, board.fingerprint + str(len(board.rounds)), used)
    if len(chosen) < 2 or all(c["truth"] for c in chosen):
        raise HTTPException(422, "这个函数能说错的地方太少，换一个有分支或外部调用的。")
    fresh = {"id": uuid4().hex, "gap_id": gap.id if gap else None, "at": format_utc_datetime(utc_now()), "items": chosen}
    board.rounds = [*board.rounds, fresh][-20:]
    return fresh


async def answer_round(db, board: Board, round_id: str, number: int, agree: bool) -> dict:
    """点头还是反驳。揭晓之后不能改。"""
    rounds = [dict(r) for r in board.rounds]
    found = next((r for r in rounds if r["id"] == round_id), None)
    if found is None or not 0 <= number < len(found["items"]):
        raise ResourceNotFoundError("找不到这句话。")
    items = [dict(x) for x in found["items"]]
    if "stance" in items[number]:
        if items[number]["stance"] is agree:
            return found
        raise StateConflictError("这句已经答过了。")
    if any("stance" not in x for x in items[:number]):
        raise StateConflictError("请按顺序回答。")
    items[number]["stance"] = agree
    found["items"], board.rounds = items, rounds
    if found["gap_id"] and all("stance" in x for x in items):
        gap = await db.scalar(select(gaps.Gap).where(gaps.Gap.id == found["gap_id"], gaps.Gap.user_id == board.user_id).with_for_update())
        if gap is not None:
            found["settled"] = gaps.settle(gap, all(x["stance"] is x["truth"] for x in items), board.id)
            board.rounds = rounds
    return found


def show_round(board: Board, row: dict) -> dict:
    """没答的句子不给出真假。"""
    bench = Bench(**board.bench)
    items = []
    for n, x in enumerate(row["items"]):
        item = {"n": n, "text": x["text"]}
        if "stance" in x:
            result = check(bench, x["when"], x["expect"])
            item.update(stance=x["stance"], truth=x["truth"], line=bench.origin_line + x["line"] - 1, matched=result["matched"])
            if x["truth"]:
                item["props"] = _props(bench, result["killed"])
            else:
                first = result["examples"][0]
                item.update(proof={"conditions": first["conditions"], "view": first["view"], "remark": first["remark"], "scenario": first["scenario"]},
                            belief=x["belief"], fact=next(v["fact"] for v in bench.variants if v["id"] == x["variant"]))
        items.append(item)
    done = all("stance" in x for x in row["items"])
    out = {"id": row["id"], "gap_id": row["gap_id"], "items": items, "done": done, "settled": row.get("settled")}
    if done:
        out["nodded"] = sum(x["stance"] and not x["truth"] for x in row["items"])
        out["denied"] = sum(not x["stance"] and x["truth"] for x in row["items"])
    return out


async def keep_round(db, board: Board, round_id: str, number: int) -> gaps.Gap:
    row = next((r for r in board.rounds if r["id"] == round_id), None)
    item = row["items"][number] if row and 0 <= number < len(row["items"]) else {}
    if "stance" not in item or item["stance"] is item["truth"]:
        raise InvalidInputError("这句你判断对了，不用记。")
    shown = show_round(board, row)["items"][number]
    if item["truth"]:
        return await _record(db, board, "不是这样：" + item["text"], "代码确实是这样", item["family"], shown["line"], [], round_id)
    proof = shown["proof"]
    return await _record(db, board, item["text"], shown["fact"], item["family"], shown["line"],
                         [{"when": proof["conditions"], "said": item["text"], "real": proof["view"]["head"]}], round_id)


async def run_again(board: Board, scenario: int) -> dict:
    """现场重跑一遍这个情形，返回走过的行。不读缓存。"""
    bench = Bench(**board.bench)
    if not 0 <= scenario < len(bench.scenarios):
        raise InvalidInputError("没有这种情形。")
    try:
        async with Slot():
            done = await replay(bench, bench.scenarios[scenario]["knobs"])
    except Explained as error:
        raise mind.refuse(error, bench.lang) from None
    return {"scenario": scenario, "lines": [bench.origin_line + n - 1 for n in done["lines"]]}


async def board_view(db, board: Board) -> dict:
    bench = Bench(**board.bench)
    rows = await db.scalars(select(Duel).where(Duel.board_id == board.id).order_by(Duel.created_at.desc()).limit(12))
    current = board.rounds[-1] if board.rounds else None
    return {
        "id": board.id, "title": board.title, "entry": bench.entry, "mission_id": board.mission_id, "lang": bench.lang,
        "origin": {k: v for k, v in board.origin.items() if k != "refs"}, "code": {"text": bench.function_text, "line": bench.origin_line},
        "scenarios": len(bench.scenarios), "versions": len(bench.variants), "skipped": bench.skipped, "hints": board.hints,
        "round": show_round(board, current) if current else None, "rounds": len(board.rounds), "duels": [_brief(r) for r in rows],
    }


def _brief(row: Duel) -> dict:
    kinds = [r["kind"] for r in ((row.log or {}).get("results") or {}).values()]
    return {"id": row.id, "text": row.text, "state": row.state, "holds": kinds.count("holds"), "checked": sum(k in BETTER for k in kinds),
            "created_at": format_utc_datetime(relay.aware(row.created_at))}


async def listing(db, user_id: int, mission_id: str | None = None) -> list[dict]:
    """列表不读执行记录，它有上百KB。"""
    b = Board
    query = select(b.id, b.title, b.origin, b.mission_id, b.updated_at).where(b.user_id == user_id)
    if mission_id:
        query = query.where(b.mission_id == mission_id)
    rows = list(await db.execute(query.order_by(b.updated_at.desc()).limit(12)))
    said = dict(list(await db.execute(select(Duel.board_id, func.count()).where(Duel.board_id.in_([r.id for r in rows])).group_by(Duel.board_id))))
    return [{"id": r.id, "title": r.title, "origin": {k: v for k, v in r.origin.items() if k != "refs"}, "mission_id": r.mission_id, "said": said.get(r.id, 0),
             "updated_at": format_utc_datetime(relay.aware(r.updated_at))} for r in rows]


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """材料撤回后，删去用到它的执行记录和说过的话。"""
    rows = await db.execute(select(Board.id, Board.origin).where(Board.mission_id == mission_id))
    gone = [key for key, origin in rows if set((origin or {}).get("refs", ())) & refs]
    if gone:
        await db.execute(delete(Duel).where(Duel.board_id.in_(gone)))
        await db.execute(delete(Board).where(Board.id.in_(gone)))
    return len(gone)
