"""模型费用只由完整供应商用量和明确价格推导。"""

import pytest

from proofpilot.domain.budget.pricing import ModelPrice, quote


@pytest.mark.parametrize("usage", [{"prompt_tokens": 12}, {"completion_tokens": 8}, {"prompt_tokens": 12, "completion_tokens": False}])
def test_partial_usage_does_not_invent_zero_tokens_or_price(usage):
    """缺失或非法的一侧不能补零，账单和总用量必须保留未知。"""
    result = quote("test-model", usage, prices={"test-model": ModelPrice(1000, 2000)})
    assert result["usage_status"] == "partial"
    assert result["tokens_total"] is None
    assert result["cost_micros"] is None
    assert result["tokens_input"] is None or result["tokens_output"] is None


def test_explicit_zero_is_a_complete_usage_receipt():
    """供应商明确报告零与没有报告是不同事实。"""
    result = quote("test-model", {"input_tokens": 12, "output_tokens": 0}, prices={"test-model": ModelPrice(1000, 2000)})
    assert result["usage_status"] == "reported"
    assert result["tokens_total"] == 12
    assert result["cost_micros"] == 12


def test_invalid_usage_retains_unknown_cost():
    """负数和布尔值不能进入账本。"""
    result = quote("test-model", {"prompt_tokens": -1, "completion_tokens": True}, prices={"test-model": ModelPrice(1000, 2000)})
    assert result["usage_status"] == "missing"
    assert result["cost_micros"] is None


def test_partial_usage_retains_reported_lower_bound():
    """总量未知也不能丢弃已经明确发生的大额输入消耗。"""
    result = quote("test-model", {"prompt_tokens": 130000}, prices={"test-model": ModelPrice(1000, 2000)})
    assert result["tokens_total"] is None
    assert result["cost_micros"] is None
    assert result["tokens_lower_bound"] == 130000
    assert result["cost_lower_bound_micros"] == 130000


def test_partially_measured_workflow_preserves_reported_floor():
    result = quote(
        "test-model",
        {"input_tokens": 100, "output_tokens": 20, "complete": False},
        prices={"test-model": ModelPrice(1000, 2000)},
    )
    assert result["usage_status"] == "partial"
    assert result["tokens_total"] is None and result["cost_micros"] is None
    assert result["tokens_lower_bound"] == 120
    assert result["cost_lower_bound_micros"] == 140
