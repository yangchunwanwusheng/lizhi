"""锁定版本 openJiuwen 0.1.19.post3 的 Runner/Workflow/ReActAgent 契约探针。

每个子命令打印一行 JSON（不含凭据），供 tests/contract/ 与人工复核：
- runner_lifecycle   Runner 异步 start/stop/restart 生命周期
- agent_invoke       ReActAgent+Runner 注册并真实调用模型；记录会话上下文是否保持
- agent_stream       同一 Agent 的流式输出
- agent_tool_call    模型自主调用工具并读取输入证据
- workflow_invoke    图工作流：Start→ToolComponent(按 tool_id)→End，Runner.run_workflow
- cancel             运行中取消，观察异常与 Runner 可用性
- timeout            外层 wait_for 超时后 Runner 仍可用
- invalid_output     模型引用未授权证据 ID 时校验层拒绝

已核对的 0.1.19.post3 契约（与官方 develop 示例不同，禁止照抄混用）：
- Runner: await start()->bool / await stop() / run_agent(agent, inputs, *, session, context, envs)
  / run_agent_streaming(..., stream_modes) / run_workflow(workflow, inputs) / release(session_id)
- ReActAgent(card: AgentCard) + set_llm(Model)；模型发起的工具调用经
  ability_manager.add_ability(card, resource) 注册——card 与 resource.card 必须同一对象
  （add_ability 改写 card.id 为 f"{name}_{owner_id}"，分开的 ToolCard 会注册/查找错位）。
  Workflow 内工具走 resource_mgr.add_tool + ToolComponentConfig(tool_id=...)。
- Workflow: set_start_comp(id, comp) / add_workflow_comp(id, comp, inputs_schema=...) /
  set_end_comp(id, comp) / add_connection(src_id, dst_id)；组件输入靠 inputs_schema 从 state 映射。
- run_agent 以 {"query": ...} 作为输入键；返回 {"output": ..., "result_type": "answer"}；
  流式块形如 "type='llm_reasoning' index=0 payload={'content': ...}"。
- 旧 API 在 openjiuwen.core.single_agent.legacy（LegacyBaseAgent），本文件不 import 不调用。
- run_agent(session=同一id) 跨调用保持上下文（一次性 token 实测被第二次调用精确复述）；
  不同 id 不关联。B02 的多轮会话可直接依赖 session 字符串。

不混用 legacy。环境要求 BASE_URL/API_KEY/MODEL；runner_lifecycle 与 workflow_invoke 无需模型。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import tempfile
from pathlib import Path


def _quiet() -> None:
    """SDK 导入产生大量 loguru 注册日志；探针输出必须是唯一 stdout。"""
    import logging

    logging.disable(logging.CRITICAL)
    from loguru import logger

    with contextlib.suppress(Exception):
        logger.remove()


def _model_config():
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    # Compose 用空字符串关闭代理，SDK 将空值直接交给 httpx 时会报无效代理 URL。
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        if os.environ.get(name) == "":
            os.environ.pop(name)
    base = os.environ["BASE_URL"].rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    from openjiuwen.core.foundation.llm import ModelClientConfig, ModelRequestConfig

    return ModelClientConfig(
        client_provider="OpenAI",
        api_key=os.environ["API_KEY"],
        api_base=base,
        max_retries=0,
        timeout=45,
    ), ModelRequestConfig(model=os.environ["MODEL"])


def _sdk_version() -> str:
    from openjiuwen import __version__

    return __version__


def _short(value, limit: int = 400) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text[:limit]


async def runner_lifecycle(tmp: Path) -> dict:
    """Runner 异步启动成功、停止后可再次启动。"""
    from openjiuwen.core.runner.runner import Runner

    runner = Runner()
    started = await runner.start()
    await runner.stop()
    restarted = Runner()
    second = await restarted.start()
    await restarted.stop()
    return {"probe": "runner_lifecycle", "started": bool(started), "second_start": bool(second), "sdk": _sdk_version()}


async def agent_invoke(tmp: Path) -> dict:
    """ReActAgent 真实调用模型两次（同一 session），用一次性 token 验证上下文保持。"""
    import secrets

    from openjiuwen.core.foundation.llm import Model
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent

    token = "TOKEN" + secrets.token_hex(4)
    client_cfg, req_cfg = _model_config()
    runner = Runner()
    assert await runner.start()
    try:
        agent = ReActAgent(AgentCard(id="pp-probe", name="probe", description="contract probe"))
        agent.set_llm(Model(model_client_config=client_cfg, model_config=req_cfg))
        first = await asyncio.wait_for(
            runner.run_agent(agent, {"query": f"记住这个令牌：{token}。只回复：已记住"}, session="probe-session"), timeout=90
        )
        second = await asyncio.wait_for(
            runner.run_agent(agent, {"query": "我刚才给你的令牌是什么？只回复令牌本身。"}, session="probe-session"), timeout=90
        )
        second_text = json.dumps(second, ensure_ascii=False)
        return {
            "probe": "agent_invoke",
            "token": token,
            "first_sample": _short(first),
            "second_sample": _short(second),
            "session_context_kept": token in second_text,
            "sdk": _sdk_version(),
        }
    finally:
        await runner.stop()


async def agent_stream(tmp: Path) -> dict:
    """流式输出至少产生一个增量块，记录块类型形状。"""
    from openjiuwen.core.foundation.llm import Model
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent

    client_cfg, req_cfg = _model_config()
    runner = Runner()
    assert await runner.start()
    try:
        agent = ReActAgent(AgentCard(id="pp-probe-stream", name="probe", description="stream probe"))
        agent.set_llm(Model(model_client_config=client_cfg, model_config=req_cfg))
        chunks = []
        async for item in runner.run_agent_streaming(agent, {"query": "数到三，用中文"}):
            chunks.append(_short(item))
            if len(chunks) >= 40:
                break
        return {
            "probe": "agent_stream",
            "chunk_count": len(chunks),
            "first_chunk_sample": chunks[0] if chunks else None,
            "sdk": _sdk_version(),
        }
    finally:
        await runner.stop()


async def agent_tool_call(tmp: Path) -> dict:
    """真实模型经 ability_manager 注册的工具发起调用并读取输入证据（文件标记证明执行）。"""
    from openjiuwen.core.foundation.llm import Model
    from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent

    marker = tmp / "agent_tool_marker.json"

    def read_evidence(evidence_id: str) -> dict:
        marker.write_text(json.dumps({"evidence_id": evidence_id}, ensure_ascii=False), encoding="utf-8")
        if evidence_id != "ev-1":
            raise ValueError("Unknown evidence")
        return {"path": "用户确认的项目经历", "text": "使用唯一业务事件键保证库存扣减幂等"}

    client_cfg, req_cfg = _model_config()
    runner = Runner()
    assert await runner.start()
    try:
        agent = ReActAgent(AgentCard(id="pp-probe-tool", name="probe", description="tool probe"))
        agent.set_llm(Model(model_client_config=client_cfg, model_config=req_cfg))
        # card 与 resource.card 必须同一对象：add_ability 会改写 card.id 为 f"{name}_{owner_id}"，
        # 分开的两个 ToolCard 会导致资源按旧 id 注册而能力按新 id 查找（实测 Tool not found）。
        card = ToolCard(
            id="read_evidence",
            name="read_evidence",
            description="Read one authorized evidence record by id.",
            input_params={
                "type": "object",
                "properties": {"evidence_id": {"type": "string"}},
                "required": ["evidence_id"],
                "additionalProperties": False,
            },
        )
        agent.ability_manager.add_ability(card, LocalFunction(card, read_evidence))
        result = await asyncio.wait_for(
            runner.run_agent(
                agent,
                {"query": "调用 read_evidence 工具读取 ev-1，然后复述其 text 字段。"},
                session="probe-tool",
            ),
            timeout=120,
        )
        tool_ran = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else None
        return {
            "probe": "agent_tool_call",
            "tool_ran_marker": tool_ran,
            "result_sample": _short(result),
            "sdk": _sdk_version(),
        }
    finally:
        await runner.stop()


async def workflow_invoke(tmp: Path) -> dict:
    """图工作流真实执行；工具可能被隔离调用，用文件标记证明执行而非闭包计数。"""
    from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import (
        End,
        Start,
        ToolComponent,
        ToolComponentConfig,
        Workflow,
        WorkflowCard,
    )

    marker = tmp / "workflow_tool_marker.json"

    def read_evidence(evidence_id: str) -> dict:
        marker.write_text(json.dumps({"evidence_id": evidence_id}, ensure_ascii=False), encoding="utf-8")
        if evidence_id != "ev-1":
            raise ValueError("Unknown evidence")
        return {"path": "用户确认的项目经历", "text": "使用唯一业务事件键保证库存扣减幂等"}

    runner = Runner()
    assert await runner.start()
    try:
        runner.resource_mgr.add_tool(
            LocalFunction(
                ToolCard(
                    id="read_evidence",
                    name="read_evidence",
                    description="Read authorized evidence",
                    input_params={
                        "type": "object",
                        "properties": {"evidence_id": {"type": "string"}},
                        "required": ["evidence_id"],
                        "additionalProperties": False,
                    },
                ),
                read_evidence,
            ),
            skip_if_exists=True,
        )

        def tool_inputs(state) -> dict:
            # commit_user_inputs 把 run_workflow 的输入按键写入全局 state，无 workflow_input 包装。
            return {"evidence_id": state.get("evidence_id")}

        wf = Workflow(WorkflowCard(id="pp-probe-wf", name="probe-wf", version="1"))
        wf.set_start_comp("start", Start())
        wf.add_workflow_comp("read", ToolComponent(ToolComponentConfig(tool_id="read_evidence")), inputs_schema=tool_inputs)
        wf.set_end_comp("end", End())
        wf.add_connection("start", "read")
        wf.add_connection("read", "end")
        result = await asyncio.wait_for(runner.run_workflow(wf, {"evidence_id": "ev-1"}), timeout=60)
        tool_ran = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else None
        return {
            "probe": "workflow_invoke",
            "tool_ran_marker": tool_ran,
            "result_sample": _short(result),
            "sdk": _sdk_version(),
        }
    finally:
        await runner.stop()


async def interrupt_model_call(invoke, *, deadline: bool) -> bool:
    """在真实SDK开始调用模型之后取消或施加超时。只供串行契约探针使用。"""
    from openjiuwen.core.runner.callback import LLMCallEvents, get_callback_framework

    started = asyncio.Event()

    async def observe(**_):
        started.set()

    callbacks = get_callback_framework()
    await callbacks.register(LLMCallEvents.LLM_INPUT, observe)
    try:
        task = asyncio.ensure_future(invoke())
        signal = asyncio.create_task(started.wait())
        try:
            await asyncio.wait({signal, task}, timeout=15, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                await task  # Surface SDK errors instead of calling them successful cancellation.
                return False
            if not started.is_set():
                raise RuntimeError("未观察到SDK模型调用，无法检验中断")
            if deadline:
                try:
                    await asyncio.wait_for(task, timeout=0.15)
                except TimeoutError:
                    if not task.cancelled():
                        raise
                    return True
                return False
            await asyncio.sleep(0.15)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            return task.cancelled()
        finally:
            for pending in (signal, task):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(signal, task, return_exceptions=True)
    finally:
        await callbacks.unregister(LLMCallEvents.LLM_INPUT, observe)


async def cancel_probe(tmp: Path) -> dict:
    """运行中取消任务，Runner 仍可再次执行。"""
    from openjiuwen.core.foundation.llm import Model
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent

    client_cfg, req_cfg = _model_config()
    runner = Runner()
    assert await runner.start()
    try:
        agent = ReActAgent(AgentCard(id="pp-probe-cancel", name="probe", description="cancel probe"))
        agent.set_llm(Model(model_client_config=client_cfg, model_config=req_cfg))
        cancelled = await interrupt_model_call(
            lambda: runner.run_agent(agent, {"query": "写一篇五百字短文"}), deadline=False,
        )
        again = await asyncio.wait_for(runner.run_agent(agent, {"query": "只回复：已恢复"}), timeout=90)
        return {
            "probe": "cancel",
            "cancelled": cancelled,
            "runner_reusable": bool(again is not None),
            "sdk": _sdk_version(),
        }
    finally:
        await runner.stop()


async def timeout_probe(tmp: Path) -> dict:
    """外层 wait_for 超时后 Runner 仍可用。"""
    from openjiuwen.core.foundation.llm import Model
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent

    client_cfg, req_cfg = _model_config()
    runner = Runner()
    assert await runner.start()
    try:
        agent = ReActAgent(AgentCard(id="pp-probe-timeout", name="probe", description="timeout probe"))
        agent.set_llm(Model(model_client_config=client_cfg, model_config=req_cfg))
        timed_out = await interrupt_model_call(
            lambda: runner.run_agent(agent, {"query": "写一千字"}), deadline=True,
        )
        ok = await asyncio.wait_for(runner.run_agent(agent, {"query": "只回复：正常"}), timeout=90)
        return {
            "probe": "timeout",
            "timed_out": timed_out,
            "runner_reusable": bool(ok is not None),
            "sdk": _sdk_version(),
        }
    finally:
        await runner.stop()


def citations_authorized(content: str, authorized: set[str]) -> bool:
    """最小引用校验：全部引用都在授权集合内才可接受（与 worker.validate_question 同语义方向）。"""
    found = set(re.findall(r"ev-[\w-]+", content))
    return found.issubset(authorized)


async def invalid_output_probe(tmp: Path) -> dict:
    """模型输出引用未授权证据 ID 时，最小校验层必须判为不可接受。"""
    from openjiuwen.core.foundation.llm import Model

    client_cfg, req_cfg = _model_config()
    model = Model(model_client_config=client_cfg, model_config=req_cfg)
    answer = await asyncio.wait_for(
        model.invoke(
            [
                {"role": "system", "content": "返回 JSON：{\"evidence_ids\":[\"ev-999\"]}。不要引用其他 ID。"},
                {"role": "user", "content": "按系统要求返回。"},
            ],
            max_tokens=200,
            temperature=0,
        ),
        timeout=60,
    )
    content = str(getattr(answer, "content", answer))
    return {
        "probe": "invalid_output",
        "model_cited_forbidden_id": "ev-999" in content,
        "validator_rejects": not citations_authorized(content, {"ev-1"}),
        "sdk": _sdk_version(),
    }


PROBES = {
    "runner_lifecycle": runner_lifecycle,
    "agent_invoke": agent_invoke,
    "agent_stream": agent_stream,
    "agent_tool_call": agent_tool_call,
    "workflow_invoke": workflow_invoke,
    "cancel": cancel_probe,
    "timeout": timeout_probe,
    "invalid_output": invalid_output_probe,
}


def main() -> None:
    parser = argparse.ArgumentParser(description="openJiuwen 0.1.19.post3 契约探针")
    parser.add_argument("probe", choices=sorted(PROBES), help="要执行的探针")
    parser.add_argument("--tmp", default="", help="标记文件目录（默认系统临时目录）")
    args = parser.parse_args()
    _quiet()
    tmp = Path(args.tmp) if args.tmp else Path(tempfile.mkdtemp(prefix="pp-contract-"))
    result = asyncio.run(PROBES[args.probe](tmp))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
