"""内部面试作业通过真实 HTTP 路由发布失败类别。"""

import asyncio
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError, APITimeoutError, RateLimitError
from openjiuwen.core.common.exception.codes import StatusCode
from openjiuwen.core.common.exception.errors import build_error
from openjiuwen.core.common.logging import llm_logger, workflow_logger
from openjiuwen.core.foundation.llm.schema.message import UsageMetadata
from openjiuwen.core.runner.callback import LLMCallEvents, trigger
from server import app, runtime
from workflows.runtime import WorkflowRejectionError


@pytest.mark.parametrize(
    ("cause", "status"),
    [
        (WorkflowRejectionError("PRIVATE_PROVIDER_BODY"), 502),
        (
            build_error(
                StatusCode.COMPONENT_LLM_EXECUTION_PROCESS_ERROR,
                error_msg="PRIVATE_PROVIDER_BODY",
                cause=build_error(
                    StatusCode.COMPONENT_LLM_CONFIG_INVALID,
                    error_msg="PRIVATE_SDK_TEXT",
                ),
            ),
            502,
        ),
        (APITimeoutError(httpx.Request("POST", "https://example.invalid")), 504),
        (
            APIConnectionError(
                message="PRIVATE_PROVIDER_BODY",
                request=httpx.Request("POST", "https://example.invalid"),
            ),
            503,
        ),
        (
            RateLimitError(
                "PRIVATE_PROVIDER_BODY",
                response=httpx.Response(
                    429, request=httpx.Request("POST", "https://example.invalid")
                ),
                body=None,
            ),
            429,
        ),
    ],
)
def test_route_preserves_failure_class_without_exposing_provider_data(
    monkeypatch, caplog, cause, status
):
    """覆盖 SDK 包装异常与 HTTP 适配，用户响应和运行日志都不回显正文。"""
    caplog.set_level(logging.WARNING, logger="proofpilot.jiuwen.http")
    token = "synthetic-jiuwen-test-credential-0000"
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", token)

    async def fail(_request):
        raise RuntimeError("PRIVATE_SDK_TEXT") from cause

    monkeypatch.setattr(runtime, "execute", fail)
    client = TestClient(app)
    response = client.post(
        "/interview",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "request_id": "negative-model-boundary",
            "claim": "synthetic claim",
            "evidence": [
                {"id": "e1", "path": "test.md", "excerpt": "PRIVATE_MATERIAL"}
            ],
        },
    )

    assert response.status_code == status
    assert "negative-model-boundary" in caplog.text
    assert type(cause).__name__ in caplog.text
    for sensitive in (
        "PRIVATE_PROVIDER_BODY",
        "PRIVATE_SDK_TEXT",
        "PRIVATE_MATERIAL",
        token,
    ):
        assert sensitive not in response.text
        assert sensitive not in caplog.text


def test_lifespan_keeps_sdk_payload_out_of_diagnostics(caplog, capfd):
    """SDK 的默认流程日志可包含用户材料，即使在错误事件中也不保留。"""
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        llm_logger.error("PRIVATE_MODEL_BODY")
        workflow_logger.error("PRIVATE_WORKFLOW_INPUT")

    output = capfd.readouterr()
    for sensitive in ("PRIVATE_MODEL_BODY", "PRIVATE_WORKFLOW_INPUT"):
        assert sensitive not in caplog.text
        assert sensitive not in output.out + output.err


def test_model_event_usage_is_isolated_and_survives_rejection(monkeypatch, caplog):
    """并行请求按自身回执结算，结果拒绝仍带已经完成的用量。"""
    token = "synthetic-jiuwen-test-credential-0000"
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", token)

    async def execute(request):
        rejected = request.request_id == "meter-rejected"
        await trigger(LLMCallEvents.LLM_INPUT, messages=["PRIVATE_MODEL_INPUT"])
        await asyncio.sleep(0.01)
        count = 200 if rejected else 100
        await trigger(
            LLMCallEvents.LLM_OUTPUT,
            usage=UsageMetadata(input_tokens=count, output_tokens=10, total_tokens=count + 10),
            response="PRIVATE_MODEL_OUTPUT",
        )
        if rejected:
            await trigger(LLMCallEvents.LLM_INPUT)
            await trigger(LLMCallEvents.LLM_CALL_ERROR)
            raise WorkflowRejectionError("PRIVATE_REJECTION")
        return {"usage": {"tool_calls": 1}}

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                return await asyncio.gather(*[
                    client.post(
                        "/interview",
                        headers={"Authorization": f"Bearer {token}"},
                        json={"request_id": request_id, "claim": "synthetic", "evidence": [
                            {"id": "e1", "path": "test.md", "excerpt": "synthetic"}
                        ]},
                    )
                    for request_id in ("meter-ok", "meter-rejected")
                ])

    monkeypatch.setattr(runtime, "execute", execute)
    normal, rejected = asyncio.run(run())
    assert normal.status_code == 200 and rejected.status_code == 502
    for response, calls, count, complete in ((normal, 1, 100, True), (rejected, 2, 200, False)):
        usage = response.json()["usage"]
        assert usage["input_tokens"] == count
        assert usage["output_tokens"] == 10
        assert usage["model_calls"] == calls
        assert usage["complete"] is complete
        assert usage["model_elapsed_ms"] >= 1
        for marker in ("PRIVATE_MODEL_INPUT", "PRIVATE_MODEL_OUTPUT", "PRIVATE_REJECTION"):
            assert marker not in response.text + caplog.text


MISSHAPEN = [
    WorkflowRejectionError("PRIVATE_REJECTION", reason="output_schema_invalid"),
    build_error(StatusCode.SCHEMA_VALIDATE_INVALID, reason="PRIVATE_SDK_TEXT", data="PRIVATE_PROVIDER_BODY"),
]


@pytest.mark.parametrize("cause", MISSHAPEN)
@pytest.mark.parametrize(("purpose", "bad", "status", "calls"), [
    ("live_turn", 1, 200, 2), ("live_turn", 2, 502, 2), ("question", 1, 502, 1)])
def test_a_live_reply_in_the_wrong_shape_is_asked_for_once_more(monkeypatch, caplog, cause, purpose, bad, status, calls):
    """面试现场答得不成格式，就在原来的时限里再请它说一遍，不让候选人重发。只重来一次，别的用途照旧。"""
    token = "synthetic-jiuwen-test-credential-0000"
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", token)
    seen = []

    async def execute(request):
        seen.append(request.request_id)
        await trigger(LLMCallEvents.LLM_INPUT)
        await trigger(LLMCallEvents.LLM_OUTPUT, usage=UsageMetadata(input_tokens=10, output_tokens=4, total_tokens=14))
        if len(seen) <= bad:
            raise RuntimeError("PRIVATE_SDK_TEXT") from cause
        return {"usage": {"tool_calls": 1}}

    monkeypatch.setattr(runtime, "execute", execute)
    with TestClient(app) as client:
        response = client.post("/interview", headers={"Authorization": f"Bearer {token}"}, json={
            "request_id": "misshapen", "claim": "synthetic", "purpose": purpose, "answer": "synthetic",
            "candidates": [{"action": "ask", "eligible": True}],
            "evidence": [{"id": "e1", "path": "test.md", "excerpt": "synthetic"}],
        })
    assert response.status_code == status and len(seen) == calls, response.text
    assert response.json()["usage"]["input_tokens"] == 10 * calls, "多花的那次照实计数"
    for marker in ("PRIVATE_REJECTION", "PRIVATE_SDK_TEXT", "PRIVATE_PROVIDER_BODY"):
        assert marker not in response.text + caplog.text


@pytest.mark.parametrize(
    ("reason", "header"),
    [("action_not_allowed", "action"), ("action_basis_mismatch", "action"), ("missing_citation", None)],
)
def test_unopened_action_is_told_apart_from_other_rejections(monkeypatch, reason, header):
    """模型硬选没开放的去向时，业务侧要能认出来并换个接法。模型已经调用过也不能丢掉原因。"""
    token = "synthetic-jiuwen-test-credential-0000"
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", token)

    async def execute(_request):
        await trigger(LLMCallEvents.LLM_INPUT)
        await trigger(LLMCallEvents.LLM_OUTPUT, usage=UsageMetadata(input_tokens=10, output_tokens=4, total_tokens=14))
        raise RuntimeError("PRIVATE_SDK_TEXT") from WorkflowRejectionError("PRIVATE_REJECTION", reason=reason)

    monkeypatch.setattr(runtime, "execute", execute)
    with TestClient(app) as client:
        response = client.post("/interview", headers={"Authorization": f"Bearer {token}"}, json={
            "request_id": "unopened", "claim": "synthetic",
            "evidence": [{"id": "e1", "path": "test.md", "excerpt": "synthetic"}],
        })
    assert response.status_code == 502 and response.json()["usage"]["input_tokens"] == 10
    assert response.headers.get("X-Workflow-Failure") == header


def test_stopping_workflow_returns_usage_collected_before_cancellation(monkeypatch):
    """停止当前请求后，停止响应和原请求响应均包含已采集用量。"""
    token = "synthetic-jiuwen-test-credential-0000"
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", token)

    async def run():
        ready = asyncio.Event()

        async def execute(_request):
            await trigger(LLMCallEvents.LLM_INPUT)
            await trigger(LLMCallEvents.LLM_OUTPUT, usage=UsageMetadata(input_tokens=10, output_tokens=4, total_tokens=14))
            await trigger(LLMCallEvents.LLM_INPUT)
            ready.set()
            await asyncio.Future()

        monkeypatch.setattr(runtime, "execute", execute)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
                headers={"Authorization": f"Bearer {token}"},
            ) as client:
                result = asyncio.create_task(client.post("/interview", json={
                    "request_id": "meter-stop", "claim": "synthetic", "evidence": [
                        {"id": "e1", "path": "test.md", "excerpt": "synthetic"}
                    ]
                }))
                await asyncio.wait_for(ready.wait(), timeout=5)
                stopped = await client.delete("/requests/meter-stop")
                return stopped, await asyncio.wait_for(result, timeout=5)

    stopped, original = asyncio.run(run())
    assert stopped.status_code == 200 and original.status_code == 409
    for response in (stopped, original):
        usage = response.json()["usage"]
        assert usage["input_tokens"] == 10 and usage["output_tokens"] == 4
        assert usage["model_calls"] == 2 and usage["complete"] is False
