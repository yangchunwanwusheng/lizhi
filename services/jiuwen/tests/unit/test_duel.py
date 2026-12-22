"""检查员只能提检查，不能宣布结论；复核员看不到代码和检查；一句没核完不影响其他句。"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mindiff.claims import build_bench
from openjiuwen.core.runner.runner import Runner

from agents import duel
from server import app, runtime

TOKEN = "synthetic-jiuwen-test-credential-0000"
PAY = """
async def pay(db, bank, order_id):
    order = await db.find(order_id)
    if order is None:
        raise KeyError(order_id)
    try:
        await bank.charge(order_id)
    except ConnectionError:
        await db.mark(order_id, "unknown")
        raise
    await db.mark(order_id, "paid")
    return True
"""
WIDE = {"reading": "付款出错时，应当标记订单", "when": 'fails("bank.charge") != ""', "expect": 'count("db.mark") >= 1'}
NARROW = {"reading": "付款连不上时，应当标记订单", "when": 'fails("bank.charge") == "ConnectionError"', "expect": 'count("db.mark") >= 1'}
CLAIM = "付款出任何错都会标记订单"


@pytest.fixture(scope="module")
def bench():
    return asyncio.run(build_bench(PAY, "pay"))


@pytest.fixture
def staff(monkeypatch):
    """替身：检查员按次序提交plan里的检查，复核员用opinion表态。记录两人各自看到了什么。"""
    seen = {"writes": [], "asks": [], "plan": [WIDE], "opinion": lambda text: "breaks"}

    async def write(self, feedback=""):
        self.found = None
        seen["writes"].append(feedback or self._ask())
        step = seen["plan"][min(len(seen["writes"]), len(seen["plan"])) - 1]
        for row in step if isinstance(step, list) else [step]:
            if isinstance(row, str):
                return row
            await self.run_check(**row)
        return ""

    async def ask(system, user, shape, **_):
        seen["asks"].append((shape.__name__, system, user))
        if shape.__name__ == "Parts":
            return shape(items=[{"text": CLAIM, "checkable": True, "about": ""}, {"text": "写得很稳", "checkable": False, "about": "评价"}])
        rows = [line.split("：", 1) for line in user.split("实际表现：\n")[1].splitlines()]
        return shape(items=[{"id": key, "because": "看表现", "label": seen["opinion"](text)} for key, text in rows])

    monkeypatch.setattr(duel, "config_from_env", config)
    monkeypatch.setattr(duel.Checker, "write", write)
    monkeypatch.setattr(duel, "ask", ask)
    return seen


def config():
    from openjiuwen.core.foundation.llm import ModelClientConfig, ModelRequestConfig

    return ModelClientConfig(client_provider="OpenAI", api_base="http://127.0.0.1:9/v1", api_key="synthetic"), ModelRequestConfig(model="stub")


def play(make):
    async def go():
        runner = Runner()
        assert await runner.start()
        try:
            return [e async for e in make(runner)]
        finally:
            await runner.stop()

    return asyncio.run(go())


def kinds(events):
    return [e["event"] for e in events]


def test_counterexample_decides_and_the_reviewer_sees_no_code(bench, staff):
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    assert kinds(events) == ["try", "cases", "review", "ruling"]
    assert events[0]["status"] == "refuted" and events[-1]["kind"] == "partial"
    _, system, user = staff["asks"][0]
    assert "async def" not in system + user and "fails(" not in user and "count(" not in user
    assert "result" not in events[0] and "role" not in json.dumps(events, ensure_ascii=False)


def test_disagreement_goes_back_with_the_concrete_case(bench, staff):
    staff["plan"] = [NARROW, WIDE]
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    rulings = [(e["kind"], e["why"]) for e in events if e["event"] == "ruling"]
    assert rulings == [("disputed", "narrow"), ("partial", "")]
    assert "TimeoutError" in staff["writes"][1] and "放宽when" in staff["writes"][1]
    labelled = [line for _, _, user in staff["asks"] for line in user.split("实际表现：\n")[1].splitlines()]
    texts = [line.split("：", 1)[1] for line in labelled]
    assert len(texts) == len(set(texts)), "同一种表现只问一次"


def test_stubborn_disagreement_is_left_to_the_speaker(bench, staff):
    staff["plan"] = [NARROW]
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    rulings = [e["kind"] for e in events if e["event"] == "ruling"]
    assert rulings == ["disputed"] * duel.ROUNDS


def test_unusable_checks_are_sent_back_and_opinions_are_not_forced(bench, staff):
    broken = {"reading": "写错名字", "when": "True", "expect": 'count("bank.refund") >= 1'}
    staff["plan"] = [[broken, WIDE]]
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    assert [e.get("status") for e in events if e["event"] == "try"] == ["invalid", "refuted"] and "bank.charge" in events[0]["message"]
    staff["writes"].clear()
    staff["plan"] = ["不能检查：说的是感受"]
    assert play(lambda r: duel.run(r, claim="写得很稳", bench=bench)) == [{"event": "unchecked", "said": "说的是感受"}]


def test_each_sentence_is_followed_separately(bench, staff):
    events = play(lambda r: duel.trial(r, claim="付款出任何错都会标记订单，写得很稳", bench=bench))
    assert [p["checkable"] for p in events[0]["items"]] == [True, False]
    assert {e["part"] for e in events[1:]} == {"s1"} and kinds(events)[-1] == "settled"
    assert "async def" not in staff["asks"][0][1] + staff["asks"][0][2], "拆句的人看不到代码，不会替人改口"


def test_one_lost_sentence_reports_only_its_class(bench, staff, monkeypatch):
    async def down(*_, **__):
        raise TimeoutError("PRIVATE_BODY")

    monkeypatch.setattr(duel, "review", down)
    events = play(lambda r: duel.trial(r, claim=CLAIM, bench=bench))
    assert events[-2:] == [{"part": "s1", "event": "lost", "why": "TimeoutError"}, {"part": "s1", "event": "settled"}]
    assert "PRIVATE" not in json.dumps(events)


def test_real_agent_is_bound_to_one_tool_and_a_budget(bench, monkeypatch):
    monkeypatch.setattr(duel, "config_from_env", config)

    async def go():
        runner = Runner()
        await runner.start()
        try:
            async with duel.Checker(runner, CLAIM, bench, limit=2) as checker:
                assert await checker.run_check("不存在的调用", "True", 'count("nope") == 0') == "检查写法有误：" + checker.tries[0]["message"]
                assert await checker.run_check(**WIDE) == "已执行" and checker.found["status"] == "refuted"
                assert await checker.run_check(**NARROW) == "已执行" and len(checker.tries) == 2, "有了定论就不再接受新检查"
                assert "代码：" in checker._ask() and "bank.charge" in checker._ask()
        finally:
            await runner.stop()

    asyncio.run(go())


def test_route_checks_the_caller_and_reports_only_the_failure_class(bench, monkeypatch):
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", TOKEN)
    body, client = {"request_id": "a" * 32, "claim": CLAIM, "bench": bench.dump()}, TestClient(app)
    assert client.post("/duel", json=body).status_code == 401
    head = {"Authorization": "Bearer " + TOKEN}
    assert client.post("/duel", json={**body, "claim": "短"}, headers=head).status_code == 422
    assert client.post("/duel", json={**body, "verdict": "holds"}, headers=head).status_code == 422

    async def broken(_runner, **_):
        yield {"event": "parts", "items": []}
        raise TimeoutError("PRIVATE_BODY")

    monkeypatch.setattr(duel, "trial", broken)
    monkeypatch.setattr(runtime, "_runner", object())
    reply = client.post("/duel", json=body, headers=head)
    rows = [json.loads(line) for line in reply.text.splitlines()]
    assert [r["event"] for r in rows] == ["parts", "failed"] and rows[1]["why"] == "timeout" and "PRIVATE" not in reply.text
