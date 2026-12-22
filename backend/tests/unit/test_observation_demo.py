"""内置案例的独立预测、执行与回执校验。"""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from proofpilot.domain import observation_demo as demo


@pytest.mark.parametrize(("name", "value", "predicted", "observed"), [
    ("shipping", 100, False, True), ("stock", 12, True, False),
])
def test_real_local_prediction(name, value, predicted, observed, monkeypatch):
    monkeypatch.setattr(demo, "get_settings", lambda: SimpleNamespace(jiuwen_configured=False))
    result = asyncio.run(demo.observe(name))
    assert (result["value"], result["predicted"], result["observed"]) == (value, predicted, observed)
    assert result["review"] == "unavailable"


@pytest.mark.parametrize(("reply", "expected"), [
    ("valid", "retract"), ("identity", "unresolved"), ("prediction", "unresolved"),
    ("observed", "unresolved"), ("false_confirm", "unresolved"), ("error", "unavailable"),
    ("bad_json", "unavailable"),
])
def test_review_rejects_mismatched_or_failed_receipts(monkeypatch, reply, expected):
    monkeypatch.setattr(demo, "get_settings", lambda: SimpleNamespace(
        jiuwen_configured=True, jiuwen_url="http://127.0.0.1", jiuwen_service_token="synthetic"))
    def handler(request):
        import json
        body = json.loads(request.content)
        assert set(body) == {"receipt_id", "prior_snapshot", "run_snapshot", "predicted", "observed"}
        assert request.headers["authorization"] == "Bearer synthetic"
        if reply == "error":
            return httpx.Response(503)
        if reply == "bad_json":
            return httpx.Response(200, text="invalid")
        data = {k: body[k] for k in ("receipt_id", "predicted", "observed")}
        data["change"] = "retract"
        if reply == "identity":
            data["receipt_id"] = "other"
        if reply == "prediction":
            data["predicted"] = "pass"
        if reply == "observed":
            data["observed"] = "fail"
        if reply == "false_confirm":
            data["change"] = "confirm"
        return httpx.Response(200, json=data)
    client = httpx.AsyncClient
    monkeypatch.setattr(demo.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    assert asyncio.run(demo.observe("shipping"))["review"] == expected


def test_concurrent_predictions_are_isolated(monkeypatch):
    monkeypatch.setattr(demo, "get_settings", lambda: SimpleNamespace(jiuwen_configured=False))
    async def run():
        return await asyncio.gather(*(demo.observe(x) for x in ["shipping", "stock"] * 5))
    results = asyncio.run(run())
    assert [(r["example"], r["value"]) for r in results] == [("shipping", 100), ("stock", 12)] * 5


@pytest.mark.parametrize("name", ["shipping", "stock"])
async def test_observation_one_condition_at_a_time(monkeypatch, name):
    """无候选时不运行，换实现可支持预判，换版本和缺回执都不能改判。"""
    reviews = []

    async def review(prediction, version, observed, receipt_id):
        reviews.append((prediction, version, receipt_id))
        return "confirm" if prediction.expected == observed else "retract"

    monkeypatch.setattr(demo, "_review", review)
    missing = await demo.observe(name, boundary=False)
    assert not reviews and missing["reason"] == "no_witness"
    assert not missing["executed"] and missing["value"] is None and missing["observed"] is None
    lost = await demo.observe(name, condition="missing_receipt")
    assert not reviews and lost["observed"] is None and not lost["receipt_id"]
    wrong = await demo.observe(name, condition="different_version")
    assert wrong["review"] == "unresolved" and wrong["run_version"] != wrong["version"]
    alternative = await demo.observe(name, implementation="alternative")
    assert alternative["review"] == "confirm"
    valid = await demo.observe(name)
    assert valid["review"] == "retract" and valid["run_version"] == valid["version"]
    assert len({entry[2] for entry in reviews}) == 3
