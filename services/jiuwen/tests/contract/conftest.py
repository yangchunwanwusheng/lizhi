"""contract 测试共享事件循环的会话级收尾。"""

import pytest

from tests.contract._shared_loop import close_shared_loop


@pytest.fixture(scope="session", autouse=True)
def _close_shared_event_loop():
    """会话结束时关闭共享循环，避免 unclosed event loop 告警。"""

    yield
    close_shared_loop()
