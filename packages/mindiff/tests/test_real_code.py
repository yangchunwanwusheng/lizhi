"""拿真人项目里的函数大批量复压时查出来的几种写法。复压用tools/stress.py，这里留下能单独跑的小样。"""

import asyncio
import io
import json
import sys
import time

import pytest

from mindiff import NotAskable, build_bench, runner, use_executor
from mindiff.analysis import cut, failures_for, hints_for
from mindiff.variants import build_variants

CIRCLE = '''
def pick(node, rows):
    found = walk(node, rows)
    if found is None:
        return "none"
    return found


def walk(node, rows):
    if not node:
        return None
    return step(node[1:], rows)


def step(node, rows):
    if len(rows) > 2:
        return rows[0]
    return walk(node, rows)
'''
CHOICES = '''
from typing import Literal

from pydantic import BaseModel


class Control(BaseModel):
    kind: Literal["skip", "hint"]
    note: str = ""

    def check(self):
        if self.kind == "skip" and self.note:
            return "extra"
        return "ok"
'''
FEE = '''
def fee(amount, member, coupon):
    if member and amount >= 100:
        return amount * 0.9
    if coupon:
        return amount - 5
    return amount
'''


@pytest.fixture
def replaced():
    yield use_executor
    use_executor(None)


def test_helpers_that_call_each_other_are_not_followed_forever():
    assert asyncio.run(build_bench(CIRCLE, "pick")).scenarios


def test_a_field_limited_to_a_few_words_can_be_asked_about():
    bench = asyncio.run(build_bench(CHOICES, "Control.check"))
    assert {"extra", "ok"} <= {o.get("r") for o in bench.outcomes}


def test_time_spent_on_compiling_does_not_eat_the_exploration(monkeypatch):
    """函数所在的文件很大时，编译各个改动版就要几秒。这几秒不能算进探查的时间，否则只看得到一种情形。"""
    piece, clock = cut(FEE, "fee"), [0.0]
    task = {"source": piece.text, "entry": "fee", "hints": hints_for(piece), "handled": failures_for(piece), "keep_all": True, "lang": "zh",
            "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in build_variants(piece, "zh")[:3]]}
    compiled = runner.Program.__init__

    def slowly(self, *given):
        compiled(self, *given)
        clock[0] += 1.0  # 原代码加三个改动版，一共4秒

    monkeypatch.setattr(runner.Program, "__init__", slowly)
    monkeypatch.setattr(time, "process_time", lambda: clock[0])
    monkeypatch.setattr(time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(task)))
    depth = sys.getrecursionlimit()
    try:
        result = runner.main()
    finally:
        sys.setrecursionlimit(depth)
    assert len(result["scenarios"]) > 5


@pytest.mark.parametrize(("late", "said"), [(True, "too_slow"), (False, "no_scenario")])
def test_an_empty_record_is_refused_with_a_reason(replaced, late, said):
    async def nothing_ran(source, task, seconds):
        return {"ok": True, "scenarios": [], "outcomes": [], "skipped": [], "truncated": late}

    replaced(nothing_ran)
    with pytest.raises(NotAskable) as refused:
        asyncio.run(build_bench(FEE, "fee"))
    assert refused.value.key == said
