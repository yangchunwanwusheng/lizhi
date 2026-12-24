"""可选的独立撤权日志。只存不透明ID，必须与旧业务备份分开保管。"""
from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, update

from proofpilot.core.db import db_manager
from proofpilot.domain.models import Mission

ENV = "PROOFPILOT_REVOCATION_JOURNAL"


def initialize(path: Path):
    """只初始化全新文件，不重置已有撤权记录。"""
    path = path.resolve()
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE withdrawn (kind TEXT, owner INTEGER, mission TEXT, resource TEXT, "
                   "PRIMARY KEY(kind, owner, mission, resource))")
        db.execute("PRAGMA user_version=1")


def _journal():
    """运行中不自动创建日志，防止恢复时误将丢失的日志当成空记录。"""
    path = Path(os.environ[ENV])
    if not path.is_absolute() or not path.is_file():
        raise RuntimeError("撤权日志缺失。请先恢复独立保管的日志，再启动服务。")
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=8)
    if db.execute("PRAGMA user_version").fetchone() != (1,):
        db.close()
        raise RuntimeError("撤权日志版本无法识别。")
    return db


async def remember(kind: str, owner: int, mission: str, resource: str):
    """归属与版本已核实后先持久记录撤权意图，确保恢复旧库也不会逆转选择。"""
    if not os.environ.get(ENV):
        return

    def write():
        with closing(_journal()) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("INSERT OR IGNORE INTO withdrawn VALUES(?,?,?,?)", (kind, owner, mission, resource))

    await asyncio.to_thread(write)


async def reconcile():
    """在接受请求前重放撤权，仅对同账户同投递同ID生效，不调用外部服务。"""
    if not os.environ.get(ENV):
        return 0
    from proofpilot.domain import casefile
    from proofpilot.domain.coach import CoachItem
    from proofpilot.domain.commands import invalidate_derived, withdraw_source
    from proofpilot.domain.interview_sessions import erase
    from proofpilot.domain.memory import AgentMemoryItem
    from proofpilot.domain.memory_mirror import MirrorReceipt, mark_mission_cleanup
    from proofpilot.domain.repository import records_for

    def load():
        with closing(_journal()) as log:
            return log.execute("SELECT kind,owner,mission,resource FROM withdrawn ORDER BY rowid").fetchall()

    entries = await asyncio.to_thread(load)
    async with db_manager.get_async_session_context() as db:
        for kind, owner, mid, key in entries:
            if kind not in {"source", "mission", "memory", "coach", "session", "case"}:
                raise RuntimeError("无法识别撤权记录，已阻止服务启动。")
            mission = await db.scalar(select(Mission).filter_by(id=mid, user_id=owner).with_for_update())
            if mission is None:
                continue
            if kind == "mission" and mid == key:
                from proofpilot.domain.repository_queue import revoke_jobs
                await revoke_jobs(db, mid)
                await mark_mission_cleanup(db, owner, mid)
                await db.delete(mission)
            elif kind == "source":
                rows = await records_for(db, mid)
                if any(row.id == key and row.kind in {"material", "source", "claim", "evidence"} for row in rows):
                    invalidate_derived(mission)
                    mission.version += 1
                    await withdraw_source(db, mission, rows, key)
            elif kind == "session":
                rows = await records_for(db, mid)
                if any(row.data.get("session_id") == key and row.kind != "session_removed" for row in rows):
                    await erase(db, mission, rows, key)
            elif kind == "coach":
                await db.execute(update(CoachItem).where(CoachItem.mission_id == mid, CoachItem.id == key,
                                  CoachItem.status != "forgotten").values(status="forgotten", source_refs=[],
                                  payload={}, create_digest=None, version=CoachItem.version + 1))
            elif kind == "case":
                await casefile.replay(db, mid, owner, key)
            elif kind == "memory":
                await db.execute(update(AgentMemoryItem).filter_by(id=key, user_id=owner, mission_id=mid)
                                 .values(status="forgotten", content="", source_ref=""))
                await db.execute(update(MirrorReceipt).filter_by(memory_id=key, user_id=owner, mission_id=mid,
                                  operation="upsert").values(operation="forget", status="unconfirmed",
                                  reason="restored", attempt_id=uuid4().hex))
        await db.commit()
    return len(entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只为全新环境创建独立撤权日志。恢复环境请指定原日志。")
    parser.add_argument("path", type=Path)
    initialize(parser.parse_args().path)
