"""条件说全了才算数：直接拿来判断真假的值要写明真假，默认就有期限的库不会一直等，前后两次说法要对得上，造不出来的情形不拿来说。"""

import asyncio
import re

import pytest
from test_true_to_life import told

from mindiff import build_bench, build_deck
from mindiff.render import conditions, describe

# ---- 拿来判断真假的值 ----

TESTED = '''import argparse
import subprocess


def last_commit(folder):
    done = subprocess.run(["git", "log", "-1"], cwd=folder, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError("git failed")
    return done.stdout


def find_root(start):
    for place in [start, *start.parents]:
        if (place / "setup.cfg").exists():
            raise LookupError(place)
    return None


def first_text(client, question):
    text = client.create(question).choices[0].text
    assert text
    print(text)
    return None


async def ask_model(client, question, stream):
    if stream:
        return await client.stream(question)
    return await client.post(question)


def cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fix", action="store_true")
    args = parser.parse_args()
    if args.fix:
        return apply_fixes()
    return 0
'''


def test_a_failed_exit_code_is_a_number():
    rows = told(TESTED, "last_commit")
    failed = [c for c, t in rows if "RuntimeError" in t and "第" not in c]
    assert failed and all(re.search("returncode=-?[1-9]", c) for c in failed)
    assert any("returncode=0" in c and re.search(r"返回`'?stdout1?'?`", t) for c, t in rows)


def test_whether_it_exists_is_yes_or_no():
    rows = told(TESTED, "find_root")
    assert any("返回`True`" in c and "LookupError" in t for c, t in rows)
    assert not any("exists_result" in c for c, _ in rows)  # 连着调用两次的，第二次也要说清


def test_what_an_assert_needs_is_said():
    printed = [c for c, t in told(TESTED, "first_text") if t.startswith("调用") and "打印" in t]
    assert printed and all("不为空" in c or "text='" in c for c in printed)


def test_a_flag_is_said_to_be_on():
    streamed = [c for c, t in told(TESTED, "ask_model") if "client.stream" in t]
    assert streamed and all("`stream`不为空" in c or "`stream`为真" in c for c in streamed)
    fixed = [c for c, t in told(TESTED, "cli") if "apply_fixes" in t]
    assert fixed and all("fix=True" in c for c in fixed)


@pytest.mark.parametrize(("lang", "words"), [("zh", ("不为空", "为真")), ("en", ("not empty", "is true", "truthy", "is set"))])
def test_questions_say_it_too(lang, words):
    deck = asyncio.run(build_deck(TESTED, "ask_model", lang=lang))
    streamed = [conditions(deck, i) for i, row in enumerate(deck.scenarios) if any("client.stream" in e[1] for e in deck.outcomes[row["base"]]["e"])]
    assert streamed and all(any("stream" in c and any(w in c for w in words) for c in told_) for told_ in streamed), streamed


PAGES = '''
def fetch_all(client, most=5):
    items, cursor = [], None
    for _ in range(most):
        page = client.list(cursor)
        items.extend(page["items"])
        cursor = page["next"]
        if not cursor:
            break
    return items
'''


@pytest.mark.parametrize(("lang", "whole"), [("zh", "到`next6`都不为空"), ("en", "each of `next1` to `next6` is not empty")])
def test_many_of_a_kind_are_said_in_one_line(lang, whole):
    bench = asyncio.run(build_bench(PAGES, "fetch_all", lang))
    listed = [describe(row, lang) for row in bench.scenarios]
    assert any(any(whole in c for c in cs) for cs in listed)
    assert not any(sum("next" in c and ("不为空" in c or "not empty" in c) for c in cs) > 1 for cs in listed)
    assert not any(any("`next`" in c for c in cs) and not any("client.list" in c for c in cs) for cs in listed), "没叫过的调用，它给回来的东西不用提"


# ---- 默认就有期限的库 ----

WAITING = '''import asyncio

import aiohttp
import httpx
import requests
from openai import OpenAI


async def status(url):
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as reply:
                return await reply.json()
    except Exception:
        return "offline"


async def patient(url):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None)) as session:
        async with session.get(url) as reply:
            return await reply.json()


def fetch(url):
    try:
        return httpx.get(url).json()
    except httpx.TimeoutException:
        return "slow"


def fetch_forever(url):
    with httpx.Client(timeout=None) as client:
        return client.get(url).text


def fetch_plain(url):
    return requests.get(url).json()


class Bot:
    def __init__(self):
        self.client = OpenAI()

    def ask(self, text):
        try:
            return self.client.responses.create(input=text).output_text
        except Exception:
            return "sorry"
'''


def silent(source, entry):
    return [t for c, t in told(source, entry) if "没有响应" in c and "连续" not in c]


@pytest.mark.parametrize(("entry", "ends"), [("status", "'offline'"), ("fetch", "'slow'"), ("Bot.ask", "'sorry'")])
def test_a_library_with_a_limit_gives_up(entry, ends):
    results = [t for _, t in told(WAITING, entry)]
    assert not any("一直卡住" in t or "一直卡在" in t for t in results)
    assert any(ends in t for t in results)


@pytest.mark.parametrize("entry", ["patient", "fetch_forever", "fetch_plain"])
def test_without_a_limit_it_waits(entry):
    assert any("一直卡在" in t for t in silent(WAITING, entry))


# ---- 环境变量 ----

SETTINGS = '''import os


class Settings:
    def __init__(self, region, retries, bucket):
        self.region = region
        self.retries = retries
        self.bucket = bucket

    @classmethod
    def load(cls):
        hours = [int(x) for x in os.getenv("QUIET_HOURS", "1,2").split(",")]
        return cls(os.getenv("REGION", "eu"), int(os.getenv("RETRIES", "3")) + len(hours), os.getenv("BUCKET"))


def database_url():
    host = os.getenv("DB_HOST")
    port = os.environ.get("DB_PORT", "5432")
    if not host:
        raise RuntimeError("DB_HOST is not set")
    return f"postgres://{host}:{port}"


def all_set(names):
    for name in names:
        value = os.getenv(name)
        if not value or value == "NOT_SET":
            return False
    return True
'''


@pytest.mark.parametrize("entry", ["Settings.load", "database_url"])
def test_settings_are_given_by_name(entry):
    rows = told(SETTINGS, entry)
    assert rows and not any("getenv`返回" in c or "getenv`每次" in c or "self." in c for c, _ in rows)
    assert not any("getenv" in t for _, t in rows)
    assert any("os.environ" in c for c, _ in rows)


def test_an_unknown_name_is_still_looked_up():
    rows = told(SETTINGS, "all_set")
    assert any("`True`" in t for c, t in rows if "getenv1" in c) and any("NOT_SET" in c and "`False`" in t for c, t in rows)


# ---- 写出来的结果 ----

WRITTEN = '''import json

import requests


def status(url):
    return json.dumps(requests.get(url).json(), indent=2)


def report(jobs):
    rows = [{"id": job["id"], "title": job["title"], "priority": job["priority"], "agent": "planner-agent", "state": "waiting for a free worker"} for job in jobs]
    print(json.dumps({"assignments": rows, "total": len(rows)}, indent=2))
    return len(rows)
'''


def test_text_made_from_unknown_data_says_how_it_was_made():
    results = [t for _, t in told(WRITTEN, "status")]
    assert any("json.dumps(data, indent=2)" in t for t in results) and not any("`'data'`" in t for t in results)


def test_a_long_printout_says_there_is_more():
    long = [t for c, t in told(WRITTEN, "report") if "assignments" in t and "'title': title1" in c]
    assert long and all("中间省略" in t for t in long)


# ---- 第一次留下的变化 ----

TWICE = '''import os
import sqlite3
import zipfile


def unpack(archive, folder):
    with zipfile.ZipFile(archive) as box:
        box.extractall(folder)
    os.remove(archive)
    return True


def rotate(log):
    if os.path.exists(log):
        os.replace(log, log + ".old")
        return "moved"
    return "nothing"


def claim(tx, path):
    link = sqlite3.connect(path)
    try:
        link.execute("CREATE TABLE IF NOT EXISTS spent (tx TEXT PRIMARY KEY)")
        link.execute("INSERT INTO spent VALUES (?)", (tx,))
        link.commit()
        return "claimed"
    finally:
        link.close()


def note(link, text):
    link.execute("INSERT INTO notes VALUES (?)", (text,))
    return "kept"


class Guard:
    def init_app(self, app):
        self.app = app

        @app.route("/ping")
        def ping():
            return "pong"
'''


def twice(entry):
    return [t for c, t in told(TWICE, entry) if "连续调用两次" in c]


@pytest.mark.parametrize(("entry", "result"), [("unpack", "`True`"), ("rotate", "`'moved'`"), ("claim", "`'claimed'`")])
def test_the_second_call_sees_what_the_first_did(entry, result):
    assert not any(t.count(result) == 2 for t in twice(entry))
    assert any(result in t for _, t in told(TWICE, entry))


def test_the_same_note_can_be_kept_twice():
    assert any(t.count("`'kept'`") == 2 for t in twice("note"))


def test_the_same_route_is_not_registered_twice():
    assert not twice("Guard.init_app")


# ---- 造不出来的 ----

MADE_UP = '''import os
import random
import subprocess

from flask import request

from .rows import clean, grade


class Settings:
    region = "eu"


def pick_row(page, wanted):
    page.wait_for_selector("tr.item")
    rows = page.locator("tr.item")
    for i in range(rows.count()):
        if wanted in rows.nth(i).inner_text():
            return i
    return None


def roll(rng, names):
    return {name: rng.uniform(1.0, 9.0) + rng.choice((1, 2)) for name in names}


def digest(store, day):
    alerts = store.get_alerts(day)
    return len([a for a in alerts if a["open"]])


def owner(store, day):
    found = store.get_owners(day)
    return "nobody" if found is None else len(found)


def token():
    return request.headers.get("X-TOKEN", "").strip() or "missing"


def changed(folder):
    out = subprocess.run(["git", "diff"], cwd=folder, capture_output=True)
    return [p.decode() for p in out.stdout.split(b"\\n") if p]


def names(folder):
    return [os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".txt")]


def archive_key(order):
    return f"orders/{order.created_at:%Y}/{order.order_id}.json"


def export(rows, sink):
    kept = [r["id"] for r in rows if r["ok"]]
    return len(kept), len(sink.write_rows(kept))


def flat(root):
    return [os.path.join(base, name) for base, _, files in os.walk(root) for name in files]


def graded(rows):
    return [{**row, "grade": grade(row["score"])} for row in clean(rows)]


def titles(catalog, wanted):
    return [catalog()[k]["title"] for k in sorted(wanted) if k in catalog()]


def region():
    return Settings.from_file("a.toml").region
'''


@pytest.mark.parametrize(("entry", "calls"), [("pick_row", ("page.locator", "locator_result.nth")), ("roll", ("rng.uniform", "rng.choice"))])
def test_what_only_happens_in_memory_cannot_time_out(entry, calls):
    rows = told(MADE_UP, entry)
    assert rows and not any(re.search(rf"`{re.escape(call)}`(?:每次都|第1次)?(?:抛出|没有响应|返回`None`)", c) for c, _ in rows for call in calls)


def test_a_draw_stays_inside_its_range():
    rows = [c for c, _ in told(MADE_UP, "roll") if "rng.uniform" in c]
    assert rows and not any(re.search(r"rng\.uniform`(?:每次都|第\d次)?返回`(?:0|None)`|rng\.choice`(?:每次都|第\d次)?返回`(?:0|3|None)`", c) for c in rows)


def test_a_list_of_things_is_empty_not_none():
    rows = told(MADE_UP, "digest")
    assert any("返回`[]`" in c and "`0`" in t for c, t in rows) and not any("`None`" in c and "get_alerts" in c for c, _ in rows)
    assert any("`None`" in c and "nobody" in t for c, t in told(MADE_UP, "owner"))  # 代码自己防着None的，照样看


def test_a_header_is_text_or_missing():
    rows = told(MADE_UP, "token")
    assert any("missing" in t for _, t in rows) and not any("None" in c for c, _ in rows)


def test_a_child_process_prints_bytes():
    rows = told(MADE_UP, "changed")
    assert any("stdout=b'" in c and "['stdout1']" in t for c, t in rows) and not any("stdout='" in c for c, _ in rows)


def test_an_empty_path_cannot_be_listed():
    rows = told(MADE_UP, "names")
    assert any("'folder1/x.txt'" in t for _, t in rows) and not any("`folder`是`''`" in c and "listdir`返回" in c for c, _ in rows)


def test_a_formatted_date_is_a_date():
    rows = told(MADE_UP, "archive_key")
    assert any("{created_at:%Y}" in t for _, t in rows) and not any("ValueError" in t for _, t in rows)


def test_nothing_in_nothing_out():
    rows = [c for c, _ in told(MADE_UP, "export") if "`rows`是`[]`" in c and "连续" not in c]
    assert rows and not any("write_rows_result" in c for c in rows)


def test_a_folder_is_walked_once():
    walked = [c for c, _ in told(MADE_UP, "flat") if "folder1/sub1" in c]
    assert walked and not any(re.search(r"\['folder1', .*\['folder1', ", c) and "连续" not in c for c in walked)


def test_our_own_helper_gives_what_we_read():
    rows = told(MADE_UP, "graded")
    assert any("'score': score" in c for c, _ in rows) and not any("KeyError" in t for _, t in rows)


def test_asked_for_by_key_is_a_dict():
    rows = told(MADE_UP, "titles")
    assert rows and not any("IndexError" in t or "catalog`返回`[" in c or "catalog`每次都返回`[" in c for c, t in rows)


def test_a_class_method_that_builds_does_not_give_none():
    assert not any("from_file`返回`None`" in c for c, _ in told(MADE_UP.replace("class Settings:\n    region = \"eu\"", "from config import Settings"), "region"))
