"""计划只能选择授权环节。回场对话不再具有第二次裁定执行事实的字段。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workflows.contracts import ReceiptFollowup
from workflows.nodes import check_output_node, validate_request_node


def test_focus_selection_is_scoped_to_available_interview_stages():
    inputs = {
        "purpose": "stage_plan",
        "allowed_actions": ["intro", "match", "stop"],
        "authorized_ids": ["role"],
        "used_ids": ["role"],
        "draft_evidence_ids": ["role"],
        "draft_anchor": "个人贡献",
        "draft_lens": "ownership",
    }
    for target in ("code", "stop", "missing"):
        result = check_output_node(**inputs, draft_focus=target)
        assert not result["ok"] and result["reason"] == "stage_not_allowed"
    assert check_output_node(**inputs, draft_focus="match")["ok"]


def test_return_cites_the_one_receipt_and_only_selects_a_check():
    assert set(ReceiptFollowup.model_fields) == {"focus", "evidence_ids"}
    for sources in (
        [],
        [{"id": "x", "source_type": "self_declared"}],
        [{"id": "r", "source_type": "workbench_run"}, {"id": "s", "source_type": "workbench_run"}],
    ):
        with pytest.raises(ValueError):
            validate_request_node(purpose="receipt_followup", claim="执行复核", evidence=sources)
    data = {
        "purpose": "receipt_followup",
        "authorized_ids": ["r", "repo"],
        "used_ids": ["r", "repo"],
        "evidence_types": {"r": "workbench_run", "repo": "repository"},
        "draft_focus": "trace",
    }
    assert check_output_node(**data, draft_evidence_ids=["repo"])["reason"] == "missing_review"
    passed = check_output_node(**data, draft_evidence_ids=["r"], draft_summary="任意推测", draft_verdict="contradicted")
    assert passed["ok"]
    assert not {"summary", "verdict"} & passed["payload"].keys()
    assert passed["payload"]["focus"] == "trace"


def test_busy_workflow_returns_429_and_capacity_is_reusable(monkeypatch):
    """走真实HTTP并发入口，用受控任务占用名额，不购买并发模型请求。"""
    import asyncio
    import secrets

    import httpx
    import server

    token = secrets.token_hex(24)
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", token)

    async def run():
        release, entered = asyncio.Event(), asyncio.Event()
        count = 0

        async def occupy(request):
            nonlocal count
            count += 1
            if count == 2:
                entered.set()
            await release.wait()
            return {"request_id": request.request_id, "usage": {}}

        monkeypatch.setattr(server.runtime, "execute", occupy)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:

            async def request(key):
                return await client.post(
                    "/interview",
                    json={
                        "request_id": key,
                        "claim": "synthetic",
                        "evidence": [{"id": "r", "path": "test", "excerpt": "only a test"}],
                    },
                )

            open_calls = [asyncio.create_task(request(k)) for k in ("one", "two")]
            await asyncio.wait_for(entered.wait(), timeout=4)
            try:
                assert (await request("busy")).status_code == 429
                assert count == 2
            finally:
                release.set()
                assert all(r.status_code == 200 for r in await asyncio.gather(*open_calls))
            assert (await request("again")).status_code == 200
            assert "busy" not in server.running

    asyncio.run(run())
