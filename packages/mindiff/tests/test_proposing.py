"""引擎自己说的话：真话得有代码撑着，假话得有情形推翻，复核的人看不到底细。"""

import asyncio

import pytest
from test_engine import ORDER, RETRY

from mindiff import build_bench, cases, check, pick, propose, ruling

PAY = """
async def pay(db, bank, order_id):
    order = await db.find(order_id)
    if order is None:
        raise KeyError(order_id)
    try:
        await bank.charge(order_id)
    except ConnectionError:
        await db.mark(order_id, "unknown")
        raise
    await db.mark(order_id, "paid")
    return True
"""


BACKOFF = """
import asyncio

async def send(client, payload, attempts=3):
    for attempt in range(attempts):
        try:
            return await client.post(payload)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(2**attempt)
"""


@pytest.fixture(scope="module")
def pay():
    return asyncio.run(build_bench(PAY, "pay"))


@pytest.fixture(scope="module", params=[(PAY, "pay"), (ORDER, "place_order"), (RETRY, "with_retry"), (BACKOFF, "send")], ids=["pay", "order", "retry", "backoff"])
def said(request):
    bench = asyncio.run(build_bench(*request.param))
    return bench, propose(bench)


def test_every_statement_is_backed_by_execution(said):
    bench, rows = said
    assert {r["truth"] for r in rows} == {True, False}
    for r in rows:
        result = check(bench, r["when"], r["expect"])
        assert result["status"] == ("supported" if r["truth"] else "refuted"), r["text"]
        assert r["line"] >= 1 and r["family"]
        # 假话要对应一种真有人会信的版本：在那一版里它处处成立
        if not r["truth"]:
            assert r["variant"] in {m["id"] for m in result["mends"]}, r["text"]


def test_statements_do_not_repeat_their_own_condition(said):
    _, rows = said
    assert len({r["text"] for r in rows}) == len(rows)
    for r in rows:
        if r["when"].startswith("fails("):
            assert f'count({r["when"][6:].split(")")[0]}) >= 1' != r["expect"], r["text"]


def test_questions_mix_true_and_false_and_change_with_the_seed(said):
    _, rows = said
    first = pick(rows, 5, "a")
    assert {r["truth"] for r in first} == {True, False} and pick(rows, 5, "a") == first
    later = pick(rows, 5, "a", avoid={r["text"] for r in first})
    if len(rows) >= 14:
        assert {r["text"] for r in later} != {r["text"] for r in first}
    assert pick([], 5, "a") == []


def test_retries_are_counted_only_after_saying_the_setting():
    rows = propose(asyncio.run(build_bench(BACKOFF, "send")))
    true = [r["text"] for r in rows if r["truth"]]
    assert "`attempts`用默认值`3`、`client.post`每次都抛出`TimeoutError`时，一共会调用`client.post` 3次" in true
    assert "`attempts`用默认值`3`、`client.post`每次都抛出`TimeoutError`时，会依次等待1、2秒" in true
    assert any("只有第1次抛出" in t and "一共会调用`client.post` 2次" in t for t in true)
    assert not any("UnboundLocalError" in r["text"] for r in rows)


def test_false_claim_points_at_the_version_in_your_head(pay):
    result = check(pay, 'fails("bank.charge") != ""', 'count("db.mark") >= 1')
    assert result["status"] == "refuted"
    assert result["mends"][0]["belief"] == "任何异常都会在这里被接住"
    assert [p["without"] for p in result["premises"]]


def test_reviewer_sees_behaviour_only(pay):
    shown = cases(check(pay, 'fails("bank.charge") == "ConnectionError"', 'count("db.mark") >= 1'))
    assert {"caught", "outside"} <= {c["role"] for c in shown}
    assert [c["id"] for c in shown] == [f"c{i}" for i in range(1, len(shown) + 1)]
    assert not any(word in c["text"] for c in shown for word in ("改", "caught", "outside", "belief"))


def test_ruling_needs_both_sides(pay):
    wide = check(pay, 'fails("bank.charge") != ""', 'count("db.mark") >= 1')
    shown = cases(wide)
    counters = [c["id"] for c in shown if c["role"] == "counter"]
    assert ruling(wide, shown, dict.fromkeys(counters, "breaks"))["kind"] == "partial"
    assert ruling(wide, shown, dict.fromkeys(counters, "silent"))["why"] == "strict"
    narrow = check(pay, 'fails("bank.charge") == "ConnectionError"', 'count("db.mark") >= 1')
    shown = cases(narrow)
    fair = {c["id"]: {"caught": "breaks"}.get(c["role"], "silent") for c in shown}
    assert ruling(narrow, shown, fair)["kind"] == "holds"
    dodged = ruling(narrow, shown, {**fair, **{c["id"]: "breaks" for c in shown if c["role"] == "outside"}})
    assert (dodged["kind"], dodged["why"]) == ("disputed", "narrow")
    # 最贴近原话的情形排在最前，次序不告诉复核的人
    assert "bank.charge" in "".join(dodged["about"][0]["conditions"])
    assert ruling(narrow, shown, dict.fromkeys((c["id"] for c in shown), "silent"))["why"] == "beside"


def test_repeated_calls_are_named_when_the_check_forgets_them():
    bench = asyncio.run(build_bench(ORDER, "place_order"))
    assert check(bench, "True", 'count("db.insert_order") <= 1', "重复提交也只会下一次单")["status"] == "unseen"
