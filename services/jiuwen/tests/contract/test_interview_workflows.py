"""PP-B02 执行链真实模型测试：经 WorkflowRuntime 的完整 Workflow 链路。

单事件循环聚合执行（SDK 全局异步客户端绑定首个事件循环）；无模型环境自动跳过。
覆盖三种 purpose 的真实运行与引用闭合、用量可观测断言；注入/超限等负例的
确定性部分由 tests/unit 承担，本文件不断言模型自由文本的具体内容。
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

from tests.contract._shared_loop import run_shared

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

runtime_module = importlib.import_module("workflows.runtime")
contracts = importlib.import_module("workflows.contracts")


def _has_model_env() -> bool:
    return os.getenv("PROOFPILOT_REAL_MODEL_TESTS") == "1" and all(
        os.environ.get(name) for name in ("BASE_URL", "API_KEY", "MODEL")
    )


needs_model = pytest.mark.skipif(not _has_model_env(), reason="需要显式 PROOFPILOT_REAL_MODEL_TESTS=1 和 BASE_URL/API_KEY/MODEL")
requires_sdk = pytest.mark.skipif(importlib.util.find_spec("openjiuwen") is None, reason="openjiuwen 未安装")


@pytest.fixture(autouse=True)
def _sdk_writes_logs_to_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


EVIDENCE = [
    {"id": "ev-1", "path": "auth.py", "excerpt": "使用 HS256 对 JWT 签名，并校验 exp 过期时间"},
    {"id": "ev-2", "path": "users.py", "excerpt": "密码使用 bcrypt 哈希存储，登录失败统一返回 401"},
]


@requires_sdk
@needs_model
def test_full_workflow_suite_real_model(tmp_path):
    """question/assessment/action 三条图真实执行；同一事件循环内完成。"""

    async def suite() -> dict:
        runtime = runtime_module.WorkflowRuntime()
        await runtime.start()
        try:
            question = await runtime.execute(
                contracts.Request(
                    request_id="b02-q-1",
                    purpose="question",
                    claim="实现了 JWT 登录",
                    evidence=EVIDENCE,
                    trace_id="trace-q",
                )
            )
            assessment = await runtime.execute(
                contracts.Request(
                    request_id="b02-a-1",
                    purpose="assessment",
                    claim="实现了 JWT 登录",
                    answer="我用 HS256 签发 token，中间件校验签名和过期时间，失败返回 401。",
                    evidence=EVIDENCE,
                    trace_id="trace-a",
                )
            )
            action = await runtime.execute(
                contracts.Request(
                    request_id="b02-p-1",
                    purpose="action",
                    claim="实现了 JWT 登录",
                    evidence=EVIDENCE,
                    candidates=[
                        {"action": "train", "detail": "训练一道 JWT 过期处理题", "eligible": True},
                        {"action": "review_material", "detail": "补充令牌存储方式说明", "eligible": True},
                    ],
                    trace_id="trace-p",
                )
            )
            return {"question": question, "assessment": assessment, "action": action}
        finally:
            await runtime.stop()

    results = run_shared(suite())

    question = results["question"]
    assert question["question"] and question["uncertainty"]
    assert set(question["evidence_ids"]).issubset({item["id"] for item in EVIDENCE})
    assert set(question["evidence_ids"]).issubset(set(question["retrieval_used_ids"]))
    assert question["usage"]["tool_calls"] >= 1
    assert question["prompt_version"] == contracts.PROMPT_VERSION
    assert question["trace_id"] == "trace-q"

    assessment = results["assessment"]
    assert assessment["verdict"] in {"supported", "contradicted", "insufficient"}
    assert isinstance(assessment["next_step"], str) and assessment["summary"]
    assert set(assessment["evidence_ids"]).issubset({item["id"] for item in EVIDENCE})

    action = results["action"]
    assert action["action"] in {"train", "review_material", "stop"}
    assert action["reason"]
