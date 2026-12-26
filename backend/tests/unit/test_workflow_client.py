"""调工作流的客户端：证书只读一遍，连接、身份、超时仍是每次各用各的。"""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from proofpilot.domain import studio_workflow


class Service:
    """本机的一个小服务：记下收到了什么。问到slow的先发半截再停住，等对方断开。"""

    def __init__(self):
        self.seen, self.open, self.half = [], 0, asyncio.Event()

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        self.url = "http://127.0.0.1:%d" % self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_):
        self.server.close()

    async def serve(self, reader, writer):
        self.open += 1
        try:
            while head := await reader.readuntil(b"\r\n\r\n"):
                lines = head.decode().split("\r\n")
                sent = {k.lower(): v for k, v in (line.split(": ", 1) for line in lines[1:] if ": " in line)}
                raw = await reader.readexactly(int(sent.get("content-length", 0)))
                asked = json.loads(raw) if raw else {}
                self.seen.append((lines[0].split()[0], asked.get("request_id"), sent.get("authorization"), sent.get("cookie")))
                body = json.dumps({"request_id": asked.get("request_id"), "engine": "openjiuwen", "said": asked.get("said")}).encode()
                writer.write(b"HTTP/1.1 200 OK\r\nSet-Cookie: who=me\r\nContent-Length: %d\r\n\r\n" % len(body))
                if asked.get("said") == "slow":
                    writer.write(body[:10])
                    await writer.drain()
                    self.half.set()
                    await reader.read()
                    return
                writer.write(body)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open -= 1
            writer.close()


def ask(name, said="ok", **extra):
    return studio_workflow.invoke_workflow({"request_id": name, "purpose": "live_turn", "said": said, **extra})


def wire(monkeypatch, url, token="t1"):
    monkeypatch.setattr(studio_workflow, "get_settings", lambda: SimpleNamespace(jiuwen_url=url, jiuwen_service_token=token))


async def test_cancelled_answer_never_leaks_into_the_next_one(monkeypatch):
    """几句同时在等，其中一句收到一半被取消：别的照常拿到自己的回话，之后再问的也不会读到那半截。"""
    async with Service() as service:
        wire(monkeypatch, service.url)
        slow = asyncio.create_task(ask("cut", "slow"))
        others = [asyncio.create_task(ask(f"n{i}", f"第{i}句")) for i in range(6)]
        await asyncio.wait_for(service.half.wait(), 5)
        slow.cancel()
        with pytest.raises(asyncio.CancelledError):
            await slow
        assert [r["said"] for r in await asyncio.gather(*others)] == [f"第{i}句" for i in range(6)]
        assert (await ask("after", "后一句"))["said"] == "后一句"
        assert ("DELETE", None, "Bearer t1", None) in service.seen  # 取消的那句通知了工作流
        for _ in range(50):
            if not service.open:
                break
            await asyncio.sleep(0.02)
        assert service.open == 0  # 用过的连接都关了，没有留下来的


async def test_nothing_is_carried_between_calls(monkeypatch):
    async with Service() as service:
        wire(monkeypatch, service.url, "t1")
        await ask("one")
        wire(monkeypatch, service.url, "t2")
        await ask("two")
    assert service.seen == [("POST", "one", "Bearer t1", None), ("POST", "two", "Bearer t2", None)]


async def test_each_call_keeps_its_own_deadline(monkeypatch):
    async with Service() as service:
        wire(monkeypatch, service.url)
        with pytest.raises(HTTPException) as late:
            await ask("late", "slow", budget={"total_timeout_s": -4.7})
        assert late.value.status_code == 504 and (await ask("fine"))["said"] == "ok"


def test_certificates_are_read_once_across_event_loops(monkeypatch):
    read = []
    real = httpx.create_ssl_context
    monkeypatch.setattr(studio_workflow.httpx, "create_ssl_context", lambda **kw: read.append(1) or real(**kw))
    studio_workflow._certificates.cache_clear()

    async def once():
        async with Service() as service:
            wire(monkeypatch, service.url)
            return await asyncio.gather(ask("a"), ask("b"))

    try:
        for _ in range(2):  # 每次都是新的事件循环，旧的已经关了
            assert [r["request_id"] for r in asyncio.run(once())] == ["a", "b"]
    finally:
        studio_workflow._certificates.cache_clear()
    assert len(read) == 1
