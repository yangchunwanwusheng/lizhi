"""把一次多智能体协作放到后台进行：边收边落库，刷新页面不影响，删除记录就停下。"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta

import httpx

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import UTC, utc_now
from proofpilot.core.db import db_manager
from proofpilot.core.errors import DomainError

logger = logging.getLogger(__name__)
STALE, MANY = timedelta(seconds=150), 6
CAUSES = {"timeout", "busy", "connect", "offline", "stopped", "failed"}
jobs: dict[str, asyncio.Task] = {}


class Busy(DomainError):
    http_status = 429


class Offline(DomainError):
    http_status = 503


class Lost(Exception):
    """协作没有完成。why只有类别，不含供应商原话。"""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why if why in CAUSES else "failed"


def admit(texts: dict[str, str]) -> None:
    """没接模型或同时进行的太多时，在建立记录之前就说清楚。"""
    if not get_settings().jiuwen_configured:
        raise Offline(texts["offline"], code="offline")
    if sum(1 for t in jobs.values() if not t.done()) >= MANY:
        raise Busy(texts["busy"])


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(10, read=90), trust_env=False)


async def listen(path: str, payload: dict):
    """逐条产出智能体服务的事件。结束事件一并产出，失败时抛出Lost。"""
    settings = get_settings()
    try:
        async with _client() as client, client.stream(
                "POST", settings.jiuwen_url + path, json=payload, headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"}) as reply:
            if reply.status_code != 200:
                raise Lost({429: "busy", 503: "connect", 504: "timeout"}.get(reply.status_code, "failed"))
            async for text in reply.aiter_lines():
                if text.strip():
                    item = json.loads(text)
                    if item["event"] == "failed":
                        raise Lost(item.get("why", "failed"))
                    yield item
    except httpx.TimeoutException as error:
        raise Lost("timeout") from error
    except httpx.TransportError as error:
        raise Lost("connect") from error


async def save(model, key: str, **values) -> None:
    async with db_manager.get_async_session_context() as db:
        row = await db.get(model, key)
        if row is None:
            raise asyncio.CancelledError  # 本人已删除或材料已撤回，不再继续
        for name, value in values.items():
            setattr(row, name, value)
        await db.commit()


async def _mark(model, key: str, why: str) -> None:
    try:
        await save(model, key, state="failed", why=why)
    except asyncio.CancelledError:
        pass


async def _follow(model, key: str, log: dict, path: str, payload: dict, fold, finish) -> None:
    try:
        async for item in listen(path, payload):
            log = fold(log, item)
            await save(model, key, log=log)
        await finish(key, log)
    except asyncio.CancelledError:
        await asyncio.shield(_mark(model, key, "stopped"))
        raise
    except Lost as error:
        await _mark(model, key, error.why)
    except Exception as error:  # noqa: BLE001 后台任务的最后一道边界，只记类型
        logger.warning("relay failed path=%s type=%s", path, type(error).__name__)
        await _mark(model, key, "failed")


def launch(model, key: str, log: dict, path: str, payload: dict, fold, finish) -> None:
    """提交后再启动，避免任务先于记录出现。fold(log, item)并入一条事件，finish(key, log)收尾并改状态。"""
    task = asyncio.create_task(_follow(model, key, dict(log or {}), path, payload, fold, finish))
    jobs[key] = task
    task.add_done_callback(lambda _: jobs.pop(key, None))


async def stop(key: str) -> None:
    if task := jobs.get(key):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def release() -> None:
    tasks = list(jobs.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def aware(value):
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def settle_stale(row) -> None:
    """服务重启时没做完的，说明白并允许重来。"""
    if row.state == "running" and row.id not in jobs and aware(row.updated_at) < utc_now() - STALE:
        row.state, row.why = "failed", "stopped"
