"""替身和沙箱自己引起的报错，就算被代码的except接住，也不能说成这段代码会这样。会影响结果的条件，一条都不能漏写。"""

import ast
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_true_to_life import told

from mindiff import NotAskable, build_deck, deck, render, runner
from mindiff.analysis import cut, hints_for
from mindiff.claims import build_bench, check, example
from mindiff.infer import SELF
from mindiff.runner import _made_up, brief
from mindiff.simulate import play


def seen(source, entry):
    """每个情形的条件和结果。说不准、交不出情形的，给空的。"""
    try:
        return told(source, entry)
    except NotAskable:
        return []


CAUGHT = '''import asyncio
import uuid
from datetime import timedelta
from pathlib import Path

from .config import EXPIRE_MINUTES
from .errors import not_found
from .models import User
from .store import fetch_user, sign


def login(data):
    try:
        life = timedelta(minutes=EXPIRE_MINUTES)
        return sign(data.name, life.total_seconds())
    except Exception:
        return "登录失败"


async def handle(reader, writer, executor, work):
    task = await reader.read()
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(executor, work, task)
    except Exception as exc:
        result = "出错" + type(exc).__name__
    writer.write(result)
    return result


def show(user_id):
    try:
        row = fetch_user(user_id)
        if not row:
            raise not_found("没有这个人")
        return User(**row)
    except Exception:
        return "读取失败"


def spot(folder: Path):
    try:
        folder.mkdir()
        return f"{uuid.uuid4().hex}.png"
    except Exception:
        return "建不了"


def count(text: str):
    try:
        return int(text)
    except ValueError:
        return "不是数字"


def pick(row: dict):
    try:
        return row["price"]
    except KeyError:
        return "没有价格"


def label(kind, size=3):
    options = {"kind": kind, "size": size}
    return User(**options) if size > 2 else None
'''


@pytest.mark.parametrize(("entry", "wrong"), [("login", "登录失败"), ("handle", "出错"), ("spot", "建不了")])
def test_an_error_caused_by_a_stand_in_is_not_how_the_code_behaves(entry, wrong):
    """没有值的常量、不是真的线程池、少了属性的编号，报的错被except接住以后，走的不是平时会走的路。安排好要出的错照样算。"""
    for when, text in seen(CAUGHT, entry):
        assert wrong not in text or "抛出" in when, (when, text)


def test_a_class_from_another_file_may_refuse_what_it_is_given():
    """User(**row)收不收这一行内容，由别的文件里的User说了算。raise的那个异常由别处的函数给出时，也看不到是哪一种。"""
    for when, text in seen(CAUGHT, "show"):
        assert "返回`user`" not in text and "读取失败" not in text or "抛出" in when, (when, text)
    assert any("user" in text for _, text in seen(CAUGHT, "label"))  # 内容是自己写出来的，照常说


@pytest.mark.parametrize(("entry", "answer"), [("count", "不是数字"), ("pick", "没有价格"), ("spot", "uuid1.png")])
def test_an_error_of_its_own_still_counts(entry, answer):
    assert any(answer in text for _, text in seen(CAUGHT, entry))


UNTOLD = '''import json
import os
import random
from pathlib import Path

CACHED = None


def rota(workers):
    while True:
        yield random.choice(workers)


def pause(base: float):
    return base + random.uniform(0, base)


class Command:
    def handle(self, *args, **options):
        if options["everything"]:
            return "全部"
        return "默认"


def forward(run, *args, **kwargs):
    return run(*args, **kwargs)


def load_rules():
    global CACHED
    if CACHED is not None:
        return CACHED
    where = os.environ.get("RULES")
    if not where:
        where = "/etc/rules.json" if os.path.isfile("/etc/rules.json") else "rules.json"
    with open(where) as f:
        CACHED = json.load(f)
    return CACHED


def place(folders):
    for folder in folders:
        try:
            folder.mkdir()
            return folder
        except (OSError, UnicodeError):
            continue
    raise RuntimeError("都建不了")


def agents(home: Path):
    found = []
    if (home / ".one").is_dir() or Path("/apps/one").exists():
        found.append("one")
    if (home / ".two").is_dir() or Path("/apps/two").exists():
        found.append("two")
    if (home / ".three" / "config").is_dir() or Path("/apps/three").exists():
        found.append("three")
    return found or ["one", "two", "three"]


def report(name, items):
    lines = [f"{name}一共有{len(items)}项，下面逐条列出来，请从头到尾核对一遍，有不对的地方当面指出，不要事后再说，谢谢各位的配合。"]
    return "\\n".join([*lines, *(f"- {item}" for item in items)])
'''


@pytest.mark.parametrize("entry", ["rota", "pause"])
def test_what_chance_gives_is_written_down(entry):
    rows = seen(UNTOLD, entry)
    assert rows and all("`random." in when for when, _ in rows if "抛出" not in when), rows


def test_options_that_were_not_passed_are_written_down():
    rows = seen(UNTOLD, "Command.handle")
    assert rows and all("`options`是`{}`" in when for when, text in rows if "KeyError" in text), rows
    assert not any("kwargs" in when for when, _ in seen(UNTOLD, "forward"))  # 只是往下传，不影响结果


def test_what_every_call_reads_is_not_said_to_be_only_the_last():
    """环境变量不是参数，连着调用几次读到的是同一份，第一次的也要写出来。"""
    rows = [when for when, _ in seen(UNTOLD, "load_rules") if "最后调用1次" in when]
    assert rows and not any("os.environ" in when[when.index("最后调用1次"):] for when in rows), rows


def test_a_text_that_cannot_be_encoded_raises_that_very_error():
    rows = [(when, text) for when, text in seen(UNTOLD, "place") if "UnicodeError" in when]
    assert not any("ValueError" in text for _, text in rows), rows


def test_a_place_keeps_its_name_in_every_version_of_the_code():
    """原代码和改动版接路径的先后不同，同一个名字不能一会儿指这里、一会儿指那里。"""
    rows = seen(UNTOLD, "agents")
    assert rows
    for when, _ in rows:
        names = re.findall(r"接出来的是`(joined\d*)`", when)
        assert len(names) == len(set(names)), when


def test_the_length_of_a_text_with_an_unknown_part_is_not_counted():
    rows = [text for _, text in seen(UNTOLD, "report") if "…" in text]
    assert rows and not any(re.search(r"共\d+个字", text) for text in rows), rows


RETRY = '''def fetch(client, url, tries=3):
    for n in range(tries):
        try:
            return client.get(url)
        except TimeoutError:
            if n == tries - 1:
                raise
    return None
'''

CROWDED = """import runpy, sys, time
real = time.perf_counter
time.perf_counter = lambda: real() * 40
runpy.run_path(sys.argv[1], run_name="__main__")
"""


def test_a_busy_machine_finds_the_same_questions(monkeypatch):
    """钟表走得比处理器快得多，也就是机器正忙时，按用掉的处理器时间算，找到的情形一个不少。"""
    tasks = []

    async def note(task):
        tasks.append(task)
        raise NotAskable("too_slow")

    monkeypatch.setattr(deck, "run_isolated", note)
    with pytest.raises(NotAskable):
        asyncio.run(build_deck(RETRY, "fetch"))
    asked = json.dumps(tasks[0], ensure_ascii=False).encode("utf-8")
    calm, busy = (json.loads(subprocess.run([sys.executable, *how, str(deck.RUNNER)], input=asked, capture_output=True, check=True, timeout=120).stdout) for how in ((), ("-c", CROWDED)))
    assert calm["scenarios"] and busy["scenarios"] == calm["scenarios"]


def test_running_out_of_time_is_not_the_same_as_finding_nothing(monkeypatch):
    monkeypatch.setattr(deck, "TIMEOUT", 3.0)  # 到点就交，这时一个情形都还没跑完
    with pytest.raises(NotAskable) as why:
        asyncio.run(build_deck(RETRY, "fetch"))
    assert why.value.key == "too_slow"


HURRIED = """import json, sys, time
import mindiff.runner as runner

spent, made, real = [0.0], [], runner.setup
time.process_time = lambda: spent[0]

def setup(*args):
    made.append(1)
    spent[0] = 100.0 if len(made) > 2 else 0.0
    return real(*args)

runner.setup = setup
print(json.dumps(runner.main()))
"""


def test_the_second_request_that_finds_the_first_is_never_the_one_dropped():
    """时间不够时，最不能丢的是第一次查不到、第二次查到了的那一种：没有它，“再来一次会不会重做”就会判反。"""
    source = '''async def create_order(request_id, items, db, payments):
    existing = await db.find_order(request_id)
    if existing:
        return existing
    order = await db.insert_order(request_id, items)
    await payments.charge(order["id"], order["total"])
    return order
'''
    piece = cut(source, "create_order")
    task = {"source": piece.text, "entry": "create_order", "hints": hints_for(piece), "handled": [], "keep_all": True, "lang": "zh", "variants": []}
    env = {**os.environ, "PYTHONPATH": str(deck.RUNNER.parents[1])}
    result = json.loads(subprocess.run([sys.executable, "-c", HURRIED], input=json.dumps(task).encode(), capture_output=True, check=True, timeout=120, env=env).stdout)
    assert result["truncated"] and any("#2" in path for row in result["scenarios"] for path in row["knobs"]), [row["knobs"] for row in result["scenarios"]]


ASIDE = '''import random
import re
import string
from io import StringIO
from pathlib import Path

from .api import get_user, push
from .config import TOKEN_FILE


def asked():
    text = input("说点什么")
    return "没说" if not text else text


def lines(path):
    with open(path) as file:
        return [line.strip() for line in file]


def token():
    text = TOKEN_FILE.read_text()
    return text.strip() or "空"


def fields(template):
    return "有" if any(name for _, name, _, _ in string.Formatter().parse(template)) else "没有"


def twins(a, b):
    left, right = Path(a), Path(b)
    return "同一个" if left == right else "两个"


def either(a, b):
    first, second = Path(a), Path(b)
    return first if first.exists() else second


def buffer(rows):
    out = StringIO()
    rows.to_csv(out)
    out.seek(0)
    return out


def words(book):
    with book.open() as file:
        return len(re.findall("a+", file.read()))


def nearby(name):
    spot = Path(name) if name else None
    if spot:
        return spot.parent.name
    return None


def find(home: Path, name):
    for spot in (home / "a", home / name, Path(name)):
        if spot.exists():
            return spot
    return None


def swap(user, name):
    old = get_user(name)
    return old if user else None


class Queue:
    def __init__(self, workers):
        self.workers = workers
        self.tries = {}

    async def send(self, data):
        address = random.choice(self.workers)
        host, port = address
        self.tries[address] = 0
        return await push(host, port, data)
'''


def every(source, entry):
    """核对时用的全部情形，出题时没挑上的也在里面。"""
    bench = asyncio.run(build_bench(source, entry))
    return [("；".join(e["conditions"]), e["text"]) for e in (example(bench, i) for i in range(len(bench.scenarios)))]


@pytest.mark.parametrize(("entry", "never"), [("asked", "返回`None`"), ("lines", "[None]"), ("token", "返回`None`"), ("nearby", "`Path(…)`是"), ("buffer", "`StringIO`返回`None`")])
def test_what_can_never_be_nothing_is_not_said_to_be(entry, never):
    """逐行读文件、读出整个文件，给回来的一定是文字；用类造出来的对象也一定在。不拿None、{}当条件。"""
    rows = every(ASIDE, entry)
    assert rows and not [row for row in rows if never in row[0]]


def test_a_standard_function_we_do_not_have_gives_no_verdict():
    """标准库里算东西的函数，这里没有备着的，它会给回什么不能随口说。"""
    assert seen(ASIDE, "fields") == []
    assert not [row for row in seen(ASIDE, "words") if "re.findall" in str(row)], "不知道文件里写了什么，找出几处也说不准"


def test_two_paths_built_from_different_places_are_not_called_the_same():
    """Path(a)和Path(b)在这里是同一个替身，两个相不相等看不出来，不能说成同一个。"""
    assert not [row for row in seen(ASIDE, "twins") if "同一个" in str(row)]
    assert not [row for row in seen(ASIDE, "either") if "返回`path`" in row[1]], "返回的是哪一个也说不清"


def test_a_long_text_is_not_cut_inside_a_name():
    """文字太长要省略中间，不能从名字当中切开，留下半个名字让人看不懂。"""
    text = "内容是这些，后面依次列出每一项的名字和大小，请逐项核对：‹item.name_of_the_thing› 和更多更多更多更多更多更多更多更多更多更多更多 ‹item.size_of_it› bytes"
    for most in range(30, 100):
        shown = brief(text, most)
        assert shown.count("‹") == shown.count("›"), shown


def test_a_joined_path_is_never_said_to_be_there():
    """接出来的路径本来就在，不把“正常返回了结果”当条件写出来。"""
    rows = every(ASIDE, "find")
    assert rows and not [row for row in rows if "正常返回了结果" in row[0]]


def test_what_a_call_gives_back_is_not_named_like_a_parameter():
    """参数叫user，get_user给回来的也叫user，就分不清返回的是哪一个。"""
    rows = every(ASIDE, "swap")
    assert rows and not [row for row in rows if "返回`user`" in row[0] + row[1]]


def test_a_mistake_of_ours_in_any_call_of_a_series_drops_the_series():
    """连着几次、同时几个的调用里，只要有一次是替身配错了才报的类型错误，这一串都不能说。"""
    assert not [row for row in every(ASIDE, "Queue.send") if "TypeError" in row[1]]


MODEL = '''import re
from django.db import models
from django.db.models import Q


class Redirect(models.Model):
    EXACT = "exact"

    old_path = models.CharField(max_length=2048)
    new_path = models.CharField(max_length=2048)
    match = models.CharField(max_length=20, default=EXACT)
    hits = models.PositiveIntegerField(default=0)

    def target(self, path):
        if self.match == Redirect.EXACT:
            return self.new_path if self.old_path == path else None
        self.hits += 1
        return ""

    def cleaned(self, path):
        return "对上了" if re.match(self.old_path, path) else "没对上"


def pick(store, site):
    rows = store.filter(Q(site=site) | Q(site=None))
    return rows[0] if rows else None
'''


def test_a_declared_field_is_the_value_on_the_object():
    """match = models.CharField(...)说的是每个对象都有match这一项，读到的是对象自己的值，不是CharField(...)给回来的东西。"""
    rows = every(MODEL, "Redirect.target")
    assert rows and not [row for row in rows if "CharField" in str(row) or "IntegerField" in str(row)]
    assert any("`self.match`是`'exact'`" in row[0] for row in rows) and any("`self.hits`变成" in row[1] for row in rows)


def test_no_verdict_on_an_unknown_pattern():
    """正则和文字都不知道是什么样的，匹配不匹配说不准，要么写明是什么，要么不说。"""
    for conditions, text in every(MODEL, "Redirect.cleaned"):
        assert "对上" not in text or "self.old_path" in conditions, (conditions, text)


def test_joining_two_built_objects_is_not_a_set():
    """Q(a) | Q(b)拼的是查询条件，不是集合，不会有几个元素。"""
    rows = every(MODEL, "pick")
    assert rows and not [row for row in rows if "Q(…)" in row[0]]


TURNED = '''from pathlib import Path

from .bot import api
from .modes import Color, Mode
from .store import db_client, load


def route(job):
    try:
        host, port = str(job.proxy).split(":")
        return host
    except ValueError:
        return "地址不对"


def allowed(message):
    if str(api.member(message.sender).status) not in ["creator", "administrator"]:
        return "没有权限"
    return "可以"


def link(base, name):
    url = f"{base}/{name}"
    if url.startswith("http"):
        return url
    return "不是网址"


async def keep(job):
    try:
        await db_client.insert(field=job.name, value=job.score)
        return "存好了"
    except Exception:
        return "没存上"


def index(files):
    found = {}
    for file in files:
        path = Path(file)
        found[path.name] = load(path)
    return found


def paint(args):
    color = Color(*args.color)
    return api.draw(color)


class Pool:
    conn = None

    def __init__(self, mode=Mode.FAST):
        self.mode = mode

    async def open(self):
        self.conn = await api.connect()

    async def size(self, default=0):
        try:
            return await self.conn.size()
        except AttributeError:
            return default

    def speed(self):
        return "快" if self.mode == Mode.FAST else "慢"
'''


def test_what_a_text_says_is_never_read_off_the_name_of_a_stand_in():
    rows = seen(TURNED, "route")
    assert any("job.proxy" in given and "返回`'a'`" in result for given, result in rows)
    assert all("job" in given for given, result in rows if "地址不对" in result), rows
    rows = seen(TURNED, "allowed")
    assert any("返回`'可以'`" in result for _, result in rows)
    assert all("status=" in given and "status=status" not in given for given, result in rows if "没有权限" in result), rows
    assert not [row for row in seen(TURNED, "link") if "不是网址" in row[1] and "base" not in row[0]]


def test_writing_into_a_database_is_not_adding_to_a_list():
    rows = seen(TURNED, "keep")
    assert any("存好了" in result for _, result in rows)
    assert not [row for row in rows if "`db_client`是" in row[0]]


def test_two_files_do_not_share_one_name():
    assert not [row for row in seen(TURNED, "index") if "file2" in row[0] and "返回`{name: load_result2}`" in row[1]]


def test_a_class_from_another_file_decides_how_many_values_it_takes():
    assert not [row for row in seen(TURNED, "paint") if "args.color" in row[0]]


def test_the_state_an_object_starts_with_is_written_down():
    assert all("self.conn" in given for given, result in seen(TURNED, "Pool.size") if result == "返回`0`")
    rows = [row for row in seen(TURNED, "Pool.speed") if "调用" not in row[0]]
    assert rows and all("self.mode" in given for given, _ in rows), rows


SAME = '''from .kinds import Rule


def pick(rules, path):
    for rule in rules:
        if rule.match == Rule.EXACT:
            return rule.apply(path)
    return None


def under(name, folder):
    if name.startswith(str(folder.label)):
        return "在里面"
    return "不在里面"
'''


def test_two_things_taken_as_different_are_said_to_be_different():
    rows = [row for row in seen(SAME, "pick") if "rule1" in row[0] or "[rule" in row[0]]
    assert rows and all("不相等" in given or "Rule.EXACT" in given for given, result in rows if "返回`None`" in result and "apply" not in result), rows
    rows = seen(SAME, "under")
    assert any("'在里面'" in result for _, result in rows)
    assert all("folder.label" in given and "‹" not in given for given, result in rows if "在里面" in result), rows


def test_no_condition_says_a_key_is_both_there_and_not_there():
    """机器忙、探查被截断时，翻页的循环里留下过这样的情形：“有messages这个键”和“没有messages这个键”写在一起。"""
    def odd(**extra):
        facts = {"'found' in store.list()": {"v": True}, **extra}
        stage = SimpleNamespace(vague=False, facts=facts, hit=set(facts), built={}, forks={}, joins={}, unlike={}, penned=set(), program=SimpleNamespace(housed=(), homes={}, arrays=frozenset()))
        return _made_up({"o": "return", "v": "None"}, stage, "")

    assert odd(**{"store.list()['found']": {"absent": 1}}) and odd(**{"store.list()#2['found']": {"absent": 1}})
    assert not odd(**{"store.list()['found']": {"n": 1}}) and not odd(**{"store.list()['next']": {"absent": 1}})


HOMES = '''import os
from pathlib import Path


def spot(name):
    for home in [Path(name).parent / "data", Path("/opt") / "data"]:
        if home.exists():
            return home
    return None


def parts():
    return os.environ.get("DIRS", "").split(os.pathsep)
'''


def test_each_path_that_is_built_stands_for_itself():
    """两处造出来的路径各是各的，接出来的名字不一样，就说得清是哪一个。"""
    rows = seen(HOMES, "spot")
    assert any("返回`joined1`" in result for _, result in rows) and any("返回`joined2`" in result for _, result in rows), rows
    assert all("os.pathsep`是`':'`" in given for given, _ in seen(HOMES, "parts") if "pathsep" in given)


STAMP = '''from datetime import datetime


def stamp(name):
    return f"{name}-{datetime.now().strftime('%Y%m%d')}-{datetime.today().date().strftime('%d')}"
'''


def test_dates_can_be_written_out():
    """strftime在标准库里还要导入time，隔离环境里导不进来，报出的KeyError曾经被说成是代码的。"""
    rows = seen(STAMP, "stamp")
    assert rows and all("20260115-15" in result for _, result in rows), rows


DRAIN = '''from queue import Empty


def drain(queue):
    while True:
        try:
            yield queue.get_nowait()
        except Empty:
            break


def flush(queue):
    rows = 0
    while True:
        try:
            queue.get_nowait()
            rows += 1
        except Empty:
            return rows
'''


def test_an_endless_supply_is_not_a_list_of_sixty():
    rows = seen(DRAIN, "drain")
    assert any("[nowait]" in result for _, result in rows) and not [r for r in rows if "60次" in r[1] or "…]" in r[1]]


def test_what_keeps_a_loop_going_is_stated():
    rows = [given for given, result in seen(DRAIN, "flush") if "停不下来" in result]
    assert rows and all("queue.get_nowait`第" in given for given in rows), rows


PRICE = '''from decimal import Decimal
from uuid import UUID


def price(client):
    return Decimal(client.fetch("/price").text.replace(",", ""))


def key(text):
    return UUID(text)
'''


def test_a_number_that_is_not_one_is_not_accepted():
    """Decimal("abc")、UUID("text1")会报错，替身却什么都收。"""
    rows = seen(PRICE, "price")
    assert any("text='12'" in given for given, _ in rows) and not [r for r in rows if "text='abc'" in r[0] or "text='')" in r[0]], rows
    try:
        assert not [r for r in seen(PRICE, "key") if "返回`uuid" in r[1]]
    except NotAskable:
        pass


MAKE = '''import requests


def make(name):
    reply = requests.post("https://x", json={"name": name})
    if reply.status_code == 400 and "exists" in reply.text:
        return "old"
    reply.raise_for_status()
    return reply.json()["id"]
'''


def test_a_failed_reply_does_not_pass_the_status_check():
    """状态码是400，raise_for_status()一定报错；状态码是200，它一定不报错。"""
    rows = seen(MAKE, "make")
    assert any("status_code=200" in given and "返回`id" in result for given, result in rows), rows
    assert not [r for r in rows if "status_code=400" in r[0] and r[1].endswith("返回`id`") and "第二次" not in r[1]], rows


POOL = '''class Pool:
    def __init__(self, app):
        self.app = app
        self._pool: Worker = None

    def pool(self, rows):
        return self._pool or rows
'''


def test_a_field_nobody_filled_yet_is_stated():
    """填它的那个方法不在给的源码里，也要说清它现在是None。"""
    rows = seen(POOL, "Pool.pool")
    assert rows and all("`self._pool`是`None`" in given for given, _ in rows), rows


ADDED = '''from models import User


def add(db, name):
    user = User(name=name, tags={"kind": "new"})
    db.add(user)
    return {"id": user.id, "name": user.name, "kind": user.tags.get("kind")}
'''


def test_what_was_passed_in_can_be_read_back():
    rows = seen(ADDED, "add")
    assert any("'name': name, 'kind': 'new'}" in result for _, result in rows), rows
    assert all("`User(…).name`就是创建它时传进去的那个" in given for given, result in rows if "'name': name" in result), rows


LINKS = '''from typing import Sequence, cast

from bs4 import BeautifulSoup, Tag


def links(html):
    found = cast(Sequence[Tag], BeautifulSoup(html, "html.parser").find_all("a", limit=3))
    return [a.get("href") for a in found]


def titles(html):
    found = cast(Sequence[Tag], BeautifulSoup(html, "html.parser").find_all("h1"))
    return len(found)
'''


def test_a_type_name_has_no_value():
    assert not [r for name in ("links", "titles") for r in seen(LINKS, name) if "`Tag`是" in r[0]]


OWNER = '''import json


class Book:
    def __init__(self, user):
        self.user = user

    def has(self, path):
        with open(path) as f:
            return self.user in json.load(f)
'''


def test_a_file_that_is_not_json_is_stated():
    rows = seen(OWNER, "Book.has")
    assert any("JSONDecodeError" in result for _, result in rows) and all("不是合法的JSON" in given for given, result in rows if "JSONDecodeError" in result), rows
    assert not [r for r in rows if "'self.user'" in r[0]], rows


FETCH = '''import requests


def fetch(url):
    reply = requests.get(url)
    if reply.status_code != 200:
        return None
    return reply.text


def again(url, left=1):
    reply = requests.get(url)
    if left > 0 and reply.status_code >= 500:
        return again(url, left - 1)
    reply.raise_for_status()
    return reply.text


def explain(url):
    try:
        return requests.get(url, timeout=3).text
    except Exception as error:
        if "rate" in str(error):
            return "限流"
        return f"失败：{error}"


def body(url):
    try:
        return requests.get(url, timeout=3).content.decode("utf-8")
    except Exception:
        return "读不出"
'''


LATE = '''
import subprocess
import queue
import requests
from requests.exceptions import Timeout as Slow

def ping(url):
    try:
        reply = requests.get(url, timeout=5)
    except requests.RequestException:
        return None
    return reply.status_code

def signed(app):
    try:
        done = subprocess.run(["codesign", app], timeout=10)
    except TimeoutError:
        return "late"
    return done.returncode

def renamed(url):
    try:
        reply = requests.get(url, timeout=5)
    except Slow:
        return None
    return reply.status_code

def ask(client, text):
    answer = client.send(text, timeout=3)
    return answer.text

def soft(client, text):
    try:
        return client.send(text, timeout=3)
    except Exception:
        return "sorry"

def ours(client, text):
    try:
        return client.send(text, timeout=3)
    except TimeoutError:
        return "late"
'''


@pytest.mark.parametrize("entry,said", [("ping", "返回`None`"), ("signed", "抛出`TimeoutExpired`"), ("renamed", ""), ("ask", ""), ("soft", "返回`'sorry'`"), ("ours", "返回`'late'`")])
def test_giving_up_waiting_raises_what_that_library_raises(entry, said):
    """requests等不到抛出的是requests自己的错，subprocess也是。看不出是哪一家的，就不说会抛出什么。"""
    rows = [then for given, then in seen(LATE, entry) if "没有响应" in given and "两次" not in given]
    assert len(rows) == bool(said) and all(r.endswith(said) for r in rows), rows
    assert not [r for r in seen(LATE, "signed") if "`subprocess.run`返回`None`" in r[0]]


def test_looking_at_the_status_code_does_not_hang():
    """raise_for_status只看已经拿到的状态码，不会一直没有响应。"""
    rows = seen(LATE.replace("    return reply.status_code", "    reply.raise_for_status()\n    return reply.status_code"), "ping")
    assert any("raise_for_status" in given + then for given, then in rows) and not any("raise_for_status`没有响应" in given for given, _ in rows), rows


def test_a_library_that_wraps_every_failure_is_not_asked_about_the_builtin_ones():
    """requests.RequestException管着requests的超时和连不上，不拿内置的TimeoutError来考。"""
    rows = seen(LATE, "ping")
    assert any("`requests.get`抛出`requests.RequestException`" in r[0] for r in rows) and any("`RuntimeError`" in r[0] for r in rows), rows
    assert not [r for r in rows if "`TimeoutError`" in r[0] or "`ConnectionError`" in r[0]], rows


def test_a_module_is_not_a_dictionary():
    rows = seen(FETCH, "fetch")
    assert any("`requests.get`返回" in given for given, _ in rows) and not [r for r in rows if "`requests`是" in r[0]], rows


def test_a_failed_reply_fails_every_time():
    """说了每次都是501，那么最后那一次的raise_for_status()也一定报错。"""
    rows = seen(FETCH, "again")
    assert rows and not [r for r in rows if "status_code=501" in r[0] and "第二次" not in r[1] and "返回`text" in r[1]], rows


def test_what_an_error_says_is_not_known():
    """报错里写的是什么，情形里没有说，就不能说代码走了哪一边。"""
    rows = seen(FETCH, "explain")
    assert rows and not [r for r in rows if "失败：" in r[1] or "限流" in r[1]], rows


def test_a_value_of_the_wrong_kind_is_not_the_codes_mistake():
    """给的是文字，代码要的是字节。这样的报错就算被except接住，也不是代码平时的样子。"""
    rows = seen(FETCH, "body")
    assert not [r for r in rows if "读不出" in r[1] and not re.search("抛出|没有响应|None", r[0])], rows


NUMERIC = '''import numpy as np
import torch


def add(a, b):
    a, b = np.asarray(a), np.asarray(b)
    if len(a) == 0:
        return None
    return a + b


def mean(a):
    return np.sum(a) / np.prod(a.shape)


def kind(x):
    if isinstance(x, np.ndarray):
        return "array"
    elif isinstance(x, torch.Tensor):
        return "tensor"
    return "other"
'''


def test_an_array_is_not_a_list():
    """两个数组相加是逐项相加，不是接在一起；数组除以零不报错。"""
    assert not [r for r in seen(NUMERIC, "add") if "_item" in r[0] or "返回`[" in r[1]]
    assert not [r for r in seen(NUMERIC, "mean") if "ZeroDivisionError" in r[1]]


def test_an_array_is_not_a_tensor_at_the_same_time():
    rows = seen(NUMERIC, "kind")
    assert any("tensor" in result for _, result in rows), rows
    assert not [r for r in rows if "`x`是`np.ndarray`类型" in r[0] and "`x`是`torch.Tensor`类型" in r[0]], rows


PARSED = '''import json


def load(path):
    if path is None:
        return {}
    with open(path) as f:
        raw = json.loads(f.read())
    if not isinstance(raw, dict):
        return {}
    return {k: str(v) for k, v in raw.items()}


def page(store):
    return "x" * 90 + json.dumps(store.rows())


def width(store):
    return len(json.dumps(store.rows()))
'''


def test_parsed_json_has_no_calls_of_its_own():
    rows = seen(PARSED, "load")
    assert any("`json.loads(open().read())`有1项" in given for given, _ in rows), rows
    assert not [r for r in rows if ".items`" in r[0] or "read`返回的`)" in r[0] or "ValueError" in r[1]], rows


def test_the_length_of_unknown_json_is_not_known():
    assert not [r for r in seen(PARSED, "page") if "个字" in r[1]]
    assert not [r for r in seen(PARSED, "width") if "然后返回" in r[1]]


NESTED = '''import api


def walk(items):
    for item in items:
        more = api.children(item)
        if more:
            walk(more)
    return len(items)


def down(n: int):
    return 0 if n == 5 else down(n + 1)
'''


def test_calling_itself_without_end_is_an_error_not_a_loop():
    rows = seen(NESTED, "walk")
    assert rows and not [r for r in rows if "停不下来" in r[1] or "RecursionError" in r[1]], rows  # 每次都给回新的一份，真的数据不会这样
    rows = seen(NESTED, "down")
    assert any("抛出`RecursionError`" in result for _, result in rows) and not [r for r in rows if "停不下来" in r[1]], rows


CHANCE = '''
import random, time, statistics, locale
from concurrent.futures import ThreadPoolExecutor

def event(pages):
    return {"page": random.choice(pages), "at": int(time.time() * 1000)}

def draw(kinds, weights):
    kind = random.choices(kinds, weights=weights, k=1)[0]
    return "first" if kind == "a" else kind

def spread(xs: list[float]):
    return "high" if statistics.mean(xs) > 3 else "low"

def lang():
    return locale.getlocale()[0][0:2]

def load(client, batches):
    def fetch(batch):
        try:
            return client.get(batch)
        except (ValueError, OSError):
            return []
    out = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        for rows in pool.map(fetch, batches):
            out.extend(rows)
    return out
'''


def test_milliseconds_count_as_the_time_too():
    rows = [(given, result) for given, result in seen(CHANCE, "event") if "1000000" in result]
    assert rows and all("`time.time()`是`1000.0`" in given for given, _ in rows), rows


def test_the_standard_library_is_not_made_to_do_what_it_never_does():
    """random.choices不会给回空列表，平均数不能随口说一个，线程池的map里已经接住的报错不会再抛出来，locale.getlocale给回的不是列表。"""
    assert not any("random.choices`返回" in given or "TimeoutError" in result for given, result in seen(CHANCE, "draw"))
    assert any(result.endswith("返回`'first'`") for _, result in seen(CHANCE, "draw"))
    assert not any("statistics.mean" in given for given, _ in seen(CHANCE, "spread"))
    assert not any("map`抛出" in given or "没有响应" in given for given, _ in seen(CHANCE, "load"))
    assert not seen(CHANCE, "lang")


TOOL = '''
import json
from typing import Dict
from langchain.tools import StructuredTool
from llama_cpp import ToolCall
from loguru import logger

class Registry:
    def __init__(self, kind="openai"):
        self.kind = kind
        self._tools: Dict[str, StructuredTool] = {}

    def register(self, tool: StructuredTool):
        self._tools[tool.name] = tool

    def get(self, name: str) -> StructuredTool:
        return self._tools.get(name)

    def __getitem__(self, name: str):
        return self._tools[name]

    def pop(self, name: str) -> StructuredTool:
        return self._tools.pop(name)

    def call(self, tool: ToolCall):
        found = self.get(tool.function.name)
        if not found:
            raise ValueError(tool.function.name)
        args = json.loads(tool.function.arguments)
        logger.debug(f"invoked with {args}")
        return found.invoke(args)
'''


def test_text_that_has_to_be_json_is_said_to_be_json():
    rows = [(given, result) for given, result in seen(TOOL, "Registry.call") if "invoke" in result and "抛出" not in result]
    assert rows and all("tool.function.arguments" in given for given, _ in rows), rows


NOW = '''
import json, requests

def weather(city):
    try:
        return json.dumps(requests.get(city).json().get("now")[0])
    except Exception:
        return "bad"
'''


def test_a_name_inside_quoted_text_is_the_same_name():
    rows = [(given, result) for given, result in seen(NOW, "weather") if "[now_item1, now_item2]" in given]
    assert rows and all("now_item1" in result for _, result in rows), rows


WINDOW = '''
from PyQt5.QtWidgets import *

class Window(QDialog):
    doc = None
    page = None

    def __init__(self, parent, path):
        super().__init__(parent)
        import fitz
        self.doc = fitz.open(path)
        if self.doc.page_count == 0:
            raise Exception("empty")
        self.show()

    def show(self):
        label = Label(translate("a"))
        self.page = Box()
        for i in range(0, self.doc.page_count):
            self.page.add(str(i))
'''


def test_what_was_never_filled_in_is_not_blamed_on_the_call_before():
    assert not any("AttributeError" in result for _, result in seen(WINDOW, "Window.show"))


FILL = '''
import numpy as np
import pandas as pd

def fill(cells: np.ndarray, mask: np.ndarray, value: float) -> np.ndarray:
    if cells.shape != mask.shape:
        raise ValueError("shape")
    out = cells.copy()
    out[mask.astype(bool)] = value
    return out

def tag(path, name):
    if not name:
        raise ValueError("name")
    table = pd.read_csv(path)
    table["name"] = name
    return table
'''


def test_an_array_written_into_does_not_become_a_dictionary():
    for entry in ("fill", "tag"):
        rows = [result for _, result in seen(FILL, entry)]
        assert any("ValueError" in r for r in rows) and not any("返回`{" in r for r in rows), rows


SHAPES = '''
import json
import os

def sizes(root):
    out = {}
    for base, dirs, files in os.walk(root):
        for name in files:
            if os.path.splitext(name)[1] in (".py", ".md"):
                out[name] = base
    return out

def cached(r, key, load):
    raw = r.get(key)
    if raw is not None:
        return json.loads(raw)
    value = load(key)
    r.setex(key, 60, json.dumps(value))
    return value
'''


def test_items_taken_apart_by_the_loop_have_that_many_parts():
    rows = seen(SHAPES, "sizes")
    assert any("[['folder1', ['sub1'], ['file1']]]" in given for given, _ in rows), rows
    assert not rows[0][1].startswith("抛出"), rows[0]
    assert not any("os.path.splitext" in given for given, _ in rows), rows
    assert any("'file1.py'" in result for _, result in rows) and any(result.endswith("返回`{}`") and "'file1'" in given for given, result in rows), rows


def test_something_with_other_methods_is_not_a_dictionary():
    rows = seen(SHAPES, "cached")
    assert any("r.setex" in result for _, result in rows) and not any("`r`是`{" in given for given, _ in rows), rows


PURELY = '''
import html
import unicodedata
from urllib.parse import urlparse

def slug(text, limit=8):
    text = unicodedata.normalize("NFKD", text).replace(" ", "-").strip("-")
    return text[:limit] or "untitled"

def clean(url):
    parts = urlparse(url)
    if parts.scheme not in ("http", "https"):
        raise ValueError("scheme")
    return f"{parts.scheme}://{parts.netloc}{html.escape(parts.path)}"
'''


def test_what_the_standard_library_can_work_out_is_worked_out():
    """内容都知道时，unicodedata、urllib.parse这些照着算，不能说文字是text1、规范化以后却是另一段。"""
    rows = seen(PURELY, "slug")
    assert rows and not any("normalize" in given for given, _ in rows), rows
    assert any("返回`'untitled'`" in result for _, result in rows) and any("返回`'text1'`" in result for _, result in rows), rows
    rows = seen(PURELY, "clean")
    assert not any("urlparse" in given for given, _ in rows), rows
    assert any("example.com" in given and result.endswith("返回`'https://example.com/a'`") for given, result in rows), rows
    assert any("ValueError" in result for _, result in rows), rows


HOMELY = '''
import os

def folder(name):
    base = os.getenv("DATA_DIR") or os.path.join("var", name)
    if not os.path.exists(base):
        os.makedirs(base)
    return base
'''


def test_looking_at_the_environment_never_times_out():
    """读环境变量、拼路径、看文件在不在，都不会超时；建目录才会失败。"""
    rows = seen(HOMELY, "folder")
    told = " ".join(given for given, _ in rows)
    assert rows and not any(f"`{name}`{how}" in told for name in ("os.getenv", "os.path.join", "os.path.exists") for how in ("抛出", "没有响应")), rows
    assert "`os.makedirs`抛出" in told, rows
    assert "`os.getenv`返回`{" not in told and "`os.environ`是`{}`" in told and any(result.endswith("返回`'var/name1'`") for _, result in rows), rows


ORDERED = '''
from collections import OrderedDict

class LRU:
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.items = OrderedDict()

    def put(self, key, value):
        self.items[key] = value
        if len(self.items) > self.capacity:
            self.items.popitem(last=False)
'''


def test_what_was_already_in_an_ordered_dictionary_stays_in_it():
    """OrderedDict自己另记一份先后，摆进去的内容两边都要有，否则后来少了哪一项、剩下什么都说错。"""
    rows = dict(seen(ORDERED, "LRU.put"))
    assert rows["`self.capacity`是`2`；`self.items`是`{'key1': item}`"].endswith("变成`{'key1': item, key: value}`"), rows
    assert rows["`self.capacity`是`2`；`self.items`是`{'key1': item1, 'key2': item2}`"].endswith("变成`{'key2': item2, key: value}`"), rows


STUCK = '''
import asyncio

class Job:
    def __init__(self, api):
        self.api = api

    def run(self, item):
        try:
            return self.api.send(item)
        finally:
            self.api.close()

async def crawl(api, items):
    done = await asyncio.gather(*(one(api, i) for i in items), return_exceptions=True)
    return [d for d in done if not isinstance(d, Exception)]

async def one(api, item):
    reply = await api.get(item)
    reply.check()
    return reply.text
'''


def test_nothing_runs_after_a_call_that_never_comes_back():
    """卡在send里，finally里的close就轮不到；gather也收不走一个卡死整个循环的同步调用。"""
    rows = [(given, result) for given, result in seen(STUCK, "Job.run") if given == "`self.api.send`没有响应"]
    assert rows and not any("close" in result for _, result in rows), rows
    rows = [(given, result) for given, result in seen(STUCK, "crawl") if ".check`没有响应" in given]
    assert rows and all("不会返回" in result and "Hang" not in result for _, result in rows), rows


HANDLED = '''
import csv
import shlex
import subprocess

def launch(cmd):
    done = subprocess.run(shlex.split(cmd))
    if done.returncode:
        raise RuntimeError(cmd)
    return done.stdout

def export(rows, out):
    writer = csv.DictWriter(out, fieldnames=["a"], extrasaction="ignore")
    seen = [k for row in rows for k in row]
    for row in rows:
        writer.writerow(row)
    return len(seen)
'''


def test_a_module_is_not_a_piece_of_text():
    rows = seen(HANDLED, "launch")
    assert rows and not any("`shlex`是" in given for given, _ in rows), rows


def test_rows_for_a_dict_writer_are_dictionaries():
    """DictWriter.writerow收到列表会报错，不能说照样写完了。"""
    rows = seen(HANDLED, "export")
    assert rows and not any("`rows`是`[[" in given and "然后返回" in result for given, result in rows), rows


ON_DISK = '''
import json
from pathlib import Path

class DiskCache:
    def __init__(self, root):
        self.root = Path(root)

    def get(self, key, default=None):
        kept = self.root / (key + ".json")
        if not kept.is_file():
            return default
        try:
            return json.loads(kept.read_text())["value"]
        except (ValueError, KeyError):
            return default
'''


def test_what_was_read_from_the_file_is_told():
    """文件里是不是合法的JSON、有没有value这一项，都决定返回什么，不能只说文件在不在。"""
    rows = [(given, result) for given, result in seen(ON_DISK, "DiskCache.get") if "is_file`返回`True`" in given and result.endswith("然后返回`value`")]
    assert rows and all("按JSON解析出来是`{'value': value}`" in given for given, _ in rows), rows


DATED = '''
from datetime import datetime, timedelta

def due(tasks, now=None, days=7):
    now = now or datetime.now()
    soon = []
    for task in tasks:
        day = task.get("due")
        if not day:
            continue
        when = datetime.fromisoformat(day)
        if when < now:
            soon.append((task["title"], "overdue"))
        elif when - now <= timedelta(days=days):
            soon.append((task["title"], "soon"))
    return soon
'''


def test_an_error_from_something_left_unsaid_is_not_told():
    """day是什么都没说，就不能说fromisoformat一定会报TypeError：它多半是一段文字。"""
    rows = seen(DATED, "due")
    assert rows and not any("TypeError" in result and "due1}" in given for given, result in rows), rows
    assert any("ValueError" in result for _, result in rows) and any("'overdue'" in result for _, result in rows), rows


REFUSED = '''
from celery import shared_task
from flask import abort
from werkzeug.exceptions import HTTPException

def note(notes, body):
    if not body:
        abort(400)
    try:
        if body["id"] not in notes:
            abort(404)
    except HTTPException:
        return "gone"
    return notes[body["id"]]

@shared_task(bind=True)
def sync(self, uid):
    data = fetch_user(uid)
    if data is None:
        self.retry(countdown=5)
    save(uid, data)
    return "ok"
'''


def test_abort_does_not_come_back():
    """abort(400)会抛出BadRequest，后面的代码不再执行；接得住HTTPException的就接得住它。"""
    rows = seen(REFUSED, "note")
    assert any(result.endswith("抛出`BadRequest`") for _, result in rows) and any(result.endswith("返回`'gone'`") for _, result in rows), rows
    assert not any("`abort`" in given or "调用`abort`、" in result for given, result in rows), rows


def test_a_task_that_retries_does_not_go_on():
    """Celery的self.retry会抛出Retry，不会接着存一个空的再返回ok。"""
    rows = seen(REFUSED, "sync")
    assert rows and not any("self.retry`、调用`save" in result for _, result in rows), rows


BLURRED = '''
import asyncio
from enum import Enum

class Mode(Enum):
    ON = "on"
    OFF = "off"

class Switch:
    def __init__(self):
        self.mode = Mode.OFF

    def flip(self):
        self.mode = Mode.ON if self.mode is Mode.OFF else Mode.OFF
        return self.mode is Mode.ON

def route(msg):
    match msg:
        case {"type": "ping"}:
            return "pong"
        case [first, *rest]:
            return len(rest)
        case _:
            return None

async def first_ok(calls):
    tasks = [asyncio.create_task(call()) for call in calls]
    for done in asyncio.as_completed(tasks):
        try:
            return await done
        except ValueError:
            continue
    return None
'''


def test_an_unknown_shape_does_not_fall_to_the_last_case():
    """没说清msg是什么，就不能说它落到最后一支。"""
    assert ("", "返回`None`") not in seen(BLURRED, "route")


def test_an_error_in_a_task_surfaces_where_it_is_awaited():
    """call()给回的是协程，报错要等await它的时候才冒出来，接得住；几个里谁先回来说不准。"""
    rows = dict(seen(BLURRED, "first_ok"))
    assert any("抛出`ValueError`" in given and "`calls`是`[call]`" in given and result.endswith("返回`None`") for given, result in rows.items()), rows
    assert not any("[call1, call2]" in given for given in rows), rows


def test_an_enum_member_goes_by_its_name():
    rows = seen(BLURRED, "Switch.flip")
    assert any("变成`Mode.ON`" in result for _, result in rows) and not any("_value_" in result for _, result in rows), rows


BIRTHDAY = '''
import datetime as dt

def age(born, today=None):
    today = today or dt.date.today()
    years = today.year - born.year
    if (today.month, today.day) < (born.month, born.day):
        years -= 1
    return max(years, 0)
'''


def test_what_depends_on_today_says_what_day_it_is():
    """几岁跟着今天变，不写今天是哪一天，换一年再看就不对了。"""
    rows = [(given, result) for given, result in seen(BIRTHDAY, "age") if "today" not in given]
    assert rows and all("`datetime.now()`是`'2026-01-15 09:00:00'`" in given for given, result in rows if "返回" in result), rows


CHANCY = '''
import logging
import random
import uuid

def split(rows, seed=None):
    rng = random.Random(seed)
    rows = list(rows)
    rng.shuffle(rows)
    cut = len(rows) // 2
    return rows[:cut], rows[cut:]

def ticket(kind):
    return {"id": uuid.uuid4().hex, "kind": kind}

def level(name):
    return getattr(logging, name.upper(), logging.INFO)
'''


def test_what_a_seeded_shuffle_gives_is_not_guessed():
    rows = seen(CHANCY, "split")
    assert rows and not any("[row1, row2]" in given and "返回" in result for given, result in rows), rows


def test_made_up_ids_are_explained():
    rows = seen(CHANCY, "ticket")
    assert rows and all("UUID依次记作" in given for given, _ in rows), rows


def test_a_level_that_does_not_exist_falls_back():
    """logging里没有NAME1这个级别，getattr给的是后备的INFO。"""
    rows = dict(seen(CHANCY, "level"))
    assert rows["`name`是`'name1'`"] == "返回`INFO`" and rows["`name`是`'DEBUG'`"] == "返回`DEBUG`", rows


ELSEWHERE = '''
import asyncio
import io
import os
import queue
import threading
import zlib

def run_all(jobs):
    out = []
    threads = [threading.Thread(target=lambda j=j: out.append(j())) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out

def drain(items):
    q = queue.Queue()
    for i in items:
        q.put(i)
    return "empty" if q.empty() else "waiting"

def start(loop):
    threading.Thread(target=loop, daemon=True).start()
    return "started"

def squeeze(body):
    raw = zlib.compress(body)
    return raw or b"-"

def fill(pairs):
    n = 0
    for k, v in pairs.items():
        if k not in os.environ:
            os.environ[k] = str(v)
            n += 1
    return n

class Gate:
    def __init__(self):
        self.ready = asyncio.Event()
    async def wait(self, timeout=1):
        try:
            await asyncio.wait_for(self.ready.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False
'''


def test_what_another_thread_does_is_not_reported_as_nothing():
    """线程里往out加东西，替身没有真的去跑，不能说最后得到空列表。只是开一个线程就走的，照说。"""
    rows = seen(ELSEWHERE, "run_all")
    assert not any("job1" in given and "返回" in result for given, result in rows), rows
    begun = seen(ELSEWHERE, "start")
    assert any("返回`'started'`" in result for _, result in begun) and not any("`threading.Thread`抛出" in given or "`threading.Thread`没有响应" in given for given, _ in begun), begun


def test_a_queue_filled_here_is_not_called_empty():
    rows = seen(ELSEWHERE, "drain")
    assert not any("返回`empty`" in result or "返回`'empty'`" in result for _, result in rows), rows


def test_compressing_never_gives_nothing_back():
    rows = seen(ELSEWHERE, "squeeze")
    assert not any("查不到" in given or "TimeoutError" in given for given, _ in rows), rows


def test_a_name_already_in_the_environment_is_mentioned():
    rows = seen(ELSEWHERE, "fill")
    assert any("`os.environ`是`{'key1': " in given and "'key2'" not in given.split("os.environ")[1] and result == "返回`1`" for given, result in rows), rows


def test_a_fault_that_never_happened_is_not_listed():
    """asyncio.Event在这里是真的，安排它报错并不会真的报错，条件里就不能说它报了错。它内部的账本也不算改动。"""
    rows = seen(ELSEWHERE, "Gate.wait")
    assert rows and not any("ConnectionError" in given or "Event" in result for given, result in rows), rows


MODELS = '''
import asyncio
import os
from sqlalchemy import select
from .models import Project

async def find(pid, db):
    row = (await db.execute(select(Project).where(Project.id == pid, Project.gone == False))).scalar_one_or_none()
    return row.name if row else None

def port(path):
    if not os.path.exists(path):
        return 0
    return int(os.getenv("PORT", 8000))

class Pool:
    def __init__(self, tools, n=2, ttl=5):
        self.sem = asyncio.Semaphore(n)
        self.tools = {t.name: t for t in tools}
        self.wait = ttl * 60
    async def grab(self):
        await self.sem.acquire()
        return self.sem.locked()
    def pick(self, name):
        tool = self.tools.get(name)
        return tool.run() if tool else "unknown"
    def patience(self, asked):
        return max(asked, self.wait)
'''


def test_a_query_condition_is_not_a_comparison():
    """where(Project.id == pid)拼的是查询语句，哪一行符合由数据库决定，条件里不能写“Project.id是'A'”。"""
    rows = seen(MODELS, "find")
    assert any("返回`name`" in result for _, result in rows) and not any("Project." in given or "`pid`" in given for given, _ in rows), rows


def test_the_environment_only_holds_text():
    rows = seen(MODELS, "port")
    assert rows and not any(re.search(r"`os.getenv`返回`\d", given) for given, _ in rows), rows


SETTINGS = '''
import os

LIMIT = int(os.getenv("LIMIT", "100"))
HOST = os.environ.get("HOST", "localhost")

def clip(count):
    return min(count, LIMIT)

def link(path):
    return HOST + path

def home():
    return os.getenv("HOME_DIR", "/srv")

def port():
    return int(os.environ["PORT"])

def noisy():
    return "all" if os.getenv("DEBUG", "false").lower() == "true" else "few"
'''


def test_a_missing_environment_variable_gives_the_spare():
    """os.getenv(名字, 后备)没查到时给的是后备，不是None。"""
    rows = seen(SETTINGS, "home")
    assert any("`os.environ`是`{}`" in given and then == "返回`'/srv'`" for given, then in rows) and not any("None" in given + then for given, then in rows), rows


def test_a_switch_in_the_environment_is_tried_both_ways():
    """环境变量里的一段文字先转小写再比较，开着和关着都问得到。"""
    rows = seen(SETTINGS, "noisy")
    assert {then for _, then in rows} >= {"返回`'all'`", "返回`'few'`"} and not any(".lower" in given for given, _ in rows), rows


@pytest.mark.parametrize("entry", ["clip", "link", "port"])
def test_a_constant_read_from_the_environment_agrees_with_it(entry):
    """条件里不能一边写着环境变量是什么，一边又说读出来的常量是另一个数；环境变量里放的只有文字。"""
    rows = seen(SETTINGS, entry)
    assert any("`os.environ`是`{}`" in given for given, _ in rows), rows
    assert not any("`LIMIT`是" in given or "`HOST`是" in given or re.search(r"`os.environ`是`\{'\w+': (?!')", given) for given, _ in rows), rows


def test_what_is_only_passed_at_creation_is_not_called_an_attribute():
    """Semaphore(n)以后对象里没有self.n；self.tools是拿传进来的一串另做的字典。"""
    rows = seen(MODELS, "Pool.grab")
    assert any("创建对象时传入的`n`是`1`" in given and "返回`True`" in result for given, result in rows) and not any("self.n`" in given for given, _ in rows), rows
    rows = seen(MODELS, "Pool.pick")
    assert any("创建对象时传入的`tools`是" in given and ".run`" in result for given, result in rows) and not any("`self.tools`是`[" in given for given, _ in rows), rows


def test_a_default_that_is_worked_on_is_described_as_passed():
    bench = asyncio.run(build_bench(MODELS, "Pool.patience"))
    usual = [line for i in range(len(bench.scenarios)) for line in example(bench, i)["defaults"]]
    assert any("创建对象时传入的`ttl`用默认值`5`" in line for line in usual) and not any("self.ttl" in line for line in usual), usual


STEPS = '''
class Pipeline:
    def __init__(self, *steps):
        self.steps = steps

    def run(self, rows):
        out = []
        for row in rows:
            for step in self.steps:
                row = step(row)
            out.append(row)
        return out
'''


def test_steps_that_were_never_passed_are_mentioned():
    """一步都没传，才会原样交回。"""
    rows = seen(STEPS, "Pipeline.run")
    assert rows and all("创建对象时传入的`steps`是`[]`" in given for given, result in rows if "row" in result), rows


TOOLS = '''
async def call_tool(session, name):
    res = await session.call_tool(name)
    return {"failed": bool(res.isError), "content": res.content}
'''


def test_whether_it_failed_is_said_outright():
    """bool(res.isError)是真是假，要看isError是什么，条件里要写明。"""
    rows = seen(TOOLS, "call_tool")
    assert rows and all("isError=" + told in given for given, result in rows for told in ("True", "False") if f"'failed': {told}" in result and "两次" not in given and "None" not in given), rows


DIGESTS = '''
import hashlib

def short_id(url):
    return hashlib.sha256(url.encode()).hexdigest()[:12]

def tag(url, extra):
    return url + "-" + hashlib.md5(extra.key).hexdigest()[:6]

async def size(file):
    body = await file.read()
    return len(body)
'''


def test_a_cut_digest_is_the_real_one():
    """之前写成"sha256('url1')"再切前12个字，切出来的是写法，不是摘要。"""
    rows = dict(seen(DIGESTS, "short_id"))
    assert rows["`url`是`'url1'`"] == f"返回`'{hashlib.sha256(b'url1').hexdigest()[:12]}'`", rows
    rows = seen(DIGESTS, "tag")
    assert not any("md5(" in result for _, result in rows), rows


def test_what_a_file_holds_is_counted_in_letters():
    rows = seen(DIGESTS, "size")
    assert any("`file.read`返回`'" in given and "返回`5`" in result for given, result in rows) and not any("返回`[" in given for given, _ in rows), rows


COVERED = '''
import functools
import json
from backoff import on_exception

def deco(n):
    def w(fn):
        @functools.wraps(fn)
        def inner(*a, **k):
            return fn(*a, **k) * n
        return inner
    return w

@deco(3)
def g(x):
    return x + 1

def triple():
    return g(1), g.__name__

@on_exception(Exception, max_tries=3)
def fetch(url):
    return client.get(url)

def status(url):
    if not url:
        return 0
    return fetch(url).status

class Rows:
    def __init__(self, rows):
        self.rows = rows

    @functools.cached_property
    def n(self):
        return len(self.rows)

    def total(self, k):
        return self.n * k

@app.get("/items")
def item(id: int):
    return {"id": id}

def pretty():
    return json.dumps({1: True, None: 2.5}, indent=1)

def mixed():
    return json.dumps({"a": {1, 2}})
'''


def test_a_decorator_in_the_same_file_is_put_on():
    """之前把@deco(3)拿掉了再跑，说triple()返回(2, 'g')。"""
    assert seen(COVERED, "triple")[0] == ("", "返回`(6, 'g')`")


def test_a_decorator_from_elsewhere_leaves_its_function_open():
    """fetch外面套着重试，拿掉以后说它只请求一次就抛出，是错的。"""
    rows = seen(COVERED, "status")
    assert rows and not any("client.get" in given or "client.get" in result for given, result in rows), rows


def test_a_decorator_on_the_function_itself_is_owned_up_to():
    assert all("只看函数本身，不算外面套的`@on_exception`" in given for given, _ in seen(COVERED, "fetch"))
    assert not any("只看函数本身" in given for given, _ in seen(COVERED, "item"))  # 登记路由的装饰器，直接调用时还是原来那个函数


def test_a_cached_property_is_worked_out():
    rows = dict(seen(COVERED, "Rows.total"))
    assert not any("cached_property" in given for given in rows) and "返回`4`" in rows["`k`是`2`；`self.rows`是`[row1, row2]`"], rows


def test_json_text_is_laid_out_as_asked():
    assert seen(COVERED, "pretty")[0][1] == "返回`" + repr(json.dumps({1: True, None: 2.5}, indent=1)) + "`"
    assert not any("[1, 2]" in result for _, result in seen(COVERED, "mixed"))  # 集合写不成JSON，之前说写成了[1, 2]


ABSTRACT = '''
import abc
import json

class Source(abc.ABC):
    @abc.abstractmethod
    def make(self):
        pass

    def run(self, on):
        if not on:
            return "off"
        event = self.make()
        if event:
            self.api.send(event)
        return "sent"

def line(row, name: str):
    return json.dumps({"row": row, "name": name})

def again(row):
    return json.loads(json.dumps({"row": row}))["row"]
'''


def test_an_abstract_method_is_not_the_one_that_runs():
    """之前照着空的make跑，说run从不发送。真正跑的是子类里写的那一个。"""
    rows = seen(ABSTRACT, "Source.run")
    assert rows and all("'off'" in result for _, result in rows), rows


def test_an_unknown_thing_in_json_is_not_put_in_quotes():
    assert seen(ABSTRACT, "line")[0][1] == """返回`'{"row": row, "name": "name1"}'`"""
    assert not any("'row'" in result for _, result in seen(ABSTRACT, "again"))


HERE_ONLY = '''
import os
import xml.etree.ElementTree as ET
import zlib

def titles(text):
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    return [n.text for n in root.findall("item")]

def token(n: int):
    if n < 1:
        raise ValueError(n)
    return os.urandom(n)

def unpack(data):
    try:
        return zlib.decompress(data)
    except zlib.error:
        return data
'''


def test_what_never_leaves_this_machine_does_not_time_out():
    """解析一段内存里的XML、取几个随机字节，都不用等谁，不会抛出TimeoutError。XML写错了照样会报ParseError。"""
    rows = seen(HERE_ONLY, "titles")
    assert not any("TimeoutError" in given for given, _ in rows) and any("ET.ParseError" in given and result.endswith("返回`[]`") for given, result in rows), rows
    assert not any("TimeoutError" in given or "没有响应" in given for given, _ in seen(HERE_ONLY, "token"))


def test_the_same_arguments_do_not_unpack_the_second_time():
    rows = seen(HERE_ONLY, "unpack")
    assert len(rows) > 2 and not any("第1次抛出" in given or "第2次抛出" in given for given, _ in rows), rows


OR_ELSE = '''
def greet(api):
    data = api.load() or {}
    if data.get("email"):
        return "yes"
    return "no"
'''


def test_an_empty_dict_swapped_by_or_is_still_owned_up_to():
    """data = api.load() or {}：读到空的字典时换成了另一个空的，之前条件一条都不写，只说返回'no'。"""
    rows = seen(OR_ELSE, "greet")
    assert all(given for given, _ in rows) and ("`api.load`返回`{}`", "调用`api.load`，然后返回`'no'`") in rows, rows


STARTS = '''
import asyncio
from collections import deque

class Session:
    def __init__(self, api):
        self.api, self.ready = api, False
        self.token = None

    def start(self, token):
        self.ready, self.token = True, token

    def send(self, x):
        if not self.ready:
            raise RuntimeError("not started")
        return self.api.post(x)

class Worker:
    def __init__(self, handler):
        self.handler = handler
        self.jobs = asyncio.Queue()

    async def submit(self, job):
        await self.jobs.put(job)

    async def step(self):
        job = await self.jobs.get()
        return await self.handler(job)

class Recent:
    def __init__(self):
        self.items = deque(maxlen=3)

    def put(self, x):
        self.items.append(x)

    def top(self):
        return self.items[-1] if self.items else None

class Gate:
    is_open = False

    def unlock(self):
        self.is_open = True

    def enter(self):
        return "进" if self.is_open else "等"
'''


@pytest.mark.parametrize(("entry", "said"), [("Gate.enter", "`self.is_open`是`False`"), ("Session.send", "`self.ready`是`False`"), ("Worker.step", "`self.jobs`是空的"), ("Recent.top", "`self.items`是`[]`")])
def test_a_starting_state_other_methods_change_is_spelled_out(entry, said):
    """对象刚造好时还没启动、队列还是空的：之前条件是空着的，只说“抛出RuntimeError”“一直在等”，读的人会以为平常就这样。"""
    given, _ = seen(STARTS, entry)[0]
    assert said in given


SIGNED = '''
from fastapi import Header, HTTPException

async def verify(x_sig: str = Header(None)):
    if x_sig is None:
        raise HTTPException(status_code=401, detail="no signature")
    return x_sig
'''


def test_a_header_the_request_did_not_bring_is_spelled_out():
    """Header(None)：请求里没带这一项时是None，之前没写就说会报401。"""
    rows = seen(SIGNED, "verify")
    assert ("`x_sig`是`None`", "抛出`HTTPException`") in rows and all("x_sig" in given for given, _ in rows), rows


STAMPED = '''
import random
import time
import uuid
from datetime import datetime

class Task:
    def __init__(self, name):
        self.name, self.id = name, uuid.uuid4().hex
        self.created_at = datetime.now()
        self.at = time.time()

    def to_dict(self):
        return {"name": self.name, "created_at": self.created_at.isoformat()}

    def stamp(self):
        return {"name": self.name, "at": self.at, "id": self.id}

class Ticket:
    def __init__(self, name):
        self.name, self.code = name, random.randint(1000, 9999)

    def show(self):
        return f"{self.name}-{self.code}"
'''


def test_a_time_or_id_taken_while_building_the_object_is_written_down():
    """造对象时记下的时间和编号会原样出现在结果里，之前没说现在是哪一天、几点，也没说编号怎么记。"""
    for entry, said in (("Task.to_dict", ["`datetime.now()`是`'2026-01-15 09:00:00'`"]), ("Task.stamp", ["`time.time()`是`1000.0`", "UUID依次记作"]), ("Ticket.show", ["`random.randint`给出最小的那个数"])):
        rows = seen(STAMPED, entry)
        assert rows and all(word in given for given, _ in rows for word in said), rows


WINDOWS = '''
import time
import uuid

def by_card(r, user_id, limit=2, window=60):
    now = time.time()
    r.zremrangebyscore(user_id, 0, now - window)
    if r.zcard(user_id) >= limit:
        return False
    r.zadd(user_id, {uuid.uuid4().hex: now})
    return True

def by_count(r, user_id, limit=2, window=60):
    now = time.time()
    r.zremrangebyscore(user_id, "-inf", now - window)
    if r.zcount(user_id, now - window, "+inf") >= limit:
        return False
    r.zadd(user_id, {uuid.uuid4().hex: now})
    return True

def by_range(r, user_id, limit=2, window=60):
    now = time.time()
    if len(r.zrangebyscore(user_id, f"({now - window}", "+inf")) >= limit:
        return False
    r.zadd(user_id, {uuid.uuid4().hex: now})
    return True
'''


@pytest.mark.parametrize("entry", ["by_card", "by_count", "by_range"])
def test_a_sliding_window_fills_up_and_empties_again(entry):
    """两个函数都叫_within，后一个盖掉前一个，这三个有序集合的动作一做就报错，连着调用几次会怎样就都说不出来。"""
    rows = [(given, result) for given, result in seen(WINDOWS, entry) if "先连续调用2次；" in given]
    full = [result for given, result in rows if "再过" not in given]
    later = {given.split("再过")[1].split("秒")[0]: result for given, result in rows if "再过" in given}
    assert full and all("最后一次" in r and r.endswith("返回`False`") for r in full), rows
    assert later["60"].endswith("返回`True`") and later["59"].endswith("返回`False`"), later  # 正好60秒时，第一批已经不在窗口里


def test_the_ends_of_a_score_range():
    """左括号表示不含那一端。"""
    box = {"a": 1.0, "b": 2.0, "c": 3.0}
    pick, count, drop = (runner.BOXED[name][1] for name in ("zrangebyscore", "zcount", "zremrangebyscore"))
    assert pick(box, "(1", 3) == ["b", "c"] and pick(box, 1, "(3") == ["a", "b"] and pick(box, "-inf", "+inf") == ["a", "b", "c"]
    assert count(box, "(1", "(3") == 1 and count(box, 1, 3) == 3
    assert drop(box, "-inf", "(3") == 2 and box == {"c": 3.0}


def test_writing_over_what_is_there_adds_nothing_new():
    """HSET和ZADD给回的是新加了几项，改掉原来就有的那一项给回0。"""
    for name, args in (("hset", ("f", 1)), ("zadd", ({"f": 1},))):
        box = {}
        assert [runner.BOXED[name][1](box, *args) for _ in range(2)] == [1, 0]
    assert runner.BOXED["zadd"][1]({"f": 1}, {"f": 9, "g": 2}, nx=True) == 1


def test_no_name_is_given_twice_in_one_module():
    """后写的同名函数会悄悄换掉前一个。"""
    for path in Path(runner.__file__).parent.glob("*.py"):
        names = [n.name for n in ast.parse(path.read_text("utf-8")).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        assert len(names) == len(set(names)), (path.name, sorted({n for n in names if names.count(n) > 1}))


TWICE = '''
from functools import partial

from .compat import decorator

def _again(f, tries):
    while tries:
        try:
            return f()
        except Exception:
            tries -= 1
            if not tries:
                raise

def retry(tries=-1):
    @decorator
    def wrap(f, *args, **kwargs):
        return _again(partial(f, *args, **kwargs), tries)

    return wrap
'''


def test_a_decorator_written_with_the_decorator_library_is_still_run():
    """里面那层套着@decorator，这个写法认得，不能当成别处来的装饰器，一个情形都不给结论。"""
    rows = seen(TWICE, "retry")
    assert any("用`retry`装饰`f`" in given and "`f`返回" in given and result.startswith("调用`f`，然后返回") for given, result in rows), rows
    assert any("每次都抛出`TimeoutError`" in given and "停不下来" in result for given, result in rows), rows


CACHED = '''
_SEEN = {}

def put(cache, key, value):
    if key in cache:
        return False
    cache[key] = value
    return True

def fetch_page(session, url, cache, retries=2):
    if url in cache:
        return cache[url]
    for n in range(retries):
        resp = session.get(url, timeout=5)
        if resp.status_code == 200:
            cache[url] = resp.text
            return resp.text
    return None

def shared(key, load):
    if key not in _SEEN:
        _SEEN[key] = load(key)
    return _SEEN[key]

class Store:
    def __init__(self, load):
        self.load, self.cache = load, {}

    def warm(self, key, value):
        self.cache[key] = value

    def get(self, key):
        if key not in self.cache:
            self.cache[key] = self.load(key)
        return self.cache[key]
'''


@pytest.mark.parametrize("entry", ["put", "fetch_page", "shared", "Store.get"])
def test_what_was_in_the_dict_is_still_there_after_a_write(entry):
    """条件写着cache是{'all': all}，写入url以后却说cache变成{url: text}，原来那一项没了。那一项只有改动版读过，真实版本的字典里要一样有。"""
    bench = asyncio.run(build_bench(CACHED, entry))
    wrote, stated = 0, 0
    for row in bench.scenarios:
        had = {r["p"]: {k for k in r["v"] if not k.startswith("~")} for r in row["setup"] if r["k"] == "arg" and isinstance(r["v"], dict) and "~" not in r["v"]}
        for cell in {row["base"], *row["cells"].values()}:
            for name, now in (bench.outcomes[cell].get("after") or {}).items():
                keys = {k if isinstance(k, str) else "" for k, _ in now["~d"]} if "~d" in now else set(now)
                assert had.get(name, set()) <= keys, (row["setup"], bench.outcomes[cell])
                wrote, stated = wrote + 1, stated + bool(had.get(name))
    assert wrote and (stated or entry in ("shared", "Store.get"))


COMMON = '''
import base64
import hashlib
import json
import time


def cache_key(prompt, model):
    raw = json.dumps({"prompt": prompt, "model": model}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def short_id(user_id, salt=""):
    digest = hashlib.md5(f"{user_id}:{salt}".encode()).hexdigest()
    if not salt:
        return digest[:8]
    return f"{salt}-{digest[:4]}"


def sign(payload, secret):
    body = json.dumps(payload, sort_keys=True)
    mac = hashlib.sha256((body + secret).encode()).hexdigest()
    if payload.get("debug"):
        return mac
    return base64.b64encode(f"{body}.{mac}".encode()).decode()


class TokenBucket:
    def __init__(self, rate, capacity):
        self.rate, self.capacity = rate, capacity
        self.tokens = capacity
        self.last = time.monotonic()

    def allow(self):
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
        self.last = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


class TTLCache:
    def __init__(self, ttl=60):
        self.ttl = ttl
        self.data = {}

    def get(self, key):
        if key not in self.data:
            return None
        value, saved = self.data[key]
        if time.time() - saved > self.ttl:
            del self.data[key]
            return None
        return value

    def set(self, key, value):
        self.data[key] = (value, time.time())
'''


@pytest.mark.parametrize("entry", ["cache_key", "short_id"])
def test_a_slice_of_an_unknown_digest_is_not_shown(entry):
    """不知道内容时，摘要写成sha256(…)。切下前几个字，切到的是我们写的“sha256(”，不是真的摘要。出题和核对都一样。"""
    assert not [text for _, text in seen(COMMON, entry) if "sha256(" in text or "md5(" in text]
    try:
        shown = json.dumps(asyncio.run(build_deck(COMMON, entry)).outcomes, ensure_ascii=False)
    except NotAskable:
        return
    assert "sha256(" not in shown and "md5(" not in shown


def test_unknown_content_is_not_really_encoded():
    """payload里有一项不知道是什么，编出来的base64编的是替身的名字。"""
    rows = seen(COMMON, "sign")
    assert any(given.startswith("`payload`是`{}`") and "e30u" in text for given, text in rows), rows
    unknown = [text for given, text in rows if "payload_item" in given]
    assert unknown and all("b64encode(" in text or "sha256(" in text for text in unknown), unknown  # debug有值时直接给摘要


def test_when_the_bucket_was_last_filled_is_written_down():
    """令牌桶里还剩0个，这次能不能过，取决于上次是什么时候补的。"""
    rows = [given for given, _ in seen(COMMON, "TokenBucket.allow") if "`time.monotonic()`是" in given and "先" not in given]
    assert rows and all("`self.last`是`1000.0`" in given for given in rows), rows


def test_one_thing_is_written_one_way():
    """条件写'all': [1, 2]，结果里不能写成'all': all。"""
    rows = [(given, text) for given, text in seen(COMMON, "TTLCache.get") if "'all': [1, 2]" in given and "变成" in text]
    assert rows and all("'all': [1, 2]" in text for _, text in rows), rows


TREES = '''def flatten(tree):
    out = [tree["name"]]
    for child in tree.get("children", []):
        out += flatten(child)
    return out


def max_depth(root):
    if root is None:
        return 0
    return 1 + max(max_depth(root.left), max_depth(root.right))


def length(head):
    n = 0
    while head:
        n += 1
        head = head.next
    return n


class Tree:
    def __init__(self, root=None):
        self.root = root

    def has(self, val, node=None):
        node = node or self.root
        if node is None:
            return False
        if node.val == val:
            return True
        return self.has(val, node.left) if val < node.val else self.has(val, node.right)


def parse_duration(text):
    unit = text[-1]
    value = int(text[:-1])
    return value * {"s": 1, "m": 60, "h": 3600}[unit]
'''


def asked(source, entry):
    """出题用的情形：条件、结果。"""
    made = asyncio.run(build_deck(source, entry))
    return [("；".join(render.conditions(made, at)), made.outcomes[row["base"]]) for at, row in enumerate(made.scenarios)]


def test_a_tree_has_an_end():
    """树的下一层还是同样的树。没有尽头就每次都递归到底，一道题也出不了。"""
    rows = asked(TREES, "flatten")
    fine = [(given, end["v"]) for given, end in rows if end["o"] == "return"]
    assert any("children" in given for given, _ in fine) and not any("get" in given for given, _ in fine), rows
    depths = {end["v"]: given for given, end in asked(TREES, "max_depth") if end["o"] == "return"}
    assert {"0", "1", "2"} <= set(depths) and "`root`是`None`" in depths["0"], depths


def test_a_linked_list_has_an_end():
    rows = [(given, text) for given, text in seen(TREES, "length") if "返回" in text]
    assert any("`head`是`None`" in given and "`0`" in text for given, text in rows), rows
    assert any("`head.next`是`None`" in given and "`1`" in text for given, text in rows), rows


def test_an_object_made_without_its_part_says_so():
    """Tree()创建时没传root，has才会返回False。只看has的人不知道传没传。"""
    rows = [given for given, text in seen(TREES, "Tree.has") if text == "返回`False`"]
    assert rows and all("None" in given for given in rows), rows


def test_questions_are_not_all_about_errors():
    """'12'、''、'1,200'都报错，把名额占满了，'1m'这种正常的写法就出不来。"""
    rows = asked(TREES, "parse_duration")
    assert any(end["o"] == "return" for _, end in rows), rows


NUMBERS = '''import time


def half(n):
    if n > 100:
        return {"n": [n / 2], "text": f"{n / 2}"}
    return n / 2 if n else 0


class TokenBucket:
    def __init__(self, rate, capacity):
        self.rate = rate
        self.capacity = capacity
        self.tokens = capacity
        self.last = time.monotonic()

    def allow(self, n=1):
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
        self.last = now
        if self.tokens >= n:
            self.tokens -= n
            return True
        return False
'''


def plainly(text):
    return re.sub(r"(?<![\w.])(\d+)\.0(?![\w.])", r"\1", text)


def test_two_and_two_point_zero_are_one_answer():
    """心里算出来是0的人，选项里又有0又有0.0，选了0就被说成记错了。"""
    made = asyncio.run(build_deck(NUMBERS, "TokenBucket.allow"))
    for at, row in enumerate(made.scenarios):
        shown = [json.dumps(made.outcomes[o], ensure_ascii=False) for o in {row["base"], *row["cells"].values()}]
        assert len({plainly(text) for text in shown}) == len(shown), (render.conditions(made, at), shown)


def test_a_claim_about_two_covers_two_point_zero():
    bench = asyncio.run(build_bench(NUMBERS, "half"))
    assert check(bench, "n == 2", "result == 1")["status"] == "supported"
    assert check(bench, "n == 2", "result == 2")["status"] == "refuted"


def test_zero_rewritten_as_zero_is_not_a_change():
    """self.tokens原来是0，算完是0.0。"""
    rows = [text for given, text in seen(NUMBERS, "TokenBucket.allow") if "`self.tokens`是`0`" in given and "连续" not in given and "先" not in given]
    assert rows and not any("变成`0.0`" in text for text in rows), rows


def test_state_worked_out_from_the_constructor_is_written_down():
    """self.tokens = capacity。只写capacity是几，读的人不知道桶里现在还剩几个。"""
    rows = [given for given, _ in seen(NUMBERS, "TokenBucket.allow") if "先" not in given]
    assert rows and all("`self.tokens`是" in given and "`self.last`是" in given for given in rows), [g for g in rows if "self.tokens" not in g]


SPANS = '''def merge(spans):
    spans = sorted(spans, key=lambda s: s[0])
    out = []
    for start, end in spans:
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out
'''


GRADES = '''def pick_model(task, budget):
    if task == "code" and budget > 1:
        return "big"
    elif task == "chat" or budget < 0.1:
        return "small"
    return "medium"
'''


def walked(made, mind):
    """按这一种理解一路答下去，都问了哪些情形。"""
    return [render.conditions(made, a["scenario"]) for a in play(made, mind)[1]]


@pytest.mark.parametrize(("source", "entry"), [(NUMBERS, "TokenBucket.allow"), (GRADES, "pick_model")])
def test_the_same_question_is_not_asked_three_times(source, entry):
    """只换了数的题最多再问一遍。"""
    made = asyncio.run(build_deck(source, entry))
    for mind in (SELF, *(v["id"] for v in made.variants)):
        rows = walked(made, mind)
        figures = [re.findall(r"-?\d+(?:\.\d+)?", "；".join(r)) for r in rows]
        shapes = [re.sub(r"-?\d+(?:\.\d+)?", "#", "；".join(r)) for r in rows]
        for i, shape in enumerate(shapes):
            assert sum(shape == s and sum(a != b for a, b in zip(figures[i], f, strict=True)) <= 2 for s, f in zip(shapes[:i], figures, strict=False)) <= 1, rows


def test_a_span_ends_after_it_starts():
    made = asyncio.run(build_deck(SPANS, "merge"))
    first = [walked(made, mind)[:2] for mind in (SELF, *(v["id"] for v in made.variants))]
    pairs = [(int(a), int(b)) for rows in first for row in rows for a, b in re.findall(r"\[(-?\d+), (-?\d+)\]", "；".join(row))]
    assert pairs and all(a <= b for a, b in pairs), first


SHORT = '''from datetime import date


def chunk_text(text, size=500, overlap=50):
    chunks = []
    start = 0
    while start < len(text):
        chunks.append(text[start:start + size])
        start += size - overlap
    return chunks


def coupon(day=None):
    day = day or date.today()
    if day.weekday() >= 5:
        return 0.8
    return 0.9 if day.day == 1 else 1.0


def balanced(text):
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if depth < 0:
            return False
    return depth == 0


def words(content):
    return [part["text"] for part in content if part["type"] == "text"]


def age(birthday, today):
    years = today.year - birthday.year
    if (today.month, today.day) < (birthday.month, birthday.day):
        years -= 1
    return years


class Tray:
    def __init__(self, items):
        self.items = list(items)
        self.dirty = False

    def add(self, item):
        self.items.append(item)
        self.dirty = True

    def clear(self):
        if self.items:
            self.dirty = False
        self.items = []


def listen(on_text, text):
    on_text(text[:2])
    return len(text)
'''


def test_a_parameter_called_text_is_given_text():
    """text只量了长度、切了几段，也当文字来造，不造成列表。名字里带text、其实是回调的不算。"""
    rows = seen(SHORT, "chunk_text")
    assert any("`text`是`'" in given for given, _ in rows) and not any("text_item" in given for given, _ in rows), rows
    assert hints_for(cut(SHORT, "listen")) == {"text": "str"} and hints_for(cut(SHORT, "balanced")) == {"text": "str"}
    assert "content" not in hints_for(cut(SHORT, "words"))  # 一项一项是字典，不是文字


def test_months_are_numbers():
    rows = [given for given, _ in seen(SHORT, "age") if "month" in given]
    assert rows and not any(re.search(r"`\w+\.(?:month|day)`是`'", given) for given in rows), rows


def test_an_object_the_constructor_cannot_make_is_left_out():
    """Tray(None)在list(None)那里就报错，没有这样的对象。"""
    rows = [given for given, _ in seen(SHORT, "Tray.clear")]
    assert rows and not any("`items`是`None`" in given or "`self.items`是`None`" in given for given in rows), rows


def test_a_date_does_not_time_out():
    """day.weekday()只是算一下星期几，不会超时，也不会卡住。"""
    rows = seen(SHORT, "coupon")
    assert any("返回`0.8`" in text for _, text in rows) and not any("TimeoutError" in given or "没有响应" in given for given, _ in rows), rows


DRAWS = '''import random


def sample_rows(rows, n, seed=None):
    rng = random.Random(seed)
    if n >= len(rows):
        return rows
    return rng.sample(rows, n)


def fixed(rows, n=1):
    random.seed(42)
    random.shuffle(rows)
    return rows[:n]
'''


def test_drawing_too_many_fails_like_the_real_one():
    """random.sample([], -1)真的会报ValueError。自己建的随机数生成器也一样。"""
    rows = seen(DRAWS, "sample_rows")
    assert any("选中最前面的几个" in given and text == "返回`[row1]`" for given, text in rows), rows
    assert [text for given, text in rows if "`n`是`-1`" in given and "连续" not in given] and all("ValueError" in text for given, text in rows if "`n`是`-1`" in given and "None" not in given), rows


def test_a_fixed_seed_is_not_guessed():
    """定了种子，洗出来的先后是固定的，不是整个倒过来。"""
    assert not seen(DRAWS, "fixed")


def test_a_password_is_text():
    source = "def check(form):\n    if len(form.get('password', '')) < 8:\n        return 'short'\n    return 'ok'\n"
    rows = seen(source, "check")
    assert rows and not any("password_item" in given for given, _ in rows), rows
