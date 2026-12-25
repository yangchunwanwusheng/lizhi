"""替身和真东西不一样的地方，不能算成这段代码的表现：说对的人会因此被判成说错。"""

import ast
import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import mindiff
from mindiff import NotAskable, build_bench, build_deck, list_functions, usage
from mindiff.analysis import cut
from mindiff.claims import check, example
from mindiff.infer import pick
from mindiff.render import conditions as conditions_of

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
    texts = results(PATHS, "place")  # 两段都是写明的文字，接出来是什么照真实的算，中间有斜杠
    assert "返回`'root1/name1'`" in texts and "返回`'root1/'`" in texts and not any("root1name1" in t for t in texts), texts


LINES = '''def lengths(path):
    with open(path) as f:
        return [len(line) for line in f]
'''


def test_an_opened_file_can_be_read_line_by_line():
    texts = results(LINES, "lengths")
    assert any("返回`[" in t for t in texts) and not any("TypeError" in t for t in texts), texts


# ---- 条件要写全：照着写出来的条件推，得到的就该是这个结果 ----

UNSAID = '''import sys
import time

from docs import Document


def coloured():
    if not hasattr(sys.stdout, "isatty"):
        return "plain"
    return "colour" if sys.stdout.isatty() else "plain"


def rows(path):
    book = Document(path)
    out = []
    for table in book.tables:
        out.append(table.title)
    return out


def start(st):
    if "messages" not in st.session_state:
        st.session_state["messages"] = []
        return "new"
    return "old"


def same(a, b):
    if type(a) != type(b):
        return "kinds"
    return "alike"


class Ticket:
    def __init__(self):
        self.until = 0.0

    def valid(self):
        return time.monotonic() < self.until
'''


@pytest.mark.parametrize(("entry", "result", "words"), [
    ("coloured", "返回`'plain'`", ("isatty",)),
    ("rows", "返回`[]`", ("tables",)),
    ("start", "返回`'new'`", ("session_state", "`{}`")),
    ("same", "返回`'kinds'`", ("type(a)", "type(b)", "不相等")),
    ("Ticket.valid", "返回`True`", ("self.until", "time.monotonic()")),
])
def test_every_condition_the_result_rests_on_is_written(entry, result, words):
    shown = [when for when, text in told(UNSAID, entry) if text.startswith(result) or text.endswith("，然后" + result)]
    assert shown and all(w in when for when in shown for w in words), shown


# ---- 对象自己维护的几份状态对得上 ----

LINKED = '''class Node:
    def __init__(self, key=None, value=None):
        self.key, self.value = key, value
        self.prev = self.next = self


class Shelf:
    def __init__(self, size):
        self.size = size
        self.nodes: dict[str, Node] = {}
        self.root = Node()

    def _drop(self, node):
        node.prev.next, node.next.prev = node.next, node.prev
        del self.nodes[node.key]

    def put(self, key, value):
        if len(self.nodes) >= self.size:
            self._drop(self.root.prev)
        node = self.nodes[key] = Node(key, value)
        first = self.root.next
        node.prev, node.next = self.root, first
        self.root.next = first.prev = node

    def delete(self, key):
        node = self.nodes.get(key)
        if node:
            self._drop(node)
        return node is not None


class Purse:
    def __init__(self):
        self.coins = {}

    def take(self, name):
        left = self.coins[name] - 1
        self.coins[name] = left
        return left


class Board:
    def __init__(self):
        self.watchers: dict[str, list[Callable[[Node], None]]] = {}

    def leave(self, topic, watcher):
        self.watchers[topic].remove(watcher)
'''


@pytest.mark.parametrize("entry", ["Shelf.delete", "Shelf.put"])
def test_a_node_nobody_linked_is_not_held_against_the_code(entry):
    """真的货架删得掉、挤得走。只摆进字典、没连进链表的节点，是探查时编出来的。"""
    rows = told(LINKED, entry)
    assert rows and not [r for r in rows if "KeyError" in r[1] and not re.search(r"`self\.size`是`(0|-1)`", r[0])], rows  # 容量是0时真的会出错


def test_a_missing_plain_entry_still_fails():
    assert any("KeyError" in t for t in results(LINKED, "Purse.take"))


def test_functions_kept_by_the_object_are_ordinary_content():
    """标注里提到了自己写的类，但放的是函数，照旧可以问：没登记过的取消不了。"""
    rows = told(LINKED, "Board.leave")
    assert any("[]" not in when and "[" in when and "ValueError" in text for when, text in rows), rows


# ---- 步骤很多 ----

LONG = '''def report(rows, store):
    for row in range(45):
        print(row)
    store.save(rows)
    return "done"


def endless(rows, store):
    for row in range(300):
        store.save(row)
    return "done"
'''


def test_the_second_call_keeps_its_own_steps():
    both = [text for when, text in told(LONG, "report") if "两次" in when and "返回" in text]
    assert both and all(text.split("。第二次")[1].startswith("打印") for text in both), both


def test_what_was_not_recorded_is_not_counted():
    bench = run(build_bench(LONG, "endless"))
    assert any(o.get("cut") for o in bench.outcomes)
    assert check(bench, "outcome == 'return'", "count('store.save') == 300")["status"] == "vacuous"
    assert check(bench, "outcome == 'return'", "returned == \"'done'\"")["status"] != "refuted"


# ---- 类里的函数 ----

NAMES = '''class Case:
    def _join(parts, sep):
        return sep.join(parts)

    def snake(text: str):
        if " " in text:
            return Case._join(text.split(" "), "_")
        return text

    def pick(self, text):
        return "first"

    def pick(self, text):
        return "empty" if not text else "second"
'''


def test_a_method_without_self_takes_what_it_is_given():
    rows = told(NAMES, "Case.snake")
    assert any("`text`是`'a b'`" in when and text == "返回`'a_b'`" for when, text in rows), rows


def test_the_last_definition_is_the_one_that_counts():
    piece = cut(NAMES, "Case.pick")
    assert '"second"' in piece.function_text and '"first"' not in piece.function_text
    assert [f["name"] for f in list_functions(NAMES)].count("Case.pick") == 1


def test_the_first_question_about_a_schedule_is_an_ordinary_day():
    """日程的末尾要在开头之后，会议的结束也要在开始之后，不然第一题就读不懂。"""
    source = (Path(mindiff.__file__).parent / "corpus" / "find_slot.py").read_text("utf-8")
    deck = asyncio.run(build_deck(source, "find_slot"))
    first = "；".join(conditions_of(deck, pick(deck, [])))
    start, end = (int(re.search(rf"`{name}`是`(-?\d+)`", first)[1]) for name in ("start", "end"))
    meetings = [(int(a), int(b)) for a, b in re.findall(r"\[(\d+), (\d+)\]", first)]
    assert start < end and meetings and all(a < b for a, b in meetings), first


STAGES = '''
def compare(before: dict | None, now: dict) -> str:
    if before is None:
        return "same"
    order = {"reversed": 0, "unclear": 1, "landed": 2}
    gain, step = now["full"] - before["full"], order[now["stage"]] - order[before["stage"]]
    if gain >= 2 or (step >= 2 and gain >= 0):
        return "better"
    if gain <= -2 or (step <= -2 and gain <= 0):
        return "worse"
    return "same"


def stretch(samples, speed: str):
    if speed == "normal":
        return samples
    import av

    graph = av.filter.Graph()
    sink = graph.add("sink", {"slow": "0.82", "fast": "1.18"}[speed])
    graph.push(samples[None, :])
    pieces = []
    while True:
        try:
            pieces.append(sink.pull())
        except av.error.EOFError:
            break
    return pieces
'''


def test_a_dictionary_someone_passes_in_has_the_keys_the_code_takes_from_it():
    """标注成dict的参数，代码直接按键取，平常就该有这些键，不能只看得到KeyError。没有键的情形也还在。"""
    texts = results(STAGES, "compare")
    assert {"返回`'better'`", "返回`'worse'`", "返回`'same'`", "抛出`KeyError`"} <= texts, texts


def test_an_error_class_from_a_module_imported_inside_the_function_can_be_caught():
    """函数里面才导入的模块，它的异常类照样接得住，按几维取一块数组也走得下去。停不下来的情形不把别的都挤掉。"""
    rows = told(STAGES, "stretch")
    assert any("`av.error.EOFError`" in when and text.endswith("返回`[]`") and ".pull" in text for when, text in rows), rows
    assert len({text for _, text in rows}) >= 8, rows


# ---- 第二批没看过的仓库里说错的那些：条件没写全，或者照着条件在真东西上得不到这个结果 ----

SILENT = '''import time
from datetime import datetime

REGISTRY = {}


class Answer:
    def __init__(self, text):
        self.text = text


def register(name, builder):
    REGISTRY[name] = builder


def create(config):
    builder = REGISTRY.get(config["provider"])
    if builder is None:
        raise ValueError("unknown provider")
    return builder(config)


def remove(client, msg_id=None):
    if msg_id is not None:
        return client.trash(msg_id)


def remember(text, notes, at=None):
    notes.append((text, time.time() if at is None else at))
    return notes


def ask(fn, prompt):
    out = fn(prompt)
    if isinstance(out, Reply):
        return out
    return "wrapped"


def rows_of(events):
    return [e["id"] for e in events if isinstance(e, dict)]


def when(stamp):
    seconds, _ = stamp.pair()
    return datetime.fromtimestamp(seconds)


def moment_of(info):
    began = info.read().began
    if isinstance(began, datetime):
        return began
    return None
'''


def test_an_optional_argument_that_was_passed_is_written_down():
    rows = told(SILENT, "remove")
    assert any("client.trash" in text for _, text in rows)
    assert all("传入了`msg_id`" in when for when, text in rows if "client.trash" in text), rows


def test_a_registry_that_starts_empty_is_written_down():
    rows = told(SILENT, "create")
    assert rows and all("`REGISTRY`是`{}`" in when for when, text in rows if "ValueError" in text), rows


def test_the_time_is_written_down_when_it_shows_up_in_the_result():
    rows = told(SILENT, "remember")
    assert any("1000.0" in text for _, text in rows)
    assert all("time.time()`是`1000.0`" in when for when, text in rows if "1000.0" in text), rows


def test_what_kind_of_thing_came_back_is_written_down():
    rows = [r for s in (SILENT.replace("class Answer", "class Reply"), "from replies import Reply\n" + SILENT) for r in told(s, "ask") if "没有响应" not in r[0]]
    assert any(text.endswith("返回`'wrapped'`") for _, text in rows)
    assert all("Reply`类型" in when or "返回`None`" in when for when, text in rows if "抛出" not in text), rows
    listed = told(SILENT, "rows_of")
    assert all("不是`dict`类型" in when or "events`是`[]`" in when or "None" in when for when, text in listed if text.endswith("返回`[]`")), listed


def test_the_local_time_zone_is_written_down():
    """换一台机器时区就不同，结果会差几个小时。"""
    rows = told(SILENT, "when")
    assert any("1970-01-01 08:00" in text for _, text in rows)
    assert all("本机时区是UTC+8" in when for when, text in rows if "1970-" in text), rows


def test_the_kind_of_a_date_keeps_the_name_the_code_uses():
    rows = told(SILENT, "moment_of")
    assert any("`datetime`类型" in when for when, _ in rows) and not any("FixedDatetime" in when + text for when, text in rows), rows


UNREAL = '''from datetime import datetime


def login(client, name):
    flow = client.start(name)
    flow.user_agent = "me"
    return client.finish(flow)


def slots(data):
    schedule = data.get("area", {}).get("schedule", {})
    if schedule:
        return [day["date"] for day in schedule["days"]]
    return "nothing"


def starts(day):
    return datetime.strptime(f"{day['date']}T{day['hour']}", "%Y-%m-%dT%H:%M")


def pages(client, query=None):
    if query is not None:
        response = client.list(query).execute()
        if "items" in response:
            for item in response["items"]:
                yield item
        while "next" in response:
            token = response["next"]
            response = client.list(query, token).execute()
            for item in response["items"]:
                yield item


FIELDS = {"owner": (str, lambda v: len(v) > 0, "text"), "size": (int, lambda v: v >= 0, "a number")}


def complain(rec):
    errs = []
    if not isinstance(rec, dict):
        return ["not an object"]
    for field, (typ, fits, what) in FIELDS.items():
        if field not in rec:
            errs.append(f"missing {field}")
            continue
        val = rec[field]
        if typ is int and isinstance(val, bool):
            errs.append(f"{field} must be {what}, got bool")
            continue
        if not isinstance(val, typ):
            errs.append(f"{field} must be {what}, got {type(val).__name__}")
            continue
        if not fits(val):
            errs.append(f"{field} must be {what}, got {val!r}")
    return errs


def keep(directory, name, content):
    target = directory / name
    if target.exists():
        return None
    target.write_bytes(content)
    return target


def config_of(root):
    first, second = root / "a.json", root / "b.json"
    return first.read_text() if first.exists() else second.read_text()
'''


def test_a_plain_dictionary_refuses_new_attributes():
    rows = told(UNREAL, "login")
    assert rows and not any("client.start`返回`{}`" in when and "client.finish" in text for when, text in rows), rows


def test_a_dictionary_written_as_empty_counts_as_empty():
    rows = told(UNREAL, "slots")
    assert any(text.endswith("返回`'nothing'`") for _, text in rows)
    assert not any("'schedule': {}" in when and "KeyError" in text for when, text in rows), rows


def test_text_with_an_unknown_part_is_not_a_bad_date():
    try:
        rows = told(UNREAL, "starts")
    except NotAskable:
        return
    assert not any("'date': date" in when and "ValueError" in text for when, text in rows), rows


def test_one_condition_does_not_contradict_another():
    for when, _ in told(UNREAL, "pages"):
        assert not ("里面没有`'items'`" in when and re.search(r"\['items'\]`有\d项", when)), when


def test_the_name_of_a_type_matches_the_value_that_is_written_down():
    rows = told(UNREAL, "complain")
    assert any(re.search(r"'owner': \[", when) for when, _ in rows)
    assert not any(re.search(r"'owner': \[", when) and "got list" not in text for when, text in rows), rows


def test_a_slash_after_a_folder_joins_a_path():
    """directory / name是接路径，不是除法：不会除以零，也不会把文件夹写成一个数。"""
    rows = told(UNREAL, "keep")
    assert any("write_bytes" in text for _, text in rows), rows
    assert not any("ZeroDivision" in text or re.search(r"`directory`是`\d", when) for when, text in rows), rows
    both = told(UNREAL, "config_of")  # 接出来的两个文件是两个东西
    second = [when for when, text in both if "joined2.read_text" in text]
    assert second and all("`root / 'b.json'`接出来的是`joined2`" in when for when in second), both


# ---- 同一段代码，换个Python版本、换个散列种子，情形和结论都一样 ----

SAME = """import asyncio, json, sys
from pathlib import Path
import mindiff
from mindiff import build_bench, build_deck

corpus = Path(mindiff.__file__).parent / "corpus"
out = []
for name in ("run_once", "dedupe_records", "merge_config", "smooth"):
    for build in (build_bench, build_deck):
        made = asyncio.run(build((corpus / f"{name}.py").read_text("utf-8"), name))
        out.append([name, made.scenarios, made.outcomes])
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, default=str), "utf-8")
"""


def test_the_order_of_sets_does_not_change_what_is_found(tmp_path):
    """集合的遍历顺序随散列种子变，情形的编号、提议的先后、条件的写法都不能跟着变。"""
    seen = []
    for seed in ("1", "2"):
        out = tmp_path / f"{seed}.json"
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(Path(mindiff.__file__).parents[1])}
        subprocess.run([sys.executable, "-B", "-c", SAME, str(out)], env=env, check=True, timeout=120)
        seen.append(json.loads(out.read_text("utf-8")))
    assert len(seen[0]) == 8 and seen[0] == seen[1]


def test_what_happens_after_a_call_never_returns_is_not_a_condition():
    """一直等不到回应时，finally里的释放是收尾时才跑的，什么时候跑随Python版本变。记进条件的话，同一件事会变成两个情形。"""
    source = (Path(mindiff.__file__).parent / "corpus" / "run_once.py").read_text("utf-8")
    bench = run(build_bench(source, "run_once"))
    rows = [json.dumps([s["setup"], s["knobs"].get("@repeat"), s["base"], s["cells"]], sort_keys=True) for s in bench.scenarios if "@before" not in s["knobs"]]
    assert len(rows) == len(set(rows))


def test_which_arguments_a_builtin_method_takes_does_not_depend_on_the_version():
    """标准库的签名各个版本给得不一样全，所以自己写了一张表：每个方法都在表里，和查得到的签名对得上。"""
    def takes(kind, code):
        return usage._takes(kind, ast.parse(code).body[0].value)

    missing = [(k.__name__, n) for kinds in usage.KINDS.values() for k in kinds for n in dir(k) if not n.startswith("__") and n not in usage.TAKES and (k, n) not in usage.TAKES_OWN]
    assert not missing, missing
    assert not takes(str, "text.upper(value)") and not takes(bytes, "text.upper(value)") and takes(str, "text.upper()")
    assert not takes(set, "seen.pop(0)") and takes(list, "seen.pop(0)") and not takes(dict, "seen.pop()") and not takes(str, "text.replace(a)")
    assert takes(str, "text.split(',', maxsplit=1)") and not takes(str, "text.split(',', sep=';')") and not takes(str, "text.encode(codec=c)")


ROOM = """
class Gate:
    def __init__(self, root):
        self._root = root

    def _inside(self, path):
        return str((self._root / path).resolve()).startswith(str(self._root.resolve()))

    def check(self, path):
        return "ok" if self._inside(path) else "outside"
"""

LABEL = """
def label(client, name):
    text = str(client.load(name))
    if text.startswith("http"):
        return "url"
    return "secret" if "key" in text else "plain"
"""


def test_text_of_something_unknown_does_not_decide():
    """没说清是什么的东西转成文字以后，以什么开头、有没有某一段都不知道，不能当成没有，照着往下说。路径给不出文字，就不说；读回来的内容写明是哪几个字，才说。"""
    bench = run(build_bench(ROOM, "Gate.check"))
    assert not any("outside" in str(o.get("v")) for s in bench.scenarios if not any(k[0] == "!" for k in s["knobs"]) for o in [bench.outcomes[s["base"]]])
    bench = run(build_bench(LABEL, "label"))
    said = [{**s["assumed"], **s["knobs"]}.get("client.load()", {}).get("v") for s in bench.scenarios if "@repeat" not in s["knobs"] and "plain" in str(bench.outcomes[s["base"]].get("v"))]
    assert said and all(isinstance(text, str) and "key" not in text and not text.startswith("http") for text in said), said
