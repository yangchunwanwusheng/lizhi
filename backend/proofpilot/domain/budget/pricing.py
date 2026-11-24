"""模型用量与费用换算：价格缺失就标未知，不编造人民币账单。

价格表来自部署配置而不是代码常量，因为未经核实的单价写进仓库会变成假账单。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

PRICE_ENV = "PROOFPILOT_MODEL_PRICES"


@dataclass(frozen=True)
class ModelPrice:
    """每千 token 的单价，单位是人民币的百万分之一（微元），避免浮点误差。"""

    input_micros_per_1k: int
    output_micros_per_1k: int


def load_prices(raw: str | None = None) -> dict[str, ModelPrice]:
    """从部署配置读取价格表；未配置时返回空表，所有模型都记为价格未知。"""
    text = os.getenv(PRICE_ENV, "") if raw is None else raw
    if not text.strip():
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        # 配置写坏时宁可报错，也不要把所有调用静默标成「价格未知」。
        raise ValueError(f"{PRICE_ENV} 不是合法 JSON：{error.msg}") from None
    if not isinstance(parsed, dict):
        raise ValueError(f"{PRICE_ENV} 必须是 {{模型: {{input_micros_per_1k, output_micros_per_1k}}}}")
    prices: dict[str, ModelPrice] = {}
    for model, value in parsed.items():
        if not isinstance(value, dict):
            raise ValueError(f"{PRICE_ENV} 中 {model} 的价格必须是对象")
        input_price = _as_int(value.get("input_micros_per_1k"))
        output_price = _as_int(value.get("output_micros_per_1k"))
        if input_price is None or output_price is None:
            raise ValueError(f"{PRICE_ENV} 中 {model} 缺少非负的 input/output_micros_per_1k")
        prices[str(model)] = ModelPrice(input_price, output_price)
    return prices


def _as_int(value) -> int | None:
    """只接受非负整数或数字字符串；布尔与浮点按无效处理。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def quote(model: str | None, usage, prices: dict[str, ModelPrice] | None = None) -> dict:
    """把一次模型调用折算成 token 与费用，无法确定的部分显式标未知。

    三种不可混同的情况：
    - 供应商没回 usage：usage_status=missing，token 与费用都为 None；
    - 回了 usage 但价格表没有该模型：price_status=unknown，只记 token；
    - 两者齐全：给出微元费用，且单位是人民币的百万分之一。
    """
    table = load_prices() if prices is None else prices
    result = {
        "model": model or "",
        "tokens_input": None,
        "tokens_output": None,
        "tokens_total": None,
        "tokens_lower_bound": 0,
        "cost_lower_bound_micros": 0,
        "cost_micros": None,
        "usage_status": "missing",
        "price_status": "unknown",
    }
    if not isinstance(usage, dict):
        return result
    tokens_input = _as_int(usage.get("prompt_tokens", usage.get("input_tokens")))
    tokens_output = _as_int(usage.get("completion_tokens", usage.get("output_tokens")))
    if tokens_input is None and tokens_output is None:
        return result
    result["tokens_lower_bound"] = (tokens_input or 0) + (tokens_output or 0)
    price = table.get(model or "")
    if price is not None:
        result["cost_lower_bound_micros"] = (
            (tokens_input or 0) * price.input_micros_per_1k + (tokens_output or 0) * price.output_micros_per_1k + 500
        ) // 1000
    if tokens_input is None or tokens_output is None or usage.get("complete") is False:
        result.update(tokens_input=tokens_input, tokens_output=tokens_output, usage_status="partial")
        return result
    result.update(
        {
            "tokens_input": tokens_input,
            "tokens_output": tokens_output,
            "tokens_total": tokens_input + tokens_output,
            "usage_status": "reported",
        }
    )
    if price is None:
        return result
    micros = tokens_input * price.input_micros_per_1k + tokens_output * price.output_micros_per_1k
    # 每千 token 计价，四舍五入到 1 微元，全程整数运算。
    result["cost_micros"] = (micros + 500) // 1000
    result["price_status"] = "known"
    return result
