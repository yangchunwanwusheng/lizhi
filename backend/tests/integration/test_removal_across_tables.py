"""删一场、删投递、删账号、撤回材料，面试里带出来的每张表都要跟着清。

默认用临时SQLite。设了LIZHI_SESSIONS_TEST_DB就在那个PostgreSQL库上跑同一份用例，两边的外键和JSON比较不一样。
"""

import json
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from proofpilot.core.db import Base, db_manager
from proofpilot.domain.approach import Approach, Study
from proofpilot.domain.casefile import CaseChoice
from proofpilot.domain.duel import Board, Duel
from proofpilot.domain.interview_probes import Probes
from proofpilot.domain.live_check import LiveCheck
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.prep import PrepNote
from tests.integration.test_session_removal import delivery, interview, owner, put, web  # noqa: F401

NEW = (Approach, Study, CaseChoice, Board, Duel, Probes, LiveCheck, PrepNote)


async def everything():
    """库里每张表的每一行。"""
    async with db_manager.get_async_session_context() as db:
        return {table.name: [json.dumps(dict(r._mapping), default=str, ensure_ascii=False) for r in await db.execute(select(table))] for table in Base.metadata.sorted_tables}


async def holding(mark):
    return sorted(name for name, rows in (await everything()).items() if any(mark in row for row in rows))


async def bring(target, session, mark):
    """一场面试会带出来的每样东西，都写上同一个记号。"""
    user, turn = await owner(target.mid), session.turns[0]
    async with db_manager.get_async_session_context() as db:
        plan = next(r.id for r in await db.scalars(select(Record).filter_by(mission_id=target.mid, kind="interview_plan")) if r.data["session_id"] == session.sid)
    board = Board(id=uuid4().hex, user_id=user, mission_id=target.mid, fingerprint=uuid4().hex, title="下单", bench={})
    said = Duel(id=uuid4().hex, user_id=user, board_id=board.id, request_id=uuid4().hex, text=mark, state="done")
    await put(board)
    await put(said)
    async with db_manager.get_async_session_context() as db:
        await db.execute(delete(Study).where(Study.session_id == session.sid))  # 散场时自动排了一次，换成学完了的
        await db.commit()
    await put(
        LiveCheck(session_id=session.sid, user_id=user, mission_id=target.mid, duel_id=said.id, turn_id=turn, entry="pay", quote=mark, claim=mark, scene=mark, outcome=mark, said=mark),
        Probes(session_id=session.sid, user_id=user, mission_id=target.mid, data={"revisit": [mark]}),
        CaseChoice(user_id=user, mission_id=target.mid, item_id=f"note:{uuid4().hex}", text=mark, refs=[turn], since={"session": session.sid}),
        CaseChoice(user_id=user, mission_id=target.mid, item_id=f"live:{turn}", state="corrected", text=mark, refs=[turn]),
        PrepNote(session_id=session.sid, user_id=user, mission_id=target.mid, state="done", notes=[{"question": mark}], refs=[plan, target.dossier]),
        Approach(user_id=user, mission_id=target.mid, session_id=session.sid, knob="pace", value="slow", line=mark, say=mark, evidence=[{"turn_id": turn, "quote": mark}], state="trying"),
        Study(user_id=user, mission_id=target.mid, session_id=session.sid, refs=[turn], log={"said": mark}, state="done"),
    )


async def two_sessions(web):  # noqa: F811
    target = await delivery(web)
    marks = [f"记号{uuid4().hex}" for _ in range(2)]
    sessions = [await interview(web, target, "失败后按请求号去重。"), await interview(web, target, "重试三次后转人工。")]
    for session, mark in zip(sessions, marks, strict=True):
        await bring(target, session, mark)
    assert await holding(marks[0]) == await holding(marks[1]) == sorted({m.__tablename__ for m in NEW} - {"proofpilot_duel_boards"})
    return target, sessions, marks


async def test_deleting_a_session_clears_every_table_and_leaves_the_other_one(web):  # noqa: F811
    _, (first, _), marks = await two_sessions(web)
    before = await holding(marks[1])
    assert (await web.delete(first.path)).status_code == 204
    assert await holding(marks[0]) == [] and await holding(marks[1]) == before
    assert await holding(first.sid) == [], "连场次编号也不留在别的表里"


async def test_withdrawing_the_material_clears_what_was_built_on_it(web):  # noqa: F811
    target, sessions, marks = await two_sessions(web)
    done = await web.post(f"proofpilot/missions/{target.mid}/commands", json={
        "request_id": uuid4().hex, "action": "delete_record", "payload": {"record_id": target.material}})
    assert done.is_success, done.text
    assert {sid for row in done.json()["invalidated"] for sid in row["sessions"]} == {s.sid for s in sessions}
    assert [await holding(mark) for mark in marks] == [[], []]


@pytest.mark.parametrize("whole", ["投递", "账号"])
async def test_deleting_the_delivery_or_the_account_leaves_nothing(web, whole):  # noqa: F811
    target, _, marks = await two_sessions(web)
    user = await owner(target.mid)
    if whole == "投递":
        assert (await web.delete(f"proofpilot/missions/{target.mid}")).status_code == 204
    else:
        users = Base.metadata.tables["users"]
        async with db_manager.get_async_session_context() as db:
            await db.execute(delete(users).where(users.c.id == user))
            await db.commit()
        async with db_manager.get_async_session_context() as db:
            for table in Base.metadata.sorted_tables:
                if "user_id" in table.c:
                    assert not (await db.execute(select(table).where(table.c.user_id == user))).first(), table.name
    assert [await holding(mark) for mark in marks] == [[], []]
    async with db_manager.get_async_session_context() as db:
        assert await db.get(Mission, target.mid) is None
        for table in Base.metadata.sorted_tables:
            if "mission_id" in table.c:
                assert not (await db.execute(select(table).where(table.c.mission_id == target.mid))).first(), table.name
