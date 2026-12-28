"""引擎自己说的话：真话得有代码撑着，假话得有情形推翻。"""

import asyncio
import re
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
        assert result["matched"] and result["broken"] == (0 if r["truth"] else result["matched"]), r["text"]  # 有的成立有的不成立，听着多半是真话，不能拿来考人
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


SAMPLES = Path(mindiff.__file__).parent / "corpus"


def lines(name):
    bench = asyncio.run(build_bench((SAMPLES / f"{name}.py").read_text("utf-8"), name))
    return bench, propose(bench)


def test_a_lookup_can_return_before_the_second_write():
    from mindiff.analysis import cut
    from mindiff.variants import build_variants

    source = """
def save(key, store):
    old = store.lookup(key)
    if old is not None:
        return old
    return store.insert(key)
"""
    assert not any(v.memo for v in build_variants(cut(source, "save")))
    plain = "def save(key, store):\n    value = str(key)\n    return store.insert(value)\n"
    assert [v.line for v in build_variants(cut(plain, "save")) if v.memo] == [3]


def test_a_zero_limit_still_allows_empty_rows_and_missing_keys():
    source = """
def merge_totals(rows, minimum=10, skip=()):
    totals = {}
    for row in rows:
        name = row["name"].strip()
        if name in skip:
            continue
        amount = row.get("amount") or 0
        if amount < 0:
            amount = 0
        totals[name] = totals.get(name, 0) + amount
    kept = []
    for name, total in totals.items():
        if total >= minimum:
            kept.append((name, total))
    kept.sort(key=lambda item: item[1], reverse=True)
    return kept
"""
    bench = asyncio.run(build_bench(source, "merge_totals"))
    when = "exact('minimum') == '0' and normal"
    result = check(bench, when, "raised == ''")
    assert result["status"] == "refuted"
    assert any(e["view"]["head"] == "抛出`KeyError`" for e in result["examples"])
    cases = [s for s in bench.scenarios if s["knobs"].get("minimum") == {"v": 0}]
    assert any(s["knobs"].get("rows") == {"n": 0} and bench.outcomes[s["base"]]["v"] == "[]" for s in cases)
    assert any(s["knobs"].get("rows") == {"n": 1} and bench.outcomes[s["base"]].get("m") == "'name'" for s in cases)
    claims = propose(bench)
    assert {r["truth"] for r in claims} == {True, False}
    for r in claims:
        if r["when"].startswith("exact('minimum')") and r["when"].count("exact(") == 1:
            assert r["expect"] not in {"raised == ''", "raised == 'KeyError'", "returned == '[]'"}, r


@pytest.mark.parametrize(("name", "fair"), [
    ("run_once", "`job.run`"), ("reserve_stock", "返回`True`"), ("guarded_call", "`service.call`"), ("handle_message", "`'retry'`"), ("split_text", "空列表"),
])
def test_what_usually_holds_is_not_called_wrong(name, fair):
    """一切正常时会调用job.run，正常人都会说对。拿不到锁时才不会调用，那就把拿不到锁也说出来。"""
    _, rows = lines(name)
    wrong = [r["text"] for r in rows if not r["truth"]]
    assert wrong and not any(t.startswith("一切正常时，会") and fair in t for t in wrong), wrong
    assert not any(t in {"`text`是空串时，会返回空列表", "`worker.run`抛出`TimeoutError`时，会返回`'retry'`"} for t in wrong)


def test_every_time_means_every_time():
    """说了“每次都抛出”，只有头两次抛出、第三次好了的就不能算进来。"""
    bench, rows = lines("call_with_retry")
    always = [r for r in rows if "每次都抛出" in r["text"]]
    assert any(r["truth"] and "会抛出`TimeoutError`" in r["text"] for r in always)
    assert not any("会抛出`TimeoutError`" in r["text"] for r in always if not r["truth"])
    for r in always:
        for row in bench.scenarios:
            if "@before" not in row["knobs"] and check(replace(bench, scenarios=[row]), r["when"], r["expect"])["matched"]:
                assert not any(re.search(r"^!.*#\d+$", k) for k in row["knobs"]), row["knobs"]


def test_a_failure_that_was_never_reached_is_not_a_failure():
    source = '''
def both(scorer, a, b):
    first = scorer.score(a) + 1
    return first + scorer.score(b)
'''
    bench = asyncio.run(build_bench(source, "both"))
    unreached = [r for r in bench.scenarios if any(k.startswith("!") and k.endswith("#2") for k in r["knobs"]) and "@repeat" not in r["knobs"] and bench.outcomes[r["base"]].get("v") == "TypeError"]
    for row in unreached:
        assert check(replace(bench, scenarios=[row]), 'fails("scorer.score") != ""', "raised == 'TypeError'")["matched"] == 0


def test_two_conditions_at_most_and_nothing_made_up_is_read_out():
    for name in ("split_text", "save_upload", "get_model", "rerank"):
        _, rows = lines(name)
        assert any(not r["truth"] for r in rows), name
        for r in rows:
            assert r["when"].count("exact(") + r["when"].count("fails(") <= 2 and not re.search(r"`\"?(?:name|key)\d\"?`|\[1, 1\]", r["text"]), r["text"]


def test_a_claim_that_hangs_on_something_unsaid_is_dropped():
    """max_bytes是1时先看大小，data刚好有两个字节才被挡下。话里没提data有多长，就不能说这句是假话。"""
    bench, rows = lines("save_upload")
    assert not any("max_bytes" in r["text"] and "data" not in r["text"] for r in rows if not r["truth"]), [r["text"] for r in rows]


def test_a_call_named_after_its_argument_does_not_break_the_rest():
    """Path(self.at).exists()写成Path(…).exists，有时核对认不出这个名字。这一句不说，别的照说。"""
    source = '''
from pathlib import Path


class Notes:
    def __init__(self, at="notes.txt"):
        self.at = at

    def keep(self, lines):
        kept = []
        answer = input("keep? ").strip().lower()
        if answer in ("y", "yes"):
            for line in lines:
                kept.append(line)
            with open(self.at, "a") as f:
                if not Path(self.at).exists():
                    f.write("# notes")
                for line in kept:
                    f.write(line)
        return kept
'''
    bench = asyncio.run(build_bench(source, "Notes.keep"))
    rows = propose(bench)
    assert any(not r["truth"] for r in rows)
    for r in rows:
        assert check(bench, r["when"], r["expect"])["matched"]
        assert "input1" not in r["text"] and "[" not in r["text"].split("时，")[0], r["text"]
