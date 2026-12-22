"""你走之后的HTTP链路。听众由替身给出固定转述，判定、归属和幂等走真实代码。"""

import asyncio
import json
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import db_manager
from proofpilot.domain import echo, gaps

TALK = "面试官：介绍一下项目\n候选人：我们做了一个校园问答助手。重排是我自己写的，用交叉编码器重新打分。效果提升挺明显的。"
POINTS = ["重排是我自己写的", "答对率从61%提到78%"]


def told(who, second="no", say="TA自己写了重排，用交叉编码器打分。"):
    quote = say if second == "no" else say + "答对率从61%提到78%。"
    return [
        {"event": "note", "listener": who, "lines": [{"say": quote, "quote": "重排是我自己写的，用交叉编码器重新打分"}], "puzzled": ""},
        {"event": "carried", "listener": who, "items": [
            {"id": "p1", "core": "", "quote": "TA自己写了重排", "lost": "", "carried": "full"},
            {"id": "p2", "core": "", "quote": "从61%提到78%" if second == "full" else "", "lost": "没提数字", "carried": second}]},
        {"event": "added", "listener": who, "items": []},
    ]


def story(second="no", said="no", choice="none"):
    """替身服务返回的事件流。second决定第二件事有没有被带走。"""
    quote = "答对率从61%提到78%" if said == "full" else ""
    rows = [
        {"event": "check", "items": [{"id": "p1", "said": "full", "quote": "重排是我自己写的"}, {"id": "p2", "said": said, "quote": quote}]},
        {"event": "quiz", "questions": [{"id": f"p{i}", "question": "问", "truth": p, "wrong": ["甲", "乙"]} for i, p in enumerate(POINTS, 1)],
         "key": {who: {"p1": {"A": "truth", "B": "wrong0", "C": "wrong1"}, "p2": {"A": "wrong0", "B": "truth", "C": "wrong1"}} for who in echo.LISTENERS}},
        *(row for who in echo.LISTENERS for row in told(who, second)),
        *({"event": "heard", "listener": who, "answers": [{"id": "p1", "choice": "A", "quote": "重排是我自己写的"}, {"id": "p2", "choice": choice, "quote": quote}]} for who in echo.LISTENERS),
        {"event": "memory", "remember": "TA自己写了重排", "ask": "你提升了多少？"},
        {"event": "end", "usage": {"model_calls": 9}, "model": "stub"},
    ]
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


@pytest_asyncio.fixture
async def web(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://listeners")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "stub-token")
    for key in ("LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    served = {"reply": httpx.Response(200, text=story()), "asked": []}

    def handle(request):
        served["asked"].append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer stub-token"
        reply = served["reply"]
        return httpx.Response(reply.status_code, content=reply.content)

    monkeypatch.setattr(echo, "_client", lambda: real(transport=httpx.MockTransport(handle)))
    real = httpx.AsyncClient
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'echo.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/", timeout=40) as http:
            await sign_in(http)
            http.served = served
            yield http
    finally:
        await echo.release()
        await db_manager.close()


async def sign_in(http):
    http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]


async def begin(http, **extra):
    return await http.post("echo", json={"request_id": uuid4().hex, "text": TALK, "points": POINTS, "guess": 2, **extra})


async def settled(http, run):
    for _ in range(200):
        run = (await http.get("echo/" + run["id"])).json()
        if run["state"] != "running":
            return run
        await asyncio.sleep(.01)
    raise AssertionError("一直没有听完")


async def test_shows_which_step_lost_each_point_and_never_leaks_points_to_the_quiz_taker(web):
    started = await begin(web)
    assert started.status_code == 202, started.text
    run = await settled(web, started.json())
    assert run["state"] == "done", run["why"]
    assert [r["stage"] for r in run["rows"]] == ["landed", "unsaid"]
    assert run["landed"] == 1 and run["guess"] == 2
    assert run["memory"]["remember"].startswith("TA")
    line = run["lines"][1]["text"]
    span = run["rows"][0]["spans"][0]
    assert line[span["start"]:span["end"]] == "重排是我自己写的"
    # 正确选项的位置只留在服务端
    assert "key" not in json.dumps(run) and "truth" not in json.dumps(run["questions"])
    listed = (await web.get("echo")).json()["items"]
    assert listed[0]["landed"] == 1 and listed[0]["total"] == 2


async def test_same_request_id_starts_only_one_round(web):
    key = uuid4().hex
    first, second = await begin(web, request_id=key), await begin(web, request_id=key)
    assert first.json()["id"] == second.json()["id"]
    await settled(web, first.json())
    assert len(web.served["asked"]) == 1


async def test_edit_one_line_keeps_the_same_questions_and_compares(web):
    before = await settled(web, (await begin(web)).json())
    web.served["reply"] = httpx.Response(200, text=story("full", "full", "B"))
    denied = await web.post("echo", json={"request_id": uuid4().hex, "previous_id": before["id"], "edits": [{"line": 0, "text": "替面试官改口"}]})
    assert denied.status_code == 422
    new = before["lines"][1]["text"] + "答对率从61%提到78%。"
    after = await web.post("echo", json={"request_id": uuid4().hex, "previous_id": before["id"], "edits": [{"line": 1, "text": new}]})
    after = await settled(web, after.json())
    assert [r["stage"] for r in after["rows"]] == ["landed", "landed"]
    assert [r["change"] for r in after["rows"]] == ["same", "better"]
    assert after["before"]["landed"] == 1
    assert web.served["asked"][1]["questions"] and web.served["asked"][1]["lines"][1]["text"].endswith("78%。")


async def test_lost_point_enters_the_gap_list_and_is_settled_by_telling_again(web):
    run = await settled(web, (await begin(web)).json())
    assert (await web.post(f"echo/{run['id']}/keep", json={"point": "p1"})).status_code == 422
    kept = (await web.post(f"echo/{run['id']}/keep", json={"point": "p2"})).json()
    assert kept["kept"] == ["p2"]
    gap = (await web.get("gaps")).json()["items"][0]
    assert gap["kind"] == "retell" and gap["thought"] == POINTS[1] and gap["actual"] == "没有说出口"
    async with db_manager.get_async_session_context() as db:
        row = await db.get(gaps.Gap, gap["id"])
        row.due_at = utc_now() - timedelta(minutes=1)
        await db.commit()
    web.served["reply"] = httpx.Response(200, text=story("full", "full", "A").replace('"p2"', '"p9"').replace('"p1"', '"p1"'))
    again = await settled(web, (await begin(web, gap_id=gap["id"], points=[])).json())
    assert [p["text"] for p in again["points"]] == [POINTS[1]]
    after = (await web.get("gaps")).json()["items"][0]
    assert after["step"] == 1 and after["state"] == "practising"


@pytest.mark.parametrize(("reply", "word"), [
    (httpx.Response(429), "稍后"), (httpx.Response(200, text='{"event":"failed","why":"timeout"}\n'), "太久"),
    (httpx.Response(200, text='{"event":"memory","remember":"TA","ask":"?"}\n'), "没有听完"), (httpx.Response(500), "没有听完"),
])
async def test_failure_is_explained_and_can_be_replayed(web, reply, word):
    web.served["reply"] = reply
    run = await settled(web, (await begin(web)).json())
    assert run["state"] == "failed" and word in run["why"] and "rows" not in run
    web.served["reply"] = httpx.Response(200, text=story())
    retry = await web.post("echo", json={"request_id": uuid4().hex, "previous_id": run["id"], "edits": []})
    retry = await settled(web, retry.json())
    assert retry["state"] == "done" and "before" not in retry


async def test_others_cannot_read_change_or_delete(web):
    run = await settled(web, (await begin(web)).json())
    mine = web.headers["Authorization"]
    await sign_in(web)
    for call in (web.get(f"echo/{run['id']}"), web.post(f"echo/{run['id']}/keep", json={"point": "p2"}), web.delete(f"echo/{run['id']}"),
                 web.get(f"echo/{run['id']}/voice/lead"), begin(web, previous_id=run["id"])):
        assert (await call).status_code == 404
    web.headers["Authorization"] = mine
    assert (await web.delete(f"echo/{run['id']}")).status_code == 204
    assert (await web.get(f"echo/{run['id']}")).status_code == 404


async def test_stop_and_restart_leave_a_readable_state(web, monkeypatch):
    gate = asyncio.Event()

    async def hold(run_id):
        try:
            await gate.wait()
        except asyncio.CancelledError:
            await echo._mark(run_id, "stopped")
            raise

    monkeypatch.setattr(echo, "_work", hold)
    run = (await begin(web)).json()
    stopped = (await web.post(f"echo/{run['id']}/stop")).json()
    assert stopped["state"] == "failed" and "没有听完" in stopped["why"]
    lost = (await begin(web)).json()
    echo._jobs.pop(lost["id"])  # 相当于进程重启，后台任务已经不在
    async with db_manager.get_async_session_context() as db:
        (await db.get(echo.EchoRun, lost["id"])).updated_at = utc_now() - timedelta(minutes=5)
        await db.commit()
    assert (await web.get(f"echo/{lost['id']}")).json()["state"] == "failed"


async def test_withdrawn_material_removes_the_rounds_that_used_it(web):
    run = await settled(web, (await begin(web)).json())
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(echo.EchoRun).where(echo.EchoRun.id == run["id"]))
        row.mission_id, row.source = None, {**row.source, "refs": ["m1"]}
        await db.commit()
        assert await echo.forget(db, mission_id=None, refs={"other"}) == 0
        assert await echo.forget(db, mission_id=None, refs={"m1"}) == 1
        await db.commit()
    assert (await web.get(f"echo/{run['id']}")).status_code == 404


async def test_without_a_model_samples_still_show_a_labelled_record(web, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "")
    refused = await begin(web)
    assert refused.status_code == 503 and refused.json()["code"] == "offline"
    web.headers.pop("Authorization")
    items = (await web.get("echo/samples")).json()["items"]
    assert len(items) == 3
    for item in items:
        shown = (await web.get(f"echo/samples/{item['name']}/recorded")).json()
        assert shown["recorded"] and shown["created_at"] and shown["state"] == "done"
        assert len(shown["notes"]) == 3 and [r["text"] for r in shown["rows"]] == item["points"]


async def test_too_little_to_hear_is_refused_with_advice(web):
    assert "太短" in (await begin(web, text="我做了重排")).text
    assert "至少一件" in (await begin(web, points=[])).text
    assert (await begin(web, points=["一"])).status_code == 422
