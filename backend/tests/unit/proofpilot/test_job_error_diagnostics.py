"""验证作业受控错误码、脱敏透传、边界日志与 fail_action notice 收敛。"""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from proofpilot.core.jobs import BackgroundJobRecord
from proofpilot.domain.errors import (
    CODE_ACTION_FAILED,
    CODE_MODEL_BUSY,
    CODE_MODEL_INVALID_RESULT,
    CODE_MODEL_TIMEOUT,
    CODE_MODEL_UNAVAILABLE,
    CODE_REPOSITORY_RATE_LIMITED,
    CODE_SANDBOX_UNAVAILABLE,
    encode_controlled_job_error,
    parse_controlled_job_error_text,
)
from proofpilot.domain.jobs import _raise_model_failure, _raise_sandbox_failure, fail_action
from proofpilot.domain.repository_adapters import (
    ActionFailureError,
    RateLimitedError,
    format_controlled_job_error,
    parse_controlled_job_error,
)


def test_controlled_error_parser_rejects_unregistered_and_multiline_payloads():
    encoded = encode_controlled_job_error(CODE_MODEL_UNAVAILABLE, "模型服务暂不可用（503），请稍后重试。")
    assert parse_controlled_job_error_text(encoded) == (
        CODE_MODEL_UNAVAILABLE,
        "模型服务暂不可用（503），请稍后重试。",
    )
    assert parse_controlled_job_error_text("[unknown.code] postgresql://secret") is None
    assert parse_controlled_job_error_text(f"[{CODE_MODEL_UNAVAILABLE}] ok\nsecret-line") is None
    assert parse_controlled_job_error(RuntimeError("internal pg dsn postgresql://secret")) is None
    assert parse_controlled_job_error("plain error without code") is None


def test_job_observation_surfaces_controlled_error_and_hides_uncontrolled_details():
    controlled_error = format_controlled_job_error(
        ActionFailureError(
            "模型服务暂不可用（503），面试官暂时未能完成提问。原有记录仍保留，请确认模型服务配置后重试，或先进行专项训练。",
            code=CODE_MODEL_UNAVAILABLE,
        )
    )
    controlled_record = BackgroundJobRecord(
        id="job-controlled",
        name="准备项目追问",
        type="proofpilot_action",
        status="failed",
        progress=100.0,
        message="任务执行失败",
        error=controlled_error,
        cancel_requested=0,
        handler_version=1,
        attempt_count=1,
        timeout_seconds=60.0,
    )
    obs = controlled_record.to_observation_dict(include_result=False)
    assert obs["error_code"] == CODE_MODEL_UNAVAILABLE
    assert "503" in obs["error"]
    assert obs["message"] == obs["error"]

    uncontrolled_record = BackgroundJobRecord(
        id="job-uncontrolled",
        name="准备项目追问",
        type="proofpilot_action",
        status="failed",
        progress=100.0,
        message="任务执行失败",
        error="RuntimeError: postgresql://user:pass@postgres:5432/yuxi private-input",
        cancel_requested=0,
        handler_version=1,
        attempt_count=1,
        timeout_seconds=60.0,
    )
    hidden = uncontrolled_record.to_observation_dict(include_result=False)
    assert hidden["error_code"] is None
    assert hidden["error"] == "任务执行失败，请查看业务资源状态或日志"
    assert "postgresql" not in str(hidden)
    assert "private-input" not in str(hidden)

    cancelled_record = BackgroundJobRecord(
        id="job-cancelled",
        name="准备项目追问",
        type="proofpilot_action",
        status="cancelled",
        progress=100.0,
        message="任务已取消",
        error=controlled_error,
        cancel_requested=1,
        handler_version=1,
        attempt_count=1,
        timeout_seconds=60.0,
    )
    cancelled = cancelled_record.to_observation_dict(include_result=False)
    assert cancelled["error_code"] is None
    assert cancelled["error"] == "任务已取消"


def test_model_and_sandbox_failures_classify_and_redact_upstream_body():
    request = httpx.Request("POST", "http://jiuwen:8091/interview")
    resp_503 = httpx.Response(503, request=request, text="SECRET_GATEWAY_TOKEN_123")
    with pytest.raises(ActionFailureError) as exc_503:
        _raise_model_failure(httpx.HTTPStatusError("503", request=request, response=resp_503), job_id="j1", purpose="question")
    assert exc_503.value.code == CODE_MODEL_UNAVAILABLE
    assert "503" in str(exc_503.value)
    assert "SECRET_GATEWAY_TOKEN_123" not in str(exc_503.value)

    resp_429 = httpx.Response(429, request=request, text="rate limit")
    with pytest.raises(ActionFailureError) as exc_429:
        _raise_model_failure(httpx.HTTPStatusError("429", request=request, response=resp_429), job_id="j2", purpose="assessment")
    assert exc_429.value.code == CODE_MODEL_BUSY
    assert "429" in str(exc_429.value)
    assert "核对回答与证据" in str(exc_429.value)

    with pytest.raises(ActionFailureError) as exc_timeout:
        _raise_model_failure(httpx.ReadTimeout("timed out", request=request), job_id="j3", purpose="question")
    assert exc_timeout.value.code == CODE_MODEL_TIMEOUT
    assert "超时" in str(exc_timeout.value)

    with pytest.raises(ActionFailureError) as exc_sandbox:
        _raise_sandbox_failure(httpx.ConnectError("connection refused", request=request), job_id="j4", task_id="python-boundary")
    assert exc_sandbox.value.code == CODE_SANDBOX_UNAVAILABLE
    assert "隔离执行服务" in str(exc_sandbox.value)


@pytest.mark.parametrize(
    ("status", "expected_code"),
    [(502, CODE_MODEL_INVALID_RESULT), (504, CODE_MODEL_TIMEOUT)],
)
def test_model_rejection_and_gateway_timeout_have_distinct_job_codes(status, expected_code):
    """内部服务的脱敏状态能到达用户作业，且响应正文不会随异常发布。"""
    request = httpx.Request("POST", "http://jiuwen:8091/interview")
    response = httpx.Response(status, request=request, text="PROVIDER_PRIVATE_BODY")
    with pytest.raises(ActionFailureError) as failure:
        _raise_model_failure(
            httpx.HTTPStatusError("model failure", request=request, response=response),
            job_id="j1",
            purpose="assessment",
        )
    assert failure.value.code == expected_code
    assert "PROVIDER_PRIVATE_BODY" not in str(failure.value)


class _FakeSession:
    def __init__(self, mission, action=None):
        self.mission = mission
        self.action = action
        self.added = []
        self._scalar_calls = 0

    async def scalar(self, _stmt):
        self._scalar_calls += 1
        if self._scalar_calls == 1:
            return self.mission
        if self._scalar_calls == 2:
            return None
        return self.action

    def add(self, obj):
        self.added.append(obj)


def test_fail_action_persists_controlled_code_for_worker_string_and_redacts_unknown(monkeypatch):
    async def fake_release(*_args, **_kwargs):
        return None

    monkeypatch.setattr("proofpilot.domain.jobs.budget_ledger.release", fake_release)

    async def run():
        mission = SimpleNamespace(id="m1")
        job = SimpleNamespace(id="j1", payload={"mission_id": "m1", "request_id": "req1"})

        s1 = _FakeSession(mission)
        encoded = RateLimitedError("AtomGit", 42).to_controlled_job_error()
        await fail_action(s1, job, encoded)
        assert len(s1.added) == 1
        assert s1.added[0].data["error_code"] == CODE_REPOSITORY_RATE_LIMITED
        assert "42" in s1.added[0].data["text"]
        assert "原有记录仍保留" in s1.added[0].data["text"]

        s2 = _FakeSession(mission)
        await fail_action(s2, job, RuntimeError("internal pg dsn postgresql://secret"))
        assert len(s2.added) == 1
        assert s2.added[0].data["error_code"] == CODE_ACTION_FAILED
        assert "postgresql" not in s2.added[0].data["text"]
        assert "操作未完成" in s2.added[0].data["text"]

    asyncio.run(run())
