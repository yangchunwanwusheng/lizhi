"""错位清单的排期：隔天再验通过才前进，当天重做只算练习。"""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from proofpilot.core.auth import create_guest
from proofpilot.core.db import db_manager
from proofpilot.core.errors import InvalidInputError
from proofpilot.domain import gaps

TONIGHT = datetime(2026, 12, 22, 15, 30, tzinfo=UTC)  # 北京时间23:30


@pytest_asyncio.fixture
async def db(tmp_path):
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'gaps.db').as_posix()}")
    await db_manager.create_tables()
    async with db_manager.get_async_session_context() as session:
        yield session
    await db_manager.close()


async def add(db, user, now=TONIGHT, **extra):
    return await gaps.record(db, user_id=user.id, kind="code", thought="任何异常都会重试", actual="只有超时会重试", key="catch:1",
                             family="catch", source={"type": "mind", "id": "s1"}, now=now, **extra)


async def test_a_gap_found_tonight_is_due_tomorrow_morning(db):
    row = await add(db, await create_guest(db))
    assert row.due_at == datetime(2026, 12, 22, 16, 0, tzinfo=UTC)  # 北京时间次日零点
    assert not gaps.is_due(row, TONIGHT) and gaps.is_due(row, TONIGHT + timedelta(hours=8))


async def test_three_spaced_passes_hold_and_a_slip_starts_over(db):
    row, now = await add(db, await create_guest(db)), TONIGHT
    assert gaps.settle(row, True, now=now) == "practised" and row.step == 0
    for expected in ("practising", "practising", "held"):
        now = row.due_at + timedelta(hours=9)
        assert gaps.settle(row, True, now=now) == "held"
        assert row.state == expected
    assert row.due_at is None and not gaps.is_due(row, now + timedelta(days=90))
    assert gaps.settle(row, False, now=now) == "slipped"
    assert (row.state, row.step) == ("open", 0) and row.due_at > now


async def test_the_same_gap_is_updated_and_users_never_share_rows(db):
    one, other = await create_guest(db), await create_guest(db)
    first = await add(db, one)
    gaps.settle(first, True, now=first.due_at)
    second = await add(db, one, now=TONIGHT + timedelta(days=3))
    await add(db, other)
    assert second.id == first.id and second.seen == 2 and second.step == 0
    assert await db.scalar(select(func.count()).select_from(gaps.Gap)) == 2
    assert await gaps.tendencies(db, one.id) == {"catch": 4.0}


async def test_a_gap_needs_both_sides(db):
    user = await create_guest(db)
    with pytest.raises(InvalidInputError):
        await gaps.record(db, user_id=user.id, kind="code", thought=" ", actual="x", key="k")
