"""当场核对要的是跑得起来。live只放宽能不能跑，替代码补上的东西都要写进情形里；没开的时候一切照旧，脑内代码的题面和说法不受影响。"""

import asyncio

import pytest

from mindiff.analysis import NotAskable
from mindiff.claims import BadProperty, build_bench, extend, perform, plan, rooms
from mindiff.witness import told

SPIDER = '''
from main.settings import URLS

class Spider:
    table = URLS

    def __init__(self, country):
        self.country = country

    def go(self, page):
        token = page.xpath("x").get()
        if token is None:
            return None
        return self.table[self.country] + token

    async def start(self):
        base = self.table.get(self.country)
        if not base:
            raise ValueError("country")
        yield base
'''


def bench_of(source, entry, live=True):
    return asyncio.run(build_bench(source, entry, live=live))


def ran(bench, *wishes):
    done = asyncio.run(perform(bench, [plan(bench, w) for w in wishes]))
    whole = extend(bench, done)
    return [told(whole, i) for i in range(len(bench.scenarios), len(whole.scenarios))], done["why"]


def test_a_class_built_from_a_constant_we_never_saw():
    """类里写着table = URLS，URLS是从没读到的文件里导入的。给它的值要写进情形。"""
    bench = bench_of(SPIDER, "Spider.go")
    assert "page.xpath().get" in bench.names()["calls"]
    rows, why = ran(bench, {"returns": {"page.xpath().get": "tok"}})
    assert not why and len(rows) == 1 and "URLS" in rows[0].partition(" → ")[0] and "tok" in rows[0].partition(" → ")[2]


def test_what_an_async_generator_gives_out():
    bench = bench_of(SPIDER, "Spider.start")
    seen = [told(bench, i) for i in range(len(bench.scenarios))]
    assert any("产出" in s for s in seen) and any("ValueError" in s for s in seen)


MAIL = '''
from email.mime.multipart import MIMEMultipart
import smtplib

def send(cfg, body):
    msg = MIMEMultipart()
    msg["To"] = cfg.to
    msg.attach(body)
    smtplib.SMTP(cfg.host).send_message(msg)
    return True
'''

BOARD = '''
def column(board):
    for i in range(board.shape[0]):
        row = board[i]
        if row[0] == 1:
            return i
'''

PURGE = '''
def purge(known, path):
    with open(path) as f:
        for name in [line.rstrip() for line in f]:
            known.discard(name)
    return len(known)
'''

DENSE = '''
import nn

def forward(x):
    return nn.Dense(256)(x)
'''

RETRIED = '''
import tenacity

class Client:
    def __init__(self, session):
        self.session = session

    @tenacity.retry(stop=tenacity.stop_after_attempt(3))
    async def send(self, url):
        return await self.session.get(url)

    async def follow(self, name):
        reply = await self.send("/following/" + name)
        return reply.status == 204
'''

PEEKING = '''
class Field:
    """x"""

    def __repr__(self):
        return self.__class__.__name__

    def dump(self):
        return vars(self)

    def label(self, text):
        return self.__class__.__name__ + ":" + text.strip()
'''


@pytest.mark.parametrize("source, entry, arg", [(MAIL, "send", "MIMEMultipart"), (BOARD, "column", "board"), (PURGE, "purge", "known")])
def test_one_thing_used_in_two_ways(source, entry, arg):
    """先存了一项又取了属性，或者先逐项读又调了集合才有的方法：不能头一回猜成字典、列表就一直当它是。"""
    rows, why = ran(bench_of(source, entry), {})
    assert not why and len(rows) == 1 and "AttributeError" not in rows[0] and "TypeError" not in rows[0]
    if entry != "send":
        assert arg in rows[0].partition(" → ")[0]


def test_a_made_up_name_for_what_comes_back():
    """检查员随手写的dense_result说的是给回来的那样东西，不是一段文字。代码拿它当函数调用时，情形里写的也是那样东西。"""
    rows, why = ran(bench_of(DENSE, "forward"), {"returns": {"nn.Dense": "dense_result"}})
    assert not why and len(rows) == 1 and "TypeError" not in rows[0] and "'dense_result'" not in rows[0]
    rows, why = ran(bench_of(DENSE, "forward"), {"returns": {"nn.Dense": "two words"}})
    assert not rows and "TypeError" in why


def test_a_helper_wrapped_by_someone_elses_decorator():
    """@retry怎么重试这里看不到，那就把套好以后的整个方法当成外部调用，它给回什么写进情形。"""
    bench = bench_of(RETRIED, "Client.follow")
    assert "self.send" in bench.names()["calls"]
    rows, why = ran(bench, {"returns": {"self.send": {"status": 204}}}, {"raises": {"self.send": "TimeoutError"}})
    assert not why and len(rows) == 2 and "204" in rows[1] and "True" in rows[1] and "TimeoutError" in rows[0]


def test_something_unsafe_elsewhere_in_the_class():
    """别的方法里有不能执行的写法，和要核对的这个方法没有关系。要核对的就是它时照旧拒绝。"""
    rows, why = ran(bench_of(PEEKING, "Field.label"), {"args": {"text": " a "}})
    assert not why and "Field:a" in rows[0]
    with pytest.raises(NotAskable):
        bench_of(PEEKING, "Field.dump")


WINDOW = '''
from qt import QWidget
from about import __website__

class Window(QWidget):
    area = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.band = None

    def grow(self, event):
        self.band.resize(event.pos(), self.area.size())
        return super().moved(event)

    def about(self):
        return "see " + str(__website__)
'''

ALBUMS = '''
def paths(albums):
    out = []
    for album in albums:
        if album.cover:
            out += [(album.cover, url) for url in album]
    return out
'''


def test_fields_other_methods_fill_in_later():
    """构造时先放None、别的方法才填上的字段，填好以后才会走到这个方法。情形里要写明它不是None。上一级类的方法看不到，算一次外部调用。"""
    bench = bench_of(WINDOW, "Window.grow")
    rows, why = ran(bench, {"returns": {"super().moved": 7}})
    given = rows[0].partition(" → ")[0]
    assert not why and "self.band" in given and "self.area" in given and "7" in rows[0].partition(" → ")[2]
    rows, _ = ran(bench, {"args": {"self.band": None}})
    assert not rows  # 检查员写明是None的，不替他改


def test_a_name_that_only_looks_special():
    assert not ran(bench_of(WINDOW, "Window.about"), {})[1]


def test_read_item_by_item_and_by_attribute():
    rows, why = ran(bench_of(ALBUMS, "paths"), {"args": {"albums": [{"cover": "a"}]}}, {})
    assert not why and len(rows) == 2 and any("个元素" in r for r in rows)


RAISES = '''
from errors import not_found

def load(store, key):
    try:
        row = store.get(key)
    except TimeoutError:
        raise not_found("slow")
    if row is None:
        raise not_found(key)
    return row

def wrapped(store, key):
    try:
        if store.get(key) is None:
            raise not_found(key)
    except KeyError:
        return "gone"
'''

CACHE = '''
from django.db import models

class Cache(models.Model):
    @classmethod
    def refresh(cls, names):
        for name in names:
            Cache.objects.create(name=name)
        return cls.objects.count()
'''


def test_an_exception_made_by_someone_elses_function():
    """raise not_found(...)抛出的是哪一种异常看不到，说得出的只有它是not_found给的。中途可能被except接住时，不下结论。"""
    rows, why = ran(bench_of(RAISES, "load"), {"returns": {"store.get": None}})
    assert not why and "not_found" in rows[0].partition(" → ")[2] and "TypeError" not in rows[0]


def test_what_a_class_inherits_from_somewhere_else():
    rows, why = ran(bench_of(CACHE, "Cache.refresh"), {"args": {"names": ["a"]}, "returns": {"Cache.objects.count": 3}})
    assert not why and "Cache.objects.create" in rows[0] and rows[0].endswith("`3`")


@pytest.mark.parametrize("source, shown", [
    ("def ends(path):\n    return path.split(b'/')[-1] == b'x'\n", "b'"),
    ("def pairs(store):\n    a, b, c = store.read()\n    return c\n", "read"),
    ("def free(base):\n    n = 1\n    while (base / str(n)).exists():\n        n += 1\n    return n\n", "exists"),
])
def test_bytes_and_how_many_pieces(source, shown):
    rows, why = ran(bench_of(source, source[4:source.index("(")]), {})
    assert not why and shown in rows[0].partition(" → ")[0] and "Error" not in rows[0]


def test_nothing_changes_unless_asked():
    bench = bench_of(SPIDER, "Spider.go", live=False)
    assert not any("tok" in told(bench, i) or "URLS" in told(bench, i) for i in range(len(bench.scenarios)))
    for source, entry in ((SPIDER, "Spider.start"), (RETRIED, "Client.follow"), (PEEKING, "Field.label")):
        with pytest.raises(NotAskable):
            bench_of(source, entry, live=False)


SETTINGS = '''import os
from collections import OrderedDict

from .config import RETRIES, store

HOST = os.getenv("API_HOST", "http://localhost")
SIZE = int(os.environ.get("SIZE", "3"))
KINDS = ("a", "b")
_cache = OrderedDict()
_last = None


def fetch(key):
    if key in _cache:
        return _cache[key]
    if not HOST:
        raise ValueError("no host")
    if RETRIES > 2 or len(key) > SIZE:
        return "late"
    row = store.get(key)
    left = len(key) + SIZE
    return row.name if left > 3 else None


def bare():
    return [k.upper() for k in KINDS]
'''


@pytest.mark.parametrize("name,value,shown", [
    ("API_HOST", "", "ValueError"), ("HOST", "", "ValueError"), ("os.getenv('API_HOST')", "", "ValueError"), ('os.environ["API_HOST"]', "", "ValueError"),
    ("SIZE", 1, "late"), ("RETRIES", 5, "late"), ("_cache", {"abc": 7}, "返回`7`"),
])
def test_names_outside_the_function(name, value, shown):
    """环境变量的几种写法、由它算出来的常量、导入的常量、模块里的缓存，都摆得上，并且写进情形。"""
    rows, why = ran(bench_of(SETTINGS, "fetch"), {"args": {"key": "abc", "RETRIES": 1, "SIZE": 3, "row": {"name": "x"}, name: value}})
    assert not why and len(rows) == 1 and shown in rows[0], (rows, why)


def test_what_comes_back_put_under_the_variable_that_holds_it():
    """row是接住store.get结果的变量，写row.name就是在说store.get给回的东西。"""
    rows, why = ran(bench_of(SETTINGS, "fetch"), {"args": {"key": "abc", "RETRIES": 1, "SIZE": 3, "row.name": "Ann"}})
    assert not why and "Ann" in rows[0] and "store.get" in rows[0]


@pytest.mark.parametrize("name,hint", [("left", "中间算出来"), ("nothing", "没有用到")])
def test_a_refusal_says_what_to_use_instead(name, hint):
    with pytest.raises(BadProperty) as error:
        plan(bench_of(SETTINGS, "fetch"), {"args": {name: 9}})
    assert hint in str(error.value) and "key" in str(error.value) and "store.get" in str(error.value) and "os.environ['API_HOST']" in str(error.value)


def test_a_function_with_only_one_outcome():
    """不读外面的东西，也没有参数。说清只有一种结果。"""
    bench = bench_of(SETTINGS, "bare")
    with pytest.raises(BadProperty, match="写死了.*只有一种结果"):
        plan(bench, {"args": {"KINDS": ["z"]}})
    for wish in ({}, {"args": {"KINDS": ["a", "b"]}}):  # 照原样写一遍，和没写一样
        rows, why = ran(bench, wish)
        assert not why and "['A', 'B']" in rows[0]


HANDLER = '''def host(update, create):
    found = update.get() or create.get()
    return found.get("name")
'''


def test_an_error_because_nothing_was_there():
    """情形里写明两个都没有，代码没先看一眼就用，报的错是真的。"""
    rows, why = ran(bench_of(HANDLER, "host"), {"returns": {"update.get": None, "create.get": None}})
    assert not why and "AttributeError" in rows[0]


@pytest.mark.parametrize("source,entry,shown", [
    ("import base64\n\ndef code(s):\n    return base64.b64encode(bytes(s, 'utf-8')).decode()\n", "code", "返回"),
    ("""from django.db import models

class Rows(models.QuerySet):
    pass

class Manager(models.Manager.from_queryset(Rows)):
    migrate = True

class Session(models.Model):
    objects = Manager()

    def drop(self, key):
        if key is None:
            return False
        return Session.objects.get(pk=key) is not None
""", "Session.drop", "返回"),
    ("""class Pool(Base):
    one = None

    def __new__(cls, *args):
        if cls.one is None:
            cls.one = super().__new__(cls)
        return cls.one

    def __init__(self, size=1):
        self.size = size

    @classmethod
    def grab(cls, more):
        pool = cls.one or cls()
        return pool.size + more
""", "Pool.grab", "返回"),
])
def test_common_shapes_that_would_not_load(source, entry, shown):
    """bytes(s, 编码)要的是文字；上一级是别处给回来的类；自己写__new__的单例。"""
    bench = bench_of(source, entry)
    assert any(shown in told(bench, i) for i in range(len(bench.scenarios)))


ROUTE = '''from fastapi import APIRouter, HTTPException
from .services import Songs

router = APIRouter()


@router.get("/song/{song_id}")
def song(song_id: str):
    try:
        found = Songs.find(song_id)
        if not found:
            raise HTTPException(status_code=404, detail="bad id")
        return found
    except Exception as error:
        raise HTTPException(status_code=500, detail="failed")


def region(code):
    if code not in ("cn", "us"):
        raise ValueError(f"unknown region {code}")
    return code
'''


def test_what_the_raised_error_says():
    """404被外面的except接住又抛成500，只写HTTPException就看不出来。"""
    rows, why = ran(bench_of(ROUTE, "song"), {"returns": {"Songs.find": None}})
    assert not why and "status_code=500" in rows[0] and "404" not in rows[0]
    rows, why = ran(bench_of(ROUTE, "region"), {"args": {"code": "xx"}})
    assert "ValueError('unknown region xx')" in rows[0]


def test_what_can_be_arranged_leaves_out_mere_modules():
    assert rooms(bench_of(ROUTE, "song")) == "args里可以写song_id；mock_returns和mock_raises里可以写Songs.find"


LOOK = '''import duckdb
import settings


def prices(coin, limit):
    with duckdb.connect("x.db") as c:
        rows = c.execute("SELECT 1", (coin, limit)).fetchall()
    return [r[0] for r in rows][: settings.MOST]


def columns(df):
    if "Balance" not in df.columns:
        return "skip"
    return df.describe()


def names(root):
    return [p.name for p in root.iterdir() if p.is_dir()]


from .stores import caches


def flush(keys):
    caches["default"].delete_many(keys)
    return True


SPARE = None


def sweep():
    if SPARE is None:
        return "nothing"
    return SPARE.with_suffix(".old").exists()


def chart(plt, title):
    fig, ax = plt.subplots()
    ax.set_title(title)
    return fig.number


def status(resp):
    code = getattr(resp, "code", None)
    return "none" if code is None else resp.url
'''


@pytest.mark.parametrize(("entry", "wish", "shown", "left"), [
    ("prices", {"returns": {"duckdb.connect": "c", "c.execute": "r", "r.fetchall": [[7], [8]]}}, "[7, 8]", []),
    ("prices", {"returns": {"duckdb.connect().execute().fetchall": [[7], [8]]}, "args": {"MOST": 1}}, "[7]", []),
    ("prices", {"returns": {"duckdb.connect().execute().fetchall": [[7], [8]]}, "args": {"cache_on": True}}, "[7, 8]", ["cache_on"]),
    ("prices", {"returns": {"duckdb.connect": "c", "c.execute().fetchall": [[7]], "duckdb.connect#2": "d", "d.execute().fetchall": [[9]]}}, "[7]", ["d.execute().fetchall"]),
    ("columns", {"args": {"df": "pd.DataFrame({'Balance': [1.5]})"}}, "['Balance']", []),
    ("columns", {"args": {"df": "pd.DataFrame({'Other': [1.5]})"}}, "'skip'", []),
    ("columns", {"args": {"df": "看着办"}}, "", ["df"]),
    ("sweep", {"args": {"SPARE": "=__import__('pathlib').Path('/tmp/a.db')"}}, "with_suffix", ["SPARE"]),
    ("sweep", {"args": {"SPARE": "=None"}}, "'nothing'", []),
    ("names", {"returns": {"root.iterdir": ["one", "two"], "one.is_dir": False, "two.is_dir": True}}, "item2.is_dir`返回`True", []),
    ("names", {"args": {"root.iterdir": ["/=entry(name='a.txt')"]}}, "a.txt", []),
    ("chart", {"returns": {"plt.subplots": ["fig", "ax"]}}, "number", []),
    ("chart", {"returns": {"plt.subplots": [{"number": 7}, "ax"]}}, "7", []),
    ("chart", {"returns": {"plt.subplots": [{"number": 7}, {"set_title": None}]}}, "7", []),
    ("flush", {"args": {"caches": "cache_stub"}}, "delete_many", []),
    ("status", {"args": {"resp": {"url": "u1"}}}, "'none'", []),
])
def test_the_ways_a_situation_gets_written(entry, wish, shown, left):
    """外部结果起了名字接着用、常量少写了模块名、表和对象写成文字，照本意摆。没摆上的要说出来，不能悄悄略过。"""
    bench, missed = bench_of(LOOK, entry), []
    done = asyncio.run(perform(bench, [plan(bench, wish, missed)]))
    assert missed == left and not done["why"] and shown in told(extend(bench, done), len(bench.scenarios))


def test_a_name_nobody_uses_is_still_refused():
    with pytest.raises(BadProperty, match="cache_on"):
        plan(bench_of(LOOK, "prices"), {"args": {"cache_on": True}}, [])
    with pytest.raises(BadProperty, match="cache_on"):
        plan(bench_of(LOOK, "prices"), {"args": {"cache_on": True, "limit": 3}})


BATCH = '''import pickle


def load(path):
    with open(path, "rb") as f:
        batch = pickle.load(f)
    return len(batch[b"labels"])


def send(client, body):
    return client.post(body)
'''


def test_keys_the_code_reads_as_bytes():
    """写情形只能用文字当键，代码读的是字节串。不换过去就会冒出一个假的KeyError。"""
    rows, why = ran(bench_of(BATCH, "load"), {"returns": {"pickle.load": {"labels": [1, 2, 3]}}})
    assert not why and "返回`3`" in rows[0] and "KeyError" not in rows[0]


def test_an_error_he_asked_for_is_not_a_slip():
    """点名让外部调用抛TypeError，抛出来的就是要看的结果，不是参数给错了。"""
    rows, why = ran(bench_of(BATCH, "send"), {"raises": {"client.post": "TypeError"}})
    assert not why and "TypeError" in rows[0].partition(" → ")[2]


POSTS = '''def newest(response):
    top = [a for a in response.css("article") if not a.xpath("parent").get()]
    post = next((a for a in top if a.css("a")), None)
    if post is None:
        return None
    title = response.xpath("title").get() or ""
    return title.split(" - ")[-1], post.css("text").getall()
'''


def test_a_condition_that_is_also_read_from():
    """a.css("a")先当条件用，后来又读.getall()，是个对象，不是真假。写在args里的一句话就是那次调用给回的内容。"""
    rows, why = ran(bench_of(POSTS, "newest"), {"args": {"response.xpath().get": "Home - Tom | Site"}, "returns": {"response.css()[0].xpath().get": None}})
    assert not why and "Tom | Site" in rows[0].partition(" → ")[2]


CLOSER = '''class Pool:
    def __init__(self, loop):
        self.loop = loop

    def shutdown(self):
        if not self.loop.is_closed() and callable(closer := getattr(self.loop, "aclose", None)):
            closer()
            return "closed"
        return "left open"
'''


def test_a_method_that_may_not_be_there():
    """代码用getattr(loop, "aclose", None)问有没有这个方法。写成给回None，说的是没有，不是调了之后得到None。"""
    rows, why = ran(bench_of(CLOSER, "Pool.shutdown"), {"returns": {"self.loop.is_closed": False, "self.loop.aclose": None}})
    assert not why and "'left open'" in rows[0] and "aclose" in rows[0].partition(" → ")[0]
