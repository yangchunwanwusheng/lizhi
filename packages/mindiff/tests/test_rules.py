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
    assert report["status"] == "rejected" and report["checks"][-1] == {"name": "new", "passed": False}


def test_refuses_a_rule_that_changes_nothing():
    rule = dict(id="noop", pattern="$a > 10", rewrite="$a >= 11", belief="x", fact="y")
    report = asyncio.run(examine(rule, [], witness={"source": SETTINGS, "entry": "pick", "knobs": {}}))
    assert report["status"] == "rejected" and report["checks"][-1]["name"] == "reproduces"


def test_learned_rules_join_the_questions():
    deck = asyncio.run(build_deck(SETTINGS, "pick", rules=[Rule.load(OR_DEFAULT)]))
    assert any(v["family"] == "rule:or-default" for v in deck.variants)
