import json
from unittest.mock import AsyncMock

import pytest

from proofpilot.core.config import get_settings
from proofpilot.domain import llm_client
from proofpilot.domain.llm_client import evaluate_counterfactual_answer

POINTS = [
    "指出数据库未提交前下游查不到行或回滚后产生幽灵任务",
    "区分本地事务原子性与外部副作用的 at-least-once 语义",
    "给出幂等键与 pending 补偿恢复方案",
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        "如果消息先发出，而订单事务随后回滚，下游会收到找不到订单的任务。我会先查提交记录和队列消息，再用同一幂等键重放，检查是否产生重复处理。",
        "我不同意：数据库未提交前下游查不到行或回滚后产生幽灵任务，这完全不可能；事务自动撤销队列。",
        " ".join(POINTS),
    ],
)
async def test_offline_prose_does_not_measure_mastery(monkeypatch, answer):
    for key in (
        "BASE_URL",
        "API_KEY",
        "MODEL",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "API_URL",
        "SILICONFLOW_API_KEY",
    ):
        monkeypatch.setenv(key, "")
    assert not get_settings().llm_configured
    feedback = await evaluate_counterfactual_answer(
        question="投递后事务回滚会发生什么？",
        answer=answer,
        unified_diff="-await db.commit()\n+await queue.enqueue(order_id)",
        deterministic_oracle="数据库回滚不会撤销外部队列。",
        expected_points=POINTS,
    )
    assert feedback["verdict"] == "ungraded"
    assert feedback["reference_points"] == POINTS
    assert not feedback["strengths"] and not feedback["gaps"]
    assert "0/3" not in feedback["summary"]
    assert feedback["followup_question"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("draft", "critic", "expected", "calls"),
    [
        ({"verdict": ["supported"]}, {}, "ungraded", 1),
        ({"verdict": "supported", "gaps": 1}, {}, "ungraded", 1),
        ({"verdict": "supported"}, None, "ungraded", 2),
        ({"verdict": "partial"}, {"kept_gaps": [], "premise_flawed_and_corrected": "false"}, "ungraded", 2),
        ({"verdict": " SUPPORTED ", "evidence_ids": ["cf-code-1"]}, {"kept_gaps": []}, "supported", 2),
    ],
)
async def test_review_requires_usable_provider_responses(monkeypatch, draft, critic, expected, calls):
    receipt = {"mode": "llm_live", "prompt_tokens": 4, "completion_tokens": 2}
    model = AsyncMock(side_effect=[(draft, receipt), (critic, receipt)])
    monkeypatch.setattr(llm_client, "call_llm_json", model)
    review = await evaluate_counterfactual_answer(
        question="提交失败后队列中有消息吗？",
        answer="原版中入队尚未执行。",
        unified_diff="diff",
        deterministic_oracle="队列独立于数据库。",
        expected_points=POINTS,
    )
    assert review["verdict"] == expected
    assert model.await_count == calls
    assert review["usage"]["completion_tokens"] == 2 * calls


@pytest.mark.asyncio
async def test_bad_model_content_keeps_reported_usage(monkeypatch):
    from types import SimpleNamespace

    import httpx

    settings = SimpleNamespace(
        llm_configured=True, llm_base_url="http://model.test/v1", llm_api_key="test", llm_model="fixture"
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: settings)
    real_client = httpx.AsyncClient

    def respond(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "not JSON"}}],
                "usage": {"prompt_tokens": 17, "completion_tokens": 3},
            },
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs)
    )
    reply, usage = await llm_client.call_llm_json(system_prompt="test", user_prompt="test")
    assert reply is None
    assert usage["usage_complete"] and usage["prompt_tokens"] == 17 and usage["completion_tokens"] == 3


@pytest.mark.parametrize("wrapper", ["bare", "fenced", "thinking", "thinking_fenced"])
def test_extract_json_preserves_code_and_nested_values(wrapper):
    """JSON 取出完整提案和嵌套值，忽略外层说明与思考段。"""
    expected = {
        "source": 'def repair():\n    offsets = {}\n    return f"{offsets} ``` <think>字面值</think>"\n',
        "summary": "保留 { }",
        "metadata": {"checks": [{"passed": True}]},
    }
    content = json.dumps(expected)
    if "fenced" in wrapper:
        content = f"建议如下\n```json\n{content}\n```\n完成。"
    if "thinking" in wrapper:
        content = '<think>暂定 {"source": "还不能提交"}</think>\n' + content
    assert llm_client._extract_json_block(content) == expected


@pytest.mark.parametrize(
    "content", ["", '<think>{"source": "草案"}', '[{"source": "不支持数组"}]', '```json\n{"source":"没有闭合代码围栏"}']
)
def test_extract_json_rejects_incomplete_or_wrong_shape(content):
    """空回答、未完成结构和非对象回复都不能成为提案。"""
    with pytest.raises(ValueError):
        llm_client._extract_json_block(content)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("base_url", "expected_path"),
    [
        ("https://dashscope.aliyuncs.com/compatible-mode/v1", "/compatible-mode/v1/chat/completions"),
        (
            "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
            "/compatible-mode/v1/chat/completions",
        ),
        ("https://gateway.example.net/compatible-mode/v1", "/compatible-mode/v1/chat/completions"),
    ],
)
async def test_bailian_reasoning_only_response_keeps_usage(monkeypatch, base_url, expected_path):
    """兼容百炼结构化请求，空正文仍按供应商用量记账。"""
    from dataclasses import replace

    import httpx

    from proofpilot.domain.studio_budget import reported_tokens

    settings = replace(get_settings(), llm_base_url=base_url, llm_api_key="fixture", llm_model="deepseek-v4.1-flash")
    monkeypatch.setattr(llm_client, "get_settings", lambda: settings)
    real_client = httpx.AsyncClient
    seen = []

    def respond(request):
        """记录发送的实际路径与请求体，返回只有思考文本的供应商响应。"""
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "", "reasoning_content": '{"source":"思考草案"}'}}],
                "usage": {
                    "prompt_tokens": 25,
                    "completion_tokens": 9,
                    "completion_tokens_details": {"reasoning_tokens": 7},
                },
            },
        )

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))
    parsed, usage = await llm_client.call_llm_json(system_prompt="test", user_prompt="test", max_tokens=64)
    assert parsed is None and usage["mode"] == "review_incomplete"
    assert usage["reasoning_tokens"] == 7 and reported_tokens(usage) == 34
    path, sent = seen[0]
    assert path == expected_path and sent["enable_thinking"] is False and sent["max_tokens"] == 64
