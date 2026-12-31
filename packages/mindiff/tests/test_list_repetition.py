"""Automatic list exploration must exercise distinct equality patterns."""

import asyncio

import pytest

from mindiff import build_bench, check
from mindiff.analysis import cut, hints_for
from mindiff.runner import MODE, World

SOURCE = '''
def has_echo(items: list[int]):
    for i in range(len(items) - 2):
        if items[i] == items[i + 2]:
            return True
    return False
'''


def test_automatic_list_scenarios_include_repetition_and_controls():
    bench = asyncio.run(build_bench(SOURCE, "has_echo"))
    values = [row["knobs"].get("items", {}).get("v") for row in bench.scenarios]
    assert [1, 1, 2] in values  # adjacent repeat
    assert [1, 2, 1] in values  # nonadjacent repeat
    assert [1, 2, 3] in values  # all distinct
    assert check(bench, "True", "result is False")["status"] == "refuted"


@pytest.mark.parametrize(("annotation", "expected"), [
    ("list[str]", [["a", "a", "b"], ["a", "b", "a"], ["a", "b", "c"]]),
    ("list[float]", [[1.0, 1.0, 2.0], [1.0, 2.0, 1.0], [1.0, 2.0, 3.0]]),
])
def test_scalar_list_patterns_preserve_known_element_type(annotation, expected):
    bench = asyncio.run(build_bench(SOURCE.replace("list[int]", annotation), "has_echo"))
    values = [row["knobs"].get("items", {}).get("v") for row in bench.scenarios]
    assert all(value in values for value in expected)


def test_complex_element_types_are_not_replaced_with_scalar_examples():
    source = '''
def count_named(items: list[dict]):
    return sum(1 for item in items if item.get("name"))
'''
    bench = asyncio.run(build_bench(source, "count_named"))
    values = [row["knobs"].get("items", {}).get("v") for row in bench.scenarios]
    assert [1, 2, 1] not in values


def test_unknown_element_type_does_not_assume_scalar_values():
    source = '''
def count_named(items: list):
    return sum(1 for item in items if item.get("name"))
'''
    bench = asyncio.run(build_bench(source, "count_named"))
    values = [row["knobs"].get("items", {}).get("v") for row in bench.scenarios]
    assert [1, 2, 1] not in values


def test_unannotated_equality_only_iteration_also_explores_repeats():
    source = '''
def transitions(values):
    previous = None
    total = 0
    for value in values:
        if value != previous:
            total += 1
        previous = value
    return total
'''
    bench = asyncio.run(build_bench(source, "transitions"))
    values = [row["knobs"].get("values", {}).get("v") for row in bench.scenarios]
    assert all(value in values for value in ([1, 1, 2], [1, 2, 1], [1, 2, 3]))
    assert check(bench, "values == [1, 2, 1]", "result == 2")["status"] == "refuted"


def test_equality_with_complex_element_use_does_not_assume_scalars():
    source = '''
def named_changes(values):
    previous = None
    total = 0
    for value in values:
        if value != previous and value.get("name"):
            total += 1
        previous = value
    return total
'''
    bench = asyncio.run(build_bench(source, "named_changes"))
    values = [row["knobs"].get("values", {}).get("v") for row in bench.scenarios]
    assert [1, 2, 1] not in values


def test_set_annotation_is_not_given_list_repetition_samples():
    source = "def count(values: set[int]):\n    return len(values)\n"
    assert "values[=]" not in hints_for(cut(source, "count"))


def test_non_scalar_hint_does_not_break_list_exploration(monkeypatch):
    monkeypatch.setitem(MODE, "values", True)
    world = World({}, {"items": "list", "items[=]": {"literal": [1]}}, ())
    world.takes = {"items"}
    assert world.build("items", {"n": 0}) == []
