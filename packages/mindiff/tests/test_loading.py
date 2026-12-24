"""把真人项目里的函数原样搬进来时，周围那些写法也要认得：导入的常量、数据类、框架给的参数、没贴上来的导入。条件要写全。"""

import asyncio

import pytest

from mindiff import build_bench, witness
from mindiff.render import describe

IMPORTED = '''
from app.config import MAX_RETRIES


def allowed(count):
    if count < MAX_RETRIES:
        return "retry"
    return "stop"
'''
DATACLASS = '''
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class Turn:
    role: str
    text: str = ""
    tags: list[str] = field(default_factory=list)


def speaker(role):
    turn = Turn(role)
    if turn.role == "user":
        turn.tags.append("mine")
    return len(turn.tags)
'''
ERROR = '''
class QuotaError(Exception):
    def __init__(self, used, limit):
        super().__init__(f"{used}/{limit}")
        self.used = used
        self.limit = limit

    def is_soft(self):
        return self.used <= self.limit
'''
PLAIN_MODEL = '''
from pydantic import BaseModel


class Order(BaseModel):
    amount: float

    def payable(self):
        return "off" if self.amount >= 100 else "full"
'''
SESSION = '''
from contextlib import contextmanager


@contextmanager
def session(factory):
    db = factory()
    yield db
    db.commit()
'''
CHAINED = '''
LOW = HIGH = 1
SMALL, LARGE = 1, 2


def level(n):
    if n > LARGE:
        return "large"
    if n > LOW:
        return "mid"
    return "small"
'''
UNIMPORTED = '''
def cache_key(body, limit=10):
    text = json.dumps(body, sort_keys=True)
    counts = defaultdict(int)
    counts["seen"] += 1
    if len(text) > limit:
        return "long"
    return "short"
'''
PLAIN_TABLE = '''
from app.db import Base


class User(Base):
    __tablename__ = "users"

    def can_login(self, tries):
        return "ok" if tries <= 3 else "locked"
'''
NESTED = '''
def city(user: dict):
    address = user.get("profile", {}).get("address") or {}
    if not address.get("city"):
        return "unknown"
    return address["city"]
'''
PARSED = '''
import json


def score(client, prompt):
    data = json.loads(client.complete(prompt))
    if data["score"] < 60:
        return "retry"
    return "pass"
'''
FOUND = '''
import re


def has_code(message):
    found = re.search(r"[0-9]{6}", message)
    return "no code" if found is None else "has code"
'''


def bench_of(source, entry):
    return asyncio.run(build_bench(source, entry))


def results(bench):
    return {o["r"] for r in bench.scenarios if (o := bench.outcomes[r["base"]])["o"] == "return" and isinstance(o["r"], (str, int, float))}


def told(bench):
    return [witness.told(bench, i) for i in range(len(bench.scenarios))]


@pytest.mark.parametrize(("source", "entry", "wanted"), [
    (IMPORTED, "allowed", {"retry", "stop"}),
    (DATACLASS, "speaker", {0, 1}),
    (ERROR, "QuotaError.is_soft", {True, False}),
    (PLAIN_MODEL, "Order.payable", {"off", "full"}),
    (CHAINED, "level", {"large", "mid", "small"}),
    (PLAIN_TABLE, "User.can_login", {"ok", "locked"}),
    (NESTED, "city", {"unknown"}),
    (PARSED, "score", {"retry", "pass"}),
    (FOUND, "has_code", {"no code", "has code"}),
], ids=["imported", "dataclass", "error", "model", "chained", "table", "nested", "json", "regex"])
def test_every_way_through_is_reached_and_spelled_out(source, entry, wanted):
    """每条路都走得到，而且条件写得全：写出来一模一样的条件，不会有两种结果。"""
    bench = bench_of(source, entry)
    assert wanted <= results(bench)
    said = {}
    for row in bench.scenarios:
        said.setdefault("；".join(describe(row)), set()).add(row["base"])
    assert [k for k, v in said.items() if len(v) > 1] == []


def test_imported_constants_are_part_of_the_story():
    assert all("`MAX_RETRIES`是" in r for r in told(bench_of(IMPORTED, "allowed")))


def test_standard_modules_need_no_import_line():
    bench = bench_of(UNIMPORTED, "cache_key")
    assert not [e for o in bench.outcomes for e in o["e"]]


def test_a_context_manager_is_followed_to_its_yield():
    seen = [(o["o"], [p.rpartition(".")[2] for k, p, _ in o["e"] if k == "call"]) for o in bench_of(SESSION, "session").outcomes]
    assert any(kind == "yield" and "commit" in made for kind, made in seen)


def test_nested_dicts_are_written_out_whole():
    assert any("`user`是`{'profile': {'address': {'city': city}}}`" in r for r in told(bench_of(NESTED, "city")))
