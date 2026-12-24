"""你以为的代码：把对质里说错的一句话，还原成本人记成的那种写法。

目录里有现成的写法就直接用。没有的，还原员在智能体服务里猜，改法和规则都由这边在沙箱里真跑：哪种情形变了、变成什么样、像不像、收不收，
按这边的执行结果和几位复核员的表态重新算，它自己说的不算数。
猜得对不对由本人说了算。点头以后才记进错位清单、才拿去出题，说不是就当没猜过。
"""

from __future__ import annotations

import asyncio
import contextlib
from functools import partial
from uuid import uuid4

from mindiff import Bench, Rule, adopt, alike, difference, examine, imagine, settle, weigh, witness
from mindiff.exam import MIN_IDENTIFIED
from mindiff.messages import Explained
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, select
from sqlalchemy.exc import IntegrityError

from proofpilot.core.datetime import utc_now
from proofpilot.core.db import Base, db_manager
from proofpilot.domain import gaps, mind_sources, relay
from proofpilot.domain.mind_sandbox import Slot
from proofpilot.domain.sandbox_runner import JudgeUnavailable

MINE, LEADING = "mine", 1.5  # 还原出来的那一版在执行记录里的名字；本人的误解出题时比目录里的多问一些
USERS, PLACES = 32, 6  # 检验一条规则时，每段代码请多少位模拟的人来答，最多换几段代码
WHY = {
    "timeout": "想得太久，这次没有还原出来。",
    "busy": "现在人多，稍后再试。",
    "connect": "没连上模型服务，稍后再试。",
    "offline": "还没有接上模型，没法还原。",
    "failed": "这次没有还原完，可以再来一次。",
    "stopped": "这次没有还原完，可以再来一次。",
}
_gates: dict[tuple, asyncio.Semaphore] = {}


class Belief(Base):
    """一句说错的话背后，本人以为的写法。log存还原员各步的产出和这边跑出来的结果，result由执行结果重新算出。"""

    __tablename__ = "proofpilot_mind_beliefs"
    __table_args__ = (UniqueConstraint("duel_id", "part_id", name="uq_pp_mind_belief"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    duel_id = Column(String(32), ForeignKey("proofpilot_duels.id", ondelete="CASCADE"), nullable=False, index=True)
    gap_id = Column(String(32), ForeignKey("proofpilot_gaps.id", ondelete="SET NULL"), nullable=True)
    part_id = Column(String(8), nullable=False)
    text = Column(Text, nullable=False)
    log = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=True)
    stance = Column(String(8), nullable=False, default="")
    state = Column(String(16), nullable=False, default="running")
    why = Column(String(32), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


def _gate(name: str, size: int) -> asyncio.Semaphore:
    return _gates.setdefault((asyncio.get_running_loop(), name), asyncio.Semaphore(size))


async def of(db, duel_id: str) -> dict[str, Belief]:
    """一次对质里，每一句背后的写法。"""
    rows = {row.part_id: row for row in await db.scalars(select(Belief).where(Belief.duel_id == duel_id))}
    for row in rows.values():
        relay.settle_stale(row)
    return rows


async def find(db, duel_id: str, part_id: str) -> Belief | None:
    return await db.scalar(select(Belief).where(Belief.duel_id == duel_id, Belief.part_id == part_id).with_for_update())


async def begin(db, *, user_id: int, duel_id: str, part_id: str, text: str) -> Belief | None:
    """占住这一句。在还原或者还原过的不再来一遍，上次没做完的可以重来。"""
    row = await find(db, duel_id, part_id)
    if row is None:
        row = Belief(user_id=user_id, duel_id=duel_id, part_id=part_id, text=text, log={}, state="running")
        try:
            async with db.begin_nested():
                db.add(row)
        except IntegrityError:
            return None
        return row
    relay.settle_stale(row)
    if row.state != "failed" or known(row):
        return None
    row.state, row.why, row.log, row.result, row.stance = "running", "", {}, None, ""
    return row


def launch(row: Belief, bench: Bench, *, whole: str, proof: list[int], fine: list[int], should: str, because: str, sample: str = "", after=None) -> None:
    """after(db, row)在还原完、本人又已经点过头时调用：这时才知道换到别的代码里成不成立。"""
    payload = {"request_id": uuid4().hex, "claim": row.text, "whole": whole, "bench": bench.dump(), "proof": proof[:8], "fine": fine[:20], "should": should[:400], "because": because[:600]}
    relay.launch(Belief, row.id, {}, "/mend", payload, partial(fold, bench, proof), partial(_finish, after), partial(_errand, bench, sample), _gate("mend", 2))


async def _errand(bench: Bench, sample: str, item: dict) -> dict:
    """还原员要试的改法、提炼出来的规则，都在这边真跑。跑不了时把原因告诉它。"""
    done = {"edit": None, "report": None, "why": ""}
    try:
        if "edit" in item:
            async with Slot():
                return {**done, "edit": await imagine(bench, item["edit"]["old"], item["edit"]["new"])}
        seen = {"source": bench.text, "entry": bench.entry, "knobs": bench.scenarios[item["place"]]["knobs"]}
        others = [{k: row[k] for k in ("name", "source", "entry")} for name, row in mind_sources.samples().items() if name != sample]
        async with _gate("exam", 1), Slot():  # 检验要跑好几段代码，一次只检验一条，别把名额占满
            return {**done, "report": await examine(item["rule"], others, witness=seen, users=USERS, limit=PLACES, width=2)}
    except Explained as error:
        why = error.text()
    except JudgeUnavailable:
        why = "执行环境正忙，这一处没有跑成"
    return {**done, "why": why[:300]}


def fold(bench: Bench, proof: list[int], log: dict, item: dict) -> dict:
    """并入一条事件。改法和规则以这边跑的那一份为准，后面只按凭据引用。认准一处改法就先算出来给本人看，不等规则检验完。"""
    log, kind = dict(log), item["event"]
    if "found" in item:
        log["labs"] = {**log.get("labs", {}), item["ticket"]: {k: item[k] for k in ("edit", "rule", "found") if k in item}}
    elif kind == "lab":
        log["asked"] = "rule" if "rule" in item else "edit"
    elif kind == "try":
        log["tries"] = [*log.get("tries", ()), {k: item[k] for k in ("ticket", "why", "votes", "natural")}]
    elif kind == "mend":
        log["mend"] = _mend(bench, proof, log, item["ticket"])
    elif kind == "rule":
        log["rule"] = _rule(log, item["ticket"], item["votes"])
    elif kind == "end":
        log.update(usage=item.get("usage"), model=item.get("model"))
    return log


async def _finish(after, key: str, log: dict) -> None:
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(Belief).where(Belief.id == key).with_for_update())
        if row is None:
            return
        row.log, row.result, row.state = {**{k: v for k, v in log.items() if k != "labs"}, "exams": _exams(log)}, _result(log), "done"
        if after and row.stance == MINE and row.gap_id:
            await after(db, row)
        await db.commit()


def _result(log: dict) -> dict:
    mend, rule = log.get("mend"), log.get("rule")
    if not mend or mend["family"] or not rule:
        return {"mend": mend, "rule": None}
    return {"mend": {**mend, "family": "rule:" + rule["id"]}, "rule": rule}


def known(row: Belief) -> dict | None:
    """还原出来的写法，连同提炼的规则。后面几步没做完也不耽误，已经认准的照样算数。"""
    found = row.result or _result(row.log or {})
    return found if found["mend"] else None


def _mend(bench: Bench, proof: list[int], log: dict, ticket: str) -> dict | None:
    """用这边跑出来的结果重新算这处改法像不像。凭据、表态、执行结果有一样对不上，就不认。"""
    run, tried = log.get("labs", {}).get(ticket) or {}, next((t for t in log.get("tries", ()) if t["ticket"] == ticket), None)
    edit = (run.get("found") or {}).get("edit")
    if not edit or tried is None or tried["natural"] is False:
        return None
    mine = adopt(bench, edit, MINE, run["edit"]["belief"], run["edit"]["fact"])
    seen = weigh(proof, {i for i, _ in edit["cells"]}, tried["votes"])
    if seen["kind"] != "like":
        return None
    same = set(alike(mine, MINE))
    return {**shown(mine, MINE, seen["at"]), "family": next((v["family"] for v in bench.variants if v["id"] in same), "")}


def _rule(log: dict, ticket: str, votes: list) -> dict | None:
    """收不收这条规则。spread是换个函数再验时能用的：那里认得出这种误解，请来看的人也不觉得牵强。"""
    run = log.get("labs", {}).get(ticket) or {}
    report = (run.get("found") or {}).get("report")
    if not report or report["status"] == "rejected":
        return None
    report = settle(report, votes)
    odd = {s["name"] for s, v in zip(report["spread"], votes, strict=False) if v is False}
    checks = {c["name"]: c["passed"] for c in report["checks"]}
    return {**{k: run["rule"].get(k, "") for k in ("id", "title", "pattern", "rewrite", "belief", "fact")}, "checks": checks,
            "spread": [s["name"] for s in report["spread"] if s["identified"] >= MIN_IDENTIFIED and s["name"] not in odd] if checks["sensible"] else []}


def _exams(log: dict) -> list[dict]:
    """提炼过哪几条规则，各卡在哪一项。没收下的也留个底，好知道为什么。"""
    rows = [(run["rule"], run["found"]) for run in log.get("labs", {}).values() if "rule" in run]
    return [{"pattern": rule["pattern"], "rewrite": rule["rewrite"], "why": found["why"], **({k: found["report"][k] for k in ("status", "checks")} if found["report"] else {})} for rule, found in rows]


def shown(bench: Bench, vid: str, scenario: int) -> dict:
    """心里那一版和真实代码差在哪，同一种情形下各会怎样。"""
    v, (real, mine) = next(v for v in bench.variants if v["id"] == vid), witness.versus(bench, scenario, vid)
    rows = v["text"].split("\n")
    body = "\n".join(rows[bench.first_line - 1: bench.last_line + len(rows) - len(bench.text.split("\n"))])
    return {
        "line": bench.origin_line + v["line"] - 1, **{k: v[k] for k in ("family", "belief", "fact")}, "diff": difference(bench.function_text, body, context=1),
        "scenario": scenario, "conditions": real["conditions"], "real": real["view"], "mine": mine["view"], "told": {"real": real["told"], "mine": mine["told"]},
    }


def public(row: Belief | None, mend: dict | None = None) -> dict | None:
    """给页面看的。mend是目录里现成的写法，没请还原员时直接摆出来。"""
    found = row and known(row) or mend and {"mend": mend, "rule": None}
    if row is None:
        return {"state": "done", "stance": "", **_told(found)} if found else None
    out = {"state": "done" if found and row.state == "failed" else row.state, "stance": "" if row.stance == MINE and row.gap_id is None else row.stance, "gap_id": row.gap_id}
    if found:
        return {**out, **_told(found)}
    if row.state == "failed":
        return {**out, "why": WHY.get(row.why, WHY["failed"])}
    log = row.log or {}
    tries = len(log.get("tries", ()))
    return {**out, "tries": tries, "step": "look" if len(log.get("labs", ())) > tries else "think"}


def _told(found: dict) -> dict:
    return {"mend": {k: v for k, v in found["mend"].items() if k not in {"family", "told"}}, "places": len(elsewhere(found["mend"]["family"], found["rule"]))}


def elsewhere(family: str, rule: dict | None = None) -> list[str]:
    """还有哪几段示例代码里也会出现这种误解。换个函数再验时从里面挑。"""
    return rule["spread"] if rule else [name for name, row in mind_sources.samples().items() if family in row.get("families", ())]


async def noted(db, user_id: int) -> dict[str, dict]:
    """本人点过头、还留在错位清单里的误解，按类别取。从清单里删掉，就不再拿它出题。"""
    rows = await db.scalars(select(gaps.Gap.source).where(gaps.Gap.user_id == user_id, gaps.Gap.family.like("rule:%"), gaps.Gap.state != "archived").order_by(gaps.Gap.updated_at).limit(60))
    return {"rule:" + source["rule"]["id"]: source["rule"] for source in rows if source.get("rule")}


def rules(found: dict[str, dict]) -> list[Rule]:
    """只用来问本人自己。引擎换过版本后读不懂的规则跳过。"""
    ready = []
    for rule in found.values():
        with contextlib.suppress(Explained):
            ready.append(Rule.load({**rule, "weight": LEADING}))
    return ready
