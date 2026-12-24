"""误解规则：纯数据、可迁移，并且要先通过检验才收录。"""

import asyncio

import pytest

from mindiff import BadRule, Rule, build_deck, examine
from mindiff.analysis import cut
from mindiff.rules import apply_rule

RATE = '''
def allow(hits, user, now, limit, window):
    recent = [t for t in hits.get(user, []) if now - t < window]
    if len(recent) >= limit:
        return False
    hits[user] = recent + [now]
    return True
'''

SETTINGS = '''
def pick(config, name, fallback=5):
    value = config.get(name, fallback)
    if value > 10:
        return 10
    return value
'''

PAGES = '''
def page(rows, options):
    size = options.get("size", 20)
    if size > 50:
        size = 50
    return rows[:size]
'''

TOPK = '''
def top(scores, options):
    k = options.get("k", 3)
    if k > len(scores):
        k = len(scores)
    return sorted(scores, reverse=True)[:k]
'''

OR_DEFAULT = dict(id="or-default", pattern="$d.get($k, $v)", rewrite="($d.get($k) or $v)",
                  belief="{d}里的值为空或0时，也会换成{v}", fact="只有键不存在时才用`{v}`")


def test_rewrites_expressions_and_blocks():
    rule = Rule.load(OR_DEFAULT)
    (v,) = apply_rule(rule, cut(SETTINGS, "pick"))
    assert "value = (config.get(name) or fallback)" in v.text and v.belief == "`config`里的值为空或0时，也会换成`fallback`" and v.fact == "只有键不存在时才用`fallback`"
    block = Rule.load(dict(id="early", pattern="if $c:\n    $$body", rewrite="if $c:\n    return None", belief="a", fact="b"))
    (v,) = apply_rule(block, cut(SETTINGS, "pick"))
    assert "    if value > 10:\n        return None\n" in v.text


@pytest.mark.parametrize(
    ("change", "key"),
    [({"pattern": "$x"}, "rule_any"), ({"rewrite": "$other"}, "rule_unbound"), ({"rewrite": "$d.get($k, $v)"}, "rule_same"), ({"pattern": "if"}, "rule_syntax"), ({"belief": ""}, "rule_missing")],
)
def test_says_why_a_rule_is_malformed(change, key):
    with pytest.raises(BadRule) as error:
        Rule.load({**OR_DEFAULT, **change})
    assert error.value.key == key


def test_same_placeholder_must_match_the_same_code():
    rule = Rule.load(dict(id="self", pattern="$a - $a", rewrite="0", belief="a", fact="b"))
    assert apply_rule(rule, cut("def f(x, y):\n    if x > 0:\n        return x - y\n    return x - x\n", "f"))[0].line == 4


def test_admits_a_new_misconception_that_travels():
    corpus = [dict(name=n, source=s, entry=e) for n, s, e in (("pick", SETTINGS, "pick"), ("page", PAGES, "page"), ("top", TOPK, "top"))]
    deck = asyncio.run(build_deck(PAGES, "page", rules=[Rule.load(OR_DEFAULT)]))
    mine = next(v["id"] for v in deck.variants if v["family"] == "rule:or-default")
    row = next(s for s in deck.scenarios if mine in s["cells"])
    witness = {"source": PAGES, "entry": "page", "knobs": row["knobs"], "said": deck.outcomes[row["cells"][mine]]}
    report = asyncio.run(examine(OR_DEFAULT, [c for c in corpus if c["name"] != "page"], witness=witness))
    assert [c["name"] for c in report["checks"]] == ["valid", "reproduces", "new", "travels", "useful", "harmless"]
    assert report["status"] == "admitted", report


def test_refuses_what_the_catalogue_already_covers():
    rule = dict(id="same", pattern="$a >= $b", rewrite="$a > $b", belief="x", fact="y")
    deck = asyncio.run(build_deck(RATE, "allow"))
    known = next(v["id"] for v in deck.variants if v["family"] == "boundary" and ">=" in v["fact"])
    knobs = next(s["knobs"] for s in deck.scenarios if known in s["cells"])
    report = asyncio.run(examine(rule, [], witness={"source": RATE, "entry": "allow", "knobs": knobs}))
    assert report["status"] == "rejected" and report["checks"][-1] == {"name": "new", "passed": False, "same": "boundary"}


def test_refuses_a_rule_that_changes_nothing():
    rule = dict(id="noop", pattern="$a > 10", rewrite="$a >= 11", belief="x", fact="y")
    report = asyncio.run(examine(rule, [], witness={"source": SETTINGS, "entry": "pick", "knobs": {}}))
    assert report["status"] == "rejected" and report["checks"][-1]["name"] == "reproduces"


BREAKER = '''
import time


class Breaker:
    def __init__(self, limit=2, cooldown=30):
        self.limit, self.cooldown, self.failures, self.opened_at = limit, cooldown, 0, None

    def call(self, func):
        if self.opened_at is not None:
            if time.time() - self.opened_at < self.cooldown:
                raise RuntimeError("open")
            self.opened_at, self.failures = None, 0
        try:
            result = func()
        except Exception:
            self.failures += 1
            if self.failures >= self.limit:
                self.opened_at = time.time()
            raise
        self.failures = 0
        return result
'''


def test_a_difference_that_only_shows_midway_still_counts():
    """每挡一次都重新计时：最后一次的结果一样，只有中间几步的状态不同，而且自己探查时碰不到。"""
    rule = dict(id="restart", pattern='if time.time() - $a < $b:\n    raise $e', rewrite='if time.time() - $a < $b:\n    $a = time.time()\n    raise $e', belief="每挡一次，冷却重新计时", fact="冷却从断开那一刻算起")
    knobs = {"self.limit": {"v": 2}, "self.cooldown": {"v": 30}, "func()": {"v": None},
             "@before": [{"facts": {"!func": {"raise": "TimeoutError"}}, "times": 2}, {"facts": {}, "times": 3, "every": 4}, {"facts": {}, "times": 0, "wait": 31}]}
    report = asyncio.run(examine(rule, [], witness={"source": BREAKER, "entry": "Breaker.call", "knobs": knobs}))
    assert [(c["name"], c["passed"]) for c in report["checks"]] == [("valid", True), ("reproduces", True), ("new", True), ("travels", False)]
    assert report["status"] == "personal"


def test_the_verdict_does_not_depend_on_what_finishes_first():
    corpus = [dict(name=n, source=s, entry=n) for n, s in (("pick", SETTINGS), ("page", PAGES), ("top", TOPK))]
    one, many = (asyncio.run(examine(OR_DEFAULT, corpus, width=width, limit=2)) for width in (1, 3))
    assert one == many and [s["name"] for s in one["spread"]] == ["pick", "page"]


def test_learned_rules_join_the_questions():
    deck = asyncio.run(build_deck(SETTINGS, "pick", rules=[Rule.load(OR_DEFAULT)]))
    assert any(v["family"] == "rule:or-default" for v in deck.variants)
