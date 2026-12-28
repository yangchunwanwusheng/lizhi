"""别人贴来的小仓库里常见的写法：对外的函数只是一层壳，装饰器和装饰器工厂，要接住哪种异常由参数说了算。"""

import asyncio
import io
import json
import sys
import time
from itertools import count

import pytest

from mindiff import NotAskable, build_bench, build_deck, list_functions, runner
from mindiff.analysis import cut, failures_for, hints_for
from mindiff.claims import example
from mindiff.variants import build_variants

run = asyncio.run

SHELL = '''import time
from functools import partial


def __retry(f, tries=-1, delay=0):
    while tries:
        try:
            return f()
        except Exception:
            tries -= 1
            if not tries:
                raise
            time.sleep(delay)


def untouched(rows):
    return [r for r in rows if r]


def retry_call(f, args=None, tries=2, delay=1):
    """失败了再来。"""
    return __retry(partial(f, *(args or [])), tries, delay)
'''

FACTORY = '''import functools
import time


def retry(errors, tries=3, delay=1):
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            for n in range(tries):
                try:
                    return fn(*args, **kwargs)
                except errors:
                    if n == tries - 1:
                        raise
                    time.sleep(delay)
        return inner
    return wrap
'''

ONCE = '''def once(fn):
    seen = {}

    def inner(key):
        if key not in seen:
            seen[key] = fn(key)
        return seen[key]

    return inner
'''


def told(bench):
    return [(x["conditions"], x["text"]) for x in (example(bench, i) for i in range(len(bench.scenarios)))]


def test_a_shell_is_asked_about_what_it_hands_the_work_to():
    deck = run(build_deck(SHELL, "retry_call"))
    assert deck.entry == "retry_call" and deck.inner == "__retry"
    first = SHELL.splitlines().index("def __retry(f, tries=-1, delay=0):") + 1
    assert deck.origin_line == first
    assert deck.body() == "\n".join(SHELL.splitlines()[first - 1:]), "两段连同中间的一起给人看，行号对得上原文件"
    lines = {SHELL.splitlines()[deck.origin_line + v["line"] - 2].strip() for v in deck.variants}
    assert lines & {"if not tries:", "except Exception:", "time.sleep(delay)", "raise"}


def test_the_shell_is_what_really_runs():
    """壳给的默认值和里面那个不一样时，以壳为准。只拿里面的去跑，会把说对的人判成说错。"""
    bench = run(build_bench(SHELL, "retry_call"))
    always = {"!f": {"raise": "TimeoutError"}}
    row = next(s for s in bench.scenarios if s["knobs"] == always)
    seen = bench.outcomes[row["base"]]
    assert seen["o"] == "raise" and [e[0] for e in seen["e"]] == ["call", "sleep", "call"]


def test_a_module_level_double_underscore_name_is_listed():
    names = {f["name"]: f for f in list_functions(SHELL)}
    assert "__retry" in names and names["retry_call"]["inner"] == "__retry" and names["__retry"]["inner"] == ""
    hidden = "class A:\n    def __go(self, n):\n        return 1 if n > 2 and n < 9 else 0\n    def __len__(self):\n        return 1 if self.n > 2 and self.n < 9 else 0\n"
    with pytest.raises(NotAskable):
        cut(hidden, "A.missing.gone")
    assert list_functions(hidden) == []


@pytest.mark.parametrize("between", ["\n" * 200, "def risky(x):\n    return eval(x)\n\n\n"])
def test_a_shell_too_far_from_its_work_is_left_alone(between):
    """离得太远，或者中间夹着不许执行的代码，就照旧只看它自己。"""
    head, tail = SHELL.split("def untouched")[0], "def retry_call" + SHELL.split("def retry_call")[1]
    piece = cut(head + between + tail, "retry_call")
    assert piece.inner == "" and piece.function_text.startswith("def retry_call") and "eval" not in piece.text


def test_a_function_that_decides_things_itself_is_not_a_shell():
    source = "def pick(rows, n):\n    out = []\n    for r in rows:\n        if r > n:\n            out.append(deep(r))\n    return out\n\n\ndef deep(r):\n    if r > 3:\n        return 1 if r > 5 else 2\n    return 0 if r else 4\n"
    assert cut(source, "pick").inner == ""


def test_a_decorated_stand_in_is_called():
    bench = run(build_bench(FACTORY, "retry"))
    rows = told(bench)
    assert all(any("用`retry`装饰`fn`" in c for c in when) for when, _ in rows)
    worst = next(text for when, text in rows if "`fn`每次都抛出`TimeoutError`" in when and len(when) == 3)
    assert worst.count("等待1秒") >= 1 and "抛出`TimeoutError`" in worst
    slips = next(text for when, text in rows if "`fn`每次都抛出`ConnectionError`" in when and len(when) == 3)
    assert "等待" not in slips, "不在要接的那几种里，直接抛出去"
    assert run(build_deck(FACTORY, "retry")).variants


def test_the_exception_to_catch_is_a_real_one():
    piece = cut(FACTORY, "retry")
    assert hints_for(piece)["errors"] == {"error": "TimeoutError"} and failures_for(piece) == ["TimeoutError", "ConnectionError"]
    usual = FACTORY.replace("errors, tries=3", "tries=3, errors=(ValueError, KeyError)")
    assert "errors" not in hints_for(cut(usual, "retry")) and "ValueError" in failures_for(cut(usual, "retry"))
    stored = "class Breaker:\n    def __init__(self, expected):\n        self._expected = expected\n\n    def call(self, fn):\n        try:\n            return fn()\n        except self._expected:\n            return None\n"
    assert hints_for(cut(stored, "Breaker.call"))["self.expected"] == {"error": "TimeoutError"}


def test_what_a_decorator_remembers_lasts_between_calls():
    bench = run(build_bench(ONCE, "once"))
    twice = [bench.outcomes[s["base"]] for s in bench.scenarios if s["knobs"] == {"@repeat": 2}]
    assert twice and all(len(o["e"]) == 1 and o["again"]["e"] == [] for o in twice), "同一个键第二次不再调用fn"


def test_an_async_decorator_is_awaited():
    source = FACTORY.replace("        def inner", "        async def inner").replace("return fn(", "return await fn(").replace("time.sleep", "await asyncio.sleep").replace("import time", "import asyncio")
    bench = run(build_bench(source, "retry"))
    assert any("等待1秒" in text for _, text in told(bench))


def test_a_closure_that_wraps_nothing_is_called_too():
    source = "def counter(limit=2):\n    n = 0\n\n    def step():\n        nonlocal n\n        n += 1\n        return n > limit\n\n    return step\n"
    bench = run(build_bench(source, "counter"))
    assert any("再调用它返回的`step`" in c for when, _ in told(bench) for c in when)
    assert {bench.outcomes[s["base"]]["v"] for s in bench.scenarios} == {"True", "False"}


def test_a_list_built_with_an_inner_helper_is_not_a_decorator():
    source = "def order(rows, desc=False):\n    def rank(r):\n        return -r if desc else r\n    return sorted(rows, key=rank)\n"
    bench = run(build_bench(source, "order"))
    assert not any("装饰" in c or "再调用它返回的" in c for when, _ in told(bench) for c in when)


def test_a_connection_made_from_a_path_is_not_text():
    source = "import sqlite3\n\n\nclass Store:\n    def __init__(self, db: str):\n        self.db = sqlite3.connect(db)\n\n    def add(self, row):\n        with self.db:\n            self.db.execute('INSERT', [row])\n            self.db.commit()\n"
    assert "self.db" not in hints_for(cut(source, "Store.add")) or hints_for(cut(source, "Store.add"))["self.db"] == "service"
    assert run(build_deck(source, "Store.add")).variants


def test_an_imported_helper_named_text_is_not_a_string():
    source = "from app import text\n\n\ndef show(value, out):\n    out.write(text.upper(value))\n"
    bench = run(build_bench(source, "show"))
    assert any("调用`text.upper`" in text for _, text in told(bench))


def test_letter_case_is_asked_only_when_nothing_else_is():
    flat = "import re\n\nMARK = re.compile('_(.)')\n\n\ndef camel(text):\n    return MARK.sub(lambda m: m.group(1).upper(), text)\n"
    assert {v["family"] for v in run(build_deck(flat, "camel")).variants} == {"tidy"}
    busy = "def slug(name):\n    if len(name) > 5:\n        return name.lower()\n    return name\n"
    assert "tidy" not in {v.family for v in build_variants(cut(busy, "slug"))}


def ask(source, entry):
    piece = cut(source, entry)
    return {"source": piece.text, "entry": entry, "hints": hints_for(piece), "handled": failures_for(piece), "keep_all": True, "values": True,
            "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in build_variants(piece)]}


def probe(monkeypatch, task):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(task)))
    limit = sys.getrecursionlimit()
    try:
        return runner.main()
    finally:
        sys.setrecursionlimit(limit)


def test_cpu_speed_does_not_change_the_deck(monkeypatch):
    task = {**ask(FACTORY, "retry"), "keep_all": False}
    usual = probe(monkeypatch, task)
    monkeypatch.setattr(time, "process_time", count(step=0.5).__next__)
    slow = probe(monkeypatch, task)
    assert usual["scenarios"] and slow["scenarios"] == usual["scenarios"]
    assert slow["outcomes"] == usual["outcomes"]


def test_a_record_too_big_to_hand_back_is_cut_short(monkeypatch):
    whole = probe(monkeypatch, ask(FACTORY, "retry"))
    size = len(json.dumps(whole["outcomes"], ensure_ascii=False).encode())
    monkeypatch.setattr(runner, "ROOM", size // 3)
    part = probe(monkeypatch, ask(FACTORY, "retry"))
    assert part["ok"] and part["truncated"] and 0 < len(part["scenarios"]) < len(whole["scenarios"])


def test_repeated_outcomes_still_need_room_for_the_scenarios(monkeypatch):
    """每次只交回1和2，场景里却要写出每次不同的参数。按完整的UTF-8字节数算，最后一个场景也不能超。"""
    task = {
        "source": "def read(value):\n    return 1\n", "entry": "read",
        "variants": [{"id": "other", "source": "def read(value):\n    return 2\n"}],
        "scenarios": [{"value": {"v": str(i) + "中" * 80}} for i in range(12)],
    }
    whole = probe(monkeypatch, task)
    monkeypatch.setattr(runner, "ROOM", 3000)
    part = probe(monkeypatch, task)
    assert len(json.dumps(part, ensure_ascii=False, separators=(",", ":")).encode()) <= runner.ROOM
    assert part["ok"] and part["truncated"] and 0 < len(part["scenarios"]) < len(whole["scenarios"])
    assert part["scenarios"] == whole["scenarios"][:len(part["scenarios"])]
    assert part["outcomes"] == whole["outcomes"] and len(part["outcomes"]) == 2


def test_an_oversized_last_scenario_does_not_leave_its_result_behind(monkeypatch):
    task = {
        "source": "def read(value):\n    return value\n", "entry": "read",
        "variants": [{"id": "other", "source": "def read(value):\n    return 2\n"}],
        "scenarios": [{"value": {"v": 1}}, {"value": {"v": "中" * 600}}],
    }
    monkeypatch.setattr(runner, "ROOM", 1000)
    part = probe(monkeypatch, task)
    assert part["truncated"] and len(part["scenarios"]) == 1 and len(part["outcomes"]) == 2
    row = part["scenarios"][0]
    assert part["outcomes"][row["base"]]["v"] == "1"
    assert part["outcomes"][row["cells"]["other"]]["v"] == "2"
    alone = probe(monkeypatch, {**task, "scenarios": task["scenarios"][1:]})
    assert not alone["ok"] and alone["truncated"]


def test_one_scenario_that_breaks_the_engine_does_not_spoil_the_rest(monkeypatch):
    whole, real, turn = probe(monkeypatch, ask(ONCE, "once")), runner.play, []

    def shaky(*args, **kwargs):
        if kwargs.get("before") is None and not turn:
            turn.append(1)
            raise KeyError("执行器自己的问题")
        return real(*args, **kwargs)

    monkeypatch.setattr(runner, "play", shaky)
    part = probe(monkeypatch, ask(ONCE, "once"))
    assert part["ok"] and part["scenarios"] and part["unsupported"] == whole["unsupported"] + 1


@pytest.mark.parametrize("source", [
    "def make(n):\n    def a(x):\n        return x\n\n    def b(x):\n        return x + 1\n\n    return (a, b)\n",
    "def make(n):\n    class A:\n        pass\n\n    if n > 2:\n        return A\n    return None\n",
    "from functools import partial\n\n\ndef make(f, n):\n    if n > 2:\n        return partial(f, n)\n    return None\n",
    "class A:\n    def go(self):\n        return 1\n\n\ndef make(n):\n    if n > 2:\n        return A().go\n    return None\n",
    "async def go(n):\n    return n\n\n\ndef make(n):\n    if n > 2:\n        return [go(n)]\n    return None\n",
])
def test_a_function_or_class_handed_back_settles_nothing(source):
    """有一种情形交回的看不出行为，就整个不核对：只看剩下的情形，“总是返回None”会被说成对的。"""
    with pytest.raises(NotAskable) as refused:
        run(build_bench(source, "make"))
    assert refused.value.key == "opaque" and "函数、类或生成器" in str(refused.value)


def test_a_version_that_hands_back_a_function_is_not_an_option():
    source = "def make(n, fn):\n    if n > 2:\n        fn(n)\n    return n\n"
    bench = run(build_bench(source, "make"))
    assert all("blank" not in o for o in bench.outcomes)
    assert runner.opaque(len) and runner.opaque([len, int]) and runner.opaque({"a": int}) and not runner.opaque([len, 1]) and not runner.opaque([]) and not runner.opaque("len")


def test_a_decorator_that_hands_the_function_straight_back_is_still_called():
    source = FACTORY.replace("    def wrap(fn):\n", "    def wrap(fn):\n        if tries < 2:\n            return fn\n")
    rows = told(run(build_bench(source, "retry")))
    assert not any("返回`fn`" in text for _, text in rows)
    assert any("`tries`是`1`" in when and text.startswith("调用`fn`，然后") for when, text in rows)
