"""双模异步数据库层：默认 SQLite 零依赖启动，配置 DATABASE_URL 自动切换 PostgreSQL。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import JSON, Boolean, Column, DateTime, Integer, String, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now

Base = declarative_base()
BusinessBase = Base
JSON_VALUE = JSON().with_variant(JSONB, "postgresql")


class User(Base):
    """极简用户表，支持个人隔离、一键体验与独立部署多用户。"""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    display_name = Column(String(80), nullable=False, default="")
    password_hash = Column(String(256), nullable=False)
    is_admin = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class DatabaseManager:
    """统一管理 AsyncEngine 与 AsyncSession，支持测试和生产动态初始化。"""

    def __init__(self) -> None:
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None
        self._url: str | None = None

    def initialize(self, database_url: str | None = None) -> None:
        url = database_url or get_settings().database_url
        if self._engine is not None and self._url == url:
            return
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        engine = create_async_engine(url, echo=False, future=True, connect_args=connect_args)
        if url.startswith("sqlite"):
            @event.listens_for(engine.sync_engine, "connect")
            def _enable_sqlite_fk(dbapi_conn, _connection_record) -> None:
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()
        self._engine = engine
        self._session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        self._url = url

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            self.initialize()
        assert self._engine is not None
        return self._engine

    async def create_tables(self) -> None:
        # 导入所有 ORM 模型确保建表完整
        import proofpilot.core.jobs  # noqa: F401
        import proofpilot.domain.coach  # noqa: F401
        import proofpilot.domain.duel  # noqa: F401
        import proofpilot.domain.echo  # noqa: F401
        import proofpilot.domain.gaps  # noqa: F401
        import proofpilot.domain.memory  # noqa: F401
        import proofpilot.domain.mind  # noqa: F401
        import proofpilot.domain.models  # noqa: F401

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None
            self._url = None

    @asynccontextmanager
    async def get_async_session_context(self) -> AsyncIterator[AsyncSession]:
        if self._session_factory is None:
            self.initialize()
        assert self._session_factory is not None
        async with self._session_factory() as session:
            yield session


db_manager = DatabaseManager()


async def get_db() -> AsyncIterator[AsyncSession]:
    async with db_manager.get_async_session_context() as session:
        yield session
