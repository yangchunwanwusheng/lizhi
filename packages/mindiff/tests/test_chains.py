"""一连串调用：前一次留下什么，后一次看得到。缓存淘汰、限流、熔断、去重这些说法要看前后几次才分得出对错。"""

import asyncio
from pathlib import Path

import pytest

import mindiff
from mindiff import BadProperty, build_bench, check
from mindiff.claims import example, extend, perform, plan, propose, story
from mindiff.render import describe, outcome_view, sentence

CORPUS = Path(mindiff.__file__).parent / "corpus"
LOGIN = '''
def login(user: str, password: str, redis, users):
    """连续输错五次锁十分钟。"""
    if redis.exists(f"lock:{user}"):
        raise PermissionError("locked")
    if users.verify(user, password):
        redis.delete(f"fail:{user}")
        return True
    if redis.incr(f"fail:{user}") >= 5:
        redis.setex(f"lock:{user}", 600, "1")
        redis.delete(f"fail:{user}")
    return False
'''
DEDUPE = '''
def handle(msg: dict, redis, handler) -> str:
    key = f"msg:{msg['id']}"
    if not redis.set(key, "1", nx=True, ex=300):
        return "duplicate"
    try:
        handler.process(msg)
    except Exception:
        redis.delete(key)
        raise
    return "done"
'''
WINDOW = '''
import time
from collections import defaultdict, deque


class Window:
    def __init__(self, limit=5, window=60):
        self.limit = limit
        self.window = window
        self.hits = defaultdict(deque)

    def allow(self, user_id: str) -> bool:
        now = time.time()
        q = self.hits[user_id]
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True

    def reset(self, user_id: str):
        self.hits.pop(user_id, None)
'''
LRU = '''
from collections import OrderedDict


class LRU:
    def __init__(self, capacity=2):
        self.capacity = capacity
        self.items = OrderedDict()

    def get(self, key: str, load):
        if key in self.items:
            self.items.move_to_end(key)
            return self.items[key]
        value = load(key)
        self.items[key] = value
        if len(self.items) > self.capacity:
            self.items.popitem(last=False)
        return value
'''
ABAC = [{"args": {"name": n}} for n in "abac"]


def bench_of(source, entry):
    return asyncio.run(build_bench(source, entry))


@pytest.fixture(scope="module")
def benches():
    return {n: bench_of((CORPUS / f"{n}.py").read_text(encoding="utf-8"), n) for n in ("get_model", "allow_request", "guarded_call")}


@pytest.mark.parametrize(("name", "when", "expect", "status"), [
    ("get_model", 'len(earlier) == 1 and not earlier[0].raised and earlier[0].arg("name") == arg("name")', 'count("loader.load") == 0', "supported"),
    ("get_model", 'len(earlier) == 1 and earlier[0].raised and earlier[0].arg("name") == arg("name")', 'count("loader.load") == 0', "refuted"),
    ("allow_request", 'len(earlier) >= arg("limit") and all(e.arg("key") == arg("key") for e in earlier) and waited < arg("window")', "result == False", "supported"),
    ("allow_request", "waited > 0", 'total("store.expire") == len(earlier) + 1', "refuted"),
    ("allow_request", 'earlier and earlier[-1].arg("key") != arg("key")', "result == True", "supported"),
    ("allow_request", 'waited >= arg("window")', "result == True", "supported"),
    ("guarded_call", "len(earlier) >= 3 and all(e.raised for e in earlier[-3:]) and waited < 30", 'count("service.call") == 0 and raised != ""', "supported"),
    ("guarded_call", 'sum(e.raised != "" for e in earlier) >= 3 and waited < 30', 'count("service.call") == 0', "refuted"),
], ids=["第二次来不再加载", "上次没加载成就要再加载", "超限就不放行", "窗口会顺延", "分开计数", "过了窗口重新数", "连续失败才熔断", "累计失败就熔断"])
def test_claims_about_a_series_of_calls(benches, name, when, expect, status):
    assert check(benches[name], when, expect)["status"] == status


def test_eviction_order_needs_a_designed_series(benches):
    """先进先出和最近最少使用，只有命中旧的之后再淘汰才分得开。改成哪样才对也要说得出来。"""
    bench = benches["get_model"]
    bench = extend(bench, asyncio.run(perform(bench, [plan(bench, {"args": {"name": "a"}, "before": ABAC})])))
    when = '[e.arg("name") for e in earlier] == ["a", "b", "a", "c"] and arg("name") == "a"'
    assert check(bench, when, 'count("loader.load") == 0')["status"] == "refuted"
    oldest = check(bench, when, 'count("loader.load") == 1')
    assert oldest["status"] == "supported" and any(k["family"] == "evict" for k in oldest["killed"])


def test_series_are_found_without_being_asked():
    """第五次输错之后，用对的密码也进不去；差一秒仍锁着，满了时间才放行。"""
    bench = bench_of(LOGIN, "login")
    told = {"；".join(describe(r, "zh")): bench.outcomes[r["base"]] for r in bench.scenarios if "@before" in r["knobs"]}
    five = {k: o for k, o in told.items() if "先连续调用5次，`users.verify`的返回值是`False`" in k and "再调用" not in k and "`user`是`'b'`" not in k}
    ends = {("599秒" in k, "600秒" in k): o["v"] for k, o in five.items()}
    assert ends == {(False, False): "PermissionError", (True, False): "PermissionError", (False, True): "True"}


def test_a_failed_message_can_be_retried():
    bench = bench_of(DEDUPE, "handle")
    assert check(bench, 'len(earlier) == 1 and earlier[0].fails("handler.process") and earlier[0].arg("msg[\'id\']") == arg("msg[\'id\']")', 'result == "done"')["status"] == "supported"
    assert check(bench, 'len(earlier) == 1 and not earlier[0].raised and waited == 0 and earlier[0].arg("msg[\'id\']") == arg("msg[\'id\']")', 'result == "done"')["status"] == "refuted"


def test_state_kept_inside_an_object():
    bench = bench_of(WINDOW, "Window.allow")
    recent = 'sum(e.result == True and e.ago < 60 and e.arg("user_id") == arg("user_id") for e in earlier)'
    assert check(bench, f'{recent} >= arg("self.limit") and not methods', "result == False")["status"] == "supported"
    assert check(bench, f'{recent} < arg("self.limit")', "result == True")["status"] == "supported"
    found = asyncio.run(perform(bench, [plan(bench, {"args": {"user_id": "a", "self.limit": 2}, "before": [{"times": 2}, {"call": "reset", "args": {"user_id": "a"}}]})]))
    bench = extend(bench, found)
    assert check(bench, '"reset" in methods', "result == True")["status"] in {"supported", "insensitive"}
    row = bench.scenarios[-1]
    assert describe(row, "zh")[-3:] == ["先连续调用2次", "再调用`reset()`", "最后调用1次"]


def test_misconception_works_both_ways():
    bench = bench_of(LRU, "LRU.get")
    beliefs = {v["belief"] for v in bench.variants if v["family"] == "evict"}
    assert beliefs == {"只看放进去的先后，用过也不往后排", "腾位置时先去掉最新放进去的"}


def test_series_read_like_plain_words(benches):
    bench = benches["guarded_call"]
    row = next(r for r in bench.scenarios if [s.get("times") for s in r["knobs"].get("@before", ())] == [3, 0])
    assert describe(row, "zh")[-3:] == ["先连续调用3次，`service.call`每次都抛出`ConnectionError`", "再过30秒", "最后调用1次"]
    assert describe(row, "en")[-3:] == ["first call it 3 times in a row, every call to `service.call` raises `ConnectionError`", "then wait 30s", "finally call it once more"]
    text = sentence(outcome_view(bench.outcomes[row["base"]], "zh", names=row["names"]), "zh")
    assert text.startswith("前3次都调用`service.call`，然后抛出`ConnectionError`，这时`state`是`{'failures': 3, 'opened_at': 1000}`。最后一次调用`service.call`") and "clock.now" not in text


def test_two_equal_waits_are_both_told(benches):
    """漏说一次等待，看的人会以为冷却时间还没到，把对的说成错的。"""
    bench = benches["guarded_call"]
    row = extend(bench, asyncio.run(perform(bench, [plan(bench, {"before": [{"times": 3}, {"times": 1, "wait": 30}], "wait": 30})]))).scenarios[-1]
    assert describe(row, "zh")[-5:] == ["先连续调用3次", "再过30秒", "再调用1次", "再过30秒", "最后调用1次"]


@pytest.mark.parametrize("wish", [
    {"before": [{"times": 200}]}, {"before": [{"call": "nope"}]}, {"before": ["a"]}, {"before": [{"args": {"nobody": 1}}]}, {"before": [{"args": {"name": str(i)}} for i in range(13)]},
])
def test_series_have_limits(benches, wish):
    with pytest.raises(BadProperty):
        plan(benches["get_model"], wish)


@pytest.mark.parametrize("text", ["earlier[0].__class__", "earlier[0]._row", "earlier.append(1)", "repeated and len(earlier) == 1", 'earlier[0].count("nobody.here") == 1'])
def test_series_stay_inside_the_small_language(benches, text):
    with pytest.raises(BadProperty):
        check(benches["get_model"], "True", text)


def test_records_say_what_was_sent(benches):
    bench = benches["get_model"]
    assert any("`loader.load('" in story(example(bench, i)) for i in range(len(bench.scenarios)))


def test_the_scripted_answer_of_the_last_call_is_told(benches):
    """最后一次由剧本写死的返回值也是布置，漏说会让看的人以为代码算错了。计数由存储自己累加，写死了前后对不上，所以不收。"""
    bench = benches["allow_request"]
    asked = {"args": {"key": "a", "limit": 3, "window": 60}, "returns": {"store.incr": 1}, "before": [{"returns": {"store.incr": 1}}, {"returns": {"store.incr": 2}}]}
    knobs = plan(bench, asked)
    assert not any("store.incr" in p for p in (*knobs, *(k for s in knobs["@before"] for k in s["facts"])))
    assert [s["times"] for s in knobs["@before"]] == [2], "一模一样的两步读成连续调用2次"
    found = asyncio.run(perform(bench, [knobs]))
    assert describe(found["scenarios"][-1], "zh")[-2:] == ["先连续调用2次", "最后调用1次"]
    login = bench_of(LOGIN, "login")
    knobs = plan(login, {"args": {"user": "a", "password": "p"}, "returns": {"redis.exists": 1}, "before": [{"returns": {"users.verify": False}}]})
    row = asyncio.run(perform(login, [knobs]))["scenarios"][-1]
    assert describe(row, "zh")[-1] == "最后调用1次，`redis.exists`返回`1`"


@pytest.mark.parametrize("wish", [
    {"args": {"name": "a", "before": ABAC}}, {"name": "a", "before": [{"name": n} for n in "abac"]}, {"args": {"name": "a", "loader": "loader"}, "before": ABAC},
])
def test_fields_put_in_the_wrong_place_are_moved(benches, wish):
    bench = benches["get_model"]
    assert plan(bench, wish) == plan(bench, {"args": {"name": "a"}, "before": ABAC})


def test_quiz_statements_stay_about_one_call(benches):
    rows = propose(benches["get_model"])
    assert rows and not any("earlier" in r["when"] + r["expect"] for r in rows)
