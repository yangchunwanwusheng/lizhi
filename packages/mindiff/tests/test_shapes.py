"""真人项目里常见的几种写法：指数退避、客户端和缓存、模型回复、按行读的配置、共用的默认值。都要能问，而且说得准。"""

import asyncio
import re
import time

import pytest

from mindiff import NotAskable, build_bench, build_deck, check, imagine, witness
from mindiff.analysis import cut, hints_for
from mindiff.claims import _View
from mindiff.deck import run_isolated

BACKOFF = '''
async def send(client, payload, max_tries: int = 4):
    tries = 0
    while True:
        try:
            return await client.post("/notify", json=payload)
        except ConnectionError:
            tries += 1
            if tries >= max_tries:
                raise
            await asyncio.sleep(2 ** tries)
'''
CHAT = '''
from openai import AsyncOpenAI, RateLimitError

client = AsyncOpenAI()


async def chat(messages, model="qwen-plus", max_retries=3):
    for attempt in range(max_retries):
        try:
            reply = await client.chat.completions.create(model=model, messages=messages)
            return reply.choices[0].message.content
        except RateLimitError:
            await asyncio.sleep(2 ** attempt)
    raise RuntimeError("too many retries")
'''
SEARCH = '''
def search(embedder, index, query, top_k=5, threshold=0.6):
    vector = embedder.encode(query)
    hits = index.search(vector, top_k)
    docs = [h["text"] for h in hits if h["score"] >= threshold]
    if not docs:
        return "没有找到"
    return docs[0]
'''
LOCKED = '''
async def locked(cache, key):
    count = int(await cache.get(key) or 0)
    return count >= 5
'''
ANSWER = '''
def answer(client, question):
    reply = client.chat(question)
    text = reply.content.strip()
    if not text:
        return "没听清"
    return text
'''
CLEAN = '''
def clean(rows):
    out = []
    for row in rows:
        item = {k: v for k, v in row.items() if v is not None}
        if item:
            out.append(item)
    return out
'''
CONFIG = '''
class Config:
    def __init__(self):
        self.defaults = {"top_k": 5, "model": "qwen-plus"}

    def get(self, overrides=None):
        cfg = self.defaults
        if overrides:
            cfg.update(overrides)
        return cfg
'''
MERGED = '''
DEFAULTS = {"timeout": 30, "retries": 3}


def merged(options):
    cfg = DEFAULTS
    cfg.update(options)
    return cfg
'''
COLLECT = '''
def collect(item, acc=[]):
    acc.append(item)
    return acc
'''
PAY = '''
def pay(total, vip: bool = False):
    if total > 100:
        total -= 20
    if vip:
        total *= 0.9
    return total
'''


def bench_of(source, entry):
    return asyncio.run(build_bench(source, entry))


def told(bench):
    return [witness.told(bench, i) for i in range(len(bench.scenarios))]


def hints(source, entry):
    return hints_for(cut(source, entry))


def given_back(bench):
    """原代码在各个情形里返回过的值。"""
    return [bench.outcomes[r["base"]].get("r") for r in bench.scenarios if bench.outcomes[r["base"]]["o"] in {"return", "yield"}]


# ---- 每次多等一倍的重试 ----


def test_backoff_retry_shows_both_a_late_success_and_the_final_error():
    """有一版去掉了次数上限，会一直等下去，不能因为它就整个不让问。"""
    bench = bench_of(BACKOFF, "send")
    rows = told(bench)
    assert any("`client.post`前3次都抛出`ConnectionError`，第4次返回" in r and "一共被调用4次" in r and "然后抛出" not in r for r in rows)
    assert any("每次都抛出`ConnectionError`" in r and "一共被调用4次" in r and "然后抛出`ConnectionError`" in r for r in rows)
    endless = [bench.outcomes[c]["o"] for s in bench.scenarios for c in s["cells"].values()]
    assert "loop" in endless  # 没有上限的那一版
    assert asyncio.run(build_deck(BACKOFF, "send")).variants


def test_an_empty_answer_after_a_failure_is_not_called_the_same_again():
    """先失败、后来给回一个空的，不能说成“第1次抛出，之后每次都像这样”。"""
    assert not any(re.search(r"抛出`\w+`，之后每次都像这样", r) for r in told(bench_of(CHAT, "chat")))


# ---- 是文字还是外部对象 ----


def test_an_embedder_is_called_not_read_as_text():
    rows = told(bench_of(SEARCH, "search"))
    assert any("调用`embedder.encode(query)`" in r and "返回`'没有找到'`" in r for r in rows)
    # 算向量是在本机算还是找服务要，从这一行看不出来，就不替它安排超时。
    assert not any("`embedder.encode`抛出" in r for r in rows)
    assert asyncio.run(build_deck(SEARCH, "search")).variants


@pytest.mark.parametrize(("line", "name", "kind"), [
    ("tokenizer.split(text)", "tokenizer", "service"),
    ("store.index(doc)", "store", "service"),
    ("client.format(prompt=prompt)", "client", "service"),
    ("model.encode(texts, batch_size=32)", "model", "service"),
    ("text.encode()", "text", "str"),
    ("text.encode(encoding)", "text", "str"),
    ("line.split(sep)", "line", "str"),
    ("template.format(name=name).strip()", "template", "str"),
])
def test_the_same_verb_tells_text_from_a_service_by_how_it_is_used(line, name, kind):
    names = sorted({name, *re.findall(r"\b(?:text|doc|prompt|texts|encoding|sep|name)\b", line)})
    source = f"def run({', '.join(names)}):\n    got = {line}\n    if not got:\n        return None\n    return got\n"
    assert hints(source, "run").get(name) == kind


# ---- 缓存里取出来的数 ----


def test_a_count_read_from_the_cache_reaches_the_limit():
    rows = told(bench_of(LOCKED, "locked"))
    assert any("`cache.get`返回`5`" in r and r.endswith("返回`True`") for r in rows)
    assert any("`cache.get`返回`4`" in r and r.endswith("返回`False`") for r in rows)


# ---- 对外部给回来的文字做的处理 ----


def test_cleaning_up_a_reply_is_not_an_outside_call():
    bench = bench_of(ANSWER, "answer")
    assert {p for o in bench.outcomes for k, p, _ in o["e"] if k == "call"} == {"client.chat"}
    assert "没听清" in given_back(bench)


# ---- 列表里的每一项是字典 ----


def test_rows_that_are_read_by_items_are_dicts():
    bench = bench_of(CLEAN, "clean")
    assert not [e for o in bench.outcomes for e in o["e"]]
    assert any(isinstance(v, list) and v and "key1" in v[0] for v in given_back(bench))
    assert [] in given_back(bench)


# ---- 从比较、切分、正则反推输入长什么样 ----

READS_TEXT = [
    ("""
        def check_phone(phone):
            if len(phone) != 11 or not phone.isdigit():
                return "bad"
            return "ok"
    """, {"bad", "ok"}),
    ("""
        def load_settings(text):
            out = {}
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                name, value = line.split("=", 1)
                out[name.strip()] = value.strip()
            return len(out)
    """, {0, 1, 2}),
    ("""
        import re
        PATTERN = re.compile(r"(?P<kind>[A-Z]{2})-([0-9]+)")

        def order_no(message):
            found = PATTERN.search(message)
            if not found:
                return "none"
            return "big" if int(found.group(2)) > 9999 else "small"
    """, {"none", "big", "small"}),
    ("""
        def id_card(value):
            value = value.strip().upper()
            if len(value) != 18:
                return False
            return value[:17].isdigit() and (value[17].isdigit() or value[17] == "X")
    """, {True, False}),
    ("""
        def bearer(header):
            if not header.startswith("Bearer "):
                return "missing"
            token = header.split(" ")[1]
            return "short" if len(token) < 8 else "ok"
    """, {"missing", "short", "ok"}),
    ("""
        from datetime import datetime

        def due(text):
            day = datetime.strptime(text, "%Y-%m-%d")
            return "past" if day < datetime.now() else "ahead"
    """, {"past", "ahead"}),
    ("""
        import json

        def grade(raw: str):
            data = json.loads(raw)
            if data["score"] < 60:
                return "retry"
            return "pass" if data.get("tags") else "untagged"
    """, {"retry", "pass", "untagged"}),
    ("""
        def after(text, word):
            at = text.find(word)
            if at < 0:
                return "missing"
            return "inside" if at else "start"
    """, {"missing", "inside"}),
    ("""
        def mentions(text, word):
            text = text.strip().lower()
            return "yes" if word in text else "no"
    """, {"yes", "no"}),
    ("""
        def event_line(line):
            if not line.startswith("data:"):
                return "skip"
            body = line[5:]
            if body.startswith(" "):
                body = body[1:]
            return "done" if body == "[DONE]" else "more"
    """, {"skip", "done", "more"}),
    ("""
        def cut_text(text, limit=200):
            if len(text) <= limit:
                return "whole"
            return "cut " + text[:limit].rstrip()[:1]
    """, {"whole", "cut a"}),
]


@pytest.mark.parametrize(("source", "wanted"), READS_TEXT, ids=[re.search(r"def (\w+)", s)[1] for s, _ in READS_TEXT])
def test_inputs_are_shaped_by_what_the_code_checks(source, wanted):
    source = "\n".join(line[8:] for line in source.split("\n"))
    seen = given_back(bench_of(source, re.search(r"^def (\w+)", source, re.M)[1]))
    assert wanted <= {v for v in seen if isinstance(v, (str, int))}


def test_long_text_says_how_long_it_is():
    """差一个字的两段长文字，截断以后看起来一样，要写明各有多少字。"""
    rows = told(bench_of("def fits(text, limit=200):\n    if len(text.strip()) <= limit:\n        return True\n    return False\n", "fits"))
    assert any("（共200个字）" in r and r.endswith("返回`True`") for r in rows)
    assert any("（共201个字）" in r and r.endswith("返回`False`") for r in rows)


# ---- 交出去的是不是同一份 ----


@pytest.mark.parametrize(("source", "entry", "home"), [(CONFIG, "Config.get", "self.defaults"), (MERGED, "merged", "DEFAULTS")])
def test_changing_what_came_back_shows_up_in_the_next_call(source, entry, home):
    bench = bench_of(source, entry)
    at = next(i for i, r in enumerate(bench.scenarios) if r["knobs"].get("@repeat") == "edit")
    real = witness.told(bench, at)
    assert "拿到返回值以后往里加一项`'added'`，再用同样的参数调用一次" in real
    assert re.search(rf"第二次返回`{{.*'added': 1}}`，`{home}`变成", real)
    copies = [v["id"] for v in bench.variants if v["family"] == "lent" and v["id"] in bench.scenarios[at]["cells"]]
    assert copies and all("'added'" not in witness.told(bench, at, v).split("第二次")[1] for v in copies)
    assert check(bench, "edited", "'added' not in second.result")["status"] == "refuted"


def test_a_module_level_default_is_not_called_an_argument():
    rows = told(bench_of(MERGED, "merged"))
    assert any("，`DEFAULTS`变成" in r for r in rows) and not any("传入的`DEFAULTS`" in r for r in rows)


def test_a_shared_default_argument_is_named():
    rows = told(bench_of(COLLECT, "collect"))
    assert any("用同样的参数连续调用两次；`acc`用默认值`[]`" in r and "第二次返回`[item, item]`" in r for r in rows)


def test_a_copy_can_be_changed_freely():
    bench = bench_of(CONFIG.replace("cfg = self.defaults", "cfg = dict(self.defaults)"), "Config.get")
    assert check(bench, "edited", "'added' not in second.result")["status"] == "supported"


# ---- 有默认值的开关 ----


def test_a_switch_with_a_default_is_tried_both_ways_together_with_other_conditions():
    bench = bench_of(PAY, "pay")
    assert {(r["knobs"].get("vip") or r["assumed"].get("vip"))["v"] for r in bench.scenarios} == {True, False}
    assert check(bench, "total > 100", "result == total - 20")["status"] == "refuted"
    assert check(bench, "total > 100 and not vip", "result == total - 20")["status"] == "supported"


def test_a_switch_that_decides_nothing_adds_no_scenarios():
    source = "def save(store, row, notify: bool = False):\n    if not row:\n        return None\n    return store.save(row, notify=notify)\n"
    assert not any("notify" in r["knobs"] for r in bench_of(source, "save").scenarios)


def test_a_switch_handed_to_a_helper_or_after_the_star_still_counts():
    helper = "def _off(total, apply):\n    if apply:\n        return total * 0.9\n    return total\n\n\ndef price(total, *, vip=False, coupon=None):\n    if coupon:\n        total -= 5\n    return _off(total, vip)\n"
    knobs = [r["knobs"] for r in bench_of(helper, "price").scenarios]
    assert any("vip" in k for k in knobs) and any("coupon" in k for k in knobs)


# ---- 原样交回的东西 ----


@pytest.mark.parametrize(("body", "when", "expect"), [
    ("    if prefix:\n        return prefix + name\n    return name\n", "prefix is None", "result == name"),
    ("    if prefix:\n        return prefix + name\n    return [name]\n", "prefix is None", "result[0] == name"),
    ("    if prefix:\n        return prefix + name\n    return {'name': name}\n", "prefix is None", "result['name'] == name"),
])
def test_an_argument_handed_back_equals_itself(body, when, expect):
    bench = bench_of(f"def tag(name, prefix=None):\n{body}", "tag")
    result = check(bench, when, expect)
    assert result["status"] == "supported", result


def test_a_part_of_an_argument_handed_back_equals_that_part():
    bench = bench_of("def first(rows, scale=None):\n    if not rows:\n        return None\n    if scale:\n        return rows[0] * scale\n    return rows[0]\n", "first")
    assert check(bench, "scale is None and len(rows) > 0", "result == rows[0]")["status"] == "supported"


def test_the_same_situation_is_never_told_two_ways():
    """这一版没看过name、别的版本看过时，不能一条写“返回name”、另一条写“返回2”。"""
    bench = bench_of("def tag(name, prefix=None):\n    if prefix:\n        return prefix + name\n    return name\n", "tag")
    assert not any("返回`name`" in r for r in told(bench))


# ---- 失败以后状态里剩下什么 ----


def test_a_field_that_only_some_versions_change_is_always_spoken_of():
    source = """
class Batcher:
    def __init__(self, send):
        self.send = send
        self.pending = []

    def flush(self):
        if not self.pending:
            return
        batch, self.pending = self.pending, []
        try:
            self.send(batch)
        except ConnectionError:
            %s
"""
    rows = {}
    for label, line in (("dropped", "return"), ("kept", "self.pending = batch")):
        bench = bench_of(source % line, "Batcher.flush")
        rows[label] = next(r for r in told(bench) if "`self.pending`是`[pending_item]`" in r and "`self.send`抛出`ConnectionError`" in r)
    assert "`self.pending`变成`[]`" in rows["dropped"]
    assert "`self.pending`还是`[pending_item]`" in rows["kept"]


# ---- 循环很多、数字互相算的时候 ----


def test_pieces_collected_then_joined_are_text():
    source = """
def gather(events):
    parts = []
    for event in events:
        if event.get("piece"):
            parts.append(event["piece"])
    return "".join(parts)
"""
    assert "piece1piece2" in given_back(bench_of(source, "gather"))


def test_a_number_times_a_number_can_still_cut_a_list():
    """两个输入相乘得到的数拿去切片，以前登记取值时会没完没了地自己和自己比。"""
    source = "def split(rows: list, ratio: float = 0.8):\n    users = sorted({row['user'] for row in rows})\n    head = set(users[: int(len(users) * ratio)])\n    return [r for r in rows if r['user'] in head]\n"
    assert len(bench_of(source, "split").scenarios) > 20


def test_a_long_text_in_tiny_pieces_is_not_mistaken_for_an_endless_loop():
    source = """
async def digest(document: str, llm, limit: int = 3000):
    if len(document) <= limit:
        return await llm.summarize(document)
    parts = []
    for start in range(0, len(document), limit):
        parts.append(await llm.summarize(document[start : start + limit]))
    return await llm.merge(parts)
"""
    began = time.perf_counter()
    bench = bench_of(source, "digest")
    assert not [r for r in bench.scenarios if bench.outcomes[r["base"]]["o"] == "loop"]
    assert any("（共3001个字）" in r for r in told(bench))
    assert time.perf_counter() - began < 8


COUNTED = """
def allow(store, key, limit=2):
    count = store.incr(key)
    if count == 1:
        store.expire(key, 60)
    return count <= limit
"""
TAKEN = """
def claim(store, key):
    if not store.set(key, "1", nx=True):
        return "dup"
    return "first"
"""
NOTED = """
def visit(cache, key):
    seen = cache.get(key)
    if seen:
        return "again"
    cache.set(key, "1")
    return "new"
"""


def test_a_counter_is_told_by_its_number_not_as_something_read_back():
    """计数和占位不是“读”。说成“读到刚写进去的那份”，听的人不知道第二次到底是几。"""
    rows = [r for r in told(bench_of(COUNTED, "allow")) if "连续调用两次" in r]
    assert any("第2次返回`2`" in r for r in rows) and not any("刚写进去" in r for r in rows)
    rows = [r for r in told(bench_of(TAKEN, "claim")) if "连续调用两次" in r]
    assert any("第2次返回`None`" in r for r in rows) and not any("刚写进去" in r for r in rows)
    rows = [r for r in told(bench_of(NOTED, "visit")) if "连续调用两次" in r]
    assert any("第2次读到刚写进去的那份" in r for r in rows), "真的是读，还这么说"


# ---- 等不及的时候 ----


def test_running_out_of_time_returns_what_has_run():
    """机器太忙时到点先交已经跑完的，不把整个函数判成不能问。"""
    piece = cut(PAY, "pay")
    task = {"source": piece.text, "entry": "pay", "hints": hints_for(piece), "handled": [], "keep_all": True, "lang": "zh", "variants": [], "by": 1.0}
    result = asyncio.run(run_isolated(task))
    assert result["ok"] and result["truncated"]


def test_a_rewritten_amount_parser_can_be_imagined():
    source = """
def parse_amount(text: str) -> int:
    cleaned = text.strip().replace(",", "")
    if not cleaned:
        raise ValueError("empty amount")
    yuan, _, cents = cleaned.partition(".")
    total = int(yuan) * 100 + int((cents + "00")[:2])
    if total < 0:
        raise ValueError("negative amount")
    return total
"""
    bench = bench_of(source, "parse_amount")
    try:
        found = asyncio.run(imagine(bench, 'total = int(yuan) * 100 + int((cents + "00")[:2])', "total = round(float(cleaned) * 100)"))
    except NotAskable as error:
        pytest.fail(str(error))
    texts = [_View(bench.outcomes[bench.scenarios[i]["base"]], bench.scenarios[i]).arg("text") for i, _ in found["cells"]]
    assert any(t.startswith("-") for t in texts)  # -0.5这样的，两种写法算出来不一样
