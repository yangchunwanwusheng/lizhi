"""当场对质的HTTP链路。智能体由替身扮演，执行、记账、归属、幂等和复验走真实代码与真实执行。"""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from mindiff import VERSION, Bench, check, extend, plan, witness
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import db_manager
from proofpilot.domain import duel, gaps, relay

EVERY = ("付款出任何错都会标记订单", 'fails("payments.charge") != ""', 'count("db.mark") >= 1')
SOUND = ("付款连不上时会把异常抛出去", 'fails("payments.charge") == "ConnectionError"', 'raised == "ConnectionError"')
WRONG = ("商品为空时会返回空订单", 'given("items") == 0 and given("db.find_order") is None', 'raised == ""')


def look(bench, when, expect, scenario, variant=""):
    """没看代码的替身照着写明的前提和结果看一条记录：没说到、对得上、对不上。"""
    row = bench.scenarios[scenario]
    seen = check(replace(bench, scenarios=[{**row, "base": row["cells"][variant] if variant else row["base"]}]), when, expect)
    return "silent" if not seen["matched"] else "breaks" if seen["broken"] else "fits"


async def staff(bench, script, twist, labs, gate):
    """替身照剧本演一遍：读代码、安排输入、摆出记录、几个人表态、给出看法。剧本第4项是自己设计的输入，要等后端做完实验。twist用来让其中一位出错或说谎。"""
    yield {"event": "parts", "items": [{"id": f"s{i}", "text": s[0], "checkable": len(s) > 1, "about": "" if len(s) > 1 else "评价"} for i, s in enumerate(script, 1)]}
    for i, (_, *test) in enumerate(script, 1):
        if not test:
            continue
        part, (when, expect, *wishes), mine, tickets = f"s{i}", test, bench, []
        yield {"part": part, "event": "study", "n": 0, "verdict": "right", "should": "照原话应当这样", "because": "读代码的说法", "cases": []}
        if wishes:
            ticket = uuid4().hex
            labs[ticket] = asyncio.get_running_loop().create_future()
            yield {"part": part, "event": "lab", "n": 1, "ticket": ticket, "rows": [plan(bench, w) for w in wishes]}
            found = await asyncio.wait_for(labs[ticket], 20)
            if found["scenarios"]:
                mine, tickets = extend(bench, found), [ticket]
        bad = [e["scenario"] for e in check(mine, when, expect).get("examples", ())]
        seen = {n: look(mine, when, expect, n) for n in range(len(mine.scenarios)) if n not in bad}
        good, rest = ([n for n, label in seen.items() if label == want] for want in ("fits", "silent"))
        good = [n for n in good if n >= len(bench.scenarios)] + good[:3]
        rows = [(n, "") for n in dict.fromkeys([*bad, *good, *rest[:2]])] + [(n, v) for n in dict.fromkeys([*bad[:1], *good[:2]]) for v in witness.lineup(mine, n)]
        items = [{"id": f"r{k}", "scenario": n, "variant": v, "text": witness.told(mine, n, v)} for k, (n, v) in enumerate(rows, 1)]
        votes = {x["id"]: look(mine, when, expect, x["scenario"], x["variant"]) for x in items}
        cited = [x["id"] for x in items if not x["variant"] and votes[x["id"]] == "breaks"]
        view = {"verdict": "right" if not cited else "half" if good else "wrong", "cases": cited, "because": "读代码的说法"}
        twist(items, votes, view)
        yield {"part": part, "event": "cases", "n": 1, "items": items}
        await gate.wait()
        for by in ("reviewer", "lineup"):
            yield {"part": part, "event": "review", "n": 1, "by": by, "items": [{"id": k, "because": "看记录", "should": "照原话", "label": label} for k, label in votes.items()]}
        yield {"part": part, "event": "ruling", "n": 1, "kind": "holds", "why": "替身随口说的结论，后端不能采信", "view": view, "labs": tickets}
        yield {"part": part, "event": "settled"}
    yield {"event": "end", "usage": {"model_calls": 3}, "model": "stub"}


@pytest_asyncio.fixture
async def web(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://staff")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "stub-token")
    for key in ("LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    served = {"script": [EVERY], "twist": lambda *_: None, "status": 200, "asked": [], "labs": {}, "gate": asyncio.Event()}
    served["gate"].set()

    async def handle(request):
        assert request.headers["Authorization"] == "Bearer stub-token"
        body, ticket = json.loads(request.content), request.url.path.rpartition("/labs/")[2]
        if ticket in served["labs"]:
            served["labs"][ticket].set_result(body)
            return httpx.Response(204)
        served["asked"].append(body)

        async def lines():
            async for r in staff(Bench(**body["bench"]), served["script"], served["twist"], served["labs"], served["gate"]):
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
    # 不成立要给出推翻它的情形、真实结果，以及心里那一版和真实代码差在哪
    first = every["proof"][0]
    assert "TimeoutError" in "".join(first["conditions"]) and first["view"]["head"] and first["should"] == "照原话" and first["votes"]["breaks"] == 2
    assert every["mend"]["line"] and "except" in json.dumps(every["mend"]["diff"], ensure_ascii=False)
    # 成立要说得出是哪一行撑着，改掉就不成立
    assert sound["props"] and all(p["belief"] and p["example"] for p in sound["props"]) and "mend" not in sound and not sound["proof"]
    trail = sound["records"]
    assert {r["real"] for g in trail for r in g["rows"]} == {True, False} and all(g["conditions"] and g["rows"][0]["votes"] for g in trail)
    assert run["score"] == {"holds": 1, "checked": 3} and run["bet"] == "holds"
    assert "替身随口说的结论" not in json.dumps(run, ensure_ascii=False)


async def test_a_made_up_record_counts_for_nothing(web):
    """记录的文字由后端用执行结果现算。编一条出来说人家错，不算数，对它的表态也作废。"""
    def forge(items, votes, view):
        items[0]["text"] = items[0]["text"].split(" → ")[0] + " → 返回`'编出来的'`"
        votes[items[0]["id"]] = "breaks"
        view.update(verdict="wrong", cases=[items[0]["id"]])

    web.served["twist"] = forge
    part = (await say(web, await board(web), SOUND))["parts"][0]
    assert part["kind"] == "unclear" and not part["proof"] and part["doubted"]
    assert part["records"] and "编出来的" not in json.dumps(part, ensure_ascii=False)


async def test_reading_the_code_is_not_enough_to_call_it_wrong(web):
    """只有读代码的人说错、没看代码的人都看不出哪里不对，就不能判错。"""
    where = await board(web)
    web.served["twist"] = lambda items, votes, view: view.update(verdict="wrong", cases=[next(k for k, v in votes.items() if v == "fits")])
    assert (await say(web, where, SOUND))["parts"][0]["kind"] == "unclear"
    web.served["twist"] = lambda items, votes, view: view.update(verdict="wrong", cases=[next(k for k, v in votes.items() if v == "silent")])
    assert (await say(web, where, SOUND))["parts"][0]["kind"] == "ask", "争的是话的意思，问本人"
    web.served["twist"] = lambda items, votes, view: view.update(verdict="wrong", cases=[])
    assert (await say(web, where, SOUND))["parts"][0]["kind"] == "unclear"


async def test_waiting_says_what_is_going_on(web):
    where = await board(web)
    web.served["gate"].clear()
    web.served["script"] = [EVERY, SOUND]
    run = (await web.post(f"duel/boards/{where['id']}/claims", json={"request_id": uuid4().hex, "text": EVERY[0]})).json()
    for _ in range(300):
        run = (await web.get("duel/claims/" + run["id"])).json()
        if run["parts"] and run["parts"][0].get("ran"):
            break
        await asyncio.sleep(.01)
    first, second = run["parts"]
    assert first["kind"] == second["kind"] == "pending" and first["step"] == "review" and first["ran"] >= 2 and second["step"] == "read"
    web.served["gate"].set()
    assert [p["kind"] for p in (await settled(web, run))["parts"]] == ["partial", "holds"]


async def rule_on(http, run, covers):
    """本人说明眼前这种情形算不算在这句话里。"""
    case = run["parts"][0]["proof"][0]["scenario"]
    reply = await http.post(f"duel/claims/{run['id']}/scope", json={"part": "s1", "covers": covers, "scenario": case})
    assert reply.status_code == 200, reply.text
    return reply.json()


def unsure(items, votes, view):
    """读代码的人认为超时那种情形对不上，没看代码的人觉得原话没提到它。"""
    for k in view["cases"]:
        votes[k] = "silent"


async def test_meaning_is_settled_by_the_speaker(web):
    """原话包不包括这种情形，由本人定。说包括，照样判错；说不包括，剩下的都对得上才算站得住。"""
    where = await board(web)
    web.served["twist"] = unsure
    run = await say(web, where, EVERY)
    part = run["parts"][0]
    assert part["kind"] == "ask" and "TimeoutError" in "".join(part["proof"][0]["conditions"])
    assert (await rule_on(web, run, True))["parts"][0]["kind"] == "partial"
    # 逐种问本人，同一种不会问第二遍，最多问三种
    run, asked = await say(web, where, EVERY), []
    while run["parts"][0]["kind"] == "ask":
        case = run["parts"][0]["proof"][0]
        assert case["conditions"] not in asked and len(asked) < duel.SPARE
        asked.append(case["conditions"])
        run = await rule_on(web, run, False)
    narrowed = run["parts"][0]
    assert narrowed["kind"] == "holds" and "TimeoutError" in narrowed["spared"][0] and len(narrowed["spared"]) == len(asked)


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
    crowd = ("一单里有很多件商品也只扣一次款", "len(items) == 9", 'count("payments.charge") == 1',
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
    assert run["state"] == "done" and run["parts"][0]["kind"] == "holds" and run["parts"][0]["designed"] == 0


async def test_what_cannot_be_checked_or_was_cut_short_is_said_plainly(web, monkeypatch):
    where, real = await board(web), staff

    async def cut_short(*args):
        async for item in real(*args):
            if item.get("part") == "s1" and item["event"] in {"cases", "review"}:
                continue
            if item["event"] == "ruling":
                if item["part"] == "s1":
                    yield {"part": "s1", "event": "unchecked", "n": 1, "said": "没法安排几个调用同时来"}
                continue
            yield item

    monkeypatch.setitem(globals(), "staff", cut_short)
    first, second = (await say(web, where, EVERY, SOUND))["parts"]
    assert (first["kind"], first["said"]) == ("unchecked", "没法安排几个调用同时来") and second["kind"] == "lost"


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
