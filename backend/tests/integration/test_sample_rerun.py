"""回放页的“再跑一遍”。引擎真跑，不打桩：断线只试一次，超时才试三次。"""

import ast
import json
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.domain import sample_rerun

RECORDED = Path(__file__).resolve().parents[3] / "frontend/src/product/sampleInterview.json"


@pytest_asyncio.fixture
async def web():
    """不登录，也不建库：这个接口两样都用不着。"""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/", timeout=60) as http:
        yield http


@pytest.mark.parametrize(("case", "calls", "text", "lines"), [
    ("refused", 1, "`client.get`调了1次，抛出`ConnectionError`，没有重试。", [6, 7, 8, 9]),
    ("timeout", 3, "`client.get`调了3次，中间等了0.2秒和0.4秒，最后抛出`TimeoutError`。", [6, 7, 8, 9, 10, 12] * 2 + [6, 7, 8, 9, 10, 11]),
    ("recovers", 2, "`client.get`调了2次，中间等了0.2秒，最后返回第2次查到的订单。", [6, 7, 8, 9, 10, 12, 6, 7, 8]),
])
async def test_each_case_really_runs_without_signing_in(web, case, calls, text, lines):
    got = await web.post("sample/rerun", json={"case": case})
    assert got.status_code == 200, got.text
    body = got.json()
    assert (body["calls"], body["text"], body["lines"]) == (calls, text, lines)
    assert body["code"]["line"] == 4 and body["code"]["text"].startswith("def fetch_order(") and body["ms"] > 0


async def test_it_starts_a_process_every_time(web, monkeypatch):
    """两次点击就是两次执行，不把上一次的结果再放一遍。"""
    real, seen = sample_rerun.replay, []

    async def count(*args):
        seen.append(args[1])
        return await real(*args)

    monkeypatch.setattr(sample_rerun, "replay", count)
    for _ in range(2):
        assert (await web.post("sample/rerun", json={})).json()["case"] == "refused"
    assert len(seen) == 2


@pytest.mark.parametrize("body", [{"case": "other"}, {"case": "refused", "source": "print(1)"}, {"source": "print(1)"}])
async def test_only_the_fixed_cases_are_accepted(web, body):
    assert (await web.post("sample/rerun", json=body)).status_code == 422


async def test_a_busy_machine_says_what_to_do(web, monkeypatch):
    async def busy(*_):
        raise sample_rerun.JudgeUnavailable()

    monkeypatch.setattr(sample_rerun, "replay", busy)
    got = await web.post("sample/rerun", json={})
    assert got.status_code == 503 and "再点一次" in got.json()["detail"]


def test_the_code_is_the_one_on_the_recording():
    """换了录像，这段函数也要跟着换。"""
    piece = sample_rerun.deck()
    assert piece.source_hash == "761b6d313c5627019002282e0065a2a1ed0a1739ebb740695d1695a631e17515"  # 录像库里那条核对存的源码
    first = json.loads(RECORDED.read_text("utf-8"))["sessions"][0]
    shown = next(stage["code"] for stage in first["stages"] if stage.get("code"))
    assert (shown["path"], shown["symbol"], shown["line_start"]) == ("retry.py", piece.entry, piece.origin_line)
    assert ast.dump(ast.parse(shown["before_code"])) == ast.dump(ast.parse(piece.function_text))
    assert first["checks"][0]["entry"] == piece.entry and "client.get每次都抛出ConnectionError" in first["checks"][0]["when"]
