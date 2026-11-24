"""ProofPilot 预算：账本、用量折算与幂等键约定。"""

import os

from . import ledger, pricing
from .ledger import (
    CODE_BUDGET_EXCEEDED,
    CODE_BUDGET_KEY_CONFLICT,
    charge,
    daily_limits,
    local_day,
    release,
    require_remaining,
    reserve,
    reserved_day,
    settle,
    view,
)

TOKEN_RESERVE_ENV = "PROOFPILOT_TOKEN_RESERVE_ESTIMATE"
# 派发前为模型调用预留的 token 估算值；真实用量在结算时覆盖，估算不是账单。
DEFAULT_TOKEN_RESERVE = 8_000
COST_RESERVE_ENV = "PROOFPILOT_COST_RESERVE_ESTIMATE"


def token_estimate() -> int:
    """预留用的 token 估算，部署侧可覆盖；未配置时用保守默认值。"""
    raw = os.getenv(TOKEN_RESERVE_ENV, "").strip()
    return int(raw) if raw.isdigit() else DEFAULT_TOKEN_RESERVE


def cost_estimate() -> int | None:
    """派发前为模型调用预留的费用估算（微元）。

    部署可直接配置估算值；未配置时按价格表与 token 估算推导保守上界
    （全部按输入/输出中较贵的单价计价）。价格未知时返回 None：不留一个
    编造的金额，但 require_remaining 的准入检查仍然生效。
    """
    raw = os.getenv(COST_RESERVE_ENV, "").strip()
    if raw.isdigit():
        return int(raw)
    model = os.environ.get("MODEL", "")
    price = pricing.load_prices().get(model)
    if price is None:
        return None
    per_1k = max(price.input_micros_per_1k, price.output_micros_per_1k)
    return (token_estimate() * per_1k + 500) // 1000


def action_key(request_id: str, account: str) -> str:
    """同一请求同一账户的幂等键，预留与结算共用。"""
    return f"{request_id}:{account}"


__all__ = [
    "CODE_BUDGET_EXCEEDED",
    "CODE_BUDGET_KEY_CONFLICT",
    "action_key",
    "charge",
    "cost_estimate",
    "daily_limits",
    "ledger",
    "local_day",
    "pricing",
    "release",
    "require_remaining",
    "reserve",
    "reserved_day",
    "settle",
    "token_estimate",
    "view",
]
