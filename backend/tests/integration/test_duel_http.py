"""当场对质的HTTP链路。检查员和复核员由替身扮演，裁定、归属、幂等和复验走真实代码与真实执行。"""

import asyncio
import json
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from mindiff import VERSION, Bench, cases, check, extend, plan
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import db_manager
from proofpilot.domain import duel, gaps, relay

EVERY = ("付款出任何错都会标记订单", 'fails("payments.charge") != ""', 'count("db.mark") >= 1')
ONLY = ("付款出错时会标记订单", 'fails("payments.charge") == "ConnectionError"', 'count("db.mark") >= 1')
SOUND = ("付款连不上时会把异常抛出去", 'fails("payments.charge") == "ConnectionError"', 'raised == "ConnectionError"')
WRONG = ("商品为空时会返回空订单", 'given("items") == 0 and given("db.find_order") is None', 'raised == ""')


async def staff(bench, script, opinion, labs):
    """替身检查员照剧本提交检查，替身复核员按opinion给每种表现表态。剧本第4项是检查员自己设计的输入，要等后端做完实验。"""
    yield {"event": "parts", "items": [{"id": f"s{i}", "text": s[0], "checkable": len(s) > 1, "about": "" if len(s) > 1 else "评价"} for i, s in enumerate(script, 1)]}
    for i, (text, *test) in enumerate(script, 1):
        if not test:
            continue
        part, (when, expect, *wishes), mine, tickets = f"s{i}", test, bench, []
        if wishes:
            ticket = uuid4().hex
            labs[ticket] = asyncio.get_running_loop().create_future()
            yield {"part": part, "event": "lab", "ticket": ticket, "rows": [plan(bench, w) for w in wishes]}
            found = await asyncio.wait_for(labs[ticket], 20)
            if found["scenarios"]:
                mine, tickets = extend(bench, found), [ticket]
        result = check(mine, when, expect, text, remind=False)
        shown = cases(result)
        yield {"part": part, "event": "try", "n": 1, "reading": text, "when": when, "expect": expect, "labs": tickets,
               **{k: result[k] for k in ("status", "matched", "total", "broken")}}
        yield {"part": part, "event": "cases", "n": 1, "items": [{"id": c["id"], "text": c["text"]} for c in shown]}
        yield {"part": part, "event": "review", "n": 1, "items": [{"id": c["id"], "because": "看表现", "should": "照原话", "label": opinion(c["role"])} for c in shown]}
        yield {"part": part, "event": "ruling", "n": 1, "kind": "holds", "why": "替身随口说的结论，后端不能采信", **({"open": True} if opinion("open") else {})}
        yield {"part": part, "event": "settled"}
    yield {"event": "end", "usage": {"model_calls": 3}, "model": "stub"}


def honest(role):
    return {"counter": "breaks", "caught": "breaks", "apart": "silent", "missed": "fits", "held": "fits", "fine": "fits", "outside": "silent", "open": ""}[role]


@pytest_asyncio.fixture
async def web(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://staff")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "stub-token")
    for key in ("LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    served = {"script": [EVERY], "opinion": honest, "status": 200, "asked": [], "labs": {}}

    async def handle(request):
        assert request.headers["Authorization"] == "Bearer stub-token"
        body, ticket = json.loads(request.content), request.url.path.rpartition("/labs/")[2]
        if ticket in served["labs"]:
            served["labs"][ticket].set_result(body)
            return httpx.Response(204)
        served["asked"].append(body)

        async def lines():
            async for r in staff(Bench(**body["bench"]), served["script"], served["opinion"], served["labs"]):
                yield (json.dumps(r, ensure_ascii=False) + "\n").encode()

        return httpx.Response(served["status"], content=lines())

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


async def rule_on(http, run, covers):
    """本人说明眼前这种情形算不算在这句话里。"""
    case = run["parts"][0]["proof"][0]["scenario"]
    reply = await http.post(f"duel/claims/{run['id']}/scope", json={"part": "s1", "covers": covers, "scenario": case})
    assert reply.status_code == 200, reply.text
    return reply.json()


async def test_meaning_is_settled_by_the_speaker(web):
    where = await board(web)
    web.served["opinion"] = lambda role: "" if role == "open" else "breaks" if role in {"caught", "outside"} else "fits"
    run = await say(web, where, ONLY)
    part = run["parts"][0]
    assert part["kind"] == "ask" and "TimeoutError" in "".join(part["proof"][0]["conditions"])
    assert (await rule_on(web, run, True))["parts"][0]["kind"] == "partial"
    # 替身把前提之外的情形全当成违反，于是逐种问本人。同一种不会问第二遍，最多问三种
    run, asked = await say(web, where, ONLY), []
    while run["parts"][0]["kind"] == "ask":
        case = run["parts"][0]["proof"][0]
        assert case["text"] not in asked and len(asked) < duel.SPARE
        asked.append(case["text"])
        run = await rule_on(web, run, False)
    narrowed = run["parts"][0]
    assert narrowed["kind"] == "holds" and "TimeoutError" in narrowed["spared"][0] and len(narrowed["spared"]) == len(asked)


async def test_scope_the_two_checkers_disagreed_on_is_asked_not_ruled(web):
    """检查员先认为不包括、复核员认为包括，放宽后才被推翻的，先问本人算不算；说算，照样判错，说不算，按说窄了的重新核。"""
    where = await board(web)
    web.served["opinion"] = lambda role: True if role == "open" else honest(role)
    wide = ("付款连不上会标记订单", 'fails("payments.charge") != ""', 'count("db.mark") >= 1')
    part = (await say(web, where, wide))["parts"][0]
    assert (part["kind"], part["why"]) == ("ask", "narrow") and "TimeoutError" in "".join(part["proof"][0]["conditions"])
    assert (await rule_on(web, await say(web, where, wide), True))["parts"][0]["kind"] == "partial"
    assert (await rule_on(web, await say(web, where, wide), False))["parts"][0]["kind"] == "holds"


async def test_ruling_one_case_out_leaves_the_other_counterexamples(web):
    """说错了的人不能靠一句“我说的不包括这种”就过关。"""
    where = await board(web)
    said = ("下单从来不会抛异常", "True", 'raised == ""')
    run = await say(web, where, said)
    first = run["parts"][0]
    assert first["kind"] in {"fails", "partial"}
    again = (await rule_on(web, run, False))["parts"][0]
    assert again["kind"] != "holds" and again["proof"][0]["conditions"] != first["proof"][0]["conditions"] and len(again["spared"]) == 1
    # 再点一次旧的那种情形，不会多排除一种
    stale = await web.post(f"duel/claims/{run['id']}/scope", json={"part": "s1", "covers": False, "scenario": first["proof"][0]["scenario"]})
    assert stale.status_code == 409


async def test_checker_designs_inputs_and_the_sandbox_runs_them(web):
    """已有情形分不出对错时，检查员设计输入，执行、保存和裁定都在后端。"""
    where = await board(web)
    crowd = ("一单里有很多件商品也只扣一次款", 'len(items) == 9', 'count("payments.charge") == 1',
             {"args": {"items": [{"price": 1, "qty": 1}] * 9}, "returns": {"db.find_order": None}})
    run = await say(web, where, crowd, SOUND)
    part = run["parts"][0]
    assert run["state"] == "done" and part["kind"] == "holds" and part["designed"] == 1 and part["props"]
    assert "labs" not in part and "labs" not in json.dumps(run["parts"][1])
    async with db_manager.get_async_session_context() as db:
        log = (await db.get(duel.Duel, run["id"])).log
        assert len(log["labs"]) == 1 and all("rows" not in s for s in log["steps"])
        mine = where["scenarios"]  # 自己设计的情形排在原有情形后面，只有说明是哪一句才找得到
    alone = await web.post(f"duel/boards/{where['id']}/run", json={"scenario": mine})
    known = await web.post(f"duel/boards/{where['id']}/run", json={"scenario": mine, "claim": run["id"], "part": "s1"})
    assert alone.status_code == 422 and known.status_code == 200 and known.json()["lines"]


async def test_an_impossible_experiment_is_explained_not_fatal(web):
    where = await board(web)
    broken = ("订单为空时会报错", 'given("items") == 0 and given("db.find_order") is None', 'raised == "ValueError"', {"args": {"items": 3}})
    run = await say(web, where, broken)
    assert run["state"] == "done" and run["parts"][0]["kind"] in {"holds", "unclear"} and run["parts"][0]["designed"] == 0


async def test_records_from_an_older_engine_are_redone(web):
    where = await board(web)
    run = await say(web, where, SOUND)
    async with db_manager.get_async_session_context() as db:
        row = await db.get(duel.Board, where["id"])
        row.bench = {**row.bench, "version": "mindiff-1", "scenarios": [], "outcomes": []}
        await db.commit()
    renewed = (await web.get(f"duel/boards/{where['id']}")).json()
    assert renewed["scenarios"] == where["scenarios"] and renewed["code"] == where["code"]
    old = (await web.get(f"duel/claims/{run['id']}")).json()
    assert old["state"] == "failed" and "更新过" in old["why"] and old["text"] == SOUND[0]
    async with db_manager.get_async_session_context() as db:
        assert (await db.get(duel.Board, where["id"])).bench["version"] == VERSION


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
                 web.post(f"duel/boards/{where['id']}/run", json={"scenario": 0}), web.post(f"duel/claims/{run['id']}/scope", json={"part": "s1", "covers": True, "scenario": 0}),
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
