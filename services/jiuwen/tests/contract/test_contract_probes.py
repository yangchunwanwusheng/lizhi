"""openJiuwen 0.1.19.post3 契约测试：真实 SDK 入口，无模型环境自动跳过模型用例。

运行方式（services/jiuwen 下）：`uv sync --locked && uv run pytest tests/contract -v`。
模型用例需要 BASE_URL/API_KEY/MODEL；不注入 mock，探针内部即真实 SDK 入口。
模型探针在单个事件循环内聚合执行：SDK 的全局异步客户端绑定首个事件循环，
跨 asyncio.run 复用会报 "Event loop is closed"（这本身是 0.1.19.post3 的集成契约，
B02 的常驻服务形态天然满足单循环前提）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path

import pytest

from tests.contract._shared_loop import run_shared

PROBE_PATH = Path(__file__).resolve().parents[2] / "contract_probe.py"


def _load_probe():
    spec = importlib.util.spec_from_file_location("contract_probe", PROBE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _has_model_env() -> bool:
    return os.getenv("PROOFPILOT_REAL_MODEL_TESTS") == "1" and all(
        os.environ.get(name) for name in ("BASE_URL", "API_KEY", "MODEL")
    )


needs_model = pytest.mark.skipif(not _has_model_env(), reason="需要显式 PROOFPILOT_REAL_MODEL_TESTS=1 和 BASE_URL/API_KEY/MODEL")
requires_sdk = pytest.mark.skipif(importlib.util.find_spec("openjiuwen") is None, reason="openjiuwen 未安装")


@pytest.fixture(scope="module")
def probe():
    module = _load_probe()
    module._quiet()
    return module


@pytest.fixture(autouse=True)
def _sdk_writes_logs_to_cwd(tmp_path, monkeypatch):
    """SDK 首次导入会在 CWD 创建 logs/ 文件夹；测试统一切到临时目录避免污染仓库。"""

    monkeypatch.chdir(tmp_path)


@requires_sdk
def test_runner_start_stop_and_restart(probe, tmp_path):
    """Runner 生命周期：start 真值、stop 后同一进程可再次 start。"""
    assert run_shared(probe.runner_lifecycle(tmp_path))["started"]
    result = run_shared(probe.runner_lifecycle(tmp_path))
    assert result["started"] and result["second_start"]
    assert result["sdk"] == "0.1.19.post3"


@requires_sdk
def test_runner_rejects_run_before_start(probe):
    """负例：未 start 的 Runner 上执行必须显式失败，不得静默返回空结果。"""
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent

    runner = Runner()
    agent = ReActAgent(AgentCard(id="pp-neg", name="neg", description="negative"))

    async def attempt():
        await asyncio.wait_for(runner.run_agent(agent, {"query": "hi"}), timeout=20)

    # 契约是"必须显式失败"，不限定具体异常类型。
    with pytest.raises(Exception) as exc_info:
        run_shared(attempt())
    # 区分度：失败必须发生在模型调用之前，而不是无 LLM 配置的模型层错误。
    assert "model call failed" not in str(exc_info.value)


@requires_sdk
def test_workflow_tool_component_reads_input_evidence(probe, tmp_path):
    """图工作流经真实 ToolComponent 读取输入证据（无需模型，文件标记证明执行）。"""
    result = run_shared(probe.workflow_invoke(tmp_path))
    assert result["tool_ran_marker"] == {"evidence_id": "ev-1"}


@requires_sdk
def test_interrupt_probe_distinguishes_provider_timeout_and_early_completion(probe):
    """提前完成的请求和供应商自己的超时都不是外层成功中断。"""
    from openjiuwen.core.runner.callback import LLMCallEvents, trigger

    async def run():
        async def early():
            await trigger(LLMCallEvents.LLM_INPUT)
            return "done"

        async def provider_timeout():
            await trigger(LLMCallEvents.LLM_INPUT)
            await asyncio.sleep(0.01)
            raise TimeoutError("provider")

        assert not await probe.interrupt_model_call(early, deadline=True)
        with pytest.raises(TimeoutError, match="provider"):
            await probe.interrupt_model_call(provider_timeout, deadline=True)

    run_shared(run())


@requires_sdk
@needs_model
def test_model_contract_suite(probe, tmp_path):
    """单循环聚合全部真实模型契约：invoke/流式/模型工具调用/取消/超时/非法引用。"""

    async def suite() -> dict:
        invoke = await probe.agent_invoke(tmp_path)
        stream = await probe.agent_stream(tmp_path)
        tool_call = await probe.agent_tool_call(tmp_path)
        cancel = await probe.cancel_probe(tmp_path)
        timeout = await probe.timeout_probe(tmp_path)
        invalid = await probe.invalid_output_probe(tmp_path)
        return {
            "invoke": invoke,
            "stream": stream,
            "tool_call": tool_call,
            "cancel": cancel,
            "timeout": timeout,
            "invalid": invalid,
        }

    results = run_shared(suite())

    assert results["invoke"]["first_sample"]
    # 契约记录：同一 session id 跨调用保持上下文（一次性 token 被第二次调用精确复述）。
    assert results["invoke"]["session_context_kept"] is True

    assert results["stream"]["chunk_count"] >= 1 and results["stream"]["first_chunk_sample"]

    # 验收核心：真实模型发起工具调用并读取输入证据。
    assert results["tool_call"]["tool_ran_marker"] == {"evidence_id": "ev-1"}

    assert results["cancel"]["cancelled"] and results["cancel"]["runner_reusable"]
    assert results["timeout"]["timed_out"] and results["timeout"]["runner_reusable"]

    # 模型可能不遵循指令，这里只记录方向；校验逻辑由纯函数单测独立覆盖。
    assert isinstance(results["invalid"]["model_cited_forbidden_id"], bool)


def test_citation_validator_pure_function(probe):
    """校验逻辑用固定输入独立验证，不依赖模型行为。"""
    assert probe.citations_authorized("引用了 ev-1", {"ev-1"}) is True
    assert probe.citations_authorized("引用了 ev-999", {"ev-1"}) is False
    assert probe.citations_authorized("无引用", {"ev-1"}) is True
    assert probe.citations_authorized("ev-1 和 ev-2", {"ev-1"}) is False


def test_probe_never_uses_legacy_api():
    """版本纪律：探针不得 import legacy 模块（docstring 提及不算，只查 import 行与调用）。"""
    import re

    source = PROBE_PATH.read_text(encoding="utf-8")
    import_lines = [line for line in source.splitlines() if line.strip().startswith(("import ", "from "))]
    assert not any(re.search(r"legacy", line) for line in import_lines), import_lines
    assert "LegacyBaseAgent(" not in source


@requires_sdk
def test_lifecycle_awaits_sdk_start_and_stop(probe, tmp_path, monkeypatch):
    """异步生命周期必须真正执行，协程对象的真值不能冒充启动结果。"""
    from openjiuwen.core.runner.runner import Runner

    calls = []

    async def start(*args):
        calls.append("start")
        return True

    async def stop(*args):
        calls.append("stop")

    monkeypatch.setattr(Runner, "start", start)
    monkeypatch.setattr(Runner, "stop", stop)
    result = run_shared(probe.runner_lifecycle(tmp_path))
    assert calls == ["start", "stop", "start", "stop"]
    assert result["started"] and result["second_start"]


@requires_sdk
def test_model_config_normalizes_only_empty_proxy(probe, monkeypatch):
    """Compose 的禁用代理空值不传给 SDK，显式代理仍保留。"""
    monkeypatch.setenv("BASE_URL", "https://example.invalid")
    monkeypatch.setenv("API_KEY", "synthetic-key")
    monkeypatch.setenv("MODEL", "synthetic-model")
    monkeypatch.setenv("HTTP_PROXY", "")
    monkeypatch.setenv("HTTPS_PROXY", "http://example.invalid:8080")
    probe._model_config()
    assert "HTTP_PROXY" not in os.environ
    assert os.environ["HTTPS_PROXY"] == "http://example.invalid:8080"
