"""当场对质的HTTP链路。检查员和复核员由替身扮演，裁定、归属、幂等和复验走真实代码与真实执行。"""

import json
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from mindiff import Bench, cases, check
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import db_manager
from proofpilot.domain import duel, gaps, relay

EVERY = ("付款出任何错都会标记订单", 'fails("payments.charge") != ""', 'count("db.mark") >= 1')
ONLY = ("付款出错时会标记订单", 'fails("payments.charge") == "ConnectionError"', 'count("db.mark") >= 1')
SOUND = ("付款连不上时会把异常抛出去", 'fails("payments.charge") == "ConnectionError"', 'raised == "ConnectionError"')
WRONG = ("商品为空时会返回空订单", 'given("items") == 0 and given("db.find_order") is None', 'raised == ""')


def staff(bench, script, opinion):
    """替身检查员照剧本提交检查，替身复核员按opinion给每种表现表态。"""
    rows = [{"event": "parts", "items": [{"id": f"s{i}", "text": s[0], "checkable": len(s) > 1, "about": "" if len(s) > 1 else "评价"} for i, s in enumerate(script, 1)]}]
    for i, (text, *test) in enumerate(script, 1):
        if not test:
            continue
        part, result = f"s{i}", check(bench, *test)
        shown = cases(result)
        rows += [
            {"part": part, "event": "try", "n": 1, "reading": text, "when": test[0], "expect": test[1], **{k: result[k] for k in ("status", "matched", "total", "broken")}},
            {"part": part, "event": "cases", "n": 1, "items": [{"id": c["id"], "text": c["text"]} for c in shown]},
            {"part": part, "event": "review", "n": 1, "items": [{"id": c["id"], "because": "看表现", "label": opinion(c["role"])} for c in shown]},
            {"part": part, "event": "ruling", "n": 1, "kind": "holds", "why": "替身随口说的结论，后端不能采信"},
            {"part": part, "event": "settled"},
        ]
    return [*rows, {"event": "end", "usage": {"model_calls": 3}, "model": "stub"}]


def honest(role):
    return {"counter": "breaks", "caught": "breaks", "missed": "fits", "fine": "fits", "outside": "silent"}[role]


@pytest_asyncio.fixture
async def web(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://staff")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "stub-token")
    for key in ("LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    served = {"script": [EVERY], "opinion": honest, "status": 200, "asked": []}

    def handle(request):
        body = json.loads(request.content)
        served["asked"].append(body)
        rows = staff(Bench(**body["bench"]), served["script"], served["opinion"])
        return httpx.Response(served["status"], text="".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    real = httpx.AsyncClient
    monkeypatch.setattr(relay, "_client", lambda: real(transport=httpx.MockTransport(handle)))
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'duel.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with real(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/", timeout=60) as http:
            await sign_in(http)
            http.served = served
            yield http
    finally:
        await relay.release()
        await db_manager.close()


async def sign_in(http):
    http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]


async def board(http):
    opened = await http.post("duel/boards", json={"entry": "create_order", "sample": "create_order"})
    assert opened.status_code == 200, opened.text
    return opened.json()


async def say(http, where, *script, **extra):
    http.served["script"] = list(script)
    started = await http.post(f"duel/boards/{where['id']}/claims", json={"request_id": uuid4().hex, "text": "。".join(s[0] for s in script), **extra})
    assert started.status_code == 202, started.text
    return await settled(http, started.json())


async def settled(http, run):
    import asyncio

    for _ in range(400):
        run = (await http.get("duel/claims/" + run["id"])).json()
        if run["state"] != "running":
            return run
        await asyncio.sleep(.01)
    raise AssertionError("一直没有核完")


async def truths(where):
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(duel.Board).where(duel.Board.id == where["id"]))
        return [x["truth"] for x in row.rounds[-1]["items"]]


async def test_code_is_executed_once_and_offers_lines_to_try(web):
    first, second = await board(web), await board(web)
    assert first["id"] == second["id"] and first["scenarios"] > 20 and first["versions"] > 5
    assert len(first["hints"]) == 4 and first["code"]["text"].startswith("async def create_order")
    assert "bench" not in first and [b["id"] for b in (await web.get("duel/boards")).json()["items"]] == [first["id"]]


async def test_verdict_comes_from_execution_not_from_what_the_agent_says(web):
    where = await board(web)
    run = await say(web, where, EVERY, SOUND, WRONG, ("这个函数写得很稳",), bet="holds")
    assert run["state"] == "done", run["why"]
    every, sound, wrong, opinion = run["parts"]
    assert (every["kind"], sound["kind"], wrong["kind"], opinion["kind"]) == ("partial", "holds", "fails", "opinion")
    # 不成立要给出推翻它的情形，以及心里那一版和真实代码差在哪
    assert "TimeoutError" in "".join(every["proof"][0]["conditions"]) and every["limits"]
    assert every["mend"]["line"] and "except" in json.dumps(every["mend"]["diff"], ensure_ascii=False)
    # 成立要说得出是哪一行撑着，改掉就不成立
    assert sound["props"] and all(p["belief"] for p in sound["props"])
    assert run["score"] == {"holds": 1, "checked": 3} and run["bet"] == "holds"
    assert "替身随口说的结论" not in json.dumps(run, ensure_ascii=False)


async def test_meaning_is_settled_by_the_speaker(web):
    where = await board(web)
    web.served["opinion"] = lambda role: "breaks" if role in {"caught", "outside"} else "fits"
    part = (await say(web, where, ONLY))["parts"][0]
    assert part["kind"] == "ask" and "TimeoutError" in "".join(part["proof"][0]["conditions"])
    run = await say(web, where, ONLY)
    url = f"duel/claims/{run['id']}/scope"
    assert (await web.post(url, json={"part": "s1", "covers": True})).json()["parts"][0]["kind"] == "partial"
    narrowed = (await web.post(url, json={"part": "s1", "covers": False})).json()["parts"][0]
    assert narrowed["kind"] == "holds" and narrowed["covers"] is False


async def test_saying_it_again_is_compared_with_the_first_try(web):
    where = await board(web)
    first = await say(web, where, EVERY)
    second = await say(web, where, SOUND, previous_id=first["id"])
    assert second["before"] == {"text": EVERY[0], "holds": 0, "checked": 1} and second["score"]["holds"] == 1
    other = (await web.post("duel/boards", json={"entry": "call_with_retry", "sample": "call_with_retry"})).json()
    refused = await web.post(f"duel/boards/{other['id']}/claims", json={"request_id": uuid4().hex, "text": "另一段代码", "previous_id": first["id"]})
    assert refused.status_code == 422


async def test_same_request_id_starts_one_check(web):
    where, body = await board(web), {"request_id": uuid4().hex, "text": EVERY[0]}
    a, b = [await web.post(f"duel/boards/{where['id']}/claims", json=body) for _ in range(2)]
    assert a.json()["id"] == b.json()["id"]
    await settled(web, a.json())
    assert len(web.served["asked"]) == 1


async def test_interviewer_statements_hide_the_truth_until_answered(web, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "")  # 这一半不需要模型
    where = await board(web)
    refused = await web.post(f"duel/boards/{where['id']}/claims", json={"request_id": uuid4().hex, "text": EVERY[0]})
    assert refused.status_code == 503 and refused.json()["code"] == "offline"
    row = (await web.post(f"duel/boards/{where['id']}/rounds", json={})).json()
    again = (await web.post(f"duel/boards/{where['id']}/rounds", json={})).json()
    assert row["id"] == again["id"], "没答完不换新题"
    assert len(row["items"]) == 5 and all(set(x) == {"n", "text"} for x in row["items"])
    truth, url = await truths(where), f"duel/boards/{where['id']}/rounds/{row['id']}"
    assert {True, False} == set(truth)
    assert (await web.post(url + "/answers", json={"item": 3, "agree": True})).status_code == 409
    for n in range(5):  # 句句点头
        row = (await web.post(url + "/answers", json={"item": n, "agree": True})).json()
    assert row["done"] and row["nodded"] == truth.count(False) and row["denied"] == 0
    assert (await web.post(url + "/answers", json={"item": 0, "agree": False})).status_code == 409
    for x in row["items"]:
        assert x["props"] if x["truth"] else x["proof"]["conditions"] and x["fact"] and x["line"]


async def test_a_nodded_falsehood_is_asked_again_later(web):
    where = await board(web)
    row = (await web.post(f"duel/boards/{where['id']}/rounds", json={})).json()
    truth, url = await truths(where), f"duel/boards/{where['id']}/rounds/{row['id']}"
    for n in range(5):
        await web.post(url + "/answers", json={"item": n, "agree": True})
    slipped = truth.index(False)
    assert (await web.post(url + "/keep", json={"item": truth.index(True)})).status_code == 422
    gap = (await web.post(url + "/keep", json={"item": slipped})).json()
    assert gap["kind"] == "claim" and gap["source"]["board"] == where["id"]
    async with db_manager.get_async_session_context() as db:
        (await db.get(gaps.Gap, gap["id"])).due_at = utc_now() - timedelta(minutes=1)
        await db.commit()
    retest = (await web.post(f"duel/boards/{where['id']}/rounds", json={"gap_id": gap["id"]})).json()
    asked = await truths(where)
    assert len(retest["items"]) == 2 and set(asked) == {True, False}
    for n, right in enumerate(asked):
        retest = (await web.post(f"duel/boards/{where['id']}/rounds/{retest['id']}/answers", json={"item": n, "agree": right})).json()
    assert retest["settled"] == "held"
    assert (await web.get("gaps")).json()["items"][0]["step"] == 1


async def test_wrong_claim_is_kept_with_its_counterexample(web):
    where = await board(web)
    run = await say(web, where, EVERY, SOUND)
    assert (await web.post(f"duel/claims/{run['id']}/keep", json={"part": "s2"})).status_code == 422
    assert (await web.post(f"duel/claims/{run['id']}/keep", json={"part": "s1"})).json()["kept"] == ["s1"]
    gap = (await web.get("gaps")).json()["items"][0]
    assert gap["thought"] == EVERY[0] and "TimeoutError" in gap["actual"] and gap["evidence"][0]["when"]


async def test_any_scenario_can_be_run_live(web):
    where = await board(web)
    part = (await say(web, where, EVERY))["parts"][0]
    ran = (await web.post(f"duel/boards/{where['id']}/run", json={"scenario": part["proof"][0]["scenario"]})).json()
    top = where["code"]["line"]
    assert ran["lines"] and all(top <= n < top + len(where["code"]["text"].splitlines()) for n in ran["lines"])
    assert (await web.post(f"duel/boards/{where['id']}/run", json={"scenario": 99999})).status_code == 422


@pytest.mark.parametrize(("status", "word"), [(429, "稍后"), (504, "太久"), (500, "没有核完")])
async def test_failure_is_explained(web, status, word):
    where = await board(web)
    web.served["status"] = status
    run = await say(web, where, EVERY)
    assert run["state"] == "failed" and word in run["why"] and "score" not in run


async def test_others_see_nothing(web):
    where = await board(web)
    run = await say(web, where, EVERY)
    row = (await web.post(f"duel/boards/{where['id']}/rounds", json={})).json()
    await sign_in(web)
    for call in (web.get(f"duel/boards/{where['id']}"), web.get(f"duel/claims/{run['id']}"), web.delete(f"duel/boards/{where['id']}"),
                 web.post(f"duel/boards/{where['id']}/rounds", json={}), web.post(f"duel/boards/{where['id']}/rounds/{row['id']}/answers", json={"item": 0, "agree": True}),
                 web.post(f"duel/boards/{where['id']}/run", json={"scenario": 0}), web.post(f"duel/claims/{run['id']}/scope", json={"part": "s1", "covers": True}),
                 web.post(f"duel/boards/{where['id']}/claims", json={"request_id": uuid4().hex, "text": "别人的代码"})):
        assert (await call).status_code == 404


async def test_withdrawn_source_takes_its_words_along(web):
    where = await board(web)
    run = await say(web, where, EVERY)
    async with db_manager.get_async_session_context() as db:
        row = await db.get(duel.Board, where["id"])
        row.origin = {**row.origin, "refs": ["scan1"]}
        await db.commit()
        assert await duel.forget(db, mission_id=None, refs={"other"}) == 0
        assert await duel.forget(db, mission_id=None, refs={"scan1"}) == 1
        await db.commit()
    assert (await web.get(f"duel/boards/{where['id']}")).status_code == 404
    assert (await web.get(f"duel/claims/{run['id']}")).status_code == 404
