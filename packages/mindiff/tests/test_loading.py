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
MODEL = '''
from pydantic import BaseModel, Field


class Order(BaseModel):
    amount: float
    coupon: str | None = None
    tags: list[str] = Field(default_factory=list)

    def payable(self):
        if self.coupon and self.amount >= 100:
            return "off"
        return "full"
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
ROUTE = '''
from fastapi import APIRouter, Depends, HTTPException, Query

router = APIRouter()


@router.get("/orders")
async def list_orders(page: int = Query(1, ge=1), size: int = Query(20, le=100), db=Depends(get_db)):
    if size > 50:
        raise HTTPException(status_code=400, detail="too many")
    return await db.fetch(page, size)
'''
TABLE = '''
from app.db import Base


class User(Base):
    __tablename__ = "users"
    banned: bool = False

    def can_login(self, tries):
        if self.banned:
            return "banned"
        return "ok" if tries <= 3 else "locked"
'''
PLAIN_TABLE = '''
from app.db import Base


class User(Base):
    __tablename__ = "users"

    def can_login(self, tries):
        return "ok" if tries <= 3 else "locked"
'''
PARAM_TABLE = '''
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    banned: Mapped[bool] = mapped_column(default=False)


def can_login(user: User, tries: int):
    if user.banned:
        return "banned"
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
MATCHED = '''
import re


def has_code(message):
    found = re.search(r"[0-9]{6}", message)
    if found is None:
        return "no code"
    return found.group()
'''
FOUND = '''
import re


def has_code(message):
    found = re.search(r"[0-9]{6}", message)
    return "no code" if found is None else "has code"
'''
ROW = '''
from dataclasses import dataclass


@dataclass
class Turn:
    role: str
    text: str


def load_turn(row):
    turn = Turn(**row)
    return "empty" if not turn.text else "ok"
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
    (ROW, "load_turn", {"empty", "ok"}),
    (MODEL, "Order.payable", {"off", "full"}),
    (TABLE, "User.can_login", {"banned", "ok", "locked"}),
    (PARAM_TABLE, "can_login", {"banned", "ok", "locked"}),
    (MATCHED, "has_code", {"no code", "123456"}),
], ids=["imported", "dataclass", "error", "model", "chained", "table", "nested", "json", "regex", "row", "model_optional", "table_flag", "table_param", "regex_text"])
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


def test_framework_defaults_and_dependencies_are_told_apart():
    """Query(20)的默认值就是20，Depends给的是框架传进来的对象。"""
    rows = told(bench_of(ROUTE, "list_orders"))
    assert any("`size`用默认值`20`" in r and "调用`db.fetch(1, 20)`" in r for r in rows)
    assert any("`size`是`51`" in r and "抛出`HTTPException`" in r for r in rows)


def test_a_context_manager_is_followed_to_its_yield():
    seen = [(o["o"], [p.rpartition(".")[2] for k, p, _ in o["e"] if k == "call"]) for o in bench_of(SESSION, "session").outcomes]
    assert any(kind == "yield" and "commit" in made for kind, made in seen)


def test_nested_dicts_are_written_out_whole():
    assert any("`user`是`{'profile': {'address': {'city': city}}}`" in r for r in told(bench_of(NESTED, "city")))
