"""真实 SDK 图中拒绝失败检索；替换模型节点以禁止外部模型调用。"""

import pytest
from openjiuwen.core.common.exception.errors import ExecutionError
from openjiuwen.core.workflow import WorkflowComponent
from workflows import graphs
from workflows.contracts import Request
from workflows.runtime import WorkflowRuntime

from tests.contract._shared_loop import run_shared


@pytest.mark.parametrize("retrieval_state", ["error", "empty", "success"])
def test_real_workflow_stops_before_generation_when_retrieval_invalid(monkeypatch, tmp_path, retrieval_state):
    """负例检查完整图的后继执行结果，不仅检查节点抛异常。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("API_KEY", "synthetic-key")
    monkeypatch.setenv("MODEL", "synthetic-model")
    generated = []

    async def retrieval(**inputs):
        if retrieval_state == "error":
            raise ValueError("synthetic retrieval failure")
        return {
            "used_ids": ["e1"] if retrieval_state == "success" else [],
            "digest": "原始证据",
            "tool_calls": 1,
        }

    class Generation(WorkflowComponent):
        """独立记录下游是否真正执行并输出预设结构化问题。"""

        def __init__(self, config):
            super().__init__()

        async def invoke(self, inputs, session, context):
            generated.append(inputs)
            return {
                "question": "请解释唯一约束的作用？",
                "evidence_ids": ["e1"],
                "uncertainty": "缺少并发测试",
            }

    monkeypatch.setattr(graphs, "retrieve_node", retrieval)
    monkeypatch.setattr(graphs, "LLMComponent", Generation)

    async def suite():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            request = Request(
                request_id="failure-boundary",
                claim="实现幂等",
                question="现有问题",
                evidence=[{"id": "e1", "path": "db.py", "excerpt": "UNIQUE"}],
            )
            if retrieval_state == "success":
                result = await runtime.execute(request)
                assert result["evidence_ids"] == ["e1"]
            else:
                with pytest.raises(ExecutionError, match="retriev"):
                    await runtime.execute(request)
        finally:
            await runtime.stop()

    run_shared(suite())
    assert len(generated) == (1 if retrieval_state == "success" else 0)
    if generated:
        assert generated[0]["question"] == "现有问题"
