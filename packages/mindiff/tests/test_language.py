"""检查语言：写起来接近普通Python，表达得了并发和长输入，又跑不出这几个词的范围。"""

import asyncio

import pytest
from test_engine import RETRY

from mindiff import BadProperty, build_bench, check
from mindiff.claims import LAB_SIZE, cases, extend, perform, plan

GATHER = '''
import asyncio

async def gather_all(web, docs, query):
    a, b = await asyncio.gather(web.search(query), docs.search(query), return_exceptions=True)
    rows = []
    for part in (a, b):
        if isinstance(part, Exception):
            continue
        rows.extend(part)
    return rows
'''
SPLIT = '''
def split(text: str, size: int = 500, overlap: int = 50) -> list:
    out, start = [], 0
    while start < len(text):
        out.append(text[start:start + size])
        if start + size >= len(text):
            break
        start += size - overlap
    return out
'''
EDIT = '''
def can_edit(user, doc):
    if doc.archived:
        return False
    if doc.owner_id == user.id:
        return True
    return user.role == "admin"
'''
CACHED = '''
async def load(cache, db, key):
    hit = await cache.get(key)
    if hit:
        return hit
    row = await db.fetch(key)
    await cache.set(key, row)
    return row
'''


def bench_of(source, entry):
    return asyncio.run(build_bench(source, entry))


@pytest.fixture(scope="module")
def gather():
    return bench_of(GATHER, "gather_all")


@pytest.fixture(scope="module")
def split():
    return bench_of(SPLIT, "split")


@pytest.fixture(scope="module")
def cached():
    return bench_of(CACHED, "load")


def test_parallel_sees_different_calls_in_flight_together(gather):
    assert check(gather, "True", 'parallel("web.search", "docs.search") == 1')["status"] == "refuted"
    result = check(gather, "True", 'parallel("web.search", "docs.search") == 2')
    assert result["status"] == "supported" and any(v["family"] == "concurrent" for v in result["killed"])
    assert check(gather, "True", 'parallel("web.search") == 1')["status"] != "refuted"


def test_sequential_calls_are_never_parallel(cached):
    assert check(cached, 'got("cache.get") is None and raised == ""', 'parallel("cache.get", "db.fetch", "cache.set") >= 2')["status"] == "refuted"


def test_arguments_and_exception_names_can_be_written_plainly():
    bench = bench_of(EDIT, "can_edit")
    plain = check(bench, "not doc.archived and doc.owner_id != user.id and user.role == 'admin'", "result is True")
    quoted = check(bench, "not arg('doc.archived') and arg('doc.owner_id') != arg('user.id') and arg('user.role') == 'admin'", "result is True")
    assert plain["status"] == quoted["status"] == "supported" and plain["matched"] == quoted["matched"] > 0


def test_exception_classes_compare_by_name(cached):
    assert check(cached, 'fails("db.fetch") == TimeoutError', "raised == TimeoutError")["status"] == "supported"
    assert check(cached, 'fails("db.fetch") == TimeoutError', 'raised == ""')["status"] == "refuted"


def test_names_from_a_loop_are_still_checked(gather):
    one = 'sum(fails(s) != "" for s in ["web.search", "docs.search"]) == 1'
    assert check(gather, one, 'raised == ""')["status"] == "supported"
    with pytest.raises(BadProperty):
        check(gather, one.replace("docs.search", "docs.serch"), 'raised == ""')


def test_long_inputs_are_written_as_arithmetic(split):
    lab = asyncio.run(perform(split, [plan(split, {"args": {"text": "='0123456789' * 120"}})]))
    grown = extend(split, lab)
    when, expect = "len(result) >= 2 and size == 500 and overlap == 50", "all(a[-50:] == b[:50] for a, b in zip(result, result[1:]))"
    assert len(grown.scenarios) == len(split.scenarios) + 1
    assert check(split, when, expect)["status"] == "vacuous" and check(grown, when, expect)["matched"] == 1
    with pytest.raises(BadProperty):
        plan(split, {"args": {"text": f"='x' * {LAB_SIZE * 2}"}})


@pytest.mark.parametrize("text", ["=open('x').read()", "=__import__('os')", "='x' * 10 ** 12"])
def test_arithmetic_inputs_cannot_reach_outside(split, text):
    try:
        wish = plan(split, {"args": {"text": text}})
    except BadProperty:
        return
    assert text in str(wish), "算不出来就当作普通文字，不执行"


@pytest.mark.parametrize("rule", ["'a' * 10 ** 9 != ''", "len([x for x in range(10 ** 9)]) > 0", "2 ** 10 ** 8 > 0"])
def test_runaway_checks_are_cut_short(split, rule):
    try:
        assert check(split, "True", rule)["status"] != "supported"
    except BadProperty:
        pass


def test_examples_speak_about_what_was_claimed():
    """反例里要有原话说的条件。连角色都没交代的情形单独放，不拿来反驳“管理员可以改”。"""
    result = check(bench_of(EDIT, "can_edit"), "user.role == 'admin'", "result is True", "管理员可以改别人的文档")
    assert result["status"] == "refuted" and result["premises"], "缺了“没归档”这个前提"
    assert all("user.role" in "".join(e["conditions"]) for e in result["examples"])
    assert result["aside"] and not any("user.role" in "".join(e["conditions"]) for e in result["aside"])


def test_no_return_value_equals_nothing(cached):
    raised = 'fails("db.fetch") != "" and not got("cache.get")'
    for claim in ("result is None", "result == 0", "result != 0", "not result"):
        assert check(cached, raised, claim)["status"] == "refuted", claim


def test_reviewers_read_defaults_and_only_the_calls_that_happened(cached):
    retry = bench_of(RETRY, "with_retry")
    shown = cases(check(retry, 'fails("client.post") != "" and max_retries == 3 and not repeated', 'count("client.post") <= 3'))
    assert shown and any("`max_retries`用默认值`3`" in c["text"] for c in shown), "默认上限是几、是不是自己传的，看表现的人要知道"
    for case in cases(check(cached, "got('cache.get')", "count('db.fetch') == 0")):
        before, after = case["text"].split(" → ")
        for name in ("db.fetch", "cache.set"):
            assert (name in before) <= (name in after), case["text"]
