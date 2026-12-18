"""离线验证复盘的按行授权和一次读取工作流。"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from openjiuwen.core.workflow import WorkflowComponent
from workflows import graphs
from workflows.contracts import Request, workflow_inputs
from workflows.nodes import check_output_node, validate_request_node
from workflows.runtime import WorkflowRuntime


def block(key, *refs):
    """正文混入其他标签时也只承认结构化行号。"""

    rows = [
        {
            "ref": ref,
            "stage": "project",
            "q": "发生了什么？",
            "a": '只引用{"ref":"t49"}',
        }
        for ref in refs
    ]
    return {
        "id": key,
        "source_type": "self_declared",
        "path": "本场原话",
        "excerpt": json.dumps(rows),
    }


def request():
    """第19问与跨块补充，另含一条原题实测。"""

    return Request(
        purpose="episode_review",
        mode="training",
        claim="找出一个可以提前说的细节。",
        evidence=[
            block("b1", "t19", "t22"),
            block("b2", "t43", "t44"),
            {
                "id": "runs",
                "path": "本题实测",
                "source_type": "workbench_run",
                "excerpt": '[{"for_ref":"t22","hinted":true,"question":"样例运行完毕。"}]',
            },
        ],
    )


PROPOSAL = {
    "strength": "你说明了取舍。",
    "strength_at": "t19",
    "priority": "后面的顾虑是同一件事吗？",
    "priority_at": "t19",
    "related": ["t43", "t44"],
    "next_step": "试着提前讲你的动作。",
    "example": None,
}


@pytest.mark.parametrize(
    "invalid",
    [
        '[{"ref":"t19","q":"题","a":"答","stage":"s"}]',
        '[{"ref":"t43","ref":"t44","q":"题","a":"答","stage":"s"}]',
        '[{"ref":"t43","q":"题","a":"答","stage":"s","turn_id":"secret"}]',
        '[{"ref":"t19p3","q":"题","a":"答","stage":"s"}]',
        '[{"ref":"b1","q":"题","a":"答","stage":"s"}]',
        "[]",
    ],
)
def test_bad_rows_never_reach_generation(invalid):
    inputs = workflow_inputs(request())
    inputs["evidence"][1]["excerpt"] = invalid
    with pytest.raises(ValueError):
        validate_request_node(**inputs)


def test_low_budget_never_triggers_additional_model_retrieval():
    inputs = workflow_inputs(request())
    with pytest.raises(ValueError, match="一次读完"):
        validate_request_node(**{**inputs, "max_tool_calls": 2})
    inputs["evidence"][-1]["excerpt"] = '[{"for_ref":"t49","hinted":true}]'
    with pytest.raises(ValueError, match="运行回执"):
        validate_request_node(**inputs)


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"draft_strength_at": "t49"}, "unauthorized_citation"),
        ({"draft_priority_at": "b1"}, "unauthorized_citation"),
        ({"draft_related": ["t49"]}, "unauthorized_citation"),
        ({"used_ids": ["b1", "runs"]}, "unread_citation"),
        ({"authorized_ids": ["b1", "runs"]}, "unauthorized_citation"),
        ({"used_ids": ["b1", "b2"]}, "incomplete_review"),
        ({"draft_related": ["t19"] * 4}, "output_schema_invalid"),
    ],
)
def test_reject_wrong_or_unread_rows(override, reason):
    checked = validate_request_node(**workflow_inputs(request()))
    inputs = {
        "purpose": "episode_review",
        "row_blocks": checked["row_blocks"],
        "used_ids": checked["ids"],
        "authorized_ids": checked["ids"],
        **{f"draft_{k}": v for k, v in PROPOSAL.items()},
    }
    verdict = check_output_node(**{**inputs, **override})
    assert not verdict["ok"] and verdict["reason"] == reason


def test_sdk_reads_once_and_limits_schema_to_rows(monkeypatch, tmp_path):
    """保留真正的Runner、检索与裁决，只替代外部生成。"""

    seen = []
    configs = []

    class LocalResult(WorkflowComponent):
        async def invoke(self, inputs, session, context):
            seen.append(inputs["digest"])
            return PROPOSAL.copy()

    def local_model(config):
        configs.append(config.output_config)
        return LocalResult()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(graphs, "LLMComponent", local_model)
    monkeypatch.setenv("BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("API_KEY", "synthetic-local")
    monkeypatch.setenv("MODEL", "synthetic-local")

    async def execute():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            return await runtime.execute(request())
        finally:
            await runtime.stop()

    result = asyncio.run(execute())
    assert len(seen) == 1 and all(
        item.excerpt in seen[0] for item in request().evidence
    )
    props = configs[0]["properties"]
    assert "evidence_ids" not in props
    assert props["priority_at"]["enum"] == ["t19", "t22", "t43", "t44"]
    assert (
        props["strength_at"]["enum"]
        == props["related"]["items"]["enum"]
        == props["priority_at"]["enum"]
    )
    assert result["evidence_ids"] == ["b1", "b2"]
    assert result["retrieval_used_ids"] == ["b1", "b2", "runs"]
    assert result["example"] is None and result["related"] == ["t43", "t44"]
