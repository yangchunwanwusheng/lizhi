"""同一事件循环内，所有仓库共享按平台划分的读取预算。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class _Budget:
    total: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(8))
    hosts: dict[str, asyncio.Semaphore] = field(default_factory=dict)
    users: dict[int | None, asyncio.Semaphore] = field(default_factory=dict)
    active: int = 0


_budgets: dict[asyncio.AbstractEventLoop, _Budget] = {}


_actor: ContextVar[int | None] = ContextVar("repository_actor", default=None)


@contextmanager
def read_as(user_id: int | None):
    """主体来自已校验任务，未登录的预览共享同一额度。"""
    token = _actor.set(user_id if user_id is not None else 0)
    try:
        yield
    finally:
        _actor.reset(token)


@asynccontextmanager
async def _lease(host):
    loop = asyncio.get_running_loop()
    budget = _budgets.setdefault(loop, _Budget())
    budget.active += 1
    try:
        user = budget.users.setdefault(_actor.get(), asyncio.Semaphore(4)) if _actor.get() is not None else None
        yield budget.total, budget.hosts.setdefault(host, asyncio.Semaphore(4)), user
    finally:
        budget.active -= 1
        if budget.active == 0:
            _budgets.pop(loop)


async def read_selected(adapter, reader, host, owner, name, commit, entries):
    """输入顺序决定证据顺序。失败后停止领新文件，回收同一批在途任务。"""
    if not entries:
        return []
    pending = iter(enumerate(entries))
    result = [None] * len(entries)
    async with _lease(host) as (total, platform, user):
        failed = False

        async def worker():
            nonlocal failed
            for index, item in pending:
                async with user or nullcontext(), platform, total:
                    if failed:
                        return
                    try:
                        result[index] = await adapter.read_blob(reader, owner, name, item, commit)
                    except BaseException:
                        failed = True
                        raise

        running = [asyncio.create_task(worker()) for _ in range(min(4, len(entries)))]
        try:
            await asyncio.gather(*running)
        finally:
            for job in running:
                if not job.done():
                    job.cancel()
            await asyncio.gather(*running, return_exceptions=True)
    return result
