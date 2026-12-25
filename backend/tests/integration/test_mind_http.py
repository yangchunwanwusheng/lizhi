"""脑内代码与错位清单的真实HTTP链路。题目和结论都来自本机执行，不经过模型。"""

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest_asyncio
from mindiff import Deck, Diagnosis, build_deck, next_question
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import db_manager
from proofpilot.domain import gaps, mind, mind_sources, mind_words

RETRY = '''import asyncio


async def ask(question, client, attempts=3):
    """超时才重试。"""
    for attempt in range(attempts):
        try:
            return await client.complete(question, timeout=10)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(2 ** attempt)
'''


@pytest_asyncio.fixture
async def web(tmp_path, monkeypatch):
    for key in ("JIUWEN_URL", "JIUWEN_SERVICE_TOKEN", "LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'mind.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/", timeout=40) as http:
            await sign_in(http)
            yield http
    finally:
        await db_manager.close()


async def sign_in(http):
    http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]


async def begin(http, **extra):
    body = {"request_id": uuid4().hex, "entry": "ask", "source": RETRY, "path": "app/ask.py", **extra}
    return await http.post("mind/sessions", json=body)


async def play(http, session, choose):
    """按choose(deck, 场景)给出的选择一直答到结束。"""
    while session["state"] == "asking":
        async with db_manager.get_async_session_context() as db:
            deck = Deck.load((await db.get(mind.MindSession, session["id"])).deck)
        question = session["question"]
        choice = choose(deck, question["scenario"])
        if choice not in [o["id"] for o in question["options"]]:
            choice = "none"
        reply = await http.post(f"mind/sessions/{session['id']}/answers", json={
            "number": session["answered"] + 1, "scenario": question["scenario"], "choice": choice})
        assert reply.status_code == 200, reply.text
        session = reply.json()
    return session


def truth(deck, scenario):
    return deck.scenarios[scenario]["base"]


def believes(family):
    def choose(deck, scenario):
        row = deck.scenarios[scenario]
        vid = next(v["id"] for v in deck.variants if v["family"] == family)
        return row["cells"].get(vid, row["base"])

    return choose


async def test_correct_understanding_is_confirmed_and_shows_what_was_ruled_out(web):
    started = await begin(web)
    assert started.status_code == 200, started.text
    session = started.json()
    assert session["state"] == "asking" and "verdict" not in session and "coverage" not in session
    done = await play(web, session, truth)
    assert done["verdict"]["kind"] == "aligned"
    assert done["coverage"]["ruled_out"] >= 1
    assert all(row["matched"] for row in done["history"])
    refused = await web.post(f"mind/sessions/{session['id']}/resolve", json={"choice": "memory"})
    assert refused.status_code == 422


async def test_wrong_belief_is_located_then_enters_the_gap_list(web):
    done = await play(web, (await begin(web)).json(), believes("catch"))
    verdict = done["verdict"]
    assert verdict["kind"] == "gap" and verdict["family"] == "catch"
    assert any(row["kind"] != "same" for row in verdict["diff"])
    assert done["code"]["text"].split("\n")[verdict["line"] - done["code"]["line"]].strip().startswith("except")

    scenario = done["history"][verdict["evidence"][0]]["scenario"]
    real = (await web.post(f"mind/sessions/{done['id']}/run", json={"scenario": scenario})).json()
    mine = (await web.post(f"mind/sessions/{done['id']}/run", json={"scenario": scenario, "version": "mine"})).json()
    assert real["lines"] and mine["lines"] and real["code"] != mine["code"]

    url = f"mind/sessions/{done['id']}/resolve"
    first = (await web.post(url, json={"choice": "memory"})).json()
    again = (await web.post(url, json={"choice": "memory"})).json()
    assert first["resolution"] == again["resolution"]
    assert (await web.post(url, json={"choice": "code"})).status_code == 409
    listed = (await web.get("gaps")).json()
    assert len(listed["items"]) == 1 and listed["due"] == 0
    assert listed["items"][0]["source"]["line"] == verdict["line"] and "refs" not in listed["items"][0]["source"]


async def test_same_code_can_be_guessed_again_without_losing_the_first_try(web):
    first = await play(web, (await begin(web, mode="closed")).json(), truth)
    assert all(row["proof"] for row in first["coverage"]["rows"] if row["state"] == "ruled_out")
    url, body = f"mind/sessions/{first['id']}/again", {"request_id": uuid4().hex, "mode": "open"}
    second = (await web.post(url, json=body)).json()
    assert second["id"] != first["id"] and second["state"] == "asking" and second["answered"] == 0 and second["mode"] == "open"
    assert (await web.post(url, json=body)).json()["id"] == second["id"]
    kept = (await web.get(f"mind/sessions/{first['id']}")).json()
    assert kept["state"] == "done" and kept["verdict"] == first["verdict"]
    await sign_in(web)
    assert (await web.post(url, json={"request_id": uuid4().hex})).status_code == 404


async def test_plain_words_come_from_the_service_and_stay_with_the_answer(web, monkeypatch):
    """措辞由智能体写，题目仍按执行结果判。写的一方拿不到函数体，作答后复盘用的是同一句话。"""
    sent = []

    async def write(at, asked):
        sent.append(asked)
        mind_words._done[at] = {"scene": "情形" + at[:4], "options": [f"说法{n}" for n in range(len(asked["options"]))]}

    monkeypatch.setattr(mind_words, "_write", write)
    monkeypatch.setattr(mind_words, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    monkeypatch.setattr(mind, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    session = (await begin(web)).json()
    url = f"mind/sessions/{session['id']}"
    assert session["words"] is True
    say = (await web.get(url + "/words", params={"number": 1})).json()["say"]
    assert len(say["options"]) == len(session["question"]["options"])
    assert "client.complete(" not in json.dumps(sent, ensure_ascii=False) and sent[0]["head"].startswith("async def ask(question, client, attempts=3)")
    assert (await web.get(url + "/words", params={"number": 2})).json()["say"] is None
    question = session["question"]
    picked = question["options"][0]["id"]
    after = (await web.post(url + "/answers", json={"number": 1, "scenario": question["scenario"], "choice": picked, "plain": True})).json()
    for _ in range(50):
        if len(sent) > 1:
            break
        await asyncio.sleep(0.05)
    assert len(sent) > 1, "下一题要提前写好"
    done = (await web.post(url + "/finish", json={})).json() if after["state"] == "asking" else after
    first = done["history"][0]
    assert first["say"]["scene"] == say["scene"] and first["say"]["said"] == "说法0" and first["say"]["real"].startswith("说法")


async def test_declining_the_model_keeps_the_execution_record(web, monkeypatch):
    monkeypatch.setattr(mind_words, "_write", None)
    session = (await begin(web, plain=False)).json()
    assert session["words"] is False
    assert (await web.get(f"mind/sessions/{session['id']}/words", params={"number": 1})).json()["say"] is None


async def test_every_sample_opens_in_plain_words_without_a_model(web):
    """示例的措辞随产品附带。引擎或示例改过之后没重写，这里会失败。"""
    missing = []
    for row in mind_sources.samples().values():
        deck = await build_deck(row["source"], row["entry"], "zh")
        asked = mind_words.brief(deck, next_question(deck, Diagnosis()))
        say = mind_words.known(asked)
        if say is None:
            missing.append(row["name"])
        elif any("没有响应" in c for c in asked["conditions"]) and "Timeout" not in str(asked["conditions"]):
            assert "超时" not in say["scene"], "没有响应不能说成超时，那是要他猜的"
    assert not missing, "运行 python tools/word_samples.py write"


async def test_the_code_can_be_wrong_instead_of_the_person(web):
    done = await play(web, (await begin(web)).json(), believes("catch"))
    fixed = (await web.post(f"mind/sessions/{done['id']}/resolve", json={"choice": "code"})).json()["resolution"]
    assert fixed["patch"].startswith("--- a/app/ask.py\n+++ b/app/ask.py\n@@ -")
    assert fixed["expect"] and all(row["then"] != row["now"] for row in fixed["expect"])
    assert not (await web.get("gaps")).json()["items"]


async def test_retest_uses_another_function_and_only_counts_when_due(web):
    done = await play(web, (await begin(web)).json(), believes("catch"))
    gap_id = (await web.post(f"mind/sessions/{done['id']}/resolve", json={"choice": "memory"})).json()["resolution"]["gap_id"]

    early = (await web.post(f"gaps/{gap_id}/retest", json={"request_id": uuid4().hex})).json()
    assert early["origin"]["kind"] == "sample" and early["mode"] == "open"
    assert (await play(web, early, truth))["verdict"]["retest"] == "practised"

    async with db_manager.get_async_session_context() as db:
        row = await db.get(gaps.Gap, gap_id)
        row.due_at = utc_now() - timedelta(minutes=1)
        await db.commit()
    assert (await web.get("gaps")).json()["due"] == 1
    due = (await web.post(f"gaps/{gap_id}/retest", json={"request_id": uuid4().hex})).json()
    assert due["origin"]["name"] != early["origin"]["name"]
    assert (await play(web, due, truth))["verdict"]["retest"] == "held"
    item = (await web.get("gaps")).json()["items"][0]
    assert item["state"] == "practising" and item["step"] == 1

    wrong = (await web.post(f"gaps/{gap_id}/retest", json={"request_id": uuid4().hex})).json()
    assert (await play(web, wrong, believes("catch")))["verdict"]["retest"] == "slipped"
    assert (await web.get("gaps")).json()["items"][0]["step"] == 0


async def test_requests_are_idempotent_private_and_reject_stale_pages(web):
    key = uuid4().hex
    first, again = (await begin(web, request_id=key)).json(), (await begin(web, request_id=key)).json()
    assert first["id"] == again["id"]
    assert (await begin(web, request_id=key, source=RETRY + "\nX = 1\n")).status_code == 409
    url = f"mind/sessions/{first['id']}"
    bet = {"number": 1, "scenario": first["question"]["scenario"], "choice": first["question"]["options"][0]["id"]}
    one, two = await web.post(url + "/answers", json=bet), await web.post(url + "/answers", json=bet)
    assert one.json()["answered"] == two.json()["answered"] == 1
    assert (await web.post(url + "/answers", json={**bet, "choice": "none"})).status_code == 409
    assert (await web.post(url + "/run", json={"scenario": 0})).status_code == 409
    await sign_in(web)
    assert (await web.get(url)).status_code == 404
    assert (await web.post(url + "/answers", json={**bet, "number": 2})).status_code == 404
    assert (await web.get("mind/sessions")).json()["items"] == []


async def test_unaskable_code_says_why(web):
    broken = await begin(web, source="def ask(:\n  pass\n")
    assert broken.status_code == 422 and broken.json()["detail"]["code"] == "syntax"
    missing = await begin(web, entry="nothing")
    assert missing.status_code == 422 and "nothing" in missing.json()["detail"]["message"]
    plain = await begin(web, source="def ask(a):\n    return a\n")
    assert plain.status_code == 422


async def test_repository_functions_follow_the_material_when_withdrawn(web):
    mission = (await web.post("proofpilot/missions", json={"title": "A", "role": "后端开发"})).json()["id"]
    scan = (await web.post("studio/quickscan", json={
        "mission_id": mission, "resume_text": "我负责订单工具的超时重试和幂等处理。", "demo_preset": "demo-agent-platform"})).json()
    assert "functions" not in scan
    listed = (await web.get(f"mind/project/{mission}")).json()["items"]
    assert listed and all("source" not in item for item in listed)
    pick = listed[0]
    started = await web.post("mind/sessions", json={"request_id": uuid4().hex, "entry": pick["entry"], "path": pick["path"],
                                                    "scan_id": pick["scan_id"], "mission_id": mission})
    assert started.status_code == 200, started.text
    assert "refs" not in started.json()["origin"]
    async with db_manager.get_async_session_context() as db:
        assert await mind.forget(db, mission_id=mission, refs={pick["scan_id"]}) == 1
        await db.commit()
        assert not list(await db.scalars(select(mind.MindSession)))


async def test_every_sample_can_be_played(web):
    items = (await web.get("mind/samples")).json()["items"]
    assert len(items) >= 30 and {i["topic"] for i in items} == {"rag", "agent", "web", "infra", "data"}
    session = (await web.post("mind/sessions", json={"request_id": uuid4().hex, "sample": items[0]["name"], "entry": items[0]["entry"]})).json()
    assert session["mode"] == "closed" and session["words"] and session["question"]["options"]
