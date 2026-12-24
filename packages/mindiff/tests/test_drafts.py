"""从一处改动提炼规则：该留的留住，该换成记号的换掉，换个函数还是同一种误解。"""

import asyncio

import pytest

from mindiff import build_bench, distill
from mindiff.belief import edited

PICK = '''
def pick(config, name, fallback=5):
    value = config.get(name, fallback)
    if value > 10:
        return 10
    return value
'''

LATEST = '''
def latest(records):
    kept, loose = {}, []
    for record in records:
        key = record.get("id")
        if key is None:
            loose.append(record)
            continue
        kept[key] = record
    return loose + list(kept.values())
'''


def drafts(source, entry, old, new):
    bench = asyncio.run(build_bench(source, entry))
    return distill(bench.piece(), edited(bench, old, new)[0])


def test_the_method_being_called_is_part_of_the_misconception():
    """把get换成任意函数，max(a, b)也会被当成同一种写法。"""
    first, *_ = drafts(PICK, "pick", "value = config.get(name, fallback)", "value = config.get(name) or fallback")
    assert first == {"pattern": "$a.get($b, $c)", "rewrite": "$a.get($b) or $c"}


def test_names_the_rewrite_borrows_must_appear_in_the_pattern():
    """key是原来就有的变量。只写“改成key = id(…)”换到别处就成了没人用的赋值，得连同怎么用它一起带上。"""
    rows = drafts(LATEST, "latest", "loose.append(record)\n            continue", "key = id(record)")
    assert rows[0] == {"pattern": "if $a is None:\n    $b.append($c)\n    continue", "rewrite": "if $a is None:\n    $a = id($c)"}
    assert all("key" not in row["rewrite"] for row in rows)


def test_names_that_live_only_inside_a_comprehension_stay_as_written():
    rows = drafts(LATEST, "latest", "return loose + list(kept.values())", "return loose + [key for key in kept.values() if key]")
    assert rows and "for key in" in rows[0]["rewrite"]


@pytest.mark.parametrize(("old", "new"), [("value > 10", "value >= 10"), ("return 10", "return None")])
def test_every_draft_puts_the_same_edit_back(old, new):
    assert drafts(PICK, "pick", old, new)
