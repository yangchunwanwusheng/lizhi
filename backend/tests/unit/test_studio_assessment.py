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
