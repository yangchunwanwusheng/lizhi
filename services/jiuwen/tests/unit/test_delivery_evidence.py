"""取证预算、未读和越权尝试的反例。"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agents import retrieval


def test_swallowed_overbudget_read_still_fails(monkeypatch):
    async def select(records, claim, budget, request_id, read, counters):
        read("a")
        try:
            read("b")
        except retrieval.RetrievalBudgetExceeded:
            pass
        retrieval.enforce_retrieval_invariants(counters, None, budget)

    monkeypatch.setattr(retrieval, "_select_evidence", select)
    rows = [{"id": k, "path": k, "excerpt": k} for k in ("a", "b")]
    with pytest.raises(retrieval.RetrievalBudgetExceeded):
        asyncio.run(retrieval.bounded_retrieval(rows, "判断", 1, "synthetic"))


@pytest.mark.parametrize("cited,used,authorized,reason", [
    ("src", ["reply"], ["reply", "src"], "unread_citation"),
    ("src", ["src"], ["reply"], "unauthorized_citation"),
])
def test_read_and_authorized_are_independent_requirements(cited, used, authorized, reason):
    from workflows.nodes import check_output_node

    result = check_output_node(
        purpose="question", authorized_ids=authorized, used_ids=used,
        evidence_paths={"reply": "本轮", "src": "orders.py"},
        draft_question="订单提交如何避免重复？", draft_evidence_ids=[cited],
        draft_uncertainty="缺少部署配置",
    )
    assert result["ok"] is False and result["reason"] == reason


def test_role_update_requires_an_exact_quote_from_current_utterance():
    """只有本轮本人原话允许变更分工，其他项目的旧材料没有修改权。"""
    from workflows.nodes import check_output_node

    packet = dict(purpose="live_turn", authorized_ids=["reply", "cv"], used_ids=["reply", "cv"],
                  evidence_types={"reply": "self_declared", "cv": "self_declared"},
                  allowed_actions=["rephrase"], draft_action="rephrase", draft_line="只问你负责的这部分。",
                  draft_evidence_ids=["reply"], draft_interaction="role", utterance="我只负责前端页面。",
                  draft_duty_quote="我只负责前端页面")
    assert check_output_node(**packet)["payload"]["duty_quote"] == "我只负责前端页面"
    for other in ("我实现了幂等", "", 42):
        assert check_output_node(**{**packet, "draft_duty_quote": other})["reason"] == "invalid_role_quote"



def test_select_original_clause_instead_of_paraphrasing():
    """句中分工选择仅能回读本次回答中的实际片段。"""
    from workflows.nodes import check_output_node

    packet = dict(purpose="live_turn", authorized_ids=["reply"], used_ids=["reply"],
                  evidence_types={"reply": "self_declared"}, allowed_actions=["rephrase"],
                  draft_action="rephrase", draft_line="只问你能核对的结果。", draft_evidence_ids=["reply"],
                  draft_interaction="role_answer", utterance="这属于后端鉴权逻辑，我前端只负责展示错误。通常应以登录态为准。",
                  draft_duty_ref="d2")
    assert check_output_node(**packet)["payload"]["duty_quote"] == "我前端只负责展示错误"
    assert check_output_node(**{**packet, "draft_duty_ref": "d99"})["reason"] == "invalid_role_quote"
