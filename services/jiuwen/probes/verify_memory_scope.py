"""隔离检查固定Core SDK的SQL消息层，只使用内存库里的合成问答。"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from importlib.metadata import version

from openjiuwen.core.foundation.store.db.default_db_store import DefaultDbStore
from openjiuwen.core.memory.manage.mem_model.db_model import create_tables
from openjiuwen.core.memory.manage.mem_model.message_manager import (
    MessageAddRequest,
    MessageManager,
)
from openjiuwen.core.memory.manage.mem_model.sql_db_store import SqlDbStore
from openjiuwen.core.memory.manage.mem_model.sql_message_store import SqlMessageStore
from sqlalchemy.ext.asyncio import create_async_engine


async def main():
    """SDK负责用户、场次和投递过滤，应用侧再强制时点边界。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        db = DefaultDbStore(engine)
        await create_tables(db)
        messages = MessageManager(SqlMessageStore(sql_db_store=SqlDbStore(db)))
        origin = datetime(2026, 1, 1, tzinfo=UTC)
        scope = {"user_id": "alice", "scope_id": "missionA", "session_id": "interview1"}
        samples = [
            (scope, "before"),
            (scope, "cut"),
            (scope, "after"),
            ({**scope, "user_id": "bob"}, "other-user"),
            ({**scope, "scope_id": "missionB"}, "other-mission"),
            ({**scope, "session_id": "interview2"}, "other-session"),
        ]
        for i, (target, content) in enumerate(samples):
            request = MessageAddRequest(
                **target,
                content=content,
                role="user",
                timestamp=origin + timedelta(seconds=i),
            )
            await messages.add(request)
        selected = await messages.get(**scope)
        assert [row.content for row, _ in selected] == ["before", "cut", "after"]
        cut = origin + timedelta(seconds=1)
        assert [row.content for row, time in selected if time < cut] == ["before"]
        assert await messages.delete_by_user_and_scope(
            user_id="alice", scope_id="missionA"
        )
        assert not await messages.get(**scope)
        assert not await messages.get(**samples[-1][0])
        for target, expected in samples[3:5]:
            assert [row.content for row, _ in await messages.get(**target)] == [
                expected
            ]
        print(
            json.dumps(
                {
                    "core": version("openjiuwen"),
                    "scope": True,
                    "application_cut": True,
                    "forget_scope": True,
                }
            )
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
