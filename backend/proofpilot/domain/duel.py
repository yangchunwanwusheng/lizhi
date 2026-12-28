"""当场对质：你说一句，代码来对。

一段话先拆成能单独核对的几句。审读员读代码给意见，检查员安排具体情形去取证，复核员看不到代码，只对着运行记录表态。
这里不相信任何一方给出的结论：输入由这边在沙箱里执行，记录的文字用执行结果现算，对不上的记录不算数，结论按记录和
各人的表态重新算一遍。记录是真的、争的只是这句话包不包括这种情形时，交给本人定夺。
反过来，面试官也会说几句关于这段代码的话，真假由执行决定，看你会不会跟着点头。
"""

from __future__ import annotations

import asyncio
import json
from functools import partial
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from mindiff import (
    VERSION,
    Bench,
    build_bench,
    check,
    extend,
    perform,
    pick,
    propose,
    replay,
    witness,
)
from mindiff.messages import Explained
from mindiff.render import outcome_view, sentence
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base, db_manager
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import beliefs, gaps, mind, relay
from proofpilot.domain.mind_sandbox import Slot
from proofpilot.domain.models import Record
from proofpilot.domain.sandbox_runner import JudgeUnavailable

KEEP, ROUND, SPARE = 60, 5, 3
SHAKY = {"fails", "partial"}  # 说错了，或者缺一个前提
WHY = {
    "timeout": "检查员想得太久，这次没有结论。原话还在，可以再来一次。",
    "busy": "检查员都在忙，请稍后再试。",
    "connect": "没连上模型服务，请稍后再试。",
    "offline": "还没有接上模型，暂时听不懂你自己说的话。可以先让面试官说，看你能不能挑出错来。",
    "failed": "这次没有核完。原话还在，可以再来一次。",
    "stopped": "这次没有核完。原话还在，可以再来一次。",
    "renewed": "核对的办法更新过，当时的结论不再作数。原话还在，可以再来一次。",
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


async def prepare_board(db, user_id: int, body, *, altered: str = "", live: bool = False) -> Board:
    """执行一次函数，收下全部情形。同一段代码只执行一次。altered是面试题里改过一处的那一版，来源仍记原来的。

    live是当场核对开的，引擎会想办法多跑起来一些。单独存一份，别处看到的情形和说法不受影响。"""
    source, origin, line = await mind.resolve_source(db, body, user_id)
    if altered:
        source, origin, line = altered, {**origin, "altered": True}, None
    binding = ["live", body.scan_id, body.path] if live else []
    fingerprint = sha256(json.dumps([source, body.entry, body.mission_id, body.lang, *binding]).encode()).hexdigest()
    prior = await db.scalar(select(Board).filter_by(user_id=user_id, fingerprint=fingerprint))
    if prior is not None:
        return await renew(db, prior)
    if user_id in mind.building:
        raise HTTPException(429, "上一段代码还在执行，请稍等。")
    own = beliefs.rules(await beliefs.noted(db, user_id))
    mind.building.add(user_id)
    try:
        await db.rollback()  # 执行期间不占用数据库连接
        async with Slot():
            bench = await build_bench(source, body.entry, body.lang, rules=own, live=live)
        said = await asyncio.to_thread(propose, bench)
    except Explained as error:
        raise mind.refuse(error, body.lang) from None
    finally:
        mind.building.discard(user_id)
    if line is not None:
        bench.origin_line = line
    return Board(user_id=user_id, mission_id=body.mission_id, fingerprint=fingerprint, title=(body.title or bench.entry)[:200], origin=origin,
                 bench=bench.dump(), hints=[s["text"] for s in pick(said, 4, fingerprint)], rounds=[])


async def save_board(db, row: Board) -> Board:
    """当场核对等本人那一答也核实了，再把板和那句话一起存。"""
    if row.id:
        return await find_board(db, row.id, row.user_id)
    user_id, fingerprint = row.user_id, row.fingerprint
    if row.origin.get("refs") and await db.scalar(select(Record.id).filter_by(id=row.origin["refs"][0], mission_id=row.mission_id)) is None:
        raise StateConflictError("这份源码刚刚被撤回，没有保存。")
    try:
        async with db.begin_nested():
            db.add(row)
    except IntegrityError:
        return await db.scalar(select(Board).filter_by(user_id=user_id, fingerprint=fingerprint))
    old = list(await db.scalars(select(Board.id).where(Board.user_id == user_id).order_by(Board.updated_at.desc()).offset(KEEP)))
    if old:
        await db.execute(delete(Board).where(Board.id.in_(old)))
    return row


async def open_board(db, user_id: int, body) -> Board:
    return await save_board(db, await prepare_board(db, user_id, body))


async def renew(db, board: Board) -> Board:
    """引擎换过版本时，用存下的源码重新执行一遍。说过的话留着，结论要重新核。"""
    old, key, print_ = board.bench, board.id, board.fingerprint
    if old.get("version") == VERSION:
        return board
    own = beliefs.rules(await beliefs.noted(db, board.user_id))
    await db.rollback()  # 执行期间不占用数据库连接
    async with Slot():
        bench = await build_bench(old["text"], old["entry"], old.get("lang", "zh"), rules=own, live=old.get("live", False))
    bench.origin_line = old["origin_line"]
    said = await asyncio.to_thread(propose, bench)
    board = await db.get(Board, key, with_for_update=True, populate_existing=True)
    if board is None:
        raise ResourceNotFoundError("找不到这段代码的记录。")
    board.bench, board.hints, board.rounds = bench.dump(), [s["text"] for s in pick(said, 4, print_)], []
    await db.execute(delete(beliefs.Belief).where(beliefs.Belief.duel_id.in_(select(Duel.id).where(Duel.board_id == key))))
    await db.execute(update(Duel).where(Duel.board_id == key).values(state="failed", why="renewed", log={}, scopes={}))
    await db.commit()
    return board


async def find_board(db, board_id: str, user_id: int, *, lock: bool = False) -> Board:
    query = select(Board).where(Board.id == board_id, Board.user_id == user_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("找不到这段代码的记录。")
    return row


def visible():
    """从面试来的主张跟着那一答撤回，手动写在同一块板上的照旧。"""
    from proofpilot.domain.casefile import CaseChoice
    from proofpilot.domain.live_check import LiveCheck

    gone = select(LiveCheck.id).join(CaseChoice, CaseChoice.mission_id == LiveCheck.mission_id).where(
        LiveCheck.duel_id == Duel.id, CaseChoice.state == "withdrawn",
        CaseChoice.item_id.in_(["live:" + LiveCheck.turn_id, "past:" + LiveCheck.turn_id]))
    return ~gone.correlate(Duel).exists()


async def find(db, duel_id: str, user_id: int, *, lock: bool = False) -> Duel:
    query = select(Duel).where(Duel.id == duel_id, Duel.user_id == user_id, visible())
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("找不到这次对质。")
    return row


async def say(db, board: Board, body) -> Duel:
    submitted = select(Duel.id).filter_by(user_id=board.user_id, request_id=body.request_id)
    prior = await db.scalar(submitted)
    if prior is not None:
        return await find(db, prior, board.user_id)
    relay.admit(WHY)
    if body.previous_id and (await find(db, body.previous_id, board.user_id)).board_id != board.id:
        raise InvalidInputError("上一次说的是另一段代码。")
    row = Duel(user_id=board.user_id, board_id=board.id, previous_id=body.previous_id, request_id=body.request_id, text=body.text.strip(), bet=body.bet)
    try:
        async with db.begin_nested():
            db.add(row)
    except IntegrityError:
        return await find(db, await db.scalar(submitted), board.user_id)
    board.updated_at = utc_now()
    return row


def launch(row: Duel, board: Board) -> None:
    payload, bench = {"request_id": uuid4().hex, "claim": row.text, "bench": board.bench}, Bench(**board.bench)
    relay.launch(Duel, row.id, row.log, "/duel", payload, partial(fold, bench), partial(_finish, board, bench), partial(_experiment, bench))


async def _experiment(bench: Bench, item: dict) -> dict:
    """检查员自己设计的输入，拿到原代码和全部改动版上真的跑一遍。走不通时把原因告诉它。"""
    try:
        async with Slot():
            return await perform(bench, item["rows"])
    except Explained as error:
        why = str(error)
    except JudgeUnavailable:
        why = "执行环境正忙，先用已有的情形"
    return {"scenarios": [], "outcomes": [], "variants": [], "why": why[:300]}


def _grown(bench: Bench, log: dict, labs) -> Bench:
    """检查员为这句话设计过的输入，也算在情形里。"""
    for ticket in labs:
        if found := (log.get("labs") or {}).get(ticket):
            bench = extend(bench, found)
    return bench


def fold(bench: Bench, log: dict, item: dict) -> dict:
    """并入一条事件。一句话核完时立刻用执行记录重新裁定，不等其他句。"""
    log, kind = dict(log), item["event"]
    if kind == "parts":
        log["parts"] = item["items"]
        log["results"] = {p["id"]: judge(bench, p, log) for p in item["items"] if not p["checkable"]}
    elif kind == "settled":
        part = next((p for p in log.get("parts", ()) if p["id"] == item["part"]), None)
        if part is not None:
            log["results"] = {**log.get("results", {}), part["id"]: judge(bench, part, log)}
    elif kind == "end":
        log.update(usage=item.get("usage"), model=item.get("model"))
    elif "found" in item:
        log["labs"] = {**log.get("labs", {}), item["ticket"]: item["found"]}
    elif item.get("part"):
        log["steps"] = [*log.get("steps", ()), {k: v for k, v in item.items() if k != "rows"}]
    return log


async def _finish(board: Board, bench: Bench, duel_id: str, log: dict) -> None:
    if not log.get("parts") or all(r["kind"] == "lost" for r in log.get("results", {}).values()):
        raise relay.Lost("failed")
    used = {ticket for r in log["results"].values() for ticket in r.get("labs", ())}
    log = {**log, "labs": {k: v for k, v in log.get("labs", {}).items() if k in used}}  # 没用上的实验不留
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(Duel).where(Duel.id == duel_id, visible()).with_for_update())
        if row is None:
            return
        row.log, row.state = log, "done"
        ready = [await puzzle(db, row, board, bench, key) for key in log["results"]]
        await db.commit()
    for start in filter(None, ready):
        start()


async def puzzle(db, row: Duel, board: Board, bench: Bench, part_id: str):
    """说错的这句，目录里找不到现成的写法时，请还原员去猜。返回启动它的办法，提交之后再调用。"""
    found = row.log["results"].get(part_id) or {}
    if found.get("kind") not in SHAKY or found.get("mend"):
        return None
    fresh = await beliefs.begin(db, user_id=row.user_id, duel_id=row.id, part_id=part_id, text=found["text"])
    if fresh is None:
        return None
    return partial(beliefs.launch, fresh, _grown(bench, row.log, found["labs"]), whole=row.text, proof=found["at"]["proof"], fine=found["at"]["fine"],
                   should=found["proof"][0]["should"] or found["should"], because=found["because"], sample=board.origin.get("name", ""), after=remember)


async def puzzle_again(db, row: Duel, part_id: str):
    if row.state != "done":
        raise StateConflictError("等这句核完再说。")
    relay.admit(beliefs.WHY)
    board = await find_board(db, row.board_id, row.user_id)
    return await puzzle(db, row, board, Bench(**board.bench), part_id)


def judge(bench: Bench, part: dict, log: dict, scope: dict | None = None) -> dict:
    """一句话站不站得住。scope记着本人对范围的说明：in是算在这句话里的情形，out是不算在内的情形。"""
    out = {"id": part["id"], "text": part["text"]}
    if not part["checkable"]:
        return {**out, "kind": "opinion", "about": part.get("about", "")}
    mine = [s for s in log.get("steps", ()) if s["part"] == part["id"]]
    read = next((s for s in mine if s["event"] == "study"), {})
    last = next((s for s in reversed(mine) if s["event"] == "ruling"), None)
    if last is None:
        silent = next((s for s in mine if s["event"] == "unchecked"), None)
        return {**out, "kind": "unchecked", "said": silent["said"]} if silent else {**out, "kind": "lost"}
    known, scope = len(bench.scenarios), {"in": [], "out": [], **(scope or {})}
    bench = _grown(bench, log, last["labs"])
    records, votes = _testimony(bench, mine)
    view = _meant(records, votes, last["view"], scope)
    rule = witness.decide(records, votes, view)
    byid, real = {r["id"]: r for r in records}, [r for r in records if not r["variant"]]
    show = partial(_case, bench, votes=votes)
    word = next((s for s in reversed(mine) if s["event"] == "tell" and s["by"] == "reader"), read)  # 检查员的说法里带着内部编号，给人看的用审读员的
    out.update(
        kind=rule["kind"], labs=last["labs"], should=read.get("should", ""), because=word.get("because", ""), doubted=view["verdict"] in witness.BAD,
        tried=len(real), designed=sum(r["scenario"] >= known for r in real), fits=len(rule["fine"]),
        proof=[show(byid[i]) for i in (rule["proof"] or rule["about"])[:3]], at={k: [byid[i]["scenario"] for i in rule[k]] for k in ("proof", "fine")},
        spared=[" · ".join(witness.record(bench, n)["conditions"]) for n in scope["out"]],
        records=_shown(bench, sorted(records, key=lambda r: (r["id"] not in rule["proof"], r["id"] not in rule["fine"])), votes),
    )
    if rule["kind"] == "holds":
        out["props"] = _props(bench, [byid[i] for i in rule["caught"]])
        out["unsaid"] = [show(r) for r in _unsaid(bench, real, votes)]
    elif rule["proof"] and (found := witness.mends(bench, records, votes, rule["proof"], rule["fine"])):
        near = found[0]
        out["slip"] = {"line": bench.origin_line + near["line"] - 1, "family": near["family"]}
        if near["clean"]:  # 照着改会在别处出错的那种，不会是人心里的写法
            out["mend"] = beliefs.shown(bench, near["id"], near["at"])
    return out


def _testimony(bench: Bench, steps: list[dict]) -> tuple[list[dict], dict[str, list[dict]]]:
    """摆出来的记录和各人的表态。文字和执行结果现算出来的对不上，就不是真记录，对它的表态也作废。"""
    records, votes = [], {}
    for step in steps:
        if step["event"] in {"cases", "dig"}:
            records += [{k: r[k] for k in ("id", "scenario", "variant")} for r in step["items"] if _genuine(bench, r)]
        elif step["event"] == "review":
            for x in step["items"]:
                votes[x["id"]] = witness.cast(votes.get(x["id"], []), {"by": step["by"], **{k: x[k] for k in ("label", "because", "should")}})
    return records, {r["id"]: votes.get(r["id"], []) for r in records}


def _genuine(bench: Bench, row: dict) -> bool:
    try:
        return witness.told(bench, row["scenario"], row["variant"]) == row["text"]
    except (KeyError, IndexError, TypeError):
        return False


def _meant(records: list[dict], votes: dict, view: dict, scope: dict) -> dict:
    """按本人说明的范围，改写表态和看法。意思由本人定，事实还是那些记录。"""
    place = {r["id"]: r["scenario"] for r in records}
    for i in [i for i, n in place.items() if n in scope["out"]]:
        votes[i] = [{"by": "me", "label": "silent", "because": "", "should": ""}]
    left = [i for i in view["cases"] if place.get(i) not in scope["out"]]
    mine = [r["id"] for r in records if not r["variant"] and r["scenario"] in scope["in"]]
    for i in mine:
        votes[i].append({"by": "me", "label": "breaks", "because": "", "should": ""})
    if mine:
        return {**view, "verdict": "half", "cases": [*mine, *(i for i in left if i not in mine)]}
    if view["verdict"] in {"right", "unseen"} or left or not view["cases"]:
        return {**view, "cases": left}
    return {**view, "verdict": "right", "cases": []}  # 推翻它的情形全被本人排除了，剩下的记录里没有和它冲突的


def _shown(bench: Bench, records: list[dict], votes: dict) -> list[dict]:
    """查的经过。同一个情形放在一起，条件只说一遍，真实结果在前，改掉一处之后的在后。"""
    found: dict[int, dict] = {}
    for r in sorted((r for r in records if votes.get(r["id"])), key=lambda r: bool(r["variant"])):
        c = witness.record(bench, r["scenario"], r["variant"])
        found.setdefault(r["scenario"], {"conditions": c["conditions"], "rows": []})["rows"].append({"text": c["told"], "real": not r["variant"], "votes": _heard(votes[r["id"]])["votes"]})
    return list(found.values())


def _heard(votes: list[dict]) -> dict:
    """几个人怎么看这条记录。人数最多的说法排在前面，一样多时按对不上算。"""
    tally = {label: sum(v["label"] == label for v in votes) for label in ("breaks", "fits", "silent")}
    return {"label": max(tally, key=tally.get), "votes": tally}


def _unsaid(bench: Bench, real: list[dict], votes: dict) -> list[dict]:
    """这句话没说到、又容易被接着问的：出错和一直没响应。先挑检查时已经摆出来的。"""
    bad, seen = {"raise", "hang"}, {r["scenario"] for r in real}
    quiet = [r for r in real if _heard(votes[r["id"]])["label"] == "silent"]
    rest = [{"id": "", "scenario": n, "variant": ""} for n in witness.landscape(bench, 8) if n not in seen]
    return [r for r in (*quiet, *rest) if bench.outcomes[bench.scenarios[r["scenario"]]["base"]]["o"] in bad][:2]


def _case(bench: Bench, row: dict, votes: dict) -> dict:
    """一条真实记录：什么情形、真实结果，以及没看代码的人觉得照原话应当怎样。"""
    c, said = witness.record(bench, row["scenario"], row["variant"]), votes.get(row["id"], [])
    should = next((v["should"] for v in said if v["label"] == "breaks" and v["should"]), "")
    return {**{k: c[k] for k in ("conditions", "view", "remark", "scenario", "text")}, "should": should, "votes": _heard(said)["votes"]}


def _props(bench: Bench, caught: list[dict]) -> list[dict]:
    """撑着这句话的行：把它改掉，这句话就不成立了。"""
    versions, rows = {v["id"]: v for v in bench.variants}, []
    for r in caught:
        v, seen = versions[r["variant"]], witness.record(bench, r["scenario"], r["variant"])
        rows.append({"line": v["line"], "belief": v["belief"], "example": seen["text"], "conditions": seen["conditions"]})
    return _lines(bench, rows)


def _lines(bench: Bench, rows: list[dict]) -> list[dict]:
    """同一行只说一次，改动它最容易被看出来的排前三。"""
    found: dict[int, dict] = {}
    for r in rows:
        found.setdefault(r["line"], {**r, "line": bench.origin_line + r["line"] - 1, "count": 0})["count"] += 1
    return sorted(sorted(found.values(), key=lambda r: -r["count"])[:3], key=lambda r: r["line"])


async def settle_scope(db, row: Duel, part_id: str, covers: bool, scenario: int) -> None:
    """意思由本人说了算，事实由执行说了算。一次只说明眼前这一种情形，别的反例照样算数。"""
    found = (row.log.get("results") or {}).get(part_id)
    if row.state != "done" or found is None:
        raise StateConflictError("等这句核完再说明。")
    if found["kind"] not in {"ask", "partial", "fails"}:
        raise InvalidInputError("这句不需要说明范围。")
    if all(c["scenario"] != scenario for c in found["proof"]):
        raise StateConflictError("这句的结论刚更新过，请按最新的来说明。")
    scope = {"in": [], "out": [], **((row.scopes or {}).get(part_id) or {})}
    if not covers and len(scope["out"]) >= SPARE:
        raise InvalidInputError("排除的情形太多了，不如换个说法，把前提说进去。")
    side = "in" if covers else "out"
    scope[side] = [*scope[side], scenario]
    board = await find_board(db, row.board_id, row.user_id)
    part = next(p for p in row.log["parts"] if p["id"] == part_id)
    row.scopes = {**(row.scopes or {}), part_id: scope}
    row.log = {**row.log, "results": {**row.log["results"], part_id: judge(Bench(**board.bench), part, row.log, scope)}}


BETTER = {"holds": 3, "partial": 2, "ask": 1, "unclear": 1, "fails": 0}
INNER = {"labs", "slip", "at"}  # 只在后端用的几项


async def view(db, row: Duel) -> dict:
    log = row.log or {}
    found = {k: {n: v for n, v in r.items() if n not in INNER} for k, r in (log.get("results") or {}).items()}
    parts = [{"id": p["id"], "text": p["text"], **found.get(p["id"], {"kind": "pending", **_step(log, p["id"])})} for p in log.get("parts", ())]
    minds = await beliefs.of(db, row.id)
    for p in parts:
        mend = p.pop("mend", None)
        if p["kind"] in SHAKY and (belief := beliefs.public(minds.get(p["id"]), mend)):
            p["belief"] = belief
    out = {
        "id": row.id, "board_id": row.board_id, "state": row.state, "text": row.text, "bet": row.bet, "previous": row.previous_id, "parts": parts,
        "why": WHY.get(row.why, WHY["failed"]) if row.state == "failed" else "", "model": log.get("model"), "usage": log.get("usage"),
        "created_at": format_utc_datetime(relay.aware(row.created_at)),
    }
    if row.state == "done":
        checked = [p["kind"] for p in parts if p["kind"] in BETTER]
        out["score"] = {"holds": checked.count("holds"), "checked": len(checked)}
        out["kept"] = sorted(await _kept(db, row, parts))
        if row.previous_id and (before := await db.scalar(select(Duel).where(Duel.id == row.previous_id, visible()))) and before.state == "done":
            kinds = [r["kind"] for r in before.log["results"].values() if r["kind"] in BETTER]
            out["before"] = {"text": before.text, "holds": kinds.count("holds"), "checked": len(kinds)}
    return out


STEPS = {"study": "plan", "lab": "run", "dig": "review", "try": "review", "cases": "review", "review": "review", "tell": "weigh", "ruling": "weigh", "unchecked": "weigh"}


def _step(log: dict, part_id: str) -> dict:
    """等待时告诉本人走到哪了，已经真的跑过几组。"""
    seen = [s for s in log.get("steps", ()) if s["part"] == part_id and s["event"] in STEPS]
    ran = {r["scenario"] for s in seen if s["event"] in {"cases", "dig"} for r in s["items"] if not r["variant"]}
    return {"step": STEPS[seen[-1]["event"]] if seen else "read", "ran": len(ran)}


def _key(board: Board, text: str) -> str:
    return f"{board.fingerprint}:{text}"


async def _kept(db, row: Duel, parts: list[dict]) -> set[str]:
    board = await db.get(Board, row.board_id)
    keys = {gaps.digest("claim", board.mission_id, _key(board, p["text"])): p["id"] for p in parts}
    found = await db.scalars(select(gaps.Gap.key).where(gaps.Gap.user_id == row.user_id, gaps.Gap.key.in_(list(keys)), gaps.Gap.state != "archived"))
    return {keys[k] for k in found}


async def keep(db, row: Duel, part_id: str) -> gaps.Gap:
    """说错的那句记进错位清单，到期换几句同一处的话再考。"""
    found = (row.log.get("results") or {}).get(part_id)
    if row.state != "done" or found is None:
        raise StateConflictError("等这句核完再记。")
    if found["kind"] not in SHAKY:
        raise InvalidInputError("这句没有站不住的地方，不用记。")
    slip = found.get("slip") or {}
    return await _keep(db, await find_board(db, row.board_id, row.user_id), row, found, slip.get("family", ""), slip.get("line"))


async def _keep(db, board: Board, row: Duel, found: dict, family: str, line: int | None, rule: dict | None = None) -> gaps.Gap:
    proof = found["proof"][0]
    return await _record(db, board, found["text"], proof["text"], family, line, [{"when": proof["conditions"], "said": found["text"], "real": proof["text"]}], row.id, rule=rule)


async def _record(db, board: Board, thought, actual, family, line, evidence, ref, kind="claim", key="", rule=None) -> gaps.Gap:
    return await gaps.record(
        db, user_id=board.user_id, mission_id=board.mission_id, kind=kind, thought=thought, actual=actual, family=family, key=key or _key(board, thought), evidence=evidence,
        source={"type": "duel", "id": ref, "board": board.id, "title": board.title, "path": board.origin.get("path", ""), "line": line, "refs": board.origin.get("refs", []),
                **({"rule": rule} if rule else {})})


async def own(db, row: Duel, part_id: str, mine: bool) -> None:
    """心里是不是那样写的，本人说了算。点头才记进错位清单、以后拿它出题，说不是就当没猜过。"""
    found = (row.log.get("results") or {}).get(part_id)
    if row.state != "done" or found is None or found["kind"] not in SHAKY:
        raise StateConflictError("等这句核完再说。")
    belief = await beliefs.find(db, row.id, part_id)
    if belief is None and found.get("mend"):
        belief = beliefs.Belief(user_id=row.user_id, duel_id=row.id, part_id=part_id, text=found["text"], state="done", log={})
        db.add(belief)
    if belief is None or not (beliefs.known(belief) or found.get("mend")):
        raise StateConflictError("这句还没有还原出来。")
    if belief.stance == beliefs.MINE and belief.gap_id:
        if mine:
            return
        raise StateConflictError("已经记进错位清单了。想改主意，可以先从清单里删掉那一条。")
    if not beliefs.known(belief):
        belief.result = {"mend": found["mend"], "rule": None}
    belief.stance = beliefs.MINE if mine else "other"
    if mine:
        await remember(db, belief)


async def remember(db, belief: beliefs.Belief) -> None:
    """记进错位清单。换到别的代码里也会出错的，记成记错了一种写法，到期换个函数再验；只在这段代码里成立的，记下这句话。"""
    row = await db.get(Duel, belief.duel_id)
    board, found, known = await db.get(Board, row.board_id), row.log["results"][belief.part_id], beliefs.known(belief)
    mend, family = known["mend"], known["mend"]["family"]
    rule = known["rule"] or (await beliefs.noted(db, row.user_id)).get(family)
    before = belief.gap_id
    if beliefs.elsewhere(family, rule):
        seen = [{"when": mend["conditions"], "said": mend["told"]["mine"], "real": mend["told"]["real"]}]
        gap = await _record(db, board, mend["belief"], mend["fact"], family, mend["line"], seen, row.id, "code", f"{family}:{board.fingerprint}:{mend['line']}", rule)
        same = select(gaps.Gap.id).where(gaps.Gap.user_id == row.user_id, gaps.Gap.key == gaps.digest("claim", board.mission_id, _key(board, found["text"])))
        await db.execute(delete(gaps.Gap).where(gaps.Gap.id.in_([x for x in (before, await db.scalar(same)) if x and x != gap.id]), gaps.Gap.seen <= 1, gaps.Gap.step == 0))  # 刚记的那句话并到这一条里
    elif before:
        return
    else:
        gap = await _keep(db, board, row, found, family, mend["line"], rule)
    belief.gap_id = gap.id


async def new_round(db, board: Board, gap: gaps.Gap | None = None) -> dict:
    """面试官说几句关于这段代码的话，有真有假。复验时只围着上次说错的地方出。"""
    from proofpilot.domain import casefile  # 案卷要读对质记录，两边互相引用
    from proofpilot.domain.interview_slip import _piece

    await casefile.require_code(db, board.mission_id, _piece(board))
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
                item["props"] = _lines(bench, [{"line": v["line"], "belief": v["belief"], "example": v["example"]["text"], "conditions": v["example"]["conditions"]} for v in result["killed"]])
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
        return await _record(db, board, "不是这样：" + item["text"], f"试过的{shown['matched']}种情形都是这样", item["family"], shown["line"], [], round_id)
    proof = shown["proof"]
    return await _record(db, board, item["text"], shown["fact"], item["family"], shown["line"],
                         [{"when": proof["conditions"], "said": item["text"], "real": proof["view"]["head"]}], round_id)


async def bench_for(db, board: Board, duel_id: str | None = None, part_id: str | None = None) -> Bench:
    """某次对质里的某一句，可能带着检查员为它设计的情形。"""
    bench = Bench(**board.bench)
    if duel_id:
        log = (await find(db, duel_id, board.user_id)).log or {}
        bench = _grown(bench, log, (log.get("results") or {}).get(part_id, {}).get("labs", ()))
    return bench


async def run_again(bench: Bench, scenario: int) -> dict:
    """现场重跑一遍这个情形，返回走过的行和这次的结果。不读缓存。"""
    if not 0 <= scenario < len(bench.scenarios):
        raise InvalidInputError("没有这种情形。")
    try:
        async with Slot():
            done = await replay(bench, bench.scenarios[scenario]["knobs"])
    except Explained as error:
        raise mind.refuse(error, bench.lang) from None
    view = outcome_view(done["result"], bench.lang, names=bench.scenarios[scenario]["names"])
    return {"scenario": scenario, "lines": [bench.origin_line + n - 1 for n in done["lines"]], "text": sentence(view, bench.lang)}


async def board_view(db, board: Board) -> dict:
    bench = Bench(**board.bench)
    rows = await db.scalars(select(Duel).where(Duel.board_id == board.id, visible()).order_by(Duel.created_at.desc()).limit(12))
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
    said = dict(list(await db.execute(select(Duel.board_id, func.count()).where(Duel.board_id.in_([r.id for r in rows]), visible()).group_by(Duel.board_id))))
    return [{"id": r.id, "title": r.title, "origin": {k: v for k, v in r.origin.items() if k != "refs"}, "mission_id": r.mission_id, "said": said.get(r.id, 0),
             "updated_at": format_utc_datetime(relay.aware(r.updated_at))} for r in rows]


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """材料撤回后，删去用到它的执行记录和说过的话。"""
    rows = await db.execute(select(Board.id, Board.origin).where(Board.mission_id == mission_id))
    gone = [key for key, origin in rows if set((origin or {}).get("refs", ())) & refs]
    if gone:
        await db.execute(delete(beliefs.Belief).where(beliefs.Belief.duel_id.in_(select(Duel.id).where(Duel.board_id.in_(gone)))))
        await db.execute(delete(Duel).where(Duel.board_id.in_(gone)))
        await db.execute(delete(Board).where(Board.id.in_(gone)))
    return len(gone)
