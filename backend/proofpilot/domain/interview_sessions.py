"""单场面试的标题和删除。只动这一场自己的记录，别的场次原样留着。"""

from __future__ import annotations

import unicodedata
from datetime import datetime

from sqlalchemy import delete, select

from proofpilot.core.datetime import utc_now
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import echo, revocations
from proofpilot.domain.coach import CoachItem
from proofpilot.domain.interview_probes import Probes
from proofpilot.domain.material_lineage import earlier_sessions, forget_links
from proofpilot.domain.models import Record
from proofpilot.domain.reporting.studio_review import was_assisted
from proofpilot.domain.workbench_tasks import CATALOG

TITLE_LIMIT = 40
# 重答、练习和提交靠这几个字段挂在某一问或某次提交上。
LINKS = ("review_turn_id", "source_turn_id", "challenge_turn_id", "turn_id", "parent_attempt_id")
# 会参考前面场次的几种记录。session_removed是删掉的场次留下的编号，不含内容。
PLANS = {"interview_plan", "interview_proposal", "session_removed"}


def clean_title(text: str) -> str:
    """标题只当一行字用。换行、控制字符、零宽字符和改变书写方向的字符都不留。"""
    shown = (" " if c.isspace() else c for c in unicodedata.normalize("NFC", text)
             if c.isspace() or not unicodedata.category(c).startswith("C"))
    title = " ".join("".join(shown).split())
    if len(title) > TITLE_LIMIT:
        raise InvalidInputError(f"标题最多{TITLE_LIMIT}个字。")
    return title


def titles(rows) -> dict[str, str]:
    return {r.data["session_id"]: r.data["title"] for r in rows if r.kind == "session_title"}


def _context(row) -> dict:
    value = row.data.get("context")
    return value if isinstance(value, dict) else {}


def _session(row) -> str | None:
    """这条记录写明的所属场次。"""
    data = row.data
    return (data.get("session_id") or data.get("interview_session_id") or _context(row).get("interview_session_id")
            or (data.get("challenge_receipt") or {}).get("session_id"))


def belongings(rows, sid: str) -> set[str]:
    """收齐这一场自己的记录：计划、计时、回答、讲评、重答、练习和提交。写明属于别的场次的一律不收。"""
    found, challenges = set(), set()
    while True:
        before = len(found), len(challenges)
        for row in rows:
            if row.kind == "session_removed":
                continue
            data, context, owner = row.data, _context(row), _session(row)
            linked = any(part.get(key) in found for part in (data, context) for key in LINKS)
            asked = {data.get("challenge_id"), context.get("challenge_id")} - {None}
            if owner == sid or (owner is None and (linked or asked & challenges)):
                found.add(row.id)
                challenges |= asked
                if row.kind == "event" and data.get("challenge"):
                    challenges.add(data["challenge"]["id"])
        if before == (len(found), len(challenges)):
            break
    if not found:
        raise ResourceNotFoundError("找不到这一场面试。")
    # 只为这一场做过的面试建议一起走，别的场次用过的留下。
    used = {r.data.get("proposal_id") for r in rows if r.kind == "interview_plan" and r.id not in found}
    own = {r.data.get("proposal_id") for r in rows if r.kind == "interview_plan" and r.id in found}
    return found | {r.id for r in rows if r.kind == "interview_proposal" and r.id not in used
                    and (r.id in own or sid in earlier_sessions(r.data))}


async def _saved(db, mission_id: str, found: set[str]) -> list[CoachItem]:
    items = await db.scalars(select(CoachItem).where(CoachItem.mission_id == mission_id, CoachItem.status != "forgotten"))
    return [item for item in items if set(item.source_refs) & found]


def _open_session(rows) -> str | None:
    """还没结束的那一场，同一投递最多一场。"""
    clock = next((r.data for r in reversed(rows) if r.kind == "event" and r.data.get("action") == "studio_interview"), None)
    return clock["session_id"] if clock and clock["status"] != "finished" else None


async def holding(db, mission, rows, sid: str, found: set[str]) -> str:
    """有别的事正用着这一场，现在还不能删的原因。可以删时返回空字符串。"""
    running = _open_session(rows)
    if running and running != sid:
        plan = next((r.data for r in rows if r.kind == "interview_plan" and r.data.get("session_id") == running), {})
        goals = {item.id for item in await _saved(db, mission.id, found)}
        if sid in earlier_sessions(plan) or (plan.get("context_selection") or {}).get("goal_id") in goals:
            return "进行中的面试正接着这一场的内容。先结束那一场，再来删除。"
    now = utc_now()
    if any(r.id in found and r.data.get("status") == "in_progress" and now < datetime.fromisoformat(r.data["lease_expires_at"])
           for r in rows):
        return "编码助手还在处理这一场的练习，等它回复完再删除。"
    return ""


async def outlook(db, mission, rows, sid: str) -> dict:
    """删除前说清会带走什么。和真正删除用同一份清单。"""
    found = belongings(rows, sid)
    refs = [set((source or {}).get("refs", ())) for source in await db.scalars(
        select(echo.EchoRun.source).where(echo.EchoRun.mission_id == mission.id))]
    gone, _ = await echo.leaving(db, mission_id=mission.id, refs=found)
    return {
        "blocked": await holding(db, mission, rows, sid, found),
        "unfinished": _open_session(rows) == sid,
        "submissions": sum(r.id in found and r.kind == "attempt" for r in rows),
        "retries": sum(r.id in found and r.kind == "review_practice" for r in rows),
        "saved": sum(item.kind in {"story", "goal"} for item in await _saved(db, mission.id, found)),
        "retells": sum(bool(ids & found) for ids in refs),
        "gaps": len(gone),
        "others": len({_session(r) for r in rows if r.kind in {"interview_plan", "counterfactual_turn"}} - {None, sid}),
        "followed": sum(r.kind == "interview_plan" and r.id not in found and sid in earlier_sessions(r.data) for r in rows),
    }


def _outline(plan: dict) -> dict:
    """后来的场次参考过这一场。只留编号，以后撤回材料时还能顺着找到它们。"""
    basis, chosen = plan.get("material") or {}, plan.get("context_selection") or {}
    return {
        "material": {
            **{key: basis.get(key) for key in ("dossier_id", "scan_id")},
            **{key: {"session_id": (basis.get(key) or {}).get("session_id")} for key in ("previous", "rehearsal")},
        },
        "context_selection": {"source_session": chosen.get("source_session"), "turns": chosen.get("turns", [])},
    }


def _exposures(rows, found: set[str]) -> list[Record]:
    """见过的题、看过的提示仍然算数，否则删掉一场就能把旧题当新题重测。只留题号，不留作答。"""
    seen = {}
    for row in rows:
        task = row.data.get("task_id")
        if row.id in found and row.kind == "attempt" and task in CATALOG:
            first, helped = seen.get(task, (row, False))
            seen[task] = first, helped or was_assisted(row.data)
    marks = []
    for row, helped in seen.values():
        mark = {key: row.data[key] for key in ("task_id", "skill_id", "family_id") if row.data.get(key)}
        marks.append(Record(
            mission_id=row.mission_id, created_at=row.created_at, kind="hint" if helped else "event",
            data=mark if helped else {"action": "issue_challenge", "previously_issued": True, **mark},
        ))
    return marks


async def erase(db, mission, rows, sid: str) -> None:
    """删掉一场和它带出来的内容。调用方已持有任务写锁，并负责提交。"""
    found = belongings(rows, sid)
    left = [r for r in rows if r.id not in found]
    plan = next((r for r in rows if r.id in found and r.kind == "interview_plan"), None)
    if plan and any(r.kind in PLANS and sid in earlier_sessions(r.data) for r in left):
        db.add(Record(mission_id=mission.id, kind="session_removed", created_at=plan.created_at,
                      data={"session_id": sid, **_outline(plan.data)}))
    db.add_all(_exposures(rows, found))
    _, elsewhere = await echo.leaving(db, mission_id=mission.id, refs=found)
    for gap, finding in elsewhere:
        for field, value in finding.items():
            setattr(gap, field, value)
    await db.flush()
    await forget_links(db, mission, found)
    await db.execute(delete(Probes).where(Probes.session_id == sid, Probes.mission_id == mission.id))
    for row in rows:
        if row.id in found:
            await db.delete(row)
    await db.flush()


async def remove(db, mission, rows, sid: str) -> None:
    """本人确认后删除。先核对有没有正在用它的面试，再记进撤权日志。"""
    found = belongings(rows, sid)
    if _open_session(rows) == sid:
        raise StateConflictError("这一场还没结束。先结束面试，再来删除。")
    if reason := await holding(db, mission, rows, sid, found):
        raise StateConflictError(reason)
    await erase(db, mission, rows, sid)
    await revocations.remember("session", mission.user_id, mission.id, sid)
    await db.commit()


async def rename(db, mission, rows, sid: str, text: str) -> str:
    """改这一场的标题。留空就恢复原来的叫法。"""
    title = clean_title(text)
    belongings(rows, sid)
    row = next((r for r in rows if r.kind == "session_title" and r.data["session_id"] == sid), None)
    if row and not title:
        await db.delete(row)
    elif row:
        row.data = {**row.data, "title": title}
    elif title:
        db.add(Record(mission_id=mission.id, kind="session_title", request_id=f"session-title:{sid}",
                      data={"session_id": sid, "title": title}))
    await db.commit()
    return title
