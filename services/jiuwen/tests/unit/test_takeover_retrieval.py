"""Core取证的候选隔离、预算和失败契约。"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agents import retrieval


def records():
    return [{"id": key, "path": key + ".py", "excerpt": "text " + key, "source_type": "repository" if key.startswith("code") else "self_declared", "repository_role": "user_project" if key.startswith("code") else None}
            for key in ("job", "cv", "reply", "h1", "code", "code_alt1")]


def test_selection_preserves_required_material(monkeypatch):
    async def select(candidates, claim, budget, request_id, read, counters):
        assert set(candidates) == {"code", "code_alt1"}
        assert budget == 1
        read("code_alt1")
    monkeypatch.setattr(retrieval, "_select_evidence", select)
    result = asyncio.run(retrieval.bounded_retrieval(records(), "claim", 5, "test"))
    assert set(result["used_ids"]) == {"job", "cv", "reply", "h1", "code_alt1"}
    assert "[code] " not in result["digest"]
    assert result["tool_calls"] <= 5


def test_unknown_attempt_rejected_even_if_selector_swallows_error(monkeypatch):
    async def select(candidates, claim, budget, request_id, read, counters):
        try:
            read("reply")
        except ValueError:
            pass
        # 模拟SDK吞掉未知编号异常。
    monkeypatch.setattr(retrieval, "_select_evidence", select)
    with pytest.raises(retrieval.RetrievalViolationError):
        asyncio.run(retrieval.bounded_retrieval(records(), "claim", 5, "test"))


def test_selector_failure_propagates(monkeypatch):
    async def select(*args):
        raise TimeoutError("synthetic timeout")
    monkeypatch.setattr(retrieval, "_select_evidence", select)
    with pytest.raises(TimeoutError):
        asyncio.run(retrieval.bounded_retrieval(records(), "claim", 5, "test"))


def test_default_budget_reads_directly(monkeypatch):
    async def forbidden(*args):
        pytest.fail("不应调用选择代理")
    monkeypatch.setattr(retrieval, "_select_evidence", forbidden)
    result = asyncio.run(retrieval.bounded_retrieval(records(), "claim", 8, "test"))
    assert result["used_ids"] == [r["id"] for r in records()]
    assert result["tool_calls"] == 6


def test_budget_too_small_rejected(monkeypatch):
    async def forbidden(*args):
        pytest.fail("必读材料已占满预算")
    monkeypatch.setattr(retrieval, "_select_evidence", forbidden)
    with pytest.raises(retrieval.RetrievalBudgetExceeded):
        asyncio.run(retrieval.bounded_retrieval(records(), "claim", 4, "test"))



def test_scoped_read_cannot_exceed_remaining_budget(monkeypatch):
    async def select(candidates, claim, budget, request_id, read, counters):
        read("code")
        read("code_alt1")
    monkeypatch.setattr(retrieval, "_select_evidence", select)
    with pytest.raises(retrieval.RetrievalBudgetExceeded):
        asyncio.run(retrieval.bounded_retrieval(records(), "claim", 5, "test"))


def test_selector_must_read_code(monkeypatch):
    async def select(*args):
        return None
    monkeypatch.setattr(retrieval, "_select_evidence", select)
    with pytest.raises(retrieval.RetrievalViolationError):
        asyncio.run(retrieval.bounded_retrieval(records(), "claim", 5, "test"))
