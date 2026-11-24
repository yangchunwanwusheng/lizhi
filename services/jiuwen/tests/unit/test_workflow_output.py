"""在真实 SDK 图里验证合法的空反馈数组跨组件后仍是空数组。"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from openjiuwen.core.workflow import WorkflowComponent
from workflows import graphs
from workflows.contracts import Request
from workflows.runtime import WorkflowRuntime


@pytest.mark.parametrize(
    ("purpose", "generated", "expected"),
    [
        (
            "assessment",
            {
                "summary": "回答充分说明了归并逻辑。",
                "verdict": "supported",
                "evidence_ids": ["code"],
                "strengths": ["准确说明了负金额不会计入。"],
                "gaps": [],
                "next_step": "用包含负金额的输入运行一次并核对汇总结果。",
                "uncertainty": "这里只核对静态实现。",
            },
            {"verdict": "supported", "gaps": []},
        ),
        (
            "assessment",
            {
                "summary": "回答充分说明了归并逻辑。",
                "verdict": "supported",
                "evidence_ids": ["code"],
                "strengths": ["准确说明了负金额不会计入。"],
                "gaps": [],
                "next_step": "",
                "uncertainty": "这里只核对静态实现。",
            },
            {"verdict": "supported", "gaps": [], "next_step": ""},
        ),
        (
            "question",
            {"question": "负金额是如何被跳过的？", "evidence_ids": ["code"], "uncertainty": "只有静态代码。"},
            {"evidence_ids": ["code"], "retrieval_used_ids": ["code"]},
        ),
        (
            "action",
            {"action": "stop", "reason": "无需执行其他行动。", "evidence_ids": [], "uncertainty": "材料不足。"},
            {"action": "stop", "evidence_ids": []},
        ),
    ],
)
def test_sdk_workflow_validates_results_and_keeps_explicit_empty_arrays(monkeypatch, purpose, generated, expected):
    class GeneratedResult(WorkflowComponent):
        async def invoke(self, inputs, session, context):
            return generated

    monkeypatch.setattr(graphs, "LLMComponent", lambda config: GeneratedResult())
    monkeypatch.setenv("BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("API_KEY", "synthetic-graph-key")
    monkeypatch.setenv("MODEL", "synthetic-graph-model")

    async def execute():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            return await runtime.execute(
                Request(
                    purpose=purpose,
                    mode="training",
                    claim="聚合同一商品的金额并跳过负金额。",
                    question="如何处理负金额？",
                    answer="跳过负金额，按商品累加其余金额。",
                    evidence=[{"id": "code", "path": "orders.py", "excerpt": "if price < 0: continue", "source_type": "repository"}],
                )
            )
        finally:
            await runtime.stop()

    result = asyncio.run(execute())
    assert {key: result[key] for key in expected} == expected
