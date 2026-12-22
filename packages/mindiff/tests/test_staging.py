"""布置：题面说全、输入像样、名字前后一致，空值和零次循环这类容易想当然的地方都要碰到。"""

import asyncio

import pytest
from test_engine import RETRY

from mindiff import VERSION, Bench, build_bench, build_deck, check, extend, perform, plan
from mindiff.render import conditions, outcome_view

CACHE = '''
async def load(cache, db, key):
    hit = await cache.get(key)
    if hit:
        return hit
    row = await db.fetch(key)
    await cache.set(key, row)
    return row
'''
SLOT = '''
def find_slot(busy: list, start: int, end: int, minutes: int = 30):
    cursor = start
    for begin, finish in sorted(busy):
        if begin - cursor >= minutes:
            return cursor
        cursor = max(cursor, finish)
    if end - cursor >= minutes:
        return cursor
    return None
'''
BACKUP = '''
def fetch(primary, backup, key):
    try:
        return primary.get(key)
    except ConnectionError:
        return backup.get(key)
'''
TRIES = '''
def poll(job, times: int):
    for n in range(times):
        if job.done():
            return n
    raise TimeoutError("gave up")
'''


def deck_of(source, entry, **options):
    return asyncio.run(build_deck(source, entry, **options))


@pytest.fixture(scope="module")
def cache():
    return deck_of(CACHE, "load")


def told(deck, i):
    return "；".join(conditions(deck, i))


def test_empty_is_tried_as_well_as_missing(cache):
    """缓存里存着空字典和没有缓存是两回事，这里却走了同一条路。"""
    empties = [i for i, s in enumerate(cache.scenarios) if s["knobs"].get("cache.get()", {}).get("v", 0) in ({}, "", 0) and s["knobs"].get("cache.get()")]
    assert empties, [s["knobs"] for s in cache.scenarios][:6]
    assert any(e[1] == "db.fetch" for e in cache.outcome(empties[0])["e"])
    assert any(v["family"] == "falsy" for v in cache.variants)


def test_conditions_and_results_use_the_same_names(cache):
    row = next(i for i, s in enumerate(cache.scenarios) if s["knobs"].get("cache.get()") == {"v": None} and cache.outcome(i)["o"] == "return")
    assert "db.fetch" in told(cache, row) and len(told(cache, row)) < 200
    name = cache.scenarios[row]["names"]["db.fetch()"]
    assert name in told(cache, row) and name in str(outcome_view(cache.outcome(row), names=cache.scenarios[row]["names"]))


def test_items_that_wait_in_line_keep_their_type():
    deck = deck_of(SLOT, "find_slot")
    crowded = [i for i, s in enumerate(deck.scenarios) if s["knobs"].get("busy", {}).get("n") == 2 or "[1]" in str(s["knobs"])]
    assert any(deck.outcome(i)["o"] == "return" for i in crowded)
    assert any(v["family"] == "sort" for v in deck.variants), "以为不会先排序的人也要能查出来"


def test_two_failures_only_when_the_second_follows_the_first():
    deck = deck_of(BACKUP, "fetch")
    both = [s for s in deck.scenarios if sum("raise" in v for k, v in s["knobs"].items() if k != "@repeat") == 2]
    assert both, "主服务和备用服务都出错，是这段代码最该问的情形"
    apart = deck_of(CACHE, "load")
    assert not [s for s in apart.scenarios if sum("raise" in v for k, v in s["knobs"].items() if k != "@repeat") >= 2]


def test_a_loop_may_run_zero_times():
    deck = deck_of(TRIES, "poll")
    zero = [i for i, s in enumerate(deck.scenarios) if s["knobs"].get("times") == {"v": 0}]
    assert zero and deck.outcome(zero[0])["v"] == "TimeoutError" and not deck.outcome(zero[0])["e"]


@pytest.fixture(scope="module")
def retry():
    return asyncio.run(build_bench(RETRY, "with_retry"))


def test_leaving_one_case_out_does_not_excuse_the_others(retry):
    """说“我说的不包括这种”，只排除这一类，别的反例照样算数。"""
    when, expect, out = 'fails("client.post") != ""', 'count("client.post") >= 2', []
    first = check(retry, when, expect)
    assert first["status"] == "refuted"
    out.append(first["examples"][0]["scenario"])
    second = check(retry, when, expect, spare=out)
    assert second["status"] == "refuted" and len(second["spared"]) == 1 and second["matched"] < first["matched"]
    assert second["examples"][0]["conditions"] != first["examples"][0]["conditions"]
    while second["status"] == "refuted" and len(out) < 6:
        out.append(second["examples"][0]["scenario"])
        second = check(retry, when, expect, spare=out)
    assert second["status"] == "supported" and second["killed"] and len(second["spared"]) == len(out)


def test_leaving_everything_out_proves_nothing(retry):
    """这句话在哪种情形下都不成立，一种一种排除下去也不会变成对的。"""
    out, result = [], check(retry, "True", 'raised == "KeyError"')
    while result["status"] == "refuted" and len(out) < 12:
        out.append(result["examples"][0]["scenario"])
        result = check(retry, "True", 'raised == "KeyError"', spare=out)
        assert result["status"] != "supported"


def test_experiments_are_compact_and_merge_once(retry):
    rows = [plan(retry, {"args": {"max_retries": 5}, "raises": {"client.post": "httpx.TimeoutException"}})]
    found = asyncio.run(perform(retry, rows))
    used = {c for s in found["scenarios"] for c in (s["base"], *s["cells"].values())}
    assert used == set(range(len(found["outcomes"])))
    twice = extend(extend(retry, found), found)
    assert len({v["id"] for v in twice.variants}) == len(twice.variants)
    assert twice.scenarios[: len(retry.scenarios)] == retry.scenarios and Bench(**twice.dump()).version == VERSION
    result = check(extend(retry, found), "max_retries == 5", 'count("client.post") == 5')
    assert result["designed"] == 1


def test_nothing_is_said_twice(cache):
    """同一次调用只交代一次给回什么，不会一条说返回、一条说出错。"""
    for i in range(len(cache.scenarios)):
        lines = [line.split("返回")[0].split("抛出")[0] for line in conditions(cache, i)]
        assert len(lines) == len(set(lines)), told(cache, i)
