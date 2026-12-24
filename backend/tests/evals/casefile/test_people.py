"""题目本身要站得住：每句依据只有一处出处，问和答里不能直接漏出来。长材料还要够长，不然测不出装不下时的取舍。"""

import importlib.util
from pathlib import Path

import pytest

SETS = ("dev", "final", "fresh", "long_dev", "long_final")
SIZES = {"中": (8000, 11000), "大": (30000, 60000)}


def people(name):
    path = Path(__file__).with_name(f"{name}_people.py")
    if not path.exists():
        return []
    spec = importlib.util.spec_from_file_location(f"casefile_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PEOPLE


def _leaves(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _leaves(item)


def tokens(text):
    wide = sum(ord(c) >= 0x3000 for c in text)
    return round(wide * 0.66 + (len(text) - wide) / 3.6)


ALL = [(name, p) for name in SETS for p in people(name)]


@pytest.mark.parametrize("person", [p for _, p in ALL], ids=[f"{n}-{p['key']}" for n, p in ALL])
def test_each_need_has_one_source_and_is_not_given_away(person):
    texts = list(_leaves({k: v for k, v in person.items() if k not in {"asks", "forbidden"}}))
    assert len(person["asks"]) == 20
    for key, _, _, _, question, answer, needs in person["asks"]:
        for need in needs:
            assert sum(need in t for t in texts) == 1, (key, need)
            assert need not in question + answer, key
    for text in person["forbidden"]:
        assert sum(text in t for t in texts) == 1, text


@pytest.mark.parametrize("person", [p for n, p in ALL if n.startswith("long")], ids=[p["key"] for n, p in ALL if n.startswith("long")])
def test_long_people_are_really_long(person):
    size = sum(map(tokens, _leaves({k: v for k, v in person.items() if k not in {"asks", "forbidden", "size"}})))
    low, high = SIZES[person["size"]]
    assert low <= size <= high, size
    assert len(person["past"]) >= (12 if person["size"] == "大" else 3) and len([p for p in person["projects"] if p["code"]]) >= (3 if person["size"] == "大" else 2)
    ids = [t[0] for part in (person["live"], *(s["turns"] for s in person["past"])) for t in part]
    assert len(ids) == len(set(ids))


def test_nobody_shares_an_id():
    ids = [t[0] for _, p in ALL for part in (p["live"], *(s["turns"] for s in p["past"])) for t in part]
    assert len(ids) == len(set(ids))
