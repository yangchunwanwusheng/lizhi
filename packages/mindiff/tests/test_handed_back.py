"""写检查的一方给外部调用填的结果。代码要拿它取属性、调方法时，随手填的文字和数不能用，要由引擎自己摆对象；代码当文字、当数用的，照填的来。"""

import asyncio

import pytest

from mindiff.claims import _handled, build_bench, extend, perform, plan
from mindiff.witness import told

INVOICES = '''
import requests

def invoices(page=None):
    params = {}
    if page is not None:
        params["page"] = page
    response = requests.get("/invoices", params=params)
    response.raise_for_status()
    return response.json()
'''
EXPORT = '''
import subprocess

def export(name, timeout):
    process = subprocess.Popen(["grok", name], text=True)
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        return None
    if process.returncode != 0:
        return None
    return out.strip()
'''
TEXTS = '''
def label(store, clock, key):
    name = store.get(key)
    left = clock.left(key)
    if left > 3:
        return name.strip().upper()
    return name.upper()
'''
EITHER = '''
def body(client, key):
    reply = client.fetch(key)
    if isinstance(reply, str):
        return reply
    return reply.json()
'''
BRANCH = '''
def body(client, key, raw):
    reply = client.fetch(key)
    if raw:
        return reply.strip()
    return reply.json()
'''
REUSED = '''
def body(client, cache, key):
    reply = cache.read(key)
    if reply:
        return reply
    reply = client.fetch(key)
    return reply.json()
'''

SOURCE_AGAIN = '''
def load(client, key):
    try:
        return client.get(key)
    except TimeoutError:
        return client.get(key)
'''


def ran(source, entry, *wishes):
    bench = asyncio.run(build_bench(source, entry))
    done = asyncio.run(perform(bench, [plan(bench, w) for w in wishes]))
    whole = extend(bench, done)
    return [told(whole, i) for i in range(len(bench.scenarios), len(whole.scenarios))], done["why"]


@pytest.mark.parametrize("filled", ["response", 200, "<Response [200]>", "response(json=json)"])
def test_a_made_up_word_does_not_stand_in_for_an_object(filled):
    """代码接着要调response.json()，填一段文字、一个数都只会让这组作废。"""
    rows, why = ran(INVOICES, "invoices", {"args": {"page": 0}, "returns": {"requests.get": filled}})
    assert len(rows) == 1 and not why
    assert "params={'page': 0}" in rows[0] and "AttributeError" not in rows[0]


def test_filling_the_second_call_is_the_same():
    assert knobs(INVOICES, "invoices", {"requests.get#1": "response", "requests.get#2": "response"}) == {}


def test_steps_before_the_last_one_are_settled_too():
    rows, why = ran(INVOICES, "invoices", {"args": {"page": 0}, "before": [{"returns": {"requests.get": "response"}}]})
    assert len(rows) == 1 and not why


@pytest.mark.parametrize("filled,seen", [("popen(returncode=1)", "返回`None`"), ("popen(returncode=0, pid=pid)", "返回`'answer'`"), ("Popen(returncode=-9, stdout=b'')", "返回`None`")])
def test_an_object_written_out_with_its_fields_is_read(filled, seen):
    rows, why = ran(EXPORT, "export", {"args": {"name": "a", "timeout": 2}, "returns": {"subprocess.Popen": filled, "subprocess.Popen().communicate": ["answer", ""]}})
    assert len(rows) == 1 and not why and seen in rows[0]


def knobs(source, entry, returns):
    return plan(asyncio.run(build_bench(source, entry)), {"args": {}, "returns": returns})


@pytest.mark.parametrize("filled", ["popen(returncode=code)", "popen(returncode='returncode1')", "popen(1)", "popen(", "popen(**kept)", "popen"])
def test_what_cannot_be_read_for_sure_counts_as_unsaid(filled):
    assert knobs(EXPORT, "export", {"subprocess.Popen": filled}) == {}


def test_a_field_that_is_called_says_what_the_call_gives_back():
    assert knobs(INVOICES, "invoices", {"requests.get": "response(json={'id': 1})"}) == knobs(INVOICES, "invoices", {"requests.get().json": {"id": 1}})


def test_an_exception_name_is_a_failure_not_an_object():
    """填的是异常名，丢掉的话就成了“一切正常”，和它的本意正相反。"""
    assert knobs(INVOICES, "invoices", {"requests.get": "RuntimeError"}) == {"!requests.get": {"raise": "RuntimeError"}}
    assert knobs(INVOICES, "invoices", {"requests.get": "response after RuntimeError"}) == {}


def test_text_and_numbers_the_code_uses_as_such_are_kept():
    rows, why = ran(TEXTS, "label", {"args": {"key": "k"}, "returns": {"store.get": " bob ", "clock.left": 5}})
    assert len(rows) == 1 and not why and "返回`'BOB'`" in rows[0]


@pytest.mark.parametrize("source,entry,name", [(EITHER, "body", "client.fetch"), (BRANCH, "body", "client.fetch"), (REUSED, "body", "cache.read")])
def test_text_is_kept_where_the_code_can_take_it(source, entry, name):
    """先看类型再用、有的分支当文字用、同一个变量名装过别的东西：说不准就照填的来。"""
    assert knobs(source, entry, {name: "hello"}) == {f"{name}()": {"v": "hello"}}


@pytest.mark.parametrize("filled,left", [("hang", {"!subprocess.Popen().communicate": {"hang": 1}}), ("communicate_result", {}), (["a", ""], {"subprocess.Popen().communicate()": {"v": ["a", ""]}})])
def test_what_is_taken_apart_into_two_is_not_a_piece_of_text(filled, left):
    """out, err = process.communicate()，填一段文字只会拆出错，那不是代码的表现。"""
    assert knobs(EXPORT, "export", {"subprocess.Popen().communicate": filled}) == left


def test_what_is_looked_up_by_name_is_not_a_piece_of_text():
    source = "def first(client):\n    data = client.fetch().json()\n    return data['items'][0]\n"
    assert knobs(source, "first", {"client.fetch().json": "data"}) == {}
    assert knobs(source, "first", {"client.fetch().json": {"items": [1]}}) == {"client.fetch().json()": {"v": {"items": [1]}}}


def test_only_the_first_call_fails_when_the_second_is_told():
    """说了第1次失败、第2次给回什么，不能让第2次也失败。没说第2次怎样的，照旧每次都失败。"""
    twice = SOURCE_AGAIN
    rows, why = ran(twice, "load", {"args": {"key": "k"}, "returns": {"client.get#2": "ok"}, "raises": {"client.get#1": "TimeoutError"}})
    assert len(rows) == 1 and not why and "返回`'ok'`" in rows[0]
    assert plan(asyncio.run(build_bench(twice, "load")), {"raises": {"client.get#1": "TimeoutError"}}) == {"!client.get": {"raise": "TimeoutError"}}


def test_a_dict_passed_in_stays_a_dict():
    source = "def owner(data):\n    user = data.get('user')\n    return user.name\n"
    assert plan(asyncio.run(build_bench(source, "owner")), {"args": {"data": {"user": None}}}) == {"data": {"v": {"user": None}}}


@pytest.mark.parametrize("body,used", [
    ("reply = client.get()\n    reply.json()", {"client.get": {"json"}}), ("with client.open() as f:\n        f.lines()", {"client.open": {"lines"}}),
    ("for c in items:\n        c.get().json()", {}), ("client = client or make()\n    client.get().json()", {}), ("a = client.get()\n    a = other.get()\n    a.json()", {}),
])
def test_where_a_result_goes_is_read_from_the_code(body, used):
    assert {k: set(v) for k, v in _handled(f"def f(client, other, items):\n    {body}\n")[0].items()} == used


def test_nothing_given_back_is_still_nothing():
    """None是有意安排的“查不到”，不是随手填的。"""
    assert knobs(INVOICES, "invoices", {"requests.get": None}) == {"requests.get()": {"v": None}}
