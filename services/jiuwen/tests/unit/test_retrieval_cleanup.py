"""检索工具与会话清理测试（PR #8 P1）：真实 SDK 注册路径 + 合成模型结果。

验证 bounded_retrieval 在成功、异常、超时、取消路径后都移除本请求注册进
进程级 resource manager 的 read_evidence 工具（闭包持有本次证据，泄漏即
内存增长与已结束请求材料持续被持有），且并发请求互不误删；会话 release
在成功路径必然调用。模型调用被替换为合成返回，注册/清理走真实 SDK。
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

retrieval = importlib.import_module("agents.retrieval")

requires_sdk = pytest.mark.skipif(importlib.util.find_spec("openjiuwen") is None, reason="openjiuwen 未安装")


EVIDENCE = [
    {"id": "e1", "path": "auth.py", "excerpt": "HS256"},
    {"id": "e2", "path": "users.py", "excerpt": "bcrypt"},
]


@pytest.fixture(autouse=True)
def _sdk_writes_logs_to_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("API_KEY", "synthetic-key")
    monkeypatch.setenv("MODEL", "synthetic-model")


@pytest.fixture(scope="module")
def shared_runner():
    """module 级真实 Runner；SDK 导入前先切临时目录，测试内替换 run_agent/release。"""

    original_cwd = os.getcwd()
    os.chdir(tempfile.mkdtemp(prefix="pp-cleanup-"))
    with contextlib.suppress(Exception):  # loguru 未初始化时移除失败可忽略
        from loguru import logger

        logger.remove()
    from openjiuwen.core.runner.runner import Runner

    runner = Runner()
    holder = {"loop": asyncio.new_event_loop()}
    holder["loop"].run_until_complete(_start(runner))
    retrieval.set_runner(runner)
    yield runner
    holder["loop"].run_until_complete(runner.stop())
    holder["loop"].close()
    os.chdir(original_cwd)


async def _start(runner) -> bool:
    return await runner.start()


def _instrument(runner, monkeypatch, mode: str = "ok"):
    """替换 run_agent/release 为合成实现，返回注册快照与 release 记录。

    mode: ok=合成成功返回；boom=抛错；slow=长睡眠（供超时/取消用）。
    """

    seen_registered: list[str] = []
    released: list[str] = []

    async def fake_run_agent(agent, inputs, *, session=None, **kwargs):
        for card in agent.ability_manager._tools.values():
            seen_registered.append(card.id)
        if mode == "boom":
            raise RuntimeError("synthetic agent failure")
        if mode == "slow":
            await asyncio.sleep(5)
        await runner.resource_mgr.get_tool(card.id).invoke({"evidence_id": "e1"})
        return {"output": "模型编造了毫无依据的结论", "result_type": "answer"}

    async def fake_release(session_id, *, force=False):
        released.append(session_id)

    monkeypatch.setattr(runner, "run_agent", fake_run_agent)
    monkeypatch.setattr(runner, "release", fake_release)
    return seen_registered, released


def _assert_all_removed(runner, seen_registered):
    assert seen_registered, "run_agent 执行时应能观察到已注册的工具"
    for qualified_id in seen_registered:
        assert runner.resource_mgr.get_tool(qualified_id) is None, qualified_id


@requires_sdk
def test_cleanup_after_success_and_cross_request_isolation(shared_runner, monkeypatch):
    """成功路径：每个请求结束后其工具从全局 resource manager 移除，互不残留。"""

    seen, _released = _instrument(shared_runner, monkeypatch, "ok")
    loop = asyncio.new_event_loop()

    async def run_two():
        first = await retrieval.bounded_retrieval(EVIDENCE, "主张A", 1, "req-a")
        second = await retrieval.bounded_retrieval(EVIDENCE, "主张B", 1, "req-b")
        return first, second

    first, second = loop.run_until_complete(run_two())
    loop.close()
    assert "HS256" in first["digest"] and "HS256" in second["digest"]
    assert "编造" not in first["digest"]
    assert first["used_ids"] == ["e1"]
    _assert_all_removed(shared_runner, seen)
    assert len(seen) == 2  # 两个请求各注册一次，均已被清理


@requires_sdk
def test_cleanup_after_agent_exception(shared_runner, monkeypatch):
    """异常路径：run_agent 抛错时工具仍被清理（尽力清理不掩盖原异常）。"""

    seen, _released = _instrument(shared_runner, monkeypatch, "boom")
    loop = asyncio.new_event_loop()
    with pytest.raises(RuntimeError, match="synthetic"):
        loop.run_until_complete(retrieval.bounded_retrieval(EVIDENCE, "主张", 1, "req-x"))
    loop.close()
    _assert_all_removed(shared_runner, seen)


@requires_sdk
def test_cleanup_after_timeout(shared_runner, monkeypatch):
    """超时路径：外层 wait_for 超时后工具仍被清理。"""

    seen, _released = _instrument(shared_runner, monkeypatch, "slow")
    monkeypatch.setattr(retrieval, "_RETRIEVAL_TIMEOUT_S", 0.1)
    loop = asyncio.new_event_loop()
    with pytest.raises(TimeoutError):
        loop.run_until_complete(retrieval.bounded_retrieval(EVIDENCE, "主张", 1, "req-t"))
    loop.close()
    _assert_all_removed(shared_runner, seen)


@requires_sdk
def test_cleanup_after_cancellation(shared_runner, monkeypatch):
    """取消路径：任务被取消后工具仍被清理（服务 DELETE /requests/{id} 的路径）。"""

    seen, _released = _instrument(shared_runner, monkeypatch, "slow")
    loop = asyncio.new_event_loop()
    task = loop.create_task(retrieval.bounded_retrieval(EVIDENCE, "主张", 1, "req-c"))
    loop.run_until_complete(asyncio.sleep(0.05))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        loop.run_until_complete(task)
    loop.close()
    _assert_all_removed(shared_runner, seen)


@requires_sdk
def test_session_released_on_success(shared_runner, monkeypatch):
    """成功路径必须调用 runner.release 释放检索会话（checkpoint 残留同样是泄漏）。"""

    _seen, released = _instrument(shared_runner, monkeypatch, "ok")
    loop = asyncio.new_event_loop()
    loop.run_until_complete(retrieval.bounded_retrieval(EVIDENCE, "主张", 1, "req-r"))
    loop.close()
    assert len(released) == 1 and released[0].startswith("pp-retrieve-"), released


def test_available_budget_reads_all_authorized_fragments_without_calling_model(monkeypatch):
    """同一份候选证据和预算直接决定读取范围，无需构建检索子代理。"""
    monkeypatch.setattr(retrieval, "_runner", None)

    result = asyncio.run(retrieval.bounded_retrieval(EVIDENCE, "主张", 2, "req-direct"))

    assert result["used_ids"] == ["e1", "e2"]
    assert result["digest"] == "[e1] auth.py\nHS256\n\n[e2] users.py\nbcrypt"
    assert result["tool_calls"] == 2


def test_comparison_digest_keeps_the_roles_of_same_named_files():
    """文件名相同时，模型可以从实际已读摘要辨认两侧来源。"""
    records = [
        {"id": "own", "path": "worker.py", "excerpt": "return cached", "repository_role": "user_project"},
        {"id": "ref", "path": "worker.py", "excerpt": "return queued", "repository_role": "reference_project"},
    ]
    result = asyncio.run(retrieval.bounded_retrieval(records, "比较任务处理方式", 2, "pair"))
    assert result["digest"] == "[own] worker.py（个人实现）\nreturn cached\n\n[ref] worker.py（参考实现，仅用于对照）\nreturn queued"
