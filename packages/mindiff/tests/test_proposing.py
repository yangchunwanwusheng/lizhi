"""引擎自己说的话：真话得有代码撑着，假话得有情形推翻。"""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from test_engine import ORDER, RETRY

import mindiff
from mindiff import build_bench, check, pick, propose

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
            for s in bench.scenarios:
                if "@before" not in s["knobs"] and check(replace(bench, scenarios=[s]), r["when"], r["expect"])["matched"]:
                    believed = replace(bench, scenarios=[{**s, "base": s["cells"].get(r["variant"], s["base"])}])
                    assert check(believed, r["when"], r["expect"])["broken"] == 0, r["text"]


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


@pytest.mark.parametrize("name", ["split_text", "summarize_long"])
def test_a_long_text_among_the_inputs_is_never_read_out(name):
    """长文本整段写进条件会超长，以前连别的句子一起丢了，这两个自带示例因此打不开对质。"""
    bench = asyncio.run(build_bench((Path(mindiff.__file__).parent / f"corpus/{name}.py").read_text("utf-8"), name))
    assert any(len(repr(s)) > 300 for r in bench.scenarios for s in r["knobs"].values()), "这个例子本身要有长文本"
    rows = propose(bench)
    assert rows and all(len(r["text"]) < 160 for r in rows)


def test_retries_are_counted_only_after_saying_the_setting():
    rows = propose(asyncio.run(build_bench(BACKOFF, "send")))
    true = [r["text"] for r in rows if r["truth"]]
    assert "`attempts`用默认值`3`、`client.post`每次都抛出`TimeoutError`时，一共会调用`client.post` 3次" in true
    assert "`attempts`用默认值`3`、`client.post`每次都抛出`TimeoutError`时，会依次等待1、2秒" in true
    assert any("只有第1次抛出" in t and "一共会调用`client.post` 2次" in t for t in true)
    assert not any("UnboundLocalError" in r["text"] for r in rows)
