"""情形里安排的事，要在现实里真会发生；写出来的条件，要够看的人自己推出结果。"""

import asyncio
import re

import pytest

from mindiff import NotAskable, build_bench
from mindiff.claims import example, perform, plan

run = asyncio.run


def told(source, entry):
    """每个情形的条件和结果，去掉反引号，写成“条件 => 结果”。"""
    bench = run(build_bench(source, entry))
    return ["；".join(e["conditions"]).replace("`", "") + " => " + e["text"].replace("`", "") for e in (example(bench, i) for i in range(len(bench.scenarios)))]


# ---- 时钟会往前走，就写明会往前走 ----

WAITS = '''import asyncio
import time


def stamp(job, retries=2):
    for _ in range(retries):
        if job.start():
            return {"at": time.time()}
        time.sleep(5)
    return None


async def until(limit, probe):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit
    while loop.time() < deadline:
        if await probe.fetch():
            return True
        await asyncio.sleep(1)
    return False


async def left(deadline, feed):
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        return None
    return await feed.receive()


def shot(page):
    page.goto("https://example.com")
    began = time.time()
    page.wait_for_timeout(3000)
    return time.time() - began
'''


def test_a_clock_that_moves_is_written_as_moving():
    rows = [r for r in told(WAITS, "stamp") if "1005.0" in r]
    assert rows and all("time.time()从1000.0开始，等几秒就走几秒" in r for r in rows), rows


def test_a_clock_that_never_moves_keeps_its_plain_number():
    rows = [r for r in told(WAITS, "until") if r.startswith("limit是0；") and "连续调用" not in r]
    assert rows and any("time()是1000.0" in r for r in rows), rows


def test_the_clock_of_the_event_loop_is_written_too():
    rows = [r for r in told(WAITS, "until") if r.endswith("然后返回False") and "等待" in r]
    assert rows and all("time()从1000.0开始，等几秒就走几秒" in r for r in rows), rows


def test_a_result_that_depends_on_the_hour_says_what_time_it_is():
    rows = [r for r in told(WAITS, "left") if r.endswith("返回None") and "receive" not in r]
    assert rows and all("time()是1000.0" in r for r in rows), rows


def test_waiting_inside_a_page_moves_the_clock():
    rows = told(WAITS, "shot")
    assert any(r.endswith("返回3.0") for r in rows) and not any(r.endswith(("返回0.0", "返回0")) for r in rows), rows


# ---- 不会等、不会出这种错的调用，不安排 ----

LOCAL = '''import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import requests


def noise(model, n):
    data = np.random.rand(n, 3)
    if not n:
        return None
    return model.predict(data)


def token(xpath_result):
    found = xpath_result.get()
    if not found:
        return None
    return found.strip()


def header(response):
    found = response.headers.getlist("Set-Cookie")
    return {"n": len(found)} if found else {}


def queue(rows):
    for row in rows["queues"]:
        if row.get("name") == "main":
            return row.get("size")
    return 0


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except (TimeoutError, FileNotFoundError):
        return None


def cache():
    where = Path.home() / ".cache"
    where.mkdir()
    return where.is_dir()


def started(command):
    try:
        process = subprocess.Popen(command)
    except subprocess.TimeoutExpired:
        return "late"
    return process.pid


def fetch(url):
    try:
        response = requests.get(url, timeout=3)
        response.raise_for_status()
    except (requests.HTTPError, requests.Timeout):
        return None
    return response.text


def table(pd, path):
    frame = pd.read_csv(path)
    return None if frame.empty else frame


def names(folder):
    return [n for n in os.listdir(folder) if n.startswith("a")]
'''


@pytest.mark.parametrize(("entry", "never"), [
    ("noise", r"numpy\.random\.rand(抛出|没有响应)"),
    ("token", r"xpath_result\.get(抛出|没有响应)"),
    ("header", r"headers\.getlist(抛出|没有响应)"),
    ("queue", r"\.get(抛出|没有响应)"),
    ("read", r"(open|read)(抛出TimeoutError|没有响应)"),
    ("cache", r"home抛出(?!RuntimeError)|mkdir(抛出TimeoutError|没有响应)|is_dir抛出"),
    ("started", r"Popen(抛出subprocess\.TimeoutExpired|抛出TimeoutExpired|抛出TimeoutError|没有响应)"),
    ("table", r"read_csv(抛出TimeoutError|没有响应)"),
    ("fetch", r"raise_for_status抛出(?!requests\.HTTPError)"),
])
def test_a_call_that_cannot_fail_that_way_is_not_made_to(entry, never):
    rows = told(LOCAL, entry)
    assert rows and not [r for r in rows if re.search(never, r)], rows


@pytest.mark.parametrize(("entry", "still"), [
    ("read", "open抛出FileNotFoundError"),
    ("table", "read_csv抛出FileNotFoundError"),
    ("cache", "mkdir抛出PermissionError"),
    ("started", "Popen抛出FileNotFoundError"),
    ("fetch", "requests.get抛出requests.Timeout"),
    ("fetch", "raise_for_status抛出requests.HTTPError"),
])
def test_what_really_can_go_wrong_is_still_arranged(entry, still):
    rows = told(LOCAL, entry)
    assert any(still in r for r in rows), rows


def test_a_name_in_a_folder_is_text():
    rows = told(LOCAL, "names")
    assert not any("listdir_result" in r for r in rows) and any(re.search(r"os\.listdir(每次都)?返回\['", r) for r in rows), rows


# ---- 库调用不会凭空返回None ----

EMPTY = '''def deploy(api, body):
    made = api.create_deployment(body)
    return made.metadata.name


def page_title(context, url):
    page = context.new_page()
    page.goto(url)
    return page.title


def owner(users, key):
    user = users.find_one(key)
    return user.name


def checked(api, body):
    made = api.create_deployment(body)
    if made is None:
        return "none"
    return made.metadata.name
'''


@pytest.mark.parametrize(("entry", "path"), [("deploy", "create_deployment"), ("page_title", "new_page")])
def test_a_call_that_makes_something_does_not_give_none(entry, path):
    rows = told(EMPTY, entry)
    assert rows and not [r for r in rows if re.search(path + r"(查不到，)?返回None", r)], rows


@pytest.mark.parametrize(("entry", "path"), [("owner", "find_one"), ("checked", "create_deployment")])
def test_a_lookup_or_a_checked_call_still_gives_none(entry, path):
    rows = told(EMPTY, entry)
    assert any(re.search(path + r"(查不到，)?返回None", r) for r in rows), rows


# ---- 一个情形里的条件不能互相打架 ----

CLASH = '''import numpy as np


class Spider:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def payload(self):
        if not (country := self.kwargs.get("country")):
            raise ValueError("国家没有给")
        return {"code": country.upper()}


def prices(api):
    rows = []
    for coin, data in api.items():
        rows.append({"coin": coin, "usd": data["usd"]})
    return rows


def crop(image):
    if image.ndim == 3:
        return image.shape[0]
    return None


def patch(data, n):
    if data.shape[0] < n:
        return None
    return data[:n, :, :, :]
'''


def test_what_was_taken_out_of_an_empty_dict_is_not_also_given():
    rows = told(CLASH, "Spider.payload")
    assert rows and not [r for r in rows if "self.kwargs是{}" in r and re.search(r"；country是", r)], rows


def test_the_first_of_each_pair_can_be_a_key():
    rows = [r for r in told(CLASH, "prices") if "'usd'" in r]
    assert any("[['key1'" in r for r in rows) and not [r for r in rows if re.search(r"\[\[[^'\]]", r)], rows


def test_ndim_and_shape_agree():
    rows = told(CLASH, "crop")
    for row in rows:
        found = re.search(r"ndim(?:=|是)(\d+).*?shape(?:=|是)\[(.*?)\]", row)
        assert not found or int(found[1]) == len([x for x in found[2].split(",") if x.strip()]), row


def test_a_shape_is_as_long_as_the_subscripts_need():
    for row in told(CLASH, "patch"):
        found = re.search(r"shape(?:=|是)\[(.*?)\]", row)
        assert not found or len([x for x in found[1].split(",") if x.strip()]) >= 4, row


# ---- 写出来的条件和数要对得上 ----

SPOKEN = '''import statistics


def spread(prices):
    if len(prices) < 2:
        return 0.0
    moves = [(b - a) / a for a, b in zip(prices, prices[1:])]
    return statistics.pstdev(moves)


def third(a, b):
    if b > 2:
        return a
    return b / 4


def cached(store):
    saved = store.load()
    if "token" in saved["cookies"]:
        return saved
    return None


def ratio(spec, sizes):
    rows = spec["targets"]
    total = 0
    for row in rows:
        if row.get("kind") == "worker":
            total += sizes.count() / row["metrics"][0].get("target").get("average")
    return total


def graph(tf):
    current = tf.get_default_graph()
    current.finalize()
    return current
'''


def test_a_rounded_number_says_so():
    rows = [r for r in told(SPOKEN, "spread") if re.search(r"返回(约)?0\.\d{4,}", r)]
    assert rows and all("返回约0." in r for r in rows), rows


def test_a_number_written_in_full_does_not_say_about():
    assert not any("约" in r for r in told(SPOKEN, "third"))


def test_whether_the_key_is_there_is_written_down():
    rows = [r for r in told(SPOKEN, "cached") if r.endswith("然后返回record")]
    assert rows and all("'token'" in r for r in rows), rows


def test_a_number_read_deep_inside_is_written_down():
    rows = [r for r in told(SPOKEN, "ratio") if re.search(r"调用sizes\.count，然后返回约?\d", r)]
    assert rows and all("'average'" in r for r in rows), rows


def test_a_single_object_is_not_given_anew():
    try:
        rows = told(SPOKEN, "graph")
    except NotAskable:
        return
    assert not [r for r in rows if "get_default_graph第1次返回" in r], rows


# ---- 说话的人把字节串写成了文字 ----

RECORDS = '''import subprocess


def listed(ref):
    done = subprocess.run(["git", "ls-tree", ref], stdout=subprocess.PIPE)
    found = []
    for record in done.stdout.split(b"\\0"):
        if not record:
            continue
        meta, path = record.split(b"\\t", 1)
        mode, kind, name = meta.split(b" ")
        if mode == b"120000":
            raise RuntimeError("不收符号链接")
        found.append(path.decode())
    return found
'''


@pytest.mark.parametrize("written", [r"b'120000 blob abc\tpath\0'", r'b"120000 blob abc\tpath\0"', "120000 blob abc\tpath\0"])
def test_bytes_written_as_text_are_taken_as_bytes(written):
    bench = run(build_bench(RECORDS, "listed"))
    found = run(perform(bench, [plan(bench, {"args": {"ref": "HEAD"}, "returns": {"subprocess.run": {"stdout": written}}})]))
    assert found["scenarios"], found["why"]
    assert [found["outcomes"][s["base"]]["v"] for s in found["scenarios"]] == ["RuntimeError"]


def test_text_that_only_starts_like_bytes_is_left_alone():
    source = "def head(line):\n    if line.startswith('b'):\n        return line[:4]\n    return None\n"
    bench = run(build_bench(source, "head"))
    for written, seen in (("b'ab", "\"b'ab\""), ("bark", "'bark'")):
        found = run(perform(bench, [plan(bench, {"args": {"line": written}})]))
        assert [found["outcomes"][s["base"]]["v"] for s in found["scenarios"]] == [seen], found


# ---- 改动版里加了超时、套了try，不等于原来那个调用就会超时 ----


def test_a_changed_version_does_not_invent_trouble():
    rows = told("def pick(tree):\n    node = tree.get()\n    if not node:\n        return None\n    return node.strip()\n", "pick")
    assert rows and not [r for r in rows if re.search(r"tree\.get(每次都|第\d次)?(抛出|没有响应)", r)], rows


# ---- 查几列是语句里写死的 ----

TABLE = '''def latest(db):
    rows = db.execute("SELECT coin, price, cap, at FROM market").fetchall()
    return [{"coin": row[0], "price": row[1], "cap": row[2], "at": row[3]} for row in rows]


def one(db, key):
    row = db.execute("SELECT coin, price, cap FROM market WHERE coin = ?", (key,)).fetchone()
    if row is None:
        return None
    return row[2]


def prices(db):
    rows = db.execute("SELECT price FROM market").fetchall()
    return [row[0] for row in rows][::-1]


def pairs(db):
    rows = db.execute("SELECT coin, price FROM market").fetchall()
    return {coin: price for coin, price in rows}
'''


@pytest.mark.parametrize("entry", ["latest", "one", "prices", "pairs"])
def test_a_row_has_the_columns_the_code_reads(entry):
    rows = told(TABLE, entry)
    assert len(rows) > 1 and not [r for r in rows if "IndexError" in r], rows


def test_a_row_of_one_column_has_one():
    rows = [r for r in told(TABLE, "prices") if "fetchall返回[[" in r or "fetchall每次都返回[[" in r]
    assert rows and not [r for r in rows if re.search(r"\[\w+, \w+\]\]? *[=,；]", r.partition(" => ")[0])], rows
