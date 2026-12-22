"""真实SDK图校验追问必须引用本轮回答。"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from openjiuwen.core.workflow import WorkflowComponent

from workflows import graphs
from workflows.contracts import Request
from workflows.runtime import WorkflowRejectionError, WorkflowRuntime


@pytest.mark.parametrize("citation,valid", [("reply", True), ("src", False)])
def test_live_graph_requires_current_answer(monkeypatch, citation, valid):
    """替换生成组件，保留实际检索、图和裁决节点。"""
    class GeneratedResult(WorkflowComponent):
        async def invoke(self, inputs, session, context):
            return {"action": "new_evidence", "line": "重试后你会查哪条记录？", "evidence_ids": [citation]}

    monkeypatch.setattr(graphs, "LLMComponent", lambda config: GeneratedResult())
    monkeypatch.setenv("BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("API_KEY", "synthetic-graph-key")
    monkeypatch.setenv("MODEL", "synthetic-graph-model")

    async def execute():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            return await runtime.execute(Request(
                purpose="live_turn", mode="interview", claim="订单重试",
                question="重试如何处理？", answer="我会先查原订单。",
                evidence=[{"id": "reply", "path": "本轮", "excerpt": "我会先查原订单。"},
                          {"id": "src", "path": "orders.py", "excerpt": "return order"}],
                candidates=[{"action": "new_evidence", "eligible": True}],
            ))
        finally:
            await runtime.stop()

    if valid:
        assert asyncio.run(execute())["action"] == "new_evidence"
    else:
        with pytest.raises(WorkflowRejectionError) as error:
            asyncio.run(execute())
        assert error.value.reason == "missing_current_answer"
