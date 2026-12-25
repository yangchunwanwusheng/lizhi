"""一次提问等多久，照这一次说的算。

SDK让地址和密钥相同的调用共用一个客户端，时限写进配置里，只有头一次造客户端时算数：
头一次写15秒，后面写60秒的也在第15秒断掉。
"""

import asyncio
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from pydantic import BaseModel

from agents import ask as asking

SLOW = 0.8  # 模型过这么多秒才回话


class Word(BaseModel):
    word: str


@pytest.fixture
def model(monkeypatch):
    class Reply(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(SLOW)
            body = json.dumps({"id": "1", "object": "chat.completion", "created": 1, "model": "m", "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                               "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": '{"word": "好"}'}}]}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass  # 那边等不及，先挂断了

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Reply)
    Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("API_KEY", "test")
    monkeypatch.setenv("MODEL", "m")

    async def once(call, **_):
        return await call()

    monkeypatch.setattr(asking, "steady", once)
    yield server
    server.shutdown()


def ask(timeout):
    return asking.ask("说一个字", "说吧", Word, timeout=timeout)


def test_a_short_wait_does_not_shorten_the_next_one(model):
    async def go():
        with pytest.raises(Exception):  # noqa: B017 等不到，哪一种错由SDK定
            await ask(SLOW / 4)
        return await ask(SLOW * 10)

    assert asyncio.run(go()).word == "好"


def test_a_long_wait_does_not_lengthen_the_next_one(model):
    async def go():
        assert (await ask(SLOW * 10)).word == "好"
        start = time.monotonic()
        with pytest.raises(Exception):  # noqa: B017
            await ask(SLOW / 4)
        return time.monotonic() - start

    assert asyncio.run(go()) < SLOW
