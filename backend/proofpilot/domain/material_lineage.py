"""从上传文件追到引用它的档案、复用目标、场次和教练条目。用业务ID，不扫描个人正文。"""

from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from proofpilot.domain.coach import CoachItem
from proofpilot.domain.memory import AgentMemoryItem
from proofpilot.domain.memory_mirror import MirrorReceipt
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.repository import records_for
from proofpilot.domain.retained_sources import retain


async def scan_sources(db, mission, ids, claims):
    """新入口传上传回执。旧入口只按本任务逐字出现的主张关联，不能靠项目名推断。"""
    docs = list(await db.scalars(select(Record).filter_by(mission_id=mission.id, kind="material")))
    selected = set(ids or ())
    if not selected.issubset({r.id for r in docs}):
        raise HTTPException(409, "原文件已撤回，请先核对档案。")
    snippets = [line.strip() for line in claims.splitlines() if len(line.strip()) >= 5]
    selected.update(r.id for r in docs if any(line in r.data.get("text", "") for line in snippets))
    latest = await db.scalar(select(Record).filter_by(mission_id=mission.id, kind="dossier")
                             .order_by(Record.created_at.desc(), Record.id.desc()).limit(1))
    previous = [p.get("contribution") or p.get("name") for p in latest.data.get("projects", ())] if latest else []
    inherited = latest.id if latest and any(text and text in claims for text in previous) else None
    return {"material_ids": sorted(selected), "dossier_id": inherited}


def direct_versions(rows, removed):
    uploads = {r.id: r.data.get("name") for r in rows if r.kind == "material" and r.id in removed}
    if not uploads:
        return set()
    revoked = {row.id for row in rows if row.kind == "dossier" and (
        set(row.data.get("material_ids") or ()) & uploads.keys()
        or ("material_ids" not in row.data and set(row.data.get("sources", ())) & set(uploads.values()))
    )}
    raw = [row.data.get("text", "") for row in rows if row.id in uploads]
    for row in rows:
        if row.kind != "studio_scan":
            continue
        binding = row.data.get("scan_sources") or {}
        if set(binding.get("material_ids", ())) & removed or (
            "scan_sources" not in row.data and any(
                len(claim) >= 5 and any(claim in text for text in raw)
                for audit in row.data.get("audits", ()) if (claim := audit.get("claim"))
            )
        ):
            revoked.add(row.id)
    return revoked


def earlier_sessions(plan) -> set[str]:
    """这份计划参考过哪几场：上次的遗留问题、原题加练、接着上一面。"""
    basis, chosen = plan.get("material") or {}, plan.get("context_selection") or {}
    return {(basis.get("previous") or {}).get("session_id"), (basis.get("rehearsal") or {}).get("session_id"),
            chosen.get("source_session")} - {None}


def related_records(rows, versions):
    """沿已验证的结构化引用闭包传播。一个场次的开场、回答、复盘和复练必须共同失效。"""
    removed, sessions = set(versions), set()
    while True:
        before = len(removed), len(sessions)
        for row in rows:
            item = row.data
            sid = item.get("session_id")
            if row.kind == "dossier":
                scans = {item.get("scan_id"), *(p.get("repository_scan") for p in item.get("projects", ()))}
                scans.discard(None)
                if scans & removed:
                    removed.add(row.id)
                if row.id in removed and item.get("copied_from"):
                    removed.update(scans)
            if row.kind == "studio_scan" and (item.get("scan_sources") or {}).get("dossier_id") in removed:
                removed.add(row.id)
            if row.kind in {"interview_plan", "interview_proposal", "session_removed"}:
                basis = item.get("material") or {}
                selection = item.get("context_selection") or {}
                if (basis.get("dossier_id") in removed or basis.get("scan_id") in removed
                        or earlier_sessions(item) & sessions
                        or set(selection.get("turns", ())) & removed):
                    removed.add(row.id)
                    if sid:
                        sessions.add(sid)
            if sid in sessions or item.get("scan_id") in removed or any(item.get(key) in removed for key in (
                "review_turn_id", "turn_id", "source_turn_id", "answer_id", "question_id",
            )):
                removed.add(row.id)
        if before == (len(removed), len(sessions)):
            return removed


async def forget_links(db, mission, removed):
    """原记录要删掉了，引用它的教练条目、错位、试听、对质和记忆一起断开。"""
    for item in await db.scalars(select(CoachItem).filter_by(mission_id=mission.id).with_for_update()):
        if set(item.source_refs) & removed:
            item.status, item.payload, item.source_refs, item.create_digest = "forgotten", {}, [], None
            item.version += 1
        elif saved := item.payload.get("comparisons"):
            # 目标留着，摘了这些原话的对照不留。早先存的没写是哪两问，也清掉，要看时会重新生成。
            item.payload = {**item.payload, "comparisons": {
                key: one for key, one in saved.items() if one.get("turns") and not removed.intersection(one["turns"])}}
    from proofpilot.domain import approach, casefile, duel, echo, interview_probes, mind, prep
    await approach.forget(db, mission_id=mission.id, refs=set(removed))
    await casefile.forget(db, mission_id=mission.id, refs=set(removed))
    await interview_probes.forget(db, mission_id=mission.id, refs=set(removed))
    await prep.forget(db, mission_id=mission.id, refs=set(removed))
    await mind.forget(db, mission_id=mission.id, refs=set(removed))
    await echo.forget(db, mission_id=mission.id, refs=set(removed))
    await duel.forget(db, mission_id=mission.id, refs=set(removed))
    for memory in await db.scalars(select(AgentMemoryItem).filter_by(
            user_id=mission.user_id, mission_id=mission.id, status="active").with_for_update()):
        if memory.source_ref.rsplit(":", 1)[-1] not in removed:
            continue
        memory.status, memory.content, memory.source_ref = "forgotten", "", ""
        await db.execute(update(MirrorReceipt).filter_by(
            user_id=mission.user_id, mission_id=mission.id, memory_id=memory.id, operation="upsert"
        ).values(operation="forget", status="unconfirmed", reason="source_removed", attempt_id=uuid4().hex))


async def withdraw(db, mission, rows, versions, *, source_ids):
    """同一事务沿服务端生成的复用回执逐级处理，先锁父投递，再锁本人派生投递。"""
    from proofpilot.domain.interview_probes import Probes

    queue = [(mission, rows, versions, None)]
    visited = set()
    invalidated = []
    while queue:
        current, records, revoked, parent = queue.pop()
        if not revoked or current.id in visited:
            continue
        visited.add(current.id)
        retained, blocked = retain(db, current, records, revoked, source_ids, parent)
        removed = related_records(records, revoked | blocked)
        revoked = removed
        invalidated.append({"mission": current.id, "versions": sorted(
            row.id for row in records if row.id in removed and row.kind == "dossier"
        ), "sessions": sorted({
            row.data["session_id"] for row in records
            if row.id in removed and row.kind == "interview_plan" and row.data.get("session_id")
        })})
        from proofpilot.domain.repository_queue import revoke_jobs
        await revoke_jobs(db, current.id, revoked, cancel_pending=current.id != mission.id)
        dossiers = [r for r in records if r.kind == "dossier"]
        if dossiers and dossiers[-1].id in revoked and dossiers[-1].id not in retained:
            last = next((r.data for r in reversed(dossiers) if r.id not in revoked), {})
            current.title = " · ".join(filter(None, (last.get("company"), last.get("role"))))[:120] or "材料已撤回"
            if not current.role_id:
                current.role, current.jd = last.get("role", "待核对")[:40], last.get("jd", "")
        if current.id != mission.id:
            current.version += 1
            current.material_revision += 1
        await forget_links(db, current, removed)
        # 整场都撤了，开场时给这一场登记的特殊提问也不留，里面有从旧错位写出来的题。
        await db.execute(delete(Probes).where(Probes.mission_id == current.id, Probes.session_id.in_(invalidated[-1]["sessions"])))
        for row in records:
            if row.kind == "dossier_copy" and row.data.get("version") in revoked:
                child = await db.scalar(select(Mission).filter_by(
                    id=row.data["target"], user_id=mission.user_id).with_for_update())
                if child and child.id not in visited:
                    children = await records_for(db, child.id)
                    linked = {r.id for r in children if r.kind == "dossier" and (
                        r.data.get("copied_from") in revoked or (
                            "从个人档案复用的项目经历" in r.data.get("sources", ()) and "copied_from" not in r.data
                        )
                    )}
                    queue.append((child, children, linked, retained.get(row.data["version"])))
                # 防止旧复用请求返回已不对应原选择的档案。
                replacement = retained.get(row.data["version"])
                row.data = {**row.data, "withdrawn": True,
                            **({"version": replacement[0]} if replacement else {})}
            if row.id in removed:
                await db.delete(row)
    return invalidated
