"""替身和真东西不一样的地方，不能算成这段代码的表现：说对的人会因此被判成说错。"""

import asyncio

import pytest

from mindiff import NotAskable, build_bench
from mindiff.claims import example

run = asyncio.run


def told(source, entry):
    """每个情形的条件和结果，写成给人看的那句话。"""
    bench = run(build_bench(source, entry))
    return [("；".join(e["conditions"]), e["text"]) for e in (example(bench, i) for i in range(len(bench.scenarios)))]


def results(source, entry):
    return {text for _, text in told(source, entry)}


# ---- 退出 ----

LEAVES = '''import argparse
import sys


def main(path):
    if not path.is_file():
        sys.exit("没有这个文件")
    return path.read_text()


def load(path, reader):
    try:
        if not path:
            raise SystemExit("没有路径")
        return reader.read(path)
    except Exception:
        return None


def early(n):
    try:
        if n > 3:
            sys.exit(2)
    except:
        return "caught"
    return n


def loop(client):
    try:
        return client.fetch()
    except KeyboardInterrupt:
        return "stopped"
    except Exception:
        return "failed"


def cli(argv):
    parser = argparse.ArgumentParser()
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("jobs要大于0")
    return args.jobs


def plain(ok):
    if not ok:
        exit(1)
    return "go"
'''


@pytest.mark.parametrize(("entry", "leaving", "never"), [
    ("main", "抛出`SystemExit`", "然后抛出`SystemExit`，然后返回"),
    ("cli", "抛出`SystemExit`", "返回`0`"),
    ("plain", "抛出`SystemExit`", "抛出`NameError`"),
    ("load", "抛出`SystemExit`", "抛出`TypeError`"),
])
def test_leaving_stops_the_code(entry, leaving, never):
    texts = results(LEAVES, entry)
    assert any(leaving in t for t in texts), texts
    assert not any(never in t for t in texts), texts


def test_the_exit_is_not_followed_by_more_work():
    for one in (part for text in results(LEAVES, "main") for part in text.split("。")):
        assert "sys.exit" not in one or "read_text" not in one, one


def test_a_bare_except_does_catch_an_exit():
    texts = results(LEAVES, "early")
    assert any("返回`'caught'`" in t for t in texts) and not any("SystemExit" in t for t in texts), texts


def test_catching_ctrl_c_leaves_other_failures_alone():
    texts = results(LEAVES, "loop")
    assert any("返回`'failed'`" in t for t in texts) and not any("TypeError" in t for t in texts), texts


# ---- 造不出来的状态 ----

BREAKER = '''class OpenError(Exception):
    pass


class Breaker:
    def __init__(self, clock, wait, cap=None):
        self.clock = clock
        self.wait = wait
        self.cap = cap
        self.state = "closed"
        self.since = None

    def open(self):
        self.state = "open"
        self.since = self.clock()

    def test(self):
        if self.state == "open":
            passed = self.clock() - self.since
            wait = self.wait
            if self.cap:
                wait = min(wait, self.cap)
            if passed < wait:
                raise OpenError()
            self.state = "half-open"
        return self.state
'''


def test_a_state_the_object_never_reaches_is_not_held_against_the_code():
    """状态改成了open，时刻却还是None，真的对象不会这样。"""
    assert not any("TypeError" in t for t in results(BREAKER, "Breaker.test"))


AGENT = '''from .memory import Memory
from .tools import Registry


class Agent:
    def __init__(self, provider, tools: Registry | None = None, memory: Memory | None = None):
        self.provider = provider
        self.tools = tools or Registry()
        self.memory = memory or Memory()

    def run(self, text: str) -> str:
        self.memory.add("user", text)
        tool = self.tools.find(text)
        if tool is None:
            return "没有这个工具"
        return tool.run(text)
'''


def test_what_the_constructor_makes_up_is_there():
    texts = results(AGENT, "Agent.run")
    assert any("返回`'没有这个工具'`" in t for t in texts), texts
    assert not any("AttributeError" in t or "TypeError" in t for t in texts), texts


def test_the_condition_never_says_that_it_is_missing():
    assert not any("`self.memory`是`None`" in c or "`self.tools`是`None`" in c for c, _ in told(AGENT, "Agent.run"))


CACHE = '''class Cache:
    def __init__(self, size=2, ttl=60.0):
        if ttl <= 0:
            raise ValueError("ttl要大于0")
        self.size = size
        self.ttl = ttl

    def fresh(self, age: float) -> bool:
        return age < self.ttl
'''


def test_an_object_the_constructor_refuses_is_never_shown():
    rows = told(CACHE, "Cache.fresh")
    assert rows and not any("`self.ttl`是`0" in c or "`self.ttl`是`-" in c for c, _ in rows), rows


PARSER = '''from .tokens import Kind


def sign(token):
    if token.kind == Kind.PLUS:
        return 1
    if token.kind == Kind.MINUS:
        return -1
    raise ValueError(token)
'''


def test_two_members_of_one_enum_are_never_equal():
    rows = told(PARSER, "sign")
    assert {"返回`1`", "返回`-1`"} <= {t for _, t in rows}, rows
    for conditions, _ in rows:
        said = [c.split("是", 1)[1] for c in conditions.split("；") if c.startswith("`Kind.")]
        assert len(said) == len(set(said)), conditions


READER = '''from .tokens import Kind


class Reader:
    def __init__(self, tokens):
        self.rest = iter(tokens)
        self.now = None
        self.step()

    def step(self):
        try:
            self.now = next(self.rest)
        except StopIteration:
            self.now = None

    def value(self):
        token = self.now
        if token.kind == Kind.OPEN:
            self.step()
            return self.value()
        if token.kind == Kind.NUMBER:
            self.step()
            return token.text
        raise ValueError(token)


class Letters:
    def __init__(self, text):
        self.text = iter(text)
        self.char = next(self.text, None)

    def digits(self):
        out = ""
        while self.char is not None and self.char in "0123456789":
            out += self.char
            self.char = next(self.text, None)
        return out
'''


def test_every_member_is_tried():
    texts = results(READER, "Reader.value")
    assert any(t.startswith("返回") for t in texts) and any("ValueError" in t for t in texts), texts


def test_what_the_constructor_hands_out_one_by_one_stays_that_way():
    texts = results(READER, "Letters.digits")
    assert any("返回" in t for t in texts) and not any("TypeError" in t for t in texts), texts


def test_what_is_left_to_read_is_what_gets_said():
    """构造时已经取走了第一个，条件里写的是还剩下的。"""
    letters = told(READER, "Letters.digits")
    assert letters and all("`self.text`是`['text1'" not in c and "`self.text`是" in c for c, _ in letters), letters
    tokens = told(READER, "Reader.value")
    assert any("`self.rest`是`[token(" in c for c, _ in tokens) and not any("`self.tokens`" in c for c, _ in tokens), tokens


def test_moving_on_to_another_object_is_a_change():
    """self.now换成了下一个，两个都是外部对象，也算变了。"""
    moved = [(c, t) for c, t in told(READER, "Reader.value") if "`self.now.kind`是`'NUMBER'`" in c and "用同样" not in c]
    assert moved and not any("`self.now`没有变化" in t or "`self.now`还是" in t for _, t in moved), moved


CLOSED = '''class Link:
    def __init__(self, dial):
        self.line = dial()

    def close(self):
        self.line = None

    def send(self, text):
        if self.line is None:
            return "已经断开"
        return self.line.send(text)
'''


def test_a_state_reached_later_is_still_looked_at():
    """构造时有，后来才变成None的，照样要问。"""
    assert any("已经断开" in t for t in results(CLOSED, "Link.send"))


SWITCH = '''class Worker:
    def __init__(self, job):
        self.job = job
        self.stopped = True

    def step(self):
        if self.stopped:
            return "停着"
        return self.job()
'''


def test_a_switch_kept_by_the_object_is_seen_both_ways():
    texts = results(SWITCH, "Worker.step")
    assert any("停着" in t for t in texts) and any("self.job" in t for t in texts), texts


# ---- 替身给得太多或者太少 ----

GATE = '''import asyncio


class Pool:
    def __init__(self, size=3):
        self.size = size
        self.slots = None
        self.home = None

    def gate(self):
        loop = asyncio.get_running_loop()
        if self.slots is None or self.home is not loop:
            self.slots = asyncio.Semaphore(self.size)
            self.home = loop
        return self.slots
'''


def test_a_plain_function_that_needs_the_loop_gets_one():
    texts = results(GATE, "Pool.gate")
    assert any("Semaphore(3)" in t for t in texts) and not any("RuntimeError" in t for t in texts), texts


TREE = '''from .syntax import read, Pair


def value(text):
    def walk(node):
        if isinstance(node, Pair):
            return walk(node.left) + walk(node.right)
        return node.value
    return walk(read(text))
'''


def test_a_stand_in_that_never_runs_out_is_not_an_endless_loop():
    assert not any("停不下来" in t for t in results(TREE, "value"))


GUARD = '''import asyncio
from .limits import limit


def guarded(func):
    async def later(*args):
        async with limit():
            return await func(*args)

    def now(*args):
        with limit():
            return func(*args)

    if asyncio.iscoroutinefunction(func):
        return later
    return now
'''


def test_a_plain_wrapper_calls_the_function_before_it_leaves():
    """同一个func，一处要await，一处直接用。直接用的那处，离开with之前就已经调用了。"""
    texts = [t for t in results(GUARD, "guarded") if "离开" in t and "func" in t and "失败" not in t]
    assert texts
    for text in texts:
        assert text.index("func") < text.index("离开"), text


COUNT = '''import tiktoken

ENCODER = tiktoken.get_encoding("p50k_base")


def tokens(text):
    if isinstance(text, str):
        return len(ENCODER.encode(text))
    return sum(len(ENCODER.encode(t)) for t in text)
'''


def test_a_module_level_object_keeps_its_own_methods():
    texts = results(COUNT, "tokens")
    assert any("ENCODER.encode" in t for t in texts) and not any("LookupError" in t for t in texts), texts


JOIN = '''def urljoin(*args):
    return "/".join(a.strip("/") for a in args if a)


def passed_on(func, *args):
    return func(*args)
'''


def test_extra_arguments_are_supplied_and_said():
    rows = told(JOIN, "urljoin")
    assert any("`args`是" in c and "/" in t for c, t in rows), rows


def test_extra_arguments_that_are_only_passed_on_are_left_out():
    assert not any("`args`是" in c for c, _ in told(JOIN, "passed_on"))


VISITOR = '''class Interpreter:
    def visit(self, node):
        name = f"visit_{type(node).__name__}"
        return getattr(self, name)(node)
'''


def test_the_name_of_a_kind_reads_well():
    try:
        rows = told(VISITOR, "Interpreter.visit")
    except NotAskable:
        return
    assert not any(")" in part for c, t in rows for part in (c + t).split("`")[1::2] if part.startswith("self.visit_")), rows


ARGV = '''import sys


def main(run):
    if len(sys.argv) > 1:
        return run(sys.argv[1])
    return "用法"
'''


def test_the_command_line_is_part_of_the_condition():
    rows = told(ARGV, "main")
    usage = [c for c, t in rows if "用法" in t]
    assert usage and all("argv" in c for c in usage), rows


PATHS = '''import os


def place(root, name):
    return os.path.join(root, name)
'''


def test_joining_a_path_is_not_joining_letters():
    texts = results(PATHS, "place")
    assert any("调用`os.path.join`" in t for t in texts) and not any("返回`'" in t for t in texts), texts


LINES = '''def lengths(path):
    with open(path) as f:
        return [len(line) for line in f]
'''


def test_an_opened_file_can_be_read_line_by_line():
    texts = results(LINES, "lengths")
    assert any("返回`[" in t for t in texts) and not any("TypeError" in t for t in texts), texts
