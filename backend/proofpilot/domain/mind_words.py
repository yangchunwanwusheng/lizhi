"""把题目说成人话。措辞来自模型，题目和对错仍只由执行决定。

模型只拿到函数签名、说明、情形和几种可能的结果，拿不到函数体，也不知道哪个结果是真的。对不上或来不及时返回None，页面照旧显示执行记录。
内置示例的措辞随产品附带，没接模型时也能看。
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import logging
import textwrap
from collections import OrderedDict
from functools import cache
from pathlib import Path
from uuid import uuid4

import httpx
from mindiff import Deck, Diagnosis, next_question, submit
from mindiff.render import sentence

from proofpilot.core.config import get_settings

logger = logging.getLogger(__name__)
SHIPPED = Path(__file__).with_name("mind_words.json")
WAIT, KEPT, AHEAD = 5.0, 800, 3
_done: OrderedDict[str, dict | None] = OrderedDict()
_jobs: dict[str, asyncio.Task] = {}


@cache
def shipped() -> dict[str, dict]:
    return json.loads(SHIPPED.read_text(encoding="utf-8")) if SHIPPED.is_file() else {}


def head(deck: Deck) -> str:
    return signature(deck.body(), deck.entry)


def signature(body: str, entry: str) -> str:
    """签名和说明。函数体不发给模型。"""
    node = ast.parse(textwrap.dedent(body)).body[0]
    back = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    lead = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    text = f"{lead} {node.name}({ast.unparse(node.args)}){back}"
    owner, _, _ = entry.rpartition(".")
    return "\n".join(filter(None, (owner and f"类{owner}的方法", text, ast.get_docstring(node))))[:1600]


def brief(deck: Deck, question: dict) -> dict:
    return {"head": head(deck), "conditions": question["conditions"], "options": [sentence(o, deck.lang) for o in question["options"]]}


def key(asked: dict) -> str:
    return hashlib.sha256(json.dumps(asked, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]


def known(asked: dict) -> dict | None:
    """已经写好的措辞。不发起新的请求。"""
    at = key(asked)
    return shipped().get(at) or _done.get(at)


async def _write(at: str, asked: dict) -> None:
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5, read=32), trust_env=False) as client:
            reply = await client.post(settings.jiuwen_url + "/plain", json={"request_id": uuid4().hex, **asked},
                                      headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"})
        reply.raise_for_status()
        found = reply.json()
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("plain wording failed type=%s", type(error).__name__)
        return
    say = found["say"]
    if say is None and found["why"] != "blurred":
        return  # 供应商一时没响应，下次还可以再试
    if say is not None and len(say["options"]) != len(asked["options"]):
        say = None
    _done[at] = say
    while len(_done) > KEPT:
        _done.popitem(last=False)


def _launch(asked: dict) -> asyncio.Task | None:
    at = key(asked)
    if at in shipped() or at in _done or not asked["conditions"] or not get_settings().jiuwen_configured:
        return None
    if at not in _jobs:
        task = _jobs[at] = asyncio.create_task(_write(at, asked))
        task.add_done_callback(lambda _: _jobs.pop(at, None))
    return _jobs[at]


async def phrase(asked: dict) -> dict | None:
    """等一份措辞写完再走。没接模型或写走样了返回None。"""
    if (job := _launch(asked)) is not None:
        await asyncio.wait({job})
    return known(asked)


def _later(deck: Deck, state: Diagnosis, question: dict) -> list[dict]:
    """每种回答之后会问到的下一题，去掉重复。"""
    out: dict[str, dict] = {}
    for choice in (*(o["id"] for o in question["options"]), "none"):
        then = Diagnosis(answers=[dict(a) for a in state.answers], focus=state.focus)
        submit(deck, then, question["scenario"], choice, True)
        if (coming := next_question(deck, then)) is not None:
            asked = brief(deck, coming)
            out.setdefault(key(asked), asked)
    return list(out.values())[:AHEAD]


async def _ahead(deck: Deck, state: Diagnosis, question: dict) -> None:
    for asked in await asyncio.to_thread(_later, deck, state, question):
        _launch(asked)


async def wording(deck: Deck, state: Diagnosis, question: dict) -> dict | None:
    """等到这道题的措辞，最多等几秒。同时把下一题可能的几种先写起来。"""
    asked = brief(deck, question)
    job = _launch(asked)
    later = asyncio.create_task(_ahead(deck, state, question))
    _jobs[f"ahead:{id(later)}"] = later
    later.add_done_callback(lambda t: _jobs.pop(f"ahead:{id(t)}", None))
    if job is not None:
        await asyncio.wait({job}, timeout=WAIT)
    return known(asked)


async def release() -> None:
    tasks = list(_jobs.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
