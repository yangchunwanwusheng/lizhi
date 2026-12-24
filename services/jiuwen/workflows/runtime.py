"""Runner 生命周期与单请求执行入口。

Runner 随服务生命周期启动/关闭；请求校验工具在启动时注册为单例
（无请求态，请求数据全部经 state 引用流转）。业务事实仍由后端 PostgreSQL 拥有，
本服务只负责真实执行与结构化输出。
"""

import asyncio
import contextlib
import importlib
import logging
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv

from workflows.contracts import (
    Request,
    duty_clauses,
    generation_model,
    response_envelope,
    workflow_inputs,
)
from workflows.graphs import (
    VALIDATE_TOOL_ID,
    GraphConfig,
    build_workflow,
)
from workflows.nodes import (
    VALIDATE_INPUT_PARAMS,
    validate_request_node,
)


class WorkflowRejectionError(RuntimeError):
    """裁决拒绝；日志只使用由节点定义的原因，不记录模型内容。"""

    def __init__(self, message: str, reason: str = "workflow_rejected"):
        super().__init__(message)
        self.reason = reason


class WorkflowRuntime:
    """服务级 Runner 宿主；一个进程一个实例。"""

    def __init__(self) -> None:
        self._runner = None

    async def start(self) -> None:
        """启动 Runner、静默 SDK 日志、注册单例工具节点。"""

        # 与旧 worker.py 相同定位 services/.env：本文件深一层，用 parents[2]。
        load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
        with contextlib.suppress(Exception):  # loguru 未初始化时移除失败可忽略
            from loguru import logger

            logger.remove()
        from openjiuwen.core.common.logging.log_config import configure_log_config
        from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
        from openjiuwen.core.runner.runner import Runner

        # SDK 的流程事件携带提示词与模型结果，服务只保留自己的脱敏诊断。
        configure_log_config(
            {
                "backend": "default",
                "level": logging.CRITICAL + 1,
                "output": [],
                "interface_output": [],
                "performance_output": [],
            }
        )
        runner = Runner()
        if not await runner.start():
            raise RuntimeError("openjiuwen runner failed to start")
        self._runner = runner
        # 0.1.19.post3 在第一道题才加载团队运行时。提前加载模块，不发模型请求。
        # 供应商可用性仍以实际调用为准。
        importlib.import_module("openjiuwen.agent_teams.runtime.manager")
        from agents import retrieval as retrieval_module

        retrieval_module.set_runner(runner)
        card = ToolCard(
            id=VALIDATE_TOOL_ID,
            name=VALIDATE_TOOL_ID,
            description=VALIDATE_TOOL_ID,
            input_params=VALIDATE_INPUT_PARAMS,
        )
        runner.resource_mgr.add_tool(
            LocalFunction(card, validate_request_node), skip_if_exists=True
        )

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.stop()
            self._runner = None

    @property
    def runner(self):
        """新能力共用服务启动时建好的Runner。"""
        return self._runner

    def _model_configs(self) -> tuple:
        """LLM 节点的模型配置；与检索子代理共用同一环境装配。"""

        from agents.retrieval import config_from_env

        return config_from_env()

    async def review_observation(self, inputs: dict) -> dict:
        """在现有Runner复核内置示例，独立会话，不接触模型或面试状态。"""
        from openjiuwen.core.workflow import WorkflowExecutionState

        from workflows.receipt_review import review_graph

        session = uuid.uuid4().hex
        try:
            async with asyncio.timeout(3):
                output = await self._runner.run_workflow(review_graph(), inputs, session=session)
            if output.state != WorkflowExecutionState.COMPLETED:
                raise WorkflowRejectionError("example review incomplete")
            verdict = output.result["output"]["result"]
            if not verdict.get("ok"):
                raise WorkflowRejectionError("example review rejected")
            return verdict["payload"]["receipt_review"]
        finally:
            await self._runner.release(session)

    async def execute(self, request: Request) -> dict:
        """执行一次请求：入口预检 → 构建图 → run_workflow 真实执行 → 裁决与装配。

        workflow 会话显式指定并在结束时 release：不传 session 时 SDK 自动创建的
        会话无法回收，常驻服务会积累执行状态；检索子任务的工具与会话清理在
        agents/retrieval.bounded_retrieval 内完成。
        """

        started = time.monotonic()
        # 入口预检复用图内 validate 节点的同一纯函数（幂等）：非法请求（重复证据 ID、
        # 空主张等）在进入模型链路前显式失败。图是静态 DAG 无法短路，若无预检，
        # validate 节点的异常会被 ToolComponent 捕获、图继续空跑两次真实模型调用。
        validated = validate_request_node(**workflow_inputs(request))
        client_cfg, request_cfg = self._model_configs()
        # SDK配置按次拷贝，不能改进程环境或共用客户端的模型名。
        request_cfg = request_cfg.model_copy(update={"model": generation_model(request)})
        graph = build_workflow(
            GraphConfig(
                model_client_config=client_cfg,
                model_request_config=request_cfg,
                purpose=request.purpose,
                evidence_ids=validated["ids"],
                pair_angles=tuple(validated["allowed_actions"]) if request.purpose == "practice_compare" else (),
                review_refs=tuple(validated["row_blocks"]),
                review_decisions=tuple(validated["review_decisions"]),
                has_history=bool(request.history),
                oral_only=all(e.source_type == "self_declared" for e in request.evidence),
                has_receipt=any(e.source_type == "workbench_run" for e in request.evidence),
                compare_receipt=request.purpose in {"interview_turn", "receipt_followup"} and request.run_comparison is not None,
                propose_rule=request.propose_rule,
                inspect_retry=request.inspect_retry,
                check_failure_mode=request.check_failure_mode,
                employer_question="answer_employer" in validated["allowed_actions"],
                live_actions=tuple(validated["allowed_actions"]) if request.purpose == "live_turn" else (),
                live_medium=request.live_medium,
                prior_refocus=request.prior_refocus,
                interpret_exchange=request.interpret_exchange,
                exchange_schema=request.exchange_schema,
                allowed_exchanges=tuple(request.allowed_exchanges),
                aside=bool(request.aside),
                listen=request.listen and not request.aside,
                awaiting=tuple(request.awaiting) if request.listen and not request.aside else (),
                manner=bool(request.manner),
                read_answer=request.read_answer,
                duty_refs=tuple(duty_clauses(request.answer)) if request.interpret_exchange else (),
                exercises=tuple(c.action for c in request.candidates if c.track=="exercise" and c.eligible),
            )
        )
        workflow_session = (
            f"pp-wf-{request.request_id or 'inline'}-{uuid.uuid4().hex[:8]}"
        )
        succeeded = False
        try:
            output = await asyncio.wait_for(
                self._runner.run_workflow(
                    graph, workflow_inputs(request), session=workflow_session
                ),
                timeout=request.budget.total_timeout_s,
            )
            succeeded = True
        finally:
            if succeeded:
                await self._runner.release(workflow_session)
            else:
                with contextlib.suppress(Exception):
                    await self._runner.release(workflow_session)
        # SDK 契约：非流式 run_workflow 的 result = End 节点输出；终态必须为 COMPLETED。
        if "COMPLETED" not in str(getattr(output, "state", "")):
            raise WorkflowRejectionError(
                f"workflow ended in state {getattr(output, 'state', None)}"
            )
        result = getattr(output, "result", None)
        inner = result.get("output") if isinstance(result, dict) else None
        verdict = inner.get("result") if isinstance(inner, dict) else None
        if not isinstance(verdict, dict) or "ok" not in verdict:
            raise WorkflowRejectionError("workflow produced no verdict")
        if not verdict["ok"]:
            raise WorkflowRejectionError(verdict["error"], reason=verdict["reason"])
        payload = verdict["payload"]
        envelope = response_envelope(request, started)
        envelope["tool_calls"] = int(payload.pop("tool_calls", 0))
        envelope["usage"]["tool_calls"] = envelope["tool_calls"]
        envelope["retrieval_used_ids"] = payload.pop("retrieval_used_ids", [])
        if record := inner.get("casefile"):
            envelope["casefile"] = record
        return {**payload, **envelope}
