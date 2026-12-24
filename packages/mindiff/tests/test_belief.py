"""把说错的话还原成代码：改法由谁给都行，像不像由执行说了算。"""

import asyncio
import json

import pytest

from mindiff import BadEdit, Bench, adopt, alike, build_bench, imagine, spoils, witness
from mindiff.belief import acts, edited

CACHE = '''
class AnswerCache:
    def __init__(self, limit=2):
        self.limit = limit
        self.rows = {}

    def get(self, question):
        return self.rows.get(question)

    def put(self, question, answer):
        if question not in self.rows and len(self.rows) >= self.limit:
            self.rows.pop(next(iter(self.rows)))
        self.rows[question] = answer
        return len(self.rows)
'''

FEE = '''
FREE = 100


def fee(total, member):
    if member and total >= FREE:
        return 0
    if total > 50:
        return 5
    return 10
'''


@pytest.fixture(scope="module")
def cache():
    return asyncio.run(build_bench(CACHE, "AnswerCache.put"))


@pytest.fixture(scope="module")
def fee():
    return asyncio.run(build_bench(FEE, "fee"))


def test_indentation_is_put_back_where_it_belongs(cache):
    text, line = edited(cache, "self.rows[question] = answer", "self.rows.pop(question, None)\nself.rows[question] = answer")
    assert "        self.rows.pop(question, None)\n        self.rows[question] = answer\n" in text and line == 3
    text, _ = edited(cache, "if question not in self.rows and len(self.rows) >= self.limit:\n            self.rows.pop(next(iter(self.rows)))", "")
    assert "pop" not in text and "self.rows[question] = answer" in text
    text, line = edited(cache, "        return self.rows.get(question)", "        return self.rows.pop(question, None)")  # 同一个对象的别的方法也能改
    assert "return self.rows.pop(question, None)" in text and line < 1


def test_part_of_a_line_and_lost_first_indent(fee):
    text, line = edited(fee, "total > 50", "total >= 50")
    assert "if total >= 50:" in text and line == 4
    text, _ = edited(fee, "if member and total >= FREE:\n        return 0", "if member:\n        return 0")
    assert "    if member:\n        return 0\n" in text


@pytest.mark.parametrize(("old", "new", "key"), [
    ("return 7", "return 8", "edit_missing"), ("", "x = 1", "edit_missing"), ("return", "return 1", "edit_twice"), ("return 0", "return  0", "edit_same"),
    ("return 0", "return (", "edit_syntax"), ("def fee(total, member):", "def fee(total):", "edit_signature"), ("return 0", "x = 1\n" * 11, "edit_long"),
])
def test_says_what_is_wrong_with_an_edit(fee, old, new, key):
    with pytest.raises(BadEdit) as error:
        edited(fee, old, new)
    assert error.value.key == key


def test_an_edit_is_run_in_every_known_scenario(fee):
    found = asyncio.run(imagine(fee, "if member and total >= FREE:", "if total >= FREE:"))
    mine = adopt(Bench(**json.loads(json.dumps(fee.dump()))), json.loads(json.dumps(found)), "me-1", "以为够数就免，不看会员", "要是会员才免")
    assert len(found["ran"]) == len(fee.scenarios) and mine.variants[-1]["line"] == 2
    changed = [i for i, _ in found["cells"]]
    assert changed and all(acts(mine, "me-1", i)["v"] == "0" and acts(fee, "", i)["v"] == "5" for i in changed)
    assert "返回`0`" in witness.told(mine, changed[0], "me-1") and "返回`5`" in witness.told(mine, changed[0])
    assert not spoils(mine, "me-1")


def test_a_reading_the_catalogue_already_has_is_recognised(fee):
    found = asyncio.run(imagine(fee, "total >= FREE", "total > FREE"))
    mine = adopt(fee, found, "me-1")
    known = alike(mine, "me-1")
    assert known and {v["family"] for v in fee.variants if v["id"] in known} == {"boundary"}
    odd = adopt(fee, asyncio.run(imagine(fee, "return 5", "return 6")), "me-2")
    assert not alike(odd, "me-2")


def test_new_failures_are_reported_and_idle_edits_refused(fee):
    broken = adopt(fee, asyncio.run(imagine(fee, "return 5", 'raise ValueError("no")')), "me-1")
    assert spoils(broken, "me-1")
    with pytest.raises(BadEdit) as error:
        asyncio.run(imagine(fee, "return 10", "return 5 + 5"))
    assert error.value.key == "edit_idle"
    with pytest.raises(BadEdit) as error:
        asyncio.run(imagine(fee, "return 10", "return __import__('os').getcwd()"))
    assert error.value.key == "edit_unsafe"
