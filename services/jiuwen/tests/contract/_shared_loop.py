"""契约测试共享事件循环：0.1.19.post3 的全局异步客户端绑定首个事件循环，
跨 asyncio.run 复用会报 "Event loop is closed"。同一 pytest 会话内的全部真实
模型测试统一用 run_shared 在同一循环上执行，彻底消除跨文件干扰。
"""

from __future__ import annotations

import asyncio

_loop: asyncio.AbstractEventLoop | None = None


def run_shared(coroutine):
    """在同一 pytest 会话内复用同一个事件循环执行协程。"""

    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
        asyncio.set_event_loop(_loop)
    return _loop.run_until_complete(coroutine)


def close_shared_loop() -> None:
    """pytest 会话结束时关闭共享循环（conftest 调用）。"""

    global _loop
    if _loop is not None and not _loop.is_closed():
        _loop.close()
    _loop = None
