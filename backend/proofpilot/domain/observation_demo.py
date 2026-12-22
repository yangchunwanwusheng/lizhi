"""对两个内置小例子先选输入、冻结假设，再运行真实函数。与面试提交、判题完全隔离。"""

import asyncio
import inspect
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

import httpx

from proofpilot.core.config import get_settings
from proofpilot.domain.counterfactual.contrast import distinguish_rule, rule_output


def shipping(x: int) -> bool:
    return x >= 100


def stock(x: int) -> bool:
    return x < 12


def shipping_strict(x: int) -> bool:
    """严格大于门槛才免运费。"""
    return x > 100


def stock_inclusive(x: int) -> bool:
    """到达补货线当天也提醒。"""
    return x <= 12


@dataclass(frozen=True)
class Example:
    program: Callable[[int], bool]
    hypothesis: str
    samples: tuple[tuple[int, bool], ...]
    version: str
    alternative: Callable[[int], bool]
    boundary: int


EXAMPLES = {
    "shipping": Example(shipping, "x > 100", ((99, False), (101, True)), "shipping-v1", shipping_strict, 100),
    "stock": Example(stock, "x <= 12", ((11, True), (13, False)), "stock-v1", stock_inclusive, 12),
}


@dataclass(frozen=True)
class Prediction:
    version: str
    value: int
    expected: bool


def _predict(case: Example, candidates: tuple[int, ...]) -> Prediction | None:
    task = {
        "function": case.program.__name__,
        "tests": [{"input": [x], "expected": y} for x, y in case.samples],
    }
    choice = distinguish_rule(inspect.getsource(case.program), task, case.hypothesis, allowed_inputs=candidates)
    if not choice or type(choice["input"]) is not int or choice["input"] not in candidates:
        return None
    value = choice["input"]
    predicted = rule_output(case.hypothesis, value)
    if type(predicted) is not bool:
        raise ValueError("Expected binary prediction")
    return Prediction(case.version, value, predicted)


async def _review(prediction: Prediction, version: str, observed: bool, receipt_id: str) -> str:
    settings = get_settings()
    # 本地Runner复核只收二元回执，与云端模型配置相互独立。
    url = settings.jiuwen_url if settings.jiuwen_configured else os.getenv("JIUWEN_RECEIPT_URL", "").rstrip("/")
    if not url or not settings.jiuwen_service_token:
        return "unavailable"
    packet = {
        "receipt_id": receipt_id,
        "prior_snapshot": prediction.version, "run_snapshot": version,
        "predicted": "pass" if prediction.expected else "fail",
        "observed": "pass" if observed else "fail",
    }
    try:
        async with asyncio.timeout(4), httpx.AsyncClient(timeout=3.5, trust_env=False) as client:
            response = await client.post(
                url + "/observation-review", json=packet,
                headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
            )
            response.raise_for_status()
            review = response.json()
    except (TimeoutError, httpx.HTTPError, ValueError):
        return "unavailable"
    if not isinstance(review, dict) or any(review.get(k) != packet[k] for k in ("receipt_id", "predicted", "observed")):
        return "unresolved"
    if prediction.version != version or review.get("change") not in ("confirm", "retract"):
        return "unresolved"
    # A mismatched proof must never be presented as the workflow's conclusion.
    if (review["change"] == "confirm") != (observed == prediction.expected):
        return "unresolved"
    return review["change"]


async def observe(
    example: Literal["shipping", "stock"],
    *,
    boundary: bool = True,
    implementation: Literal["original", "alternative"] = "original",
    condition: Literal["matched", "different_version", "missing_receipt"] = "matched",
) -> dict:
    """先从允许的输入选例，固定预判和运行对象，再执行本机受控函数。"""
    case = EXAMPLES[example]
    candidates = tuple(v for v in range(case.boundary - 1, case.boundary + 2) if boundary or v != case.boundary)
    alt = implementation == "alternative"
    version = f"{example}-v2" if alt else case.version
    result = {
        "example": example, "hypothesis": case.hypothesis, "samples": case.samples,
        "version": version, "candidates": candidates, "boundary": case.boundary,
        "implementation": implementation, "condition": condition,
        "review": "unresolved", "executed": False, "receipt_id": None, "observed": None,
        "value": None, "predicted": None, "run_version": None,
    }
    # 两个已审查的实现构成候选解释。选择依据与实际执行的实现相互独立。
    witness = _predict(case, candidates)
    if witness is None:
        return {**result, "reason": "no_witness"}
    prediction = Prediction(version, witness.value, witness.expected)
    run_alt = not alt if condition == "different_version" else alt
    run_version = f"{example}-v2" if run_alt else case.version
    program = case.alternative if run_alt else case.program
    run_id = "example-" + uuid4().hex
    observed = program(prediction.value)
    result.update(value=prediction.value, predicted=prediction.expected, executed=True, run_version=run_version)
    if condition == "missing_receipt":
        return {**result, "reason": "missing_receipt"}
    review = await _review(prediction, run_version, observed, run_id)
    reason = {"confirm": "matched", "retract": "refuted", "unresolved": "unverified",
              "unavailable": "unavailable"}[review]
    if run_version != prediction.version:
        review, reason = "unresolved", "scope_mismatch"
    return {**result, "receipt_id": run_id, "observed": observed, "review": review, "reason": reason}
