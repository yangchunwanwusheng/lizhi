"""真实SQLite验证记忆的用户和投递双重隔离与本地遗忘。"""
import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from proofpilot.core.db import Base
from proofpilot.domain.memory import add_memory, forget_memory, list_memories


def test_forget_cannot_cross_user_or_mission(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "")

    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'memory.db').as_posix()}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                a = await add_memory(db, user_id=1, mission_id="m1", category="correction", content="只负责页面")
                b = await add_memory(db, user_id=1, mission_id="m2", category="correction", content="负责调度")
                await add_memory(db, user_id=2, mission_id="m3", category="preference", content="另一个账号")
                for uid, mid in [(2, "m1"), (1, "m2")]:
                    assert await forget_memory(db, user_id=uid, mission_id=mid, memory_id=a["id"]) is None
                assert await forget_memory(db, user_id=1, mission_id="m1", memory_id=a["id"])
                assert await list_memories(db, 1, "m1") == []
                tombstone = (await list_memories(db, 1, "m1", include_forgotten=True))[0]
                assert tombstone["content"] == tombstone["source_ref"] == ""
                assert [x["id"] for x in await list_memories(db, 1, "m2")] == [b["id"]]
                assert await list_memories(db, 2, "m1") == []
        finally:
            await engine.dispose()

    asyncio.run(run())
