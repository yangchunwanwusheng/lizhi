"""主张核验：找得到反例，也不被恒真的检查蒙混过去。"""

import asyncio

import pytest
from test_engine import ORDER, RETRY

from mindiff import BadProperty, build_bench, check


@pytest.fixture(scope="module")
def order():
    return asyncio.run(build_bench(ORDER, "place_order"))


@pytest.fixture(scope="module")
def retry():
    return asyncio.run(build_bench(RETRY, "with_retry"))


def test_refuted_claim_comes_with_a_counterexample(order):
    result = check(order, 'count("queue.enqueue") > 0', 'before("db.commit", "queue.enqueue")')
    assert result["status"] == "refuted" and result["examples"][0]["conditions"]


def test_supported_claim_must_notice_a_broken_version(order):
    result = check(order, 'given("db.get_order") == "present" and not repeated', 'count("db.insert_order") == 0')
    assert result["status"] == "supported"
    assert {k["family"] for k in result["killed"]} >= {"guard_drop"}


def test_behaviour_can_change_while_the_claim_stays_true(retry):
    result = check(retry, 'fails("client.post") == "TimeoutException" and given("max_retries") == 3 and not repeated', 'count("client.post") <= 3')
    assert result["status"] == "supported"
    assert any("`max_retries + 1`次" in k["belief"] for k in result["killed"])
    assert result["survived"], "行为变了但主张仍成立的版本不能算作检查失败"


@pytest.mark.parametrize(("when", "expect", "status"), [("True", 'count("client.post") >= 0', "insensitive"), ('fails("client.post") == "KeyError"', 'raised == ""', "vacuous")])
def test_empty_checks_are_not_evidence(retry, when, expect, status):
    assert check(retry, when, expect)["status"] == status


@pytest.mark.parametrize("text", ["", "import os", "().__class__", "open('x')", "[x.y for x in calls]", "calls.append(1)", "lambda: open('x')", "count(", "missing > 1", "[calls := 1]"])
def test_rejects_anything_beyond_the_small_language(order, text):
    with pytest.raises(BadProperty):
        check(order, "True", text)


def test_second_call_needs_repetition(order):
    with pytest.raises(BadProperty):
        check(order, "True", 'second.returned == "None"')


@pytest.mark.parametrize("text", ['count("queue.enqueue") == 1 or True', "result is None and False"])
def test_conditions_that_never_vary_are_sent_back(order, text):
    with pytest.raises(BadProperty, match="永远"):
        check(order, "True", text)


MERGE = '''
def merge(defaults: dict, extra: dict) -> dict:
    merged = {how}
    for key, value in extra.items():
        merged[key] = value
    return merged
'''


@pytest.mark.parametrize("how", ["dict(defaults)", "defaults.copy()", "{**defaults}", "copy.deepcopy(defaults)"])
def test_leaving_the_input_alone_can_be_checked(how):
    """先复制一份再改的代码，要有“直接改了传进来的那份”这种改坏的版本，“原来的不会动”才核对得了。"""
    bench = asyncio.run(build_bench("import copy\n" + MERGE.replace("{how}", how), "merge"))
    result = check(bench, "True", 'after("defaults") == arg("defaults")', "原来的默认值不会被改动")
    assert result["status"] == "supported" and [k["family"] for k in result["killed"]] == ["alias"]
    assert result["killed"][0]["belief"] == "直接在传入的`defaults`上改"


def test_missing_premise_is_named():
    source = "def pay(client, order):\n    if order.paid:\n        return 'skip'\n    client.charge(order.id)\n    return 'done'\n"
    bench = asyncio.run(build_bench(source, "pay"))
    result = check(bench, "not repeated", 'count("client.charge") == 1')
    assert result["status"] == "refuted" and result["premises"]
