"""自己安排情形：几个调用同时来、最后改叫别的方法、存储会过期、拨到某个时刻、连着做几次。写得随意也要读得懂。"""

import asyncio

import pytest

from mindiff import BadProperty, build_bench, check, propose_series
from mindiff.claims import example, extend, perform, plan, story
from mindiff.render import describe, outcome_view, sentence

POOL = '''
class Pool:
    def __init__(self, connect, size=2):
        self.connect = connect
        self.size = size
        self.opened = 0
        self.idle = []

    async def acquire(self):
        if self.idle:
            return self.idle.pop()
        if self.opened >= self.size:
            raise RuntimeError("busy")
        conn = await self.connect()
        self.opened += 1
        return conn

    def release(self, conn):
        self.idle.append(conn)
'''
ONCE = '''
import asyncio


class Token:
    def __init__(self, fetch):
        self.fetch = fetch
        self.lock = asyncio.Lock()
        self.value = None

    async def get(self):
        async with self.lock:
            if self.value is None:
                self.value = await self.fetch()
            return self.value
'''
SHELF = '''
class Shelf:
    def __init__(self, room=2):
        self.room = room
        self.items = {}

    def put(self, key, value):
        if len(self.items) >= self.room:
            self.items.pop(next(iter(self.items)))
        self.items[key] = value

    def get(self, key):
        return self.items.get(key)
'''
SESSION = '''
def touch(token: str, redis, idle: int = 1800):
    data = redis.get(token)
    if data is None:
        return None
    redis.expire(token, idle)
    return data["user"]
'''
QUOTA = '''
import time


class Quota:
    def __init__(self, limit=3, window=60):
        self.limit = limit
        self.window = window
        self.marks = {}

    def allow(self, user):
        now = time.time()
        fresh = [t for t in self.marks.get(user, []) if now - t < self.window]
        ok = len(fresh) < self.limit
        fresh.append(now)
        self.marks[user] = fresh
        return ok
'''


def bench_of(source, entry):
    return asyncio.run(build_bench(source, entry))


def arranged(bench, *wishes):
    found = asyncio.run(perform(bench, [plan(bench, w) for w in wishes]))
    assert found["scenarios"], found["why"]
    return extend(bench, found)


@pytest.fixture(scope="module")
def pool():
    return bench_of(POOL, "Pool.acquire")


@pytest.fixture(scope="module")
def shelf():
    return bench_of(SHELF, "Shelf.put")


@pytest.fixture(scope="module")
def quota():
    return bench_of(QUOTA, "Quota.allow")


def test_a_crowd_slips_past_a_check_before_an_await(pool):
    """一个一个来守得住的上限，同时来就守不住：大家都在第一个连接建好之前通过了检查。"""
    assert check(pool, "True", 'count("self.connect") <= 1')["status"] != "refuted"  # 没提同时来，就不拿同时来的情形当反例
    bench = arranged(pool, {"args": {"self.size": 2}, "at_once": 4})
    result = check(bench, "mine and at_once > 1", 'count("self.connect") <= arg("self.size")')
    assert result["status"] == "refuted"
    told = story(example(bench, result["examples"][0]["scenario"]))
    assert "同时来4个一样的调用" in told and "这4个依次得到" in told and "同时有4次在跑" in told
    assert any("@together" in r["knobs"] for r in pool.scenarios)  # 没人提醒也会自己试同时来几个


def test_a_lock_holds_under_a_crowd():
    bench = arranged(bench_of(ONCE, "Token.get"), {"at_once": 3})
    result = check(bench, "mine", 'count("self.fetch") == 1 and len(set(result)) == 1')
    assert result["status"] == "supported" and result["killed"]


def test_failures_and_endless_waits_inside_a_crowd_are_spelled_out(pool):
    bench = arranged(pool, {"args": {"self.size": 1}, "before": [{}], "at_once": 2})
    assert check(bench, "mine", 'result == ["抛出RuntimeError", "抛出RuntimeError"]')["status"] == "supported"
    held = '''
import asyncio


class Gate:
    def __init__(self):
        self.lock = asyncio.Lock()

    async def enter(self):
        await self.lock.acquire()
        return "in"
'''
    bench = arranged(bench_of(held, "Gate.enter"), {"at_once": 2})
    row = next(r for r in bench.scenarios if r.get("mine"))
    assert bench.outcomes[row["base"]]["r"] == ["in", "一直没等到"]


def test_crowds_need_async_code(shelf):
    with pytest.raises(BadProperty, match="不是async"):
        plan(shelf, {"args": {"key": "a", "value": "1"}, "at_once": 2})


def test_the_last_call_can_be_another_method(shelf):
    """说的是get，就真的调用get，并且拿改坏的get来检验。"""
    bench = arranged(shelf, {"before": [{"args": {"key": "a", "value": "1"}}], "call": "get", "args": {"key": "zz"}})
    result = check(bench, "mine", 'result is None and "a" in after("self.items")')
    assert result["status"] == "supported" and any(k["id"].startswith("get~") for k in result["killed"])
    row = next(r for r in bench.scenarios if r.get("mine"))
    assert describe(row)[-1].startswith("最后调用`get()`")
    assert check(bench, "True", "result is None")["matched"] == check(shelf, "True", "result is None")["matched"]  # 没说要看它，别的检查就不把它算进来


def test_what_was_left_behind_is_written_down(shelf):
    """淘汰的是谁，要看最后一次之前里面还有什么，不让读的人自己推。"""
    bench = arranged(shelf, {"args": {"key": "c", "value": "3"}, "before": [{"args": {"key": "a", "value": "1"}}, {"args": {"key": "b", "value": "2"}}]})
    row = next(r for r in bench.scenarios if r.get("mine"))
    text = sentence(outcome_view(bench.outcomes[row["base"]], names=row["names"]))
    assert "这时`self.items`是`{'a': '1', 'b': '2'}`。最后一次" in text


def test_only_the_latest_arranged_scenarios_count_as_mine(shelf):
    bench = arranged(shelf, {"args": {"key": "a", "value": "1"}})
    bench = arranged(bench, {"args": {"key": "b", "value": "2"}})
    assert check(bench, "mine", '"b" in after("self.items") and "a" not in after("self.items")')["status"] == "supported"


def test_stored_things_expire_even_when_the_script_repeats_them():
    """剧本里两次都写了读得到。中间隔得比有效期还久，第二次就该读不到。"""
    bench = bench_of(SESSION, "touch")
    seen = {"redis.get": {"user": "u1"}}
    late = arranged(bench, {"args": {"token": "t"}, "returns": seen, "before": [{"returns": seen}], "wait": 2000})
    assert check(late, "mine", "result is None")["status"] == "supported"
    soon = arranged(bench, {"args": {"token": "t"}, "returns": seen, "before": [{"returns": seen}], "wait": 1000})
    assert check(soon, "mine", 'result == "u1"')["status"] == "supported"
    row = next(r for r in late.scenarios if r.get("mine"))
    assert describe(row)[1:] == ["先调用1次，`redis.get`的返回值是`{'user': 'u1'}`", "再过2000秒", "最后调用1次"], "最后一次已经读不到了，不能还说它读得到"


@pytest.mark.parametrize(("when", "expect", "status"), [
    ('earlier.count("time") == 0', "result == (len([e for e in earlier if e.ago < arg('self.window') and e.arg('user') == arg('user')]) < limit)", "supported"),
    ("True", 'all(now - t < arg("self.window") for t in after("self.marks")[arg("user")])', "supported"),
    ("True", 'all(now - t < window for t in after("marks")[user])', "supported"),
])
def test_casual_spelling_is_understood(quota, when, expect, status):
    """漏写self、直接写参数名、把earlier当成一个对象，本意都看得出来。"""
    try:
        assert check(quota, when, expect)["status"] == status
    except BadProperty as error:
        assert "time" in str(error) and "earlier.count" in when  # 代码里读时间不算外部调用，要指出来


def test_callables_written_as_text_become_what_they_do():
    source = '''
def guard(call, state: dict):
    if state.get("open"):
        raise RuntimeError("open")
    try:
        return call()
    except TimeoutError:
        state["open"] = True
        raise
'''
    bench = bench_of(source, "guard")
    knobs = plan(bench, {"args": {"call": "<raise TimeoutError>"}, "before": [{"args": {"call": "lambda: 1"}}, {"args": {"call": "call_fn"}}]})
    assert knobs["!call"] == {"raise": "TimeoutError"} and knobs["@before"][0]["facts"] == {"call()": {"v": 1}} and knobs["@before"][1]["facts"] == {}


def test_series_claims_come_with_true_and_false_ones(quota):
    rows = propose_series(quota)
    assert {r["truth"] for r in rows} == {True, False}
    for row in rows:
        scene = next(r for r in quota.scenarios if "，".join(describe(r)) == row["when"])
        one = check(extend(quota, {"scenarios": [{**scene, "mine": True}], "outcomes": quota.outcomes, "variants": []}), "mine", row["expect"])
        assert (one["status"] == "supported") is row["truth"], row["text"]


def test_repeating_the_last_call_keeps_its_arrangement(quota):
    """times写在最外层，说的是这一次连着做几遍，安排好的失败每一遍都在。"""
    bench = arranged(quota, {"args": {"user": "u"}, "times": 5, "every": 10})
    row = next(r for r in bench.scenarios if r.get("mine"))
    assert [(s["times"], s.get("every")) for s in row["knobs"]["@before"]] == [(4, 10), (0, None)]
    assert bench.outcomes[row["base"]]["v"] == "False" and bench.outcomes[row["base"]]["w"] == 10
    fetch = bench_of("def fetch(client):\n    return client.get()\n", "fetch")
    knobs = plan(fetch, {"raises": {"client.get": "TimeoutError"}, "times": 3})
    assert knobs["@before"][0]["facts"] == {"!client.get": {"raise": "TimeoutError"}}


def test_the_clock_can_be_set():
    """代码自己读时间时，写明几点就拨到几点，并且说给看记录的人听。"""
    bench = bench_of("import time\n\n\ndef stale(made: float, life: float = 60, clock=time.time):\n    return clock() - made >= life\n", "stale")
    for now, real in ((159, "False"), (160, "True")):
        shown = arranged(bench, {"args": {"made": 100}, "returns": {"clock": now}})
        row = next(r for r in shown.scenarios if r.get("mine"))
        assert shown.outcomes[row["base"]]["v"] == real and f"`clock()`是`{now}`" in describe(row)
    knobs = plan(bench, {"args": {"made": 100}, "before": [{"args": {"now": 90}}], "returns": {"clock": 160}}) if "now" in bench.names()["inputs"] else None
    assert knobs is None


@pytest.mark.parametrize("args", [{"text": "1.999"}, ["1.999"], {"text": "'1.999'"}])
def test_text_with_methods_is_still_an_input(args):
    """代码里写着text.strip()，传进来的文字也是要跑的输入，不是外部对象。照着记录连引号一起抄的，引号不算。"""
    bench = bench_of("def cents(text: str) -> int:\n    whole, _, part = text.strip().partition('.')\n    return int(whole) * 100 + int((part + '00')[:2])\n", "cents")
    shown = arranged(bench, {"args": args})
    row = next(r for r in shown.scenarios if r.get("mine"))
    assert row["knobs"]["text"] == {"v": "1.999"} and shown.outcomes[row["base"]]["v"] == "199"
