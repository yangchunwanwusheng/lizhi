"""引擎的行为合同。所有断言都来自真实执行。"""

import asyncio
import json

import pytest

from mindiff import Diagnosis, NotAskable, build_deck, coverage, difference, history, list_functions, next_question, replay, submit, verdict
from mindiff.infer import NONE, SELF, UNSURE, expected_choice, question
from mindiff.render import sentence
from mindiff.simulate import play, rate

ORDER = '''
async def place_order(db, queue, request):
    """创建订单并通知发货。"""
    existing = await db.get_order(request.order_no)
    if existing:
        return existing
    order = await db.insert_order(request)
    await queue.enqueue("ship", order.id)
    await db.commit()
    return order
'''

RETRY = '''
import httpx

def with_retry(client, url, max_retries=3):
    for attempt in range(max_retries):
        try:
            return client.post(url, timeout=10)
        except httpx.TimeoutException:
            continue
    return None
'''


def deck_of(source, entry, **options):
    return asyncio.run(build_deck(source, entry, **options))


@pytest.fixture(scope="module")
def order():
    return deck_of(ORDER, "place_order")


@pytest.fixture(scope="module")
def retry():
    return deck_of(RETRY, "with_retry")


def by_family(deck, family):
    return next(v for v in deck.variants if v["family"] == family)


def test_lists_functions_worth_asking():
    source = ORDER + "\n\ndef name(self):\n    return self.x\n\nclass Box:\n    def __init__(self):\n        self.a = 1\n    def put(self, x):\n        if x in self.seen:\n            return False\n        self.seen.add(x)\n        return True\n"
    names = [f["name"] for f in list_functions(source)]
    assert "place_order" in names and "Box.put" in names
    assert "name" not in names and "Box.__init__" not in names


def test_real_behaviour_needs_no_environment(order):
    row = next(i for i, s in enumerate(order.scenarios) if s["knobs"] == {"db.get_order()": {"v": None}})
    outcome = order.outcome(row)
    assert outcome["o"] == "return"
    assert [e[1] for e in outcome["e"]] == ["db.get_order", "db.insert_order", "queue.enqueue", "db.commit"]


def test_every_variant_differs_somewhere_and_keeps_layout(order):
    assert {v["family"] for v in order.variants} >= {"order", "guard_drop", "drop"}
    for v in order.variants:
        assert any(v["id"] in s["cells"] for s in order.scenarios)
        rows = difference(order.body(), order.body(v["id"]))
        assert sum(r["kind"] != "same" for r in rows) <= 10


@pytest.mark.parametrize("family", ["order", "guard_drop"])
def test_consistent_misconception_is_located(order, family):
    target = by_family(order, family)
    result, answers = play(order, target["id"])
    assert result["kind"] == "gap" and result["variant"] == target["id"]
    assert len(result["evidence"]) >= 1 and len(answers) <= 7


def test_correct_understanding_is_not_accused(order, retry):
    for deck in (order, retry):
        result, answers = play(deck, SELF)
        assert result["kind"] == "aligned" and result["slips"] == []
        assert len(answers) >= 3


def test_slips_rarely_accuse_people_who_are_right(order, retry):
    flagged = [rate(d, SELF, users=60, slip=0.1)["flagged"] for d in (order, retry)]
    assert sum(flagged) / 2 <= 0.1


def test_informative_questions_beat_random_ones(retry):
    ids = [v["id"] for v in retry.variants][:6]
    smart = sum(rate(retry, i, users=12, slip=0.1)["identified"] for i in ids)
    blind = sum(rate(retry, i, users=12, slip=0.1, strategy="random")["identified"] for i in ids)
    assert smart > blind


def test_unsure_is_not_counted_against_the_person(order):
    state = Diagnosis()
    for _ in range(3):
        q = next_question(order, state)
        submit(order, state, q["scenario"], UNSURE)
    assert verdict(order, state.answers)["kind"] == "unclear"
    assert coverage(order, state.answers)["ruled_out"] == 0


def test_options_come_from_execution_and_hold_the_real_one(order):
    q = next_question(order, Diagnosis())
    ids = [o["id"] for o in q["options"]]
    assert order.scenarios[q["scenario"]]["base"] in ids
    assert len(ids) == len(set(ids)) and 2 <= len(ids) <= 4
    assert expected_choice(order, q["scenario"], SELF, []) == NONE


def test_options_never_look_the_same(retry):
    """看不出差别的结果不能分成两个选项。漏了哪个键都只写KeyError，传没传超时只在真的没有响应时才有差别。"""
    receipt = deck_of('def receipt(db, no):\n    row = db.insert(no)\n    db.charge(row["id"], row["total"])\n    return row\n', "receipt")
    for deck in (receipt, retry):
        for i in range(len(deck.scenarios)):
            texts = [sentence(o) for o in question(deck, i, [])["options"]]
            assert len(set(texts)) == len(texts) >= 2
    waiting = by_family(retry, "timeout")["id"]
    where = [s["knobs"] for s in retry.scenarios if waiting in s["cells"]]
    assert where and all("hang" in json.dumps(k) for k in where)


def test_one_by_one_is_spelled_out_next_to_at_once():
    """一种写了“同时在跑”，其余的也要写明是一次一次来，不能让人去猜没写的是什么意思。"""
    source = "import asyncio\n\nasync def pull(web, docs, urls):\n    a, b = await asyncio.gather(web.search(urls), docs.search(urls))\n    return a, b, await asyncio.gather(*(web.fetch(u) for u in urls))\n"
    deck = deck_of(source, "pull")
    seen = [[sentence(o) for o in question(deck, i, [])["options"]] for i in range(len(deck.scenarios))]
    mixed = [texts for texts in seen if any("同时" in t for t in texts) and not all("同时" in t for t in texts)]
    assert mixed
    for text in (t for texts in mixed for t in texts if "web.search" in t and "docs.search" in t):
        assert "同时" in text or "跑完再跑" in text


def test_rejects_foreign_or_repeated_answers(order):
    state = Diagnosis()
    q = next_question(order, state)
    with pytest.raises(ValueError):
        submit(order, state, q["scenario"], 9999)
    submit(order, state, q["scenario"], q["options"][0]["id"])
    with pytest.raises(ValueError):
        submit(order, state, q["scenario"], q["options"][0]["id"])


def test_history_shows_what_was_said_and_what_ran(order):
    target = by_family(order, "order")
    _, answers = play(order, target["id"])
    rows = history(order, answers)
    assert any(not r["matched"] for r in rows)
    assert all(r["real_text"] and r["said_text"] and r["conditions"] for r in rows)


def test_replay_runs_again_and_returns_lines(order):
    seen = asyncio.run(replay(order, {"db.get_order()": {"v": None}}))
    assert seen["result"]["o"] == "return" and max(seen["lines"]) >= 7


def test_deck_survives_serialisation(order):
    from mindiff import Deck

    again = Deck.load(json.loads(json.dumps(order.dump())))
    target = by_family(again, "order")
    assert play(again, target["id"])[0]["variant"] == target["id"]


def test_infinite_loop_is_reported_as_behaviour():
    source = "def chunk(text, size, overlap):\n    out, start = [], 0\n    while start < len(text):\n        out.append(text[start:start + size])\n        start += size - overlap\n    return out\n"
    deck = deck_of(source, "chunk")
    assert any(o["o"] == "loop" for o in deck.outcomes)


def test_a_function_that_retries_forever_by_default_can_still_be_asked_about():
    """不写次数就一直重试的函数，默认情形停不下来。再调用一次的情形不能因此把整个探查弄崩。"""
    source = """
import time


def call(f, tries=-1, delay=0):
    while tries:
        try:
            return f()
        except Exception:
            tries -= 1
            if not tries:
                raise
            time.sleep(delay)
"""
    deck = asyncio.run(build_deck(source, "call"))
    assert deck.variants and any(o["o"] == "loop" for o in deck.outcomes)


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ("    return ().__class__.__bases__", "internal"),
        ("    return eval(x)", "dynamic"),
        ("    return __import__('os').system(x)", "dynamic"),
        ("    return x.__globals__", "internal"),
        ("    return (i for i in x).gi_frame", "internal"),
    ],
)
def test_refuses_code_that_reaches_for_the_interpreter(body, key):
    source = f"def f(x):\n    if x > 1:\n        return 0\n{body}\n"
    with pytest.raises(NotAskable) as error:
        deck_of(source, "f")
    assert error.value.key in {key, "special"}


def test_outside_modules_never_run():
    source = "import os\nimport subprocess\n\ndef wipe(path):\n    if os.path.exists(path):\n        subprocess.run(['rm', '-rf', path])\n        os.remove(path)\n        return True\n    return False\n"
    deck = deck_of(source, "wipe")
    names = {e[1] for o in deck.outcomes for e in o["e"]}
    assert "subprocess.run" in names and "os.remove" in names


def test_messages_follow_the_language():
    with pytest.raises(NotAskable) as error:
        deck_of("def f(x):\n    return x\n", "f")
    assert "No branches" in error.value.text("en") and "没有分支" in error.value.text("zh")
    deck = deck_of(ORDER, "place_order", lang="en")
    q = next_question(deck, Diagnosis())
    assert all(ord(c) < 128 for line in q["conditions"] for c in line)
    assert all(ord(c) < 128 for v in deck.variants for c in v["belief"] + v["fact"])
