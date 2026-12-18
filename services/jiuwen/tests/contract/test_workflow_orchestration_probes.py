"""PP-B02 前置契约探针：Workflow 图内 LLMComponent 与嵌套 ReAct 子任务的真实行为。

B01 探针已验证 Runner/ReActAgent/ToolComponent 基础契约；本文件补齐 B02 编排设计
依赖但 B01 未覆盖的两个缺口，全部走真实 SDK 入口，不注入 mock：

- workflow_llm_node   Start→LLMComponent(JSON response_format+output_config)→End：
  结构化输出经 outputs_schema→state→End 引用的确定性流转。
- workflow_react_node ToolComponent 的 LocalFunction 内嵌 runner.run_agent：
  有界 ReAct 子任务能否作为工作流节点执行，其注册工具是否真实运行（文件标记证明）。

已核对的 0.1.19.post3 Workflow 编排契约（部分与直觉相反，禁止凭文档臆测）：
- 节点间数据流用 dict 形式 schema + `${node_id.key}` 引用；lambda（Transformer）
  形式的返回值原样使用，不解析 `${}` 引用。
- ToolComponent 节点原始输出 = {"error_code", "error_message", "data": <工具返回>}，
  outputs_schema 从 `${data}` 提取；LLMComponent 的原始输出就是 OutputFormatter dict。
- outputs_schema 的 dict 值必须是 `${...}` 引用（相对节点原始输出根），纯字符串按字面量。
- 工具 input_params 的 properties 为空对象时走退化校验路径（DynamicModel None 失败
  报 189001）；工具必须声明非空 properties。
- 工具必须先注册再构造 ToolComponent，否则初始化报 "not bind a valid tool"。
- run_workflow 返回 WorkflowOutput(result, state)；非流式 result = End 节点输出，
  即 {"output": <End 的 inputs_schema 解析结果>}。
- LLMCompConfig 支持 model_client_config/model_config 直接内联（无需全局注册模型），
  response_format={"type":"json"} + output_config（JSON schema dict）做结构化校验提取。

运行方式（services/jiuwen 下）：`uv run pytest tests/contract/test_workflow_orchestration_probes.py -v`。
模型用例需要 BASE_URL/API_KEY/MODEL，在单个事件循环内聚合执行（SDK 全局异步客户端
绑定首个事件循环，与 test_contract_probes.py 相同的 0.1.19.post3 集成契约）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from pathlib import Path

import pytest

from tests.contract._shared_loop import run_shared

PROBE_PATH = Path(__file__).resolve().parents[2] / "contract_probe.py"


def _load_probe():
    """复用 B01 探针的环境准备与输出截断工具，不修改其文件。"""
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


@pytest.fixture(autouse=True)
def _sdk_writes_logs_to_cwd(tmp_path, monkeypatch):
    """SDK 首次导入会在 CWD 创建 logs/ 文件夹；测试统一切到临时目录避免污染仓库。"""

    monkeypatch.chdir(tmp_path)


async def workflow_llm_node(tmp: Path) -> dict:
    """真实模型经 Workflow 的 LLMComponent 节点产出 JSON 并按 output_config 校验提取。"""
    probe = _load_probe()
    probe._quiet()
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import (
        End,
        LLMCompConfig,
        LLMComponent,
        Start,
        Workflow,
        WorkflowCard,
    )

    client_cfg, req_cfg = probe._model_config()
    runner = Runner()
    assert await runner.start()
    try:
        config = LLMCompConfig(
            model_client_config=client_cfg,
            model_config=req_cfg,
            template_content=[
                {
                    "role": "system",
                    "content": (
                        "你是证据驱动的面试教练。返回 ONLY JSON：{\"question\": str, \"uncertainty\": str}。"
                        "所有文本必须是中文。"
                    ),
                },
                {
                    "role": "user",
                    "content": "项目主张：{{claim}}\n授权证据：{{evidence}}\n围绕该主张提出一个追问。",
                },
            ],
            response_format={"type": "json"},
            output_config={
                "question": {"type": "string", "description": "一个聚焦的追问"},
                "uncertainty": {"type": "string", "description": "不确定点"},
            },
        )
        wf = Workflow(WorkflowCard(id="pp-b02-llm-probe", name="b02-llm-probe", version="1"))
        wf.set_start_comp("start", Start())
        # LLM 节点输出 = OutputFormatter dict；outputs_schema 相对原始输出根引用字段。
        wf.add_workflow_comp(
            "ask",
            LLMComponent(config),
            inputs_schema={"claim": "${claim}", "evidence": "${evidence}"},
            outputs_schema={"question": "${question}", "uncertainty": "${uncertainty}"},
        )
        wf.set_end_comp(
            "end",
            End(),
            inputs_schema={"question": "${ask.question}", "uncertainty": "${ask.uncertainty}"},
        )
        wf.add_connection("start", "ask")
        wf.add_connection("ask", "end")
        output = await asyncio.wait_for(
            runner.run_workflow(wf, {"claim": "实现了 JWT 登录", "evidence": "auth.py 中使用 HS256 签名"}), timeout=90
        )
        return {
            "probe": "workflow_llm_node",
            "result": getattr(output, "result", None),
            "sdk": probe._sdk_version(),
        }
    finally:
        await runner.stop()


async def workflow_react_node(tmp: Path) -> dict:
    """Workflow 的 ToolComponent 内嵌有界 ReAct 子任务，其工具调用用文件标记证明。"""
    probe = _load_probe()
    probe._quiet()
    from openjiuwen.core.foundation.llm import Model
    from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent
    from openjiuwen.core.workflow import (
        End,
        Start,
        ToolComponent,
        ToolComponentConfig,
        Workflow,
        WorkflowCard,
    )

    # 每轮单独留证，不能用前一轮的文件证明本轮调用过工具。
    from uuid import uuid4

    run_id = uuid4().hex
    marker = tmp / f"react_node_{run_id}.json"

    def read_evidence(evidence_id: str) -> dict:
        marker.write_text(json.dumps({"evidence_id": evidence_id}, ensure_ascii=False), encoding="utf-8")
        if evidence_id != "ev-1":
            raise ValueError("Unknown evidence")
        return {"path": "auth.py", "text": "使用 HS256 对 JWT 签名并校验 exp"}

    client_cfg, req_cfg = probe._model_config()
    runner = Runner()
    assert await runner.start()
    try:
        agent = ReActAgent(AgentCard(id="pp-b02-react-sub", name="react-sub", description="bounded retrieval subtask"))
        agent.set_llm(Model(model_client_config=client_cfg, model_config=req_cfg))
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

        async def react_subtask(evidence_id: str) -> dict:
            """受控子任务：只读证据并复述，不做任何写操作。"""
            result = await asyncio.wait_for(
                runner.run_agent(
                    agent,
                    {"query": f"唯一可用来源是工具。先调用 read_evidence，参数evidence_id为{evidence_id}。"
                              "收到工具返回后，才用一句中文复述其中的 text 字段。不能根据编号猜测。"},
                    session=f"b02-react-node-{run_id}",
                ),
                timeout=120,
            )
            text = result.get("output") if isinstance(result, dict) else str(result)
            return {"summary": str(text)[:500]}

        # 与 B01 workflow_invoke 相同的顺序约束：工具必须先于组件构造注册。
        runner.resource_mgr.add_tool(
            LocalFunction(
                ToolCard(
                    id="b02_react_subtask",
                    name="b02_react_subtask",
                    description="Bounded ReAct retrieval subtask",
                    input_params={
                        "type": "object",
                        "properties": {"evidence_id": {"type": "string"}},
                        "required": ["evidence_id"],
                        "additionalProperties": False,
                    },
                ),
                react_subtask,
            ),
            skip_if_exists=True,
        )
        wf = Workflow(WorkflowCard(id="pp-b02-react-probe", name="b02-react-probe", version="1"))
        wf.set_start_comp("start", Start())
        wf.add_workflow_comp(
            "retrieve",
            ToolComponent(ToolComponentConfig(tool_id="b02_react_subtask")),
            inputs_schema={"evidence_id": "${evidence_id}"},
            outputs_schema={"summary": "${data.summary}"},
        )
        wf.set_end_comp("end", End(), inputs_schema={"summary": "${retrieve.summary}"})
        wf.add_connection("start", "retrieve")
        wf.add_connection("retrieve", "end")
        output = await asyncio.wait_for(runner.run_workflow(wf, {"evidence_id": "ev-1"}), timeout=150)
        tool_ran = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else None
        return {
            "probe": "workflow_react_node",
            "tool_ran_marker": tool_ran,
            "result": getattr(output, "result", None),
            "sdk": probe._sdk_version(),
        }
    finally:
        await runner.stop()


async def workflow_cancel_probe(tmp: Path) -> dict:
    """run_workflow 运行中取消（jobs.py 材料变更触发 DELETE 的生产路径）后 Runner 仍可复用。"""

    probe = _load_probe()
    probe._quiet()
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import (
        End,
        LLMCompConfig,
        LLMComponent,
        Start,
        Workflow,
        WorkflowCard,
    )

    client_cfg, req_cfg = probe._model_config()
    runner = Runner()
    assert await runner.start()
    try:
        config = LLMCompConfig(
            model_client_config=client_cfg,
            model_config=req_cfg,
            template_content=[
                {"role": "system", "content": "直接输出文本，不要 JSON。"},
                {"role": "user", "content": "写一篇八百字中文短文"},
            ],
            response_format={"type": "text"},
            output_config={"text": {"type": "string"}},
        )

        def build() -> Workflow:
            wf = Workflow(WorkflowCard(id="pp-b02-cancel-probe", name="b02-cancel-probe", version="1"))
            wf.set_start_comp("start", Start())
            wf.add_workflow_comp("write", LLMComponent(config), outputs_schema={"text": "${text}"})
            wf.set_end_comp("end", End(), inputs_schema={"text": "${write.text}"})
            wf.add_connection("start", "write")
            wf.add_connection("write", "end")
            return wf

        cancelled = await probe.interrupt_model_call(lambda: runner.run_workflow(build(), {}), deadline=False)
        again = await asyncio.wait_for(runner.run_workflow(build(), {}), timeout=90)
        return {
            "probe": "workflow_cancel",
            "cancelled": cancelled,
            "runner_reusable": bool(getattr(again, "result", None) is not None),
            "sdk": probe._sdk_version(),
        }
    finally:
        await runner.stop()


@requires_sdk
@needs_model
def test_workflow_orchestration_suite(tmp_path):
    """单循环聚合真实模型契约缺口（LLM 节点、嵌套 ReAct、run_workflow 取消），双轮验证确定性。

    结果副本写入 PP_PROBE_RECORD 指定文件（如设置）供人工核对，不含任何凭据。
    """
    async def suite() -> dict:
        llm_node = await workflow_llm_node(tmp_path)
        react_node = await workflow_react_node(tmp_path)
        cancel_node = await workflow_cancel_probe(tmp_path)
        return {"llm_node": llm_node, "react_node": react_node, "cancel_node": cancel_node}

    async def both_rounds() -> list:
        # 两轮必须在同一事件循环内执行：SDK 全局异步客户端绑定首个事件循环，
        # 跨 asyncio.run 复用会报 "Event loop is closed"（0.1.19.post3 集成契约）。
        first = await suite()
        second = await suite()
        return [{"round": 1, **first}, {"round": 2, **second}]

    record_rounds = run_shared(both_rounds())

    for results in record_rounds:
        # LLM 节点：结构化输出经 outputs_schema→state→End 引用链稳定可观察。
        question = (results["llm_node"]["result"] or {}).get("output", {}).get("question")
        assert question, results["llm_node"]

        # ReAct 节点：嵌套子任务经真实工具调用读取输入证据。
        assert results["react_node"]["tool_ran_marker"] == {"evidence_id": "ev-1"}, results["react_node"]
        assert (results["react_node"]["result"] or {}).get("output", {}).get("summary"), results["react_node"]

        # 取消：run_workflow 中途取消后 Runner 可复用（生产路径 jobs.py 材料变更触发）。
        assert results["cancel_node"]["cancelled"] and results["cancel_node"]["runner_reusable"], results["cancel_node"]

    record_path = os.environ.get("PP_PROBE_RECORD", "")
    if record_path:
        record = Path(record_path)
        record.parent.mkdir(parents=True, exist_ok=True)
        with record.open("a", encoding="utf-8") as handle:
            for item in record_rounds:
                handle.write(json.dumps(item, ensure_ascii=False, default=str) + chr(10))
