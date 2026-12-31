"""当场核对：说一句，后台真跑，下一个间隙说出来。合成身份、临时SQLite、本机ASGI；代码真实执行，只替换模型。"""

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from mindiff import Bench, build_bench, claims
from sqlalchemy import select, update

from proofpilot.api.main import create_app
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import db_manager
from proofpilot.domain import duel, interview_plan, interview_probes, live_check, relay
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain.models import Record
from tests.integration.test_duel_http import staff

SOURCE = '''def create_order(store, client, order_id, amount):
    """下单，超时重试一次"""
    if amount <= 0:
        return None
    cached = store.get(order_id)
    if cached:
        return cached
    try:
        result = client.post("/orders", order_id, timeout=5)
    except TimeoutError:
        result = client.post("/orders", order_id, timeout=5)
    store.set(order_id, result)
    return result
'''
ZERO = ("金额是0时会抛出异常", 'given("amount") == 0', 'raised != ""')
QUIET = ("金额是0时返回None", 'given("amount") == 0', "result == None")
GOES = ("改动之后金额是0也会去请求下单接口", 'given("amount") == 0 and given("store.get") is None', 'count("client.post") >= 1')
NEXT = "页面没收到结果时用户会看到什么提示？"
BREAKER = '''def guarded(state, service, payload):
    try:
        return service.call(payload)
    except ConnectionError:
        state["failures"] += 1
        raise
    except TimeoutError:
        raise
'''


@pytest_asyncio.fixture
async def room(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://staff")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "stub-token")
    for key in ("DASHSCOPE_API_KEY", "LLM_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(key, "")
    served = {"heard": {}, "script": [ZERO], "asked": [], "labs": {}, "gate": asyncio.Event(), "verdict": None}
    served["gate"].set()

    async def handle(request):
        body = json.loads(request.content)
        if request.url.path == "/live-claim":
            served["asked"].append(body)
            return httpx.Response(200, json=served["heard"])
        if request.url.path == "/live-which":
            served["shown"] = body["functions"]
            return httpx.Response(200, json=served["points"]) if served.get("points") else httpx.Response(502)
        if request.url.path == "/live-words":
            served["phrased"] = body
            return httpx.Response(200, json={"scene": "", "outcome": "", "fair": "wrong", **served.get("words", {})})

        async def lines():
            async for r in staff(Bench(**body["bench"]), served["script"], lambda *_: None, served["labs"], served["gate"]):
                yield (json.dumps(r, ensure_ascii=False) + "\n").encode()

        return httpx.Response(200, content=lines())

    async def generate(purpose, mission, instruction, evidence, **extra):
        if purpose == "stage_dialogue":  # 反问环节走的是另一条路
            return {"next_action": "answer", "next_step": "", "employer_topic": "team", "employer_kind": "unknown", "employer_reply": "", "evidence_ids": [],
                    "summary": "", "reason": "", "unresolved": "", "engine": "openjiuwen", "sdk_version": "stub", "workflow_trace": [], "usage": {"elapsed_ms": 1}}
        actions = [c["action"] for c in extra["candidates"] if c.get("eligible")]
        return {"action": "observe" if "observe" in actions else actions[0], "line": served.get("line") or f"第{len(extra.get('history') or ()) + 1}轮，{NEXT}",
                **{k: served[k] for k in ("reply", "interaction") if served.get(k)}, "evidence_ids": ["reply"], "engine": "openjiuwen", "sdk_version": "stub", "workflow_trace": [], "usage": {"elapsed_ms": 1}}

    async def judge(rules, facts, answer, *, short=False):
        served["facts"] = facts
        return served["verdict"]

    real = httpx.AsyncClient
    monkeypatch.setattr(relay, "_client", lambda: real(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(dialogue, "_generate", generate)
    monkeypatch.setattr(interview_probes, "judge", judge)
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'live.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with real(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/", timeout=60) as http:
            http.headers["Authorization"] = "Bearer " + (await http.post("auth/demo")).json()["access_token"]
            yield Room(http, served)
    finally:
        await live_check.release()
        await relay.release()
        await db_manager.close()


class Room:
    def __init__(self, http, served):
        self.http, self.served, self.revision, self.count = http, served, 1, 0

    async def call(self, method, path, body=None):
        reply = await self.http.request(method, path, json=body)
        assert reply.is_success, reply.text[:600]
        return reply.json()

    async def open(self, source=SOURCE, file="orders.py", **choices):
        self.mid = (await self.call("POST", "proofpilot/missions", {"title": "当场核对", "role": "后端开发"}))["id"]
        self.scan = await self.call("POST", "studio/quickscan", {
            "mission_id": self.mid, "resume_text": "我负责下单和超时重试。", "source_file": {"name": file, "text": source}})
        plan = {"profile": {"role": "后端开发", "contribution": "我负责下单和超时重试。"}, "scan_id": self.scan["scan_id"], "minutes": 15,
                "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"}}
        self.preview = await self.call("POST", f"studio/interview-plan/{self.mid}", plan)
        started = await self.call("POST", f"studio/interview-session/{self.mid}", {
            "operation": "start", "duration_minutes": 15, "expected_revision": 0,
            "plan": {**plan, "stages": [{"id": "project", "minutes": 8}, {"id": "questions", "minutes": 7}], **choices}})
        self.sid = started["session_id"]
        return started

    async def answer(self, text, heard=None, wait=True, **extra):
        self.served["heard"] = heard or {"quote": "", "claim": "", "changed": False}
        self.count += 1
        turn = await self.call("POST", f"studio/interview-session/{self.mid}/answer", {
            "session_id": self.sid, "expected_revision": self.revision, "answer": text, "client_submission_id": f"{self.count:032x}", **extra})
        self.revision = turn["session_revision"] + bool(turn.get("move_to"))  # 换环节另记一笔
        if wait:
            await self.settle()
        return turn

    async def settle(self):
        await asyncio.wait_for(asyncio.gather(*live_check._tasks.values()), 30)

    async def reaching(self, count):
        """等到有这么多句已经交给检查员，正卡在闸口上。"""
        for _ in range(200):
            if len(await rows(live_check.LiveCheck)) >= count and not any(t.done() for t in live_check._tasks.values()):
                return
            await asyncio.sleep(0.05)
        raise AssertionError("没等到")

    async def shown(self):
        return await self.call("GET", f"interview-checks/{self.mid}/{self.sid}")

    async def finish(self):
        await self.call("POST", f"studio/interview-session/{self.mid}", {"operation": "finish", "expected_revision": self.revision})
        return (await self.call("GET", f"studio/report/{self.mid}"))["probes"][self.sid]["checks"]


async def rows(model):
    async with db_manager.get_async_session_context() as db:
        return list(await db.scalars(select(model)))


def says(part, quote, changed=False):
    return {"quote": quote, "claim": part[0], "changed": changed}


async def test_a_wrong_sentence_is_run_in_the_background_and_told_at_the_next_gap(room):
    room.served["words"] = {"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None。"}
    await room.open(check=True)
    assert room.preview["probes"]["check"] == {"available": True, "reason": "", "most": 2}
    first = await room.answer("金额要是0，那就直接抛异常了，后面的都走不到。", says(ZERO, "那就直接抛异常了"))
    assert "live_check" not in first and first["followup_question"].endswith(NEXT), "面试不等它跑完"
    assert room.served["asked"][0]["code"].count("amount <= 0") == 1 and "amount < 0" in room.served["asked"][0]["changed"]
    waiting = (await room.shown())["items"]
    assert [(x["state"], x["text"]) for x in waiting] == [("done", ZERO[0])] and "observed" not in waiting[0], "先由面试官说出来"
    # 写措辞的人知道他说了什么、跑出来什么，看不到函数体
    code = room.served["phrased"].pop("code")
    assert "amount <= 0" in code and "amount <= 0" not in json.dumps(room.served["phrased"]), "代码只给把关的人看，单独放"
    assert room.served["phrased"]["claim"] == ZERO[0] and "返回`None`" in room.served["phrased"]["observed"]
    assert room.served["phrased"]["question"] == first["question"], "看是不是抠字眼的人要知道问的是什么"

    told = await room.answer("下单之前会先查一遍缓存。")
    assert told["followup_question"] == "回头说一句，刚才你说“金额是0时会抛出异常”。我真跑了一下，传进来的金额是0的时候，什么都不做，直接返回None。你看看是哪一步让它这样的？"
    assert told["live_check"]["kind"] == "fails" and told["live_check"]["when"] == ["amount是0"] and told["decision"]["intent"] == "ask"
    assert (await room.shown())["items"][0]["state"] == "told"
    assert len(room.served["asked"]) == 2, "这一轮说完了上一句，新的一答照样去听"

    room.served["verdict"] = {"verdict": "right", "quote": "小于等于0就先返回了"}
    turn = await room.answer("哦，最前面有个判断，小于等于0就先返回了。", says(ZERO, "小于等于0就先返回了"))
    assert "amount <= 0" in room.served["facts"] and "什么" not in turn["followup_question"][:2]
    assert len(room.served["asked"]) == 2, "正在解释原因的这一答不再拿去核"
    (item,) = await room.finish()
    assert (item["told"], item["verdict"], item["said"], item["quote"]) == (True, "right", "小于等于0就先返回了", "那就直接抛异常了")
    assert item["duel_id"] and (await room.call("GET", f"duel/claims/{item['duel_id']}"))["parts"][0]["kind"] == "fails"


RETRY = '''import time
from functools import partial

from .compat import decorator


def __retry_internal(f, exceptions=Exception, tries=-1, delay=0):
    """失败了就再来，tries是最多试几次，-1是一直试。"""
    left = tries
    while left:
        try:
            return f()
        except exceptions:
            left -= 1
            if not left:
                raise
            time.sleep(delay)


def retry(exceptions=Exception, tries=-1, delay=0):
    """返回一个装饰器。"""

    @decorator
    def retry_decorator(f, *fargs, **fkwargs):
        args = fargs if fargs else list()
        kwargs = fkwargs if fkwargs else dict()
        return __retry_internal(partial(f, *args, **kwargs), exceptions, tries, delay)

    return retry_decorator


def retry_call(f, fargs=None, exceptions=Exception, tries=-1, delay=0):
    """直接调用，失败了就再来。"""
    return __retry_internal(partial(f, *(fargs or [])), exceptions, tries, delay)
'''
THRICE = ("不传次数的话默认重试三次就放弃", 'fails("f") != "" and arg("tries") == -1', 'count("f") <= 3')


@pytest.mark.parametrize("spoken", ["retry那个函数，不传次数的话默认重试三次就放弃。", "重试那块，不传次数的话默认重试三次就放弃。", "retry call不传次数的话默认重试三次就放弃。"])
@pytest.mark.parametrize("worded", [True, False])
async def test_what_is_run_is_the_retrying_and_not_the_decorator(room, spoken, worded):
    """试面时出过的错：装饰器本身一调用就返回一个函数，被说成“没有重试，直接返回了”。要跑到真正重试的那一层。"""
    room.served["script"] = [THRICE]
    room.served["words"] = {"scene": "被装饰的函数一直失败、又没传次数的时候", "outcome": "会一直重试，停不下来"} if worded else {}
    await room.open(RETRY, "retry.py", check=True)
    await room.answer(spoken, says(THRICE, "不传次数的话默认重试三次就放弃"))
    told = await room.answer("每次失败之后会先等一会儿再试。")
    found, line = told["live_check"], told["followup_question"]
    assert found["kind"] in {"fails", "partial"} and "f每次都抛出TimeoutError" in found["when"]
    assert "一直循环，停不下来" in found["observed"] and "function" not in line and "retry_decorator" not in line
    assert ("会一直重试，停不下来" if worded else "一直循环，停不下来") in line and "你看看是哪一步让它这样的" in line


@pytest.mark.parametrize("observed", ["返回`function()`", "调用`f`，然后返回`method()`", "返回`(function(), function())`", "返回`partial()`", "返回`coroutine`", "返回`Breaker`", "依次产出`[function()]`"])
@pytest.mark.parametrize("kind", ["fails", "partial", "holds"])
def test_a_result_nobody_can_read_settles_nothing(kind, observed):
    """交回的是函数、类、协程这类东西时，对的错的都不能说，存下来的旧结论也一样。"""
    def verdict(text):
        case = {"conditions": [], "text": text}
        result = {"kind": kind, "text": "会重试三次", "proof": [] if kind == "holds" else [case], "records": [{"conditions": [], "rows": [{"text": text, "real": True}, {"text": "返回`function()`", "real": False}]}]}
        said = SimpleNamespace(id="d", board_id="b", state="done", log={"results": {"s1": result}})
        return live_check.settled(SimpleNamespace(id="c", entry="retry", altered=False, quote="", turn_id="t", claim="会重试三次", scene="", outcome="直接返回了", fair="wrong"), said)

    assert verdict(observed) is None
    for fine in ("返回`None`", "返回`True`", "返回`'Breaker'`", "调用`f`，然后返回`f_result`", "返回`Order(id=1)`", "返回`function_result`", "依次产出`[1, 2]`"):
        assert verdict(fine)["kind"] == kind


async def test_his_own_question_is_answered_before_anything_else(room):
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    room.served["reply"] = "就是等了五秒还没收到结果，对方可能已经收下了。"
    turn = await room.answer("下单之前会先查一遍缓存，查到就直接返回。你说的超时是指什么？")
    assert "live_check" not in turn and turn["followup_question"].startswith(room.served["reply"])
    room.served["reply"] = ""
    assert "live_check" in await room.answer("查不到才去请求下单接口。"), "晚一轮再说，不是不说了"


async def test_a_hint_in_between_is_still_the_same_question(room):
    """正请他找原因，他要了提示。提示之后答的照样判，复盘里写明给过提示。"""
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    assert "live_check" in await room.answer("下单之前会先查一遍缓存。")
    room.served["verdict"] = {"verdict": "right", "quote": "小于等于0就先返回了"}
    room.served["reply"] = "先看函数最前面那几行。"
    hint = await room.answer("给点提示吧。")
    assert hint["decision"]["help"]["level"] and "facts" not in room.served, "要提示的那一轮不判对错"
    room.served["reply"] = ""
    turn = await room.answer("哦，最前面有个判断，小于等于0就先返回了。")
    assert turn["assisted"] and "amount <= 0" in room.served["facts"]
    (item,) = await room.finish()
    assert (item["verdict"], item["said"], item["assisted"]) == ("right", "小于等于0就先返回了", True)


@pytest.mark.parametrize("button", [False, True])
async def test_when_he_does_not_follow_the_result_it_is_put_more_simply(room, button):
    """核对结果他没听懂。换说法照执行记录说，不原样念第二遍，也不改掉跑出来的结果；换完再答，照样判。"""
    room.served["words"] = {"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None。"}
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    told = (await room.answer("下单之前会先查一遍缓存。"))["followup_question"]

    async def lost():
        if not button:
            return await room.answer("没太听懂，能换个说法吗？")
        room.count += 1
        turn = await room.call("POST", f"studio/interview-session/{room.mid}/control", {
            "session_id": room.sid, "expected_revision": room.revision, "action": "rephrase", "client_submission_id": f"{room.count:032x}"})
        room.revision = turn["session_revision"]
        return turn

    room.served["interaction"] = "rephrase"
    first, second = await lost(), await lost()
    room.served["interaction"] = ""
    assert first["followup_question"] == "我说简单点，就看这一种情形：传进来的金额是0的时候，什么都不做，直接返回None。这是代码里哪一行造成的？"
    assert first["control"] and first["decision"]["intent"] == "rephrase" and "live_check" not in first
    assert second["followup_question"].startswith("那这样，你从函数第一行往下走一遍") and len({told, first["followup_question"], second["followup_question"]}) == 3
    room.served["verdict"] = {"verdict": "right", "quote": "小于等于0就先返回了"}
    await room.answer("哦，最前面有个判断，小于等于0就先返回了。")
    (item,) = await room.finish()
    assert (item["verdict"], item["said"]) == ("right", "小于等于0就先返回了")


async def test_a_right_sentence_gets_a_nod_and_the_next_question_stays(room):
    room.served["script"] = [QUIET]
    await room.open(check=True)
    await room.answer("金额是0的话直接返回None。", says(QUIET, "金额是0的话直接返回None"))
    turn = await room.answer("下单之前会先查一遍缓存。")
    nod = "刚才你说“金额是0时返回None”，我跑了一下，在试过的输入上确实是这样。"
    assert turn["followup_question"].startswith(nod) and len(turn["followup_question"]) > len(nod) + 6, "说完接着问下一问"
    assert turn["live_check"]["kind"] == "holds" and turn["next_action"] == "clarify"
    after = await room.answer("超时会再试一次。")
    assert "live_check" not in after and "确实是这样" not in after["followup_question"], "说过一次就不再说"


async def test_a_board_opened_for_a_live_check_is_not_used_to_say_something_wrong_on_purpose(room):
    """当场核对为了多跑起来几个函数，会替代码补上不少东西。面试官故意说错一句时，不从这种板子里挑。"""
    await room.open(check=True)
    await room.answer("金额是0的话，它会直接抛异常。", says(ZERO, "金额是0的话，它会直接抛异常"))
    (board,) = await rows(duel.Board)
    assert board.bench["live"]
    async with db_manager.get_async_session_context() as db:
        assert not await interview_probes.interview_slip._boards(db, board.user_id, room.mid, {"scan_id": room.scan["scan_id"]})
        kept = await db.get(duel.Board, board.id)
        kept.bench = {**kept.bench, "live": False}
        await db.flush()
        assert await interview_probes.interview_slip._boards(db, board.user_id, room.mid, {"scan_id": room.scan["scan_id"]}), "同一块板子，不是为当场核对开的就能用"


async def test_what_is_said_about_the_changed_version_is_run_on_the_changed_version(room):
    """题目多半在问改了以后会怎样。拿原来的代码去核，会把说对的人判错。"""
    room.served["script"] = [GOES]
    await room.open(check=True)
    await room.answer("改了以后金额是0也会去请求下单接口。", says(GOES, "金额是0也会去请求下单接口", changed=True))
    (board,) = await rows(duel.Board)
    assert board.origin["altered"] and "amount < 0" in board.bench["text"] and board.title == "create_order（题目里改过的一版）"
    turn = await room.answer("所以这个判断不能改松。")
    assert turn["live_check"]["altered"] and turn["followup_question"].startswith("刚才你说“改动之后金额是0也会去请求下单接口”，我把改过的那一版跑了一下，在试过的输入上确实是这样。")
    async with db_manager.get_async_session_context() as db:
        assert not await interview_probes.interview_slip._boards(db, board.user_id, room.mid, {"scan_id": room.scan["scan_id"]}), "改过的版本不能拿来当他自己的代码说"


@pytest.mark.parametrize("case", ["没有这句原话", "听写拿不准", "没听出来", "没开"])
async def test_nothing_is_run_without_his_own_words_or_his_consent(room, case):
    await room.open(**({} if case == "没开" else {"check": True}))
    heard = says(ZERO, "回答里没有的话" if case == "没有这句原话" else "直接抛异常") if case != "没听出来" else None
    await room.answer("金额是0就直接抛异常。", heard, **({"speech_uncertain_words": ["抛异常"]} if case == "听写拿不准" else {}))
    assert not await rows(duel.Duel) and not await rows(live_check.LiveCheck)
    assert len(room.served["asked"]) == (0 if case == "没开" else 1)
    assert (await room.shown())["items"] == []


# 后续作答针对现有代码。重复同一追问会触发备用题轮转，可能改问尚未实现的方案。
CURRENT_BEHAVIOR = "当前下单函数遇到金额为零时返回什么？"


async def _repeat_current_claim(room, count):
    prompts = (NEXT, CURRENT_BEHAVIOR, "能拿个具体例子说说吗？", "请求超时后客户端总共发出几次请求？")
    told = []
    for n in range(count):
        room.served["line"] = prompts[n]
        turn = await room.answer(f"第{n}次说，金额是0就返回None。", says(QUIET, "金额是0就返回None"))
        told.append("live_check" in turn)
    room.served.pop("line")
    return told


async def test_at_most_two_are_told_and_the_rest_go_to_the_review(room):
    room.served["script"] = [QUIET]
    await room.open(check=True)
    told = await _repeat_current_claim(room, 3)
    assert told == [False, True, True] and live_check.MOST == 2
    assert [c["told"] for c in await room.finish()] == [True, True, False], "没来得及说的，复盘里看得到"


async def test_the_same_run_is_not_brought_up_twice(room):
    """两句话错在同一处，当面只说一次。他已经找到原因了，再翻出来只是磨人；另一句写进复盘。"""
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    assert "live_check" in await room.answer("下单之前会先查一遍缓存。金额是0会报错出去。", says(ZERO, "金额是0会报错出去"))
    room.served["verdict"] = {"verdict": "right", "quote": "小于等于0就先返回了"}
    found = await room.answer("哦，最前面有个判断，小于等于0就先返回了。")
    assert "live_check" not in found and "live_check" not in await room.answer("超时会再试一次。")
    assert [(c["told"], c["kind"]) for c in await room.finish()] == [(True, "fails"), (False, "fails")]


SAME = says(QUIET, "金额是0就返回None")


async def test_the_next_one_waits_in_line_and_the_rest_are_run_before_the_review(room, monkeypatch):
    """上一句还在跑，他又接连说了两句。第二句排着，第三句面完再补，讲评要等补完才开始。"""
    room.served["script"] = [QUIET]
    room.served["gate"].clear()
    await room.open(check=True)
    first = await room.answer("第0次说，金额是0就返回None。", SAME, wait=False)
    await room.reaching(1)
    room.served["line"] = CURRENT_BEHAVIOR
    second = await room.answer("第1次说，金额是0就返回None。", SAME, wait=False)
    third = await room.answer("第2次说，金额是0就返回None。", SAME, wait=False)
    assert list(live_check._left[room.sid]) == [third["turn_id"]]
    assert len(live_check._tasks) == 2 and [k[1] for k in live_check._queued] == [second["turn_id"]]
    room.served["gate"].set()
    await room.settle()
    assert [r.turn_id for r in await rows(live_check.LiveCheck)] == [first["turn_id"], second["turn_id"]]
    await room.finish()
    seen = []

    async def graded(*_, ran=None, **__):
        seen.extend(ran)
        raise HTTPException(503, "到这里就够了")

    monkeypatch.setattr(dialogue, "feedback", graded)
    assert (await room.http.post(f"studio/report/{room.mid}/sessions/{room.sid}/feedback", json={})).status_code == 503
    assert [(r["turn_id"], r["kind"]) for r in seen] == [(t["turn_id"], "holds") for t in (first, second, third)]
    assert not live_check._left and not live_check._queued


async def test_waiting_is_registered_before_the_task_runs_and_cleaned_on_cancel():
    gate = asyncio.Event()
    before = asyncio.create_task(gate.wait())
    body = SimpleNamespace(continues=None, answer="金额是0就返回None", speech_uncertain_words=[])
    args = {"user_id": 1, "mission_id": "m", "session_id": "s", "stage": {}, "material": {}, "question": "", "body": body}
    live_check._tasks["s", "first"] = before
    try:
        live_check.follow(turn_id="said", **args)
        assert ("s", "said") in live_check._queued
        live_check.follow(turn_id="asked", asked="是不是这样", **args)
        assert list(live_check._left["s"]) == ["said"]
        assert ("s", "said") not in live_check._queued
        assert ("s", "asked") in live_check._queued
        first_asked = live_check._tasks["s", "asked"]
        replacement_one = dict(live_check._queued["s", "asked"])
        live_check._start(replacement_one, before)
        replacement = live_check._tasks["s", "asked"]
        first_asked.cancel()
        await asyncio.gather(first_asked, return_exceptions=True)
        await asyncio.sleep(0)
        assert live_check._queued["s", "asked"]["owed"]
        live_check._let_go({"asked"})
        assert ("s", "asked") not in live_check._queued
        await asyncio.gather(replacement, return_exceptions=True)
        await asyncio.sleep(0)
        assert ("s", "asked") not in live_check._queued
        live_check._start(replacement_one, before)
        old = live_check._tasks["s", "asked"]
        live_check._start(dict(replacement_one))
        newest = live_check._tasks["s", "asked"]
        assert ("s", "asked") not in live_check._queued
        old.cancel()
        newest.cancel()
        await asyncio.gather(old, newest, return_exceptions=True)
    finally:
        await live_check.release()
        live_check._tasks.pop(("s", "first"), None)


async def test_what_he_asked_about_goes_before_what_he_only_said(room):
    room.served["script"] = [ZERO]
    room.served["gate"].clear()
    await room.open(check=True)
    first = await room.answer("金额是0就直接抛异常。", says(ZERO, "直接抛异常"), wait=False)
    await room.reaching(1)
    room.served["line"] = CURRENT_BEHAVIOR
    said = await room.answer("我再说一遍，金额是0就直接抛异常。", says(ZERO, "直接抛异常"), wait=False)
    asked = await room.answer(ASKS, says(ZERO, "直接抛异常"), wait=False)
    assert list(live_check._left[room.sid]) == [said["turn_id"]]
    room.served["gate"].set()
    await room.settle()
    assert [r.turn_id for r in await rows(live_check.LiveCheck)] == [first["turn_id"], asked["turn_id"]]
    await live_check.catch_up(room.sid, {first["turn_id"], said["turn_id"], asked["turn_id"]})
    assert (await rows(live_check.LiveCheck))[-1].turn_id == said["turn_id"], "让了位的面完补上"


async def test_what_was_taken_back_is_not_run_later(room):
    room.served["script"] = [QUIET]
    room.served["gate"].clear()
    await room.open(check=True)
    first = await room.answer("第0次说，金额是0就返回None。", SAME, wait=False)
    await room.reaching(1)
    room.served["line"] = CURRENT_BEHAVIOR
    waiting = await room.answer("第1次说，金额是0就返回None。", SAME, wait=False)
    spared = await room.answer("第2次说，金额是0就返回None。", SAME, wait=False)
    assert list(live_check._left[room.sid]) == [spared["turn_id"]]
    async with db_manager.get_async_session_context() as db:
        await interview_probes.forget(db, mission_id=room.mid, refs={waiting["turn_id"]})
        await db.commit()
    room.served["gate"].set()
    await room.settle()
    await live_check.catch_up(room.sid, {first["turn_id"]})
    assert [r.turn_id for r in await rows(live_check.LiveCheck)] == [first["turn_id"]] and spared["turn_id"] not in str(live_check._left)


async def test_withdraw_during_build(room, monkeypatch):
    started, resume, build = asyncio.Event(), asyncio.Event(), live_check._board

    async def pause(*args, **kwargs):
        started.set()
        await resume.wait()
        return await build(*args, **kwargs)

    monkeypatch.setattr(live_check, "_board", pause)
    await room.open(check=True)
    turn = await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"), wait=False)
    await asyncio.wait_for(started.wait(), 5)
    await room.call("POST", f"casefile/{room.mid}/choice", {"item_id": f"live:{turn['turn_id']}", "action": "forget"})
    resume.set()
    await room.settle()
    assert not await rows(duel.Duel) and not await rows(live_check.LiveCheck)
    assert not (await room.call("GET", "duel/boards"))["items"]


async def test_withdraw_after_build(room):
    await room.open(check=True)
    turn = await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    other = await room.answer("再说一遍，金额要是0就返回None。", says(QUIET, "金额要是0就返回None"))
    first, second = await rows(duel.Duel)
    assert first.board_id == second.board_id and other["turn_id"] != turn["turn_id"]
    await room.call("POST", f"casefile/{room.mid}/choice", {"item_id": f"live:{turn['turn_id']}", "action": "forget"})
    assert (await room.http.get(f"duel/claims/{first.id}")).status_code == 404
    report = await room.call("GET", f"studio/report/{room.mid}")
    assert not any(t.get("live_check", {}).get("turn_id") == turn["turn_id"] for t in report["turns"])
    assert (await room.call("GET", "duel/boards"))["items"][0]["said"] == 1
    shown = await room.call("GET", f"duel/boards/{first.board_id}")
    assert [d["id"] for d in shown["duels"]] == [second.id]
    assert (await room.call("GET", f"duel/claims/{second.id}"))["text"] == QUIET[0]


async def test_the_review_does_not_wait_for_ever(room, monkeypatch):
    monkeypatch.setattr(live_check, "CATCH_UP", 0.2)
    room.served["gate"].clear()
    await room.open(check=True)
    turn = await room.answer("金额是0就直接抛异常。", says(ZERO, "直接抛异常"), wait=False)
    await asyncio.wait_for(live_check.catch_up(room.sid, {turn["turn_id"]}), 5)
    assert live_check._tasks, "讲评照常开始，那一句还在后台跑"
    room.served["gate"].set()


async def test_the_fourth_is_not_told(room):
    room.served["script"] = [QUIET]
    await room.open(check=True)
    told = await _repeat_current_claim(room, 3)
    assert len(await rows(live_check.LiveCheck)) == 3, "第四轮开始前，第三条核验结果已经可用"
    fourth = await room.answer("第3次说，金额是0就返回None。", says(QUIET, "金额是0就返回None"))
    assert [*told, "live_check" in fourth] == [False, True, True, False]


async def test_a_session_only_runs_so_many(room, monkeypatch):
    monkeypatch.setattr(live_check, "TRIES", 2)
    room.served["script"] = [QUIET]
    await room.open(check=True)
    await _repeat_current_claim(room, 4)
    assert len(await rows(live_check.LiveCheck)) == 2


ASKS = "金额要是0，那就直接抛异常了。我这样理解对吗？"


async def test_when_he_asks_whether_he_is_right_it_is_run_and_answered(room):
    """他问说得对不对，面试官不凭印象下判断：当场答应真跑，下一轮一定回话。"""
    room.served.update(reply="不对，金额是0会返回空。", words={"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None"})
    await room.open(check=True)
    first = await room.answer(ASKS, says(ZERO, "那就直接抛异常了"))
    assert first["followup_question"].startswith("这句我不凭印象说，真跑一遍再告诉你。") and "返回空" not in first["followup_question"]
    assert first["decision"]["explain"] == {"kind": "check", "source": "run"} and first["answer"] == ASKS and "live_check" not in first
    room.served["reply"] = ""
    told = await room.answer("下单之前会先查一遍缓存。")
    assert told["followup_question"] == "你刚才问“金额是0时会抛出异常”对不对。我真跑了一下，传进来的金额是0的时候，什么都不做，直接返回None。你看看是哪一步让它这样的？"
    assert told["live_check"]["kind"] == "fails"
    after = await room.answer("哦，最前面有个判断，小于等于0就先返回了。")
    assert "live_check" not in after and "没跑出结论" not in after["followup_question"], "回过话就不再提"


async def test_his_wish_about_how_to_ask_does_not_put_it_off(room):
    await room.open(check=True)
    await room.answer(ASKS, says(ZERO, "那就直接抛异常了"))
    told = await room.answer("下单之前会先查一遍缓存。以后问我的时候，能不能先给个具体场景再问？")
    assert told["followup_question"].startswith("好，后面我先摆个具体情形再问。你刚才问“金额是0时会抛出异常”对不对。我真跑了一下，")
    assert told["decision"]["style"] == "scene" and told["live_check"]["asked"]


async def test_asking_only_whether_the_last_answer_was_right_runs_that_answer(room):
    room.served["script"] = [QUIET]
    await room.open(check=True)
    await room.answer("金额是0的话直接返回None。")
    assert not await rows(live_check.LiveCheck), "旁听的人那时没挑出来"
    asked = await room.answer("我刚才说的对吗？", says(QUIET, "金额是0的话直接返回None"))
    assert asked["control"] and asked["followup_question"].startswith("这句我不凭印象说") and room.served["asked"][-1]["answer"] == "金额是0的话直接返回None。"
    told = await room.answer("下单之前会先查一遍缓存。")
    assert told["followup_question"].startswith("你刚才问“金额是0时返回None”对不对，我真跑了一下，在试过的输入上确实是这样。") and told["live_check"]["kind"] == "holds"


async def test_what_was_already_run_is_answered_on_the_spot(room):
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    asked = await room.answer("我刚才说的对吗？")
    assert asked["followup_question"].startswith("这句我跑过了，和你说的不一样：amount是0时，没有报错，返回None。") and asked["live_check"]["kind"] == "fails"
    assert "live_check" not in await room.answer("下单之前会先查一遍缓存。"), "当场答过就不再回头说一遍"


async def test_he_hears_back_even_when_nothing_could_be_concluded(room):
    """答应了真跑一遍，跑不出结论也要说一声，不能当没这回事。"""
    await room.open(check=True)
    assert (await room.answer(ASKS))["decision"]["explain"]["source"] == "run"
    told = await room.answer("下单之前会先查一遍缓存。")
    assert told["followup_question"].startswith("你说的“金额要是0，那就直接抛异常了”，我这边没拿到这次调用的执行记录，没跑出结论，先不算对，也不算错。") and "live_check" not in told
    assert "没跑出结论" not in (await room.answer("查不到才去请求下单接口。"))["followup_question"]


async def test_unmatched_claims_keep_the_quote(room):
    await room.open(check=True)
    lead = "这个项目去年做过一次迁移。当时我们拆开了读和写，前面的几个页面由另一位同事维护，我只接手了提交订单的这一部分。"
    await room.answer(lead + ASKS)
    told = await room.answer("下单之前会先查一遍缓存。")
    line = told["followup_question"]
    assert "金额要是0，那就直接抛异常了" in line and "执行记录" in line and "迁移" not in line
    assert "live_check" not in told and "不算对，也不算错" in line


async def test_unknown_functions_prevent_a_verdict(room):
    await room.open(TWO, check=True, stages=INTRO)
    room.served.update(reply="你说得对。", points={"quote": "没说过", "line": "", "n": 0})
    first = await room.answer(UNNAMED)
    line = first["followup_question"]
    assert "那就直接抛异常了" in line and "哪个函数" in line
    assert "没说过" not in line and "你说得对" not in line and "run" != first["decision"]["explain"]["source"]


async def test_review_case_and_exports_agree(room):
    await room.open(check=True)
    question, asked = "金额是0的时候，它会返回什么？", "想想金额是0的情况，你会怎么做？"
    room.served["line"] = question
    await room.answer("下单之前会先查一遍缓存。")
    room.served["line"] = asked
    await room.answer("给点提示吧。")
    room.served.pop("line")
    answer = "金额要是0，那就直接抛异常了。"
    turn = await room.answer(answer, says(ZERO, "那就直接抛异常了"))
    told = await room.answer("订单保存在缓存里，避免重复下单。")
    room.served.update(verdict={"verdict": "right", "quote": "小于等于0就先返回了"}, reply="先看函数最前面那几行。")
    await room.answer("给点提示吧。")
    room.served["reply"] = ""
    await room.answer("哦，最前面有个判断，小于等于0就先返回了。")
    (check,) = await room.finish()
    key = turn["turn_id"]
    assert check["turn_id"] == key and check["verdict"] == "right" and check["assisted"]
    expected = (question, asked, answer, True, "fails", "返回None")
    report = await room.call("GET", f"studio/report/{room.mid}")
    row = next(t for t in report["turns"] if t["turn_id"] == key)
    root = row["review"]
    assert (root["question"], root["asked"], row["answer"], bool(root["hint"]), check["kind"], check["observed"]) == expected

    # 备份保留当时的题面和说出核对结果的那一轮，按来源找回这一答。
    backup = json.loads((await room.http.get(f"studio/report/{room.mid}")).content)
    event = next(e for s in backup["interview_timelines"] for e in s["events"] if e.get("turn_id") == key)
    result = next(t for t in backup["turns"] if t["turn_id"] == told["turn_id"])["live_check"]
    assert result["turn_id"] == key
    original = next(t for t in backup["turns"] if t["turn_id"] == key)
    assert (original["origin"]["text"], event["question"], event["answer"], bool(event.get("assisted")), result["kind"], result["observed"]) == expected

    case = await room.call("GET", f"casefile/{room.mid}")
    items = {i["id"]: i for g in case["groups"] for i in g["items"]}
    item, seen = items["past:" + key], items["check:" + check["id"]]["text"]
    assert item["title"] == question and asked in item["note"] and item["text"] == answer and "给过提示" in item["note"]
    assert "实际不是这样" in seen and check["observed"] in seen and "提示后" in seen and "自己指对" not in seen

    part = report["session_markdown"][room.sid].split(f"### 第{row['answer_position']}问 · ")[1].split("### ")[0]
    assert part.startswith(question + "\n") and asked in part and "> " + answer in part and "给过提示" in part
    assert "实际不是这样" in part and check["observed"] in part and "提示后" in part and "自己指对" not in part

    corrected = "我得先看看这个条件。"
    await room.call("POST", f"casefile/{room.mid}/choice", {"item_id": "past:" + key, "action": "correct", "text": corrected})
    updated = await room.call("GET", f"studio/report/{room.mid}")
    assert next(t for t in updated["turns"] if t["turn_id"] == key)["answer"] == corrected
    assert corrected in updated["session_markdown"][room.sid] and "按旧说法" in updated["session_markdown"][room.sid]
    session = await room.call("GET", f"casefile/{room.mid}?session_id={room.sid}")
    assert next(i for g in session["groups"] for i in g["items"] if i["id"] == "live:" + key)["text"] == corrected
    await room.call("POST", f"casefile/{room.mid}/choice", {"item_id": "past:" + key, "action": "forget"})
    fresh = await room.call("GET", f"studio/report/{room.mid}")
    assert not fresh["probes"][room.sid]["checks"]
    assert not any(t.get("live_check", {}).get("turn_id") == key for t in fresh["turns"])
    assert answer not in fresh["session_markdown"][room.sid]
    session = await room.call("GET", f"casefile/{room.mid}?session_id={room.sid}")
    assert next(i for g in session["groups"] for i in g["items"] if i["id"] == "live:" + key)["text"] == ""


ZERO_SAID = "你刚才问“金额是0时会抛出异常”对不对。我真跑了一下，传进来的金额是0的时候，什么都不做，直接返回None。"
CLOSING = [{"id": "project", "minutes": 8}, {"id": "match", "minutes": 3}, {"id": "questions", "minutes": 4}]


def _time_is_up(monkeypatch):
    real = interview_plan.stage_progress
    monkeypatch.setattr(interview_plan, "stage_progress", lambda *a, **k: {**real(*a, **k), "spent_seconds": 10**6, "remaining_seconds": 0})


async def _handed(room):
    """进这个环节时说的那段话：前面顺口说的，和整段。"""
    async with db_manager.get_async_session_context() as db:
        clocks = [r.data for r in await db.scalars(select(Record).where(Record.mission_id == room.mid, Record.kind == "event").order_by(Record.created_at, Record.id))]
    said = max((c for c in clocks if c.get("handoff")), key=lambda c: c["revision"])["handoff"]
    return said["lead_in"], said["line"]


async def test_a_promise_is_kept_when_time_is_up(room, monkeypatch):
    """试面时出过的错：到点要换环节，答应真跑的那句明明有了结果却没说，面试就结束了。这时只说结果，不再请他找原因。"""
    room.served["words"] = {"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None"}
    await room.open(check=True)
    await room.answer(ASKS, says(ZERO, "那就直接抛异常了"))
    _time_is_up(monkeypatch)
    told = await room.answer("下单之前会先查一遍缓存。")
    assert told["move_to"] == "questions" and told["followup_question"].startswith(ZERO_SAID) and "哪一步" not in told["followup_question"]
    assert told["live_check"]["kind"] == "fails" and told["followup_question"].endswith("你还有什么想了解的？")
    before, line = await _handed(room)
    assert line == told["followup_question"] and before.startswith(ZERO_SAID) and line.startswith(before)
    after = await room.answer("没有了，谢谢。")
    assert "真跑了一下" not in after["followup_question"], "说过就不再提"
    (item,) = await room.finish()
    assert (item["told"], item["verdict"]) == (True, "")


@pytest.mark.parametrize("asks", [True, False])
async def test_a_nod_is_not_lost_while_moving_on(room, monkeypatch, asks):
    """换环节那一轮也要真的说出来，不能只在记录里算说过。"""
    room.served["script"] = [QUIET]
    await room.open(check=True, stages=CLOSING)
    await room.answer("金额是0的话直接返回None。" + ("我这样理解对吗？" if asks else ""), says(QUIET, "金额是0的话直接返回None"))
    _time_is_up(monkeypatch)
    told = await room.answer("下单之前会先查一遍缓存。")
    nod = "你刚才问“金额是0时返回None”对不对，我真跑了一下，在试过的输入上确实是这样。" if asks else "刚才你说“金额是0时返回None”，我跑了一下，在试过的输入上确实是这样。"
    assert told["move_to"] == "match" and told["followup_question"].startswith(nod) and told["followup_question"].count("确实是这样") == 1
    before, line = await _handed(room)
    assert before.startswith(nod) and line.startswith(before) and line == told["followup_question"], "引子要和说出口的话对得上，重练这题时才去得掉"


async def test_a_late_result_is_still_told_while_he_is_asking(room, monkeypatch):
    """到他反问时才跑完：先把欠他的那句说了，再答他现在问的。"""
    room.served["words"] = {"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None"}
    room.served["gate"].clear()
    await room.open(check=True)
    await room.answer(ASKS, says(ZERO, "那就直接抛异常了"), wait=False)
    await room.reaching(1)
    _time_is_up(monkeypatch)
    moved = await room.answer("下单之前会先查一遍缓存。", wait=False)
    assert moved["move_to"] == "questions" and "真跑了一下" not in moved["followup_question"], "还没跑完，先往下走"
    room.served["gate"].set()
    await room.settle()
    room.served["reply"] = "这份材料里没写团队人数。"
    told = await room.answer("团队现在有多少人？")
    assert told["followup_question"].startswith(ZERO_SAID + "再说你现在问的，") and "哪一步" not in told["followup_question"]
    assert "材料里没写" in told["followup_question"] and told["live_check"]["kind"] == "fails"
    assert "真跑了一下" not in (await room.answer("那新人进来先做什么？"))["followup_question"]
    (item,) = await room.finish()
    assert item["told"], "复盘里也写明面试时说过"


async def test_he_hears_it_even_while_asking_something_else(room, monkeypatch):
    """聊动机时他又问了别的：欠他的那句先说，他现在问的接着答，两件事都不丢。"""
    room.served["words"] = {"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None"}
    room.served["gate"].clear()
    await room.open(check=True, stages=CLOSING)
    await room.answer(ASKS, says(ZERO, "那就直接抛异常了"), wait=False)
    await room.reaching(1)
    real = interview_plan.stage_progress
    monkeypatch.setattr(interview_plan, "stage_progress", lambda *a, **k: {**real(*a, **k), "spent_seconds": 10**6})
    assert (await room.answer("下单之前会先查一遍缓存。", wait=False))["move_to"] == "match"
    monkeypatch.setattr(interview_plan, "stage_progress", real)
    room.served["gate"].set()
    await room.settle()
    told = await room.answer("我想做后端，喜欢把一件事做扎实。")
    assert told["followup_question"].startswith(ZERO_SAID) and "哪一步" not in told["followup_question"], "不在聊技术了，只说结果，不拉他回去找原因"
    assert told["live_check"]["kind"] == "fails" and told["followup_question"].endswith("？")


async def test_a_promise_is_kept_after_enough_have_been_told_already(room, monkeypatch):
    monkeypatch.setattr(live_check, "MOST", 1)
    monkeypatch.setattr(live_check, "TRIES", 1)
    room.served["script"] = [QUIET]
    await room.open(check=True)
    await _repeat_current_claim(room, 2)
    room.served["script"] = [ZERO]
    assert (await room.answer(ASKS, says(ZERO, "那就直接抛异常了")))["decision"]["explain"]["source"] == "run"
    assert "live_check" in await room.answer("下单之前会先查一遍缓存。"), "答应过的不受一场几句的限制"


TWO = SOURCE + '''

def cancel_order(store, order_id):
    """取消订单，没有这笔就报错"""
    order = store.get(order_id)
    if not order:
        raise KeyError(order_id)
    store.set(order_id, None)
    return order
'''
INTRO = [{"id": "intro", "minutes": 4}, {"id": "project", "minutes": 7}, {"id": "questions", "minutes": 4}]
UNNAMED = "我做过下单这块。金额要是0，那就直接抛异常了，我这样理解对吗？"


async def test_he_need_not_name_the_function_to_have_it_run(room):
    """自我介绍里说到代码会怎样，没点是哪个函数。认得出来就照样真跑，不按一般情形替他点头。"""
    room.served.update(reply="这个理解说得通。", verdict={"verdict": "right", "quote": "那就直接抛异常了"}, words={"scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None"})
    await room.open(TWO, check=True, stages=INTRO)
    room.served["points"] = {"quote": "金额要是0，那就直接抛异常了", "line": "    if amount <= 0:", "n": 1 if "create_order" in TWO.split("cancel_order")[0] else 2}
    first = await room.answer(UNNAMED, says(ZERO, "那就直接抛异常了"))
    explain = first["decision"]["explain"]
    assert first["followup_question"].startswith("这句我不凭印象说，真跑一遍再告诉你。") and "说得通" not in first["followup_question"]
    assert len(room.served["shown"]) == 2 and (explain["source"], explain["about"]["entry"]) == ("run", "create_order")
    assert room.served["asked"][-1]["code"].count("def create_order") == 1, "交给旁听的就是认出来的那个"
    told = await room.answer("我还负责接口的超时处理。")
    assert told["followup_question"].startswith("你刚才问“金额是0时会抛出异常”对不对。我真跑了一下，传进来的金额是0的时候，什么都不做，直接返回None。")


@pytest.mark.parametrize("points", [
    None,
    {"quote": "", "line": "", "n": 0},
    {"quote": "金额要是0就报错", "line": "if amount <= 0:", "n": 1},
    {"quote": "那就直接抛异常了", "line": "if amount is None:", "n": 1},
    {"quote": "那就直接抛异常了", "line": "if amount <= 0:", "n": 2},
    {"quote": "那就直接抛异常了", "line": "def create_order(store, client, order_id, amount):", "n": 1},
], ids=["没问成", "认不出", "不是他的原话", "代码里没有", "编号对不上", "只抄了函数头"])
async def test_an_unproven_guess_at_the_function_is_not_promised(room, points):
    room.served.update(reply="这一点我拿不准。", points=points)
    await room.open(TWO, check=True, stages=INTRO)
    first = await room.answer(UNNAMED, says(ZERO, "那就直接抛异常了"))
    assert first["decision"]["explain"]["source"] != "run" and "真跑" not in first["followup_question"] and not await rows(live_check.LiveCheck)


async def test_what_cannot_be_run_is_neither_promised_nor_judged(room):
    """跑不了就不答应去跑，也不评对错。模型说不对、另一次独立判断也说不对，都不算数：代码会怎样，只有真跑过才作准。"""
    await room.open()
    room.served["reply"] = "不对，金额是0会返回空。"
    for verdict in (None, {"verdict": "wrong", "quote": "那就直接抛异常了"}, {"verdict": "right", "quote": "那就直接抛异常了"}):
        if verdict:
            room.served["verdict"] = verdict
        told = await room.answer(ASKS)
        assert "我没真跑过，先不说对，也不说错。" in told["followup_question"] and "再告诉你" not in told["followup_question"]
        assert "不对，" not in told["followup_question"] and "返回空" not in told["followup_question"]
        assert told["decision"]["explain"] == {"kind": "check", "source": "none"}
    assert not await rows(live_check.LiveCheck)


async def test_finishing_the_sentence_starts_the_check_over(room):
    """只说了半句就拿去核的，等他说完要重来。"""
    await room.open(check=True)
    first = await room.answer("金额是0就直接抛异常", says(ZERO, "金额是0就直接抛异常"))
    (before,) = await rows(live_check.LiveCheck)
    room.served["script"] = [QUIET]
    await room.answer("金额是0就直接抛异常，不对，是返回None。", says(QUIET, "是返回None"), continues=first["turn_id"])
    (after,) = await rows(live_check.LiveCheck)
    assert after.id != before.id and after.claim == QUIET[0] and [d.text for d in await rows(duel.Duel)] == [QUIET[0]]


async def test_deleting_the_session_takes_the_sentence_out_of_the_duel_too(room):
    await room.open(check=True)
    await room.answer("金额是0就直接抛异常。", says(ZERO, "金额是0就直接抛异常"))
    async with db_manager.get_async_session_context() as db:
        (row,) = await db.scalars(select(live_check.LiveCheck))
        await interview_probes.forget(db, mission_id=room.mid, refs={row.turn_id})
        await db.commit()
    assert not await rows(live_check.LiveCheck) and not await rows(duel.Duel) and await rows(duel.Board)


async def test_a_check_cut_off_by_a_restart_does_not_block_the_rest(room):
    await room.open(check=True)
    await room.answer("金额是0就直接抛异常。", says(ZERO, "金额是0就直接抛异常"))
    async with db_manager.get_async_session_context() as db:
        await db.execute(update(duel.Duel).values(state="running", log={}, updated_at=utc_now() - timedelta(hours=1)))
        await db.commit()
    assert [x["state"] for x in (await room.shown())["items"]] == ["quiet"]
    room.served["script"] = [QUIET]
    await room.answer("金额是0会返回None。", says(QUIET, "金额是0会返回None"))
    assert [x["state"] for x in (await room.shown())["items"]] == ["quiet", "done"]


async def test_only_the_owner_can_look(room):
    await room.open(check=True)
    room.http.headers["Authorization"] = "Bearer " + (await room.http.post("auth/demo")).json()["access_token"]
    assert (await room.http.get(f"interview-checks/{room.mid}/{room.sid}")).status_code in {403, 404}


def test_the_changed_version_goes_back_into_its_own_place():
    source = "import time\n\nclass Box:\n    def take(self, n):\n        # 上限\n        if n > 3:\n            return None\n        return n\n"
    probe = {"before_code": "def take(self, n):\n    if n > 3:\n        return None\n    return n", "after_code": "def take(self, n):\n    if n >= 3:\n        return None\n    return n"}
    text = live_check.altered(source, probe)
    assert "class Box" in text and "n >= 3" in text and "n > 3" not in text
    assert live_check.altered(source, {**probe, "before_code": "def other(n):\n    return n"}) == ""
    assert live_check.altered(source, {**probe, "after_code": probe["before_code"]}) == ""
    assert live_check.altered(source, {"before_code": None, "after_code": None}) == ""


async def test_words_that_add_a_number_are_not_read_out(room):
    """写措辞的人多说了一个记录里没有的数，就照旧念执行记录。"""
    room.served["words"] = {"scene": "金额是0的时候", "outcome": "试了3次才返回None"}
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    told = await room.answer("下单之前会先查一遍缓存。")
    assert "3次" not in told["followup_question"] and "我真跑了一下，amount是0时，没有报错，返回None。" in told["followup_question"]


async def test_the_record_says_which_state_did_not_move(room):
    bench = await build_bench(BREAKER, "guarded")
    rows = [i for i, r in enumerate(bench.scenarios) if bench.outcomes[r["base"]]["o"] == "raise" and bench.outcomes[r["base"]]["v"] == "TimeoutError"]
    kept = live_check._kept(bench, rows[0])
    assert kept == ["state"] and "state" in claims.example(bench, rows[0], kept=kept)["text"]


def test_other_stages_need_the_function_named_out_loud():
    functions = [{"path": "a.py", "entry": "Store.create_order", "source": "x"}, {"path": "a.py", "entry": "Store.get", "source": "x"}]
    assert live_check.subject(functions, {"id": "resume"}, "create_order会先查缓存")["entry"] == "Store.create_order"
    assert live_check.subject(functions, {"id": "resume"}, "我们get的时候会先查缓存") is None
    assert live_check.subject(functions, {"id": "resume"}, "recreate_orders会先查缓存") is None


def _fn(entry, inner="", source="def f():\n    pass\n", path="a.py"):
    return {"path": path, "entry": entry, "inner": inner, "source": source}


SHELLS = [_fn("retry", "__retry_internal", "def retry(tries=-1):\n    pass\n"), _fn("retry_call", "__retry_internal", "def retry_call(f, tries=-1):\n    pass\n")]
MIXED = [_fn("Store.create_order"), _fn("Store.get"), _fn("get_cached", path="b.py"), _fn("RateLimiter.allow_request", path="b.py")]


@pytest.mark.parametrize(("functions", "question", "answer", "entry"), [
    (SHELLS, "", "retry call不传次数就会一直重试", "retry_call"),
    (SHELLS, "", "retry那个函数不传次数就会一直重试", "retry"),
    (SHELLS, "", "重试那块默认是一直重试的", "retry"),
    (SHELLS, "", "真正等待是在retry internal里做的", "retry"),
    (SHELLS, "retry_call的tries是-1时会怎样？", "会一直重试", "retry_call"),
    (SHELLS, "retry_call的tries是-1时会怎样？", "重试那块会一直重试", "retry_call"),
    (MIXED, "", "AllowRequest满了就返回假", "RateLimiter.allow_request"),
    (MIXED, "", "get方法会先查缓存", "Store.get"),
    (MIXED, "", "Store.get查不到就返回空", "Store.get"),
    (MIXED, "", "缓存那块查不到会去数据库", "get_cached"),
    (MIXED, "", "create_order先锁库存，create_order再写库，最后清掉get_cached里的", "Store.create_order"),
])
def test_he_can_say_it_the_way_people_talk(functions, question, answer, entry):
    assert live_check.subject(functions, {"id": "resume"}, question, answer)["entry"] == entry


@pytest.mark.parametrize(("functions", "question", "answer"), [
    (SHELLS, "", "我们重试了几次才成功"),
    (SHELLS, "", "重复那块会拦住"),
    (MIXED, "", "create_order调完再调get_cached"),
    (MIXED, "allow_request满了会怎样？", "满了就拒绝，get_cached那边不动"),
    ([_fn("clear_cache")], "", "缓存那块查不到会去数据库"),
    ([_fn("A.load_rows"), _fn("B.load_rows")], "", "load rows读不到就返回空"),
    ([_fn("retry", "_go", "def retry(tries=3):\n    pass\n"), _fn("retry_call", "_go", "def retry_call(tries=1):\n    pass\n")], "", "重试那块默认试三次"),
])
def test_nothing_is_checked_when_it_is_unclear_which_one_he_means(functions, question, answer):
    """拿不准说的是哪个就不核对。核错了函数，说对的人会被判成说错。"""
    assert live_check.subject(functions, {"id": "resume"}, question, answer) is None


NAMED = {"s1": "Python重试库 retry", "s2": "合同问答助手（两人）", "": ""}


@pytest.mark.parametrize(("question", "answer", "entry"), [
    ("先请你做个自我介绍。", "重试库里失败了就再来，不传次数的话默认重试三次就放弃。", "retry"),
    ("先请你做个自我介绍。", "我做过一个重试库和一个合同助手，都是自己写的。", "retry"),  # 合同助手里没有这几个字连着
    ("先请你做个自我介绍。", "我做过合同问答，检索是我写的。", None),  # 那个项目里能跑的代码各做各的
    ("先请你做个自我介绍。", "重试库是我写的，合同问答那边负责检索。", None),  # 两个项目都点到了，不猜
    ("说说你的重试库？", "失败了就再来，最多三次。", "retry"),
    ("说说你的重试库？", "合同问答我更熟，先说那个。", None),
    ("说说你的项目？", "我们失败了会重试三次。", None),
])
def test_naming_the_project_is_enough_when_its_code_does_one_thing(question, answer, entry):
    """他说“重试库里失败了就再来”，没点函数名。那个库能跑的几个函数做的是同一件事，就知道说的是它。"""
    functions = [{**f, "scan_id": "s1"} for f in SHELLS] + [{**f, "scan_id": "s2"} for f in (_fn("split_clauses", path="c.py"), _fn("rank", path="c.py"))]
    found = live_check.subject(functions, {"id": "intro"}, question, answer, NAMED)
    assert (found and found["entry"]) == entry


@pytest.mark.parametrize(("named", "projects", "stage", "answer", "found"), [
    ({"s2": ""}, ["合同问答助手"], {"id": "intro"}, "搜不到就返回空，对吗？", ["split_clauses", "rank"]),  # 只有一个项目，单独传上来的就是它的
    ({"s2": ""}, [], {"id": "intro"}, "搜不到就返回空，对吗？", ["split_clauses", "rank"]),
    ({"s2": ""}, ["合同问答助手", "Python重试库"], {"id": "resume", "project_name": "合同问答助手"}, "搜不到就返回空，对吗？", []),  # 不知道这份代码是哪个项目的
    ({"s1": "Python重试库", "s2": "合同问答助手"}, ["Python重试库", "合同问答助手"], {"id": "resume", "project_name": "合同问答助手"}, "搜不到就返回空，对吗？", ["split_clauses", "rank"]),
    ({"s1": "Python重试库", "s2": "合同问答助手"}, ["Python重试库", "合同问答助手"], {"id": "resume", "project_name": "合同问答助手"}, "重试库里失败了会再来，对吗？", ["retry", "retry_call"]),
    ({"s1": "Python重试库", "s2": "合同问答助手"}, ["Python重试库", "合同问答助手"], {"id": "intro"}, "失败了会再来，对吗？", []),  # 两份代码都可能
    ({"s2": "合同问答助手"}, ["合同问答助手", "校园二手市场"], {"id": "intro"}, "二手市场里搜不到就返回空，对吗？", []),  # 说的项目没有代码
    ({"s2": ""}, ["合同问答助手"], {"id": "project", "probe": {"path": "c.py"}}, "搜不到就返回空，对吗？", []),
])
def test_only_functions_of_the_project_he_is_talking_about_are_offered(named, projects, stage, answer, found):
    functions = [{**f, "scan_id": "s1"} for f in SHELLS] + [{**f, "scan_id": "s2"} for f in (_fn("split_clauses", path="c.py"), _fn("rank", path="c.py"))]
    near = live_check.nearby([f for f in functions if f["scan_id"] in named], stage, "说说你做过的项目？", answer, named, projects)
    assert [f["entry"] for f in near] == found


@pytest.mark.parametrize("answer", [
    "fetch_order默认连续超时总共请求三次，最后会抛出TimeoutError，我说得对吗？",
    "fetch_order第一次遇到ConnectionError也会继续试到第三次才抛错，对吗？",
])
def test_explicit_name_beats_the_function_on_screen(answer):
    stage = {"id": "project", "probe": {"path": "jobs.py", "symbol": "dispatch_order_job", "before_code": "pass", "after_code": "return 1"}}
    shown = _fn("dispatch_order_job", path="jobs.py")
    target = _fn("fetch_order", path="orders.py")
    functions = [shown, target]
    question = "dispatch_order_job改完以后呢？"
    actual = live_check.subject(functions, stage, question, answer)
    assert actual["entry"] == "fetch_order" and not actual["altered"] and not actual["after"]
    assert live_check.subject(functions, stage, question, "这个函数超时后怎么处理？")["altered"]
    assert live_check.subject(functions, stage, question, "prefetch_order用队列吗？")["entry"] == shown["entry"]
    assert live_check.subject([*functions, _fn("fetch_order", path="old.py")], stage, question, answer) is None
    assert live_check.subject(functions, stage, question, "fetch_order和dispatch_order_job都会重试吗？") is None
    qualified = [shown, _fn("Client.fetch_order"), _fn("Other.fetch_order")]
    assert live_check.subject(qualified, stage, question, "Client.fetch_order和dispatch_order_job都会重试吗？") is None
    assert live_check.subject(qualified, stage, question, "Client.fetch_order也会重试吗？")["entry"] == "Client.fetch_order"


@pytest.mark.parametrize("reverse", [False, True])
def test_bound_scan(reverse):
    versions = [{**_fn("create_order", source=code, path="orders.py"), "scan_id": scan}
                for scan, code in [("s1", SOURCE.replace("amount <= 0", "amount < 0")), ("s2", SOURCE)]]
    if reverse:
        versions.reverse()
    stage = {"id": "project", "probe": {"path": "orders.py", "symbol": "create_order", "before_code": SOURCE}}
    material = {"scan_id": "s2", "dossier": {"projects": [{"repository_scan": k, "name": "订单台"} for k in ("s1", "s2")]}}
    one = {"stage": stage, "material": material, "question": "金额为0呢？", "answer": "金额为0会直接返回空值。"}
    assert live_check._meant(versions, one)["scan_id"] == "s2"
    assert live_check._meant(versions, {**one, "answer": "create_order会直接返回空值。"})["scan_id"] == "s2"
    assert live_check._meant(versions, {**one, "material": {}}) is None
    assert live_check._meant([f for f in versions if f["scan_id"] == "s1"], one) is None


async def test_offscreen_selection_is_still_bound_when_the_queue_runs(monkeypatch):
    stage = {"id": "project", "probe": {"path": "jobs.py", "symbol": "dispatch_order_job"}}
    functions = [{**_fn(name, path=path), "scan_id": "s1"} for name, path in (("dispatch_order_job", "jobs.py"), ("fetch_order", "orders.py"))]

    available = functions.copy()

    async def current(*_):
        return functions, available

    monkeypatch.setattr(live_check, "_scope", current)
    answer = "fetch_order连续超时总共请求三次，我说得对吗？"
    hint = await live_check.can_run(None, "mission", {}, stage, "", answer, [])
    assert hint == {"about": {"scan_id": "s1", "path": "orders.py", "entry": "fetch_order"}}
    assert live_check._meant(functions, hint)["entry"] == "fetch_order"
    available.pop()
    assert live_check._meant(available, hint) is None
    assert await live_check.can_run(None, "mission", {}, stage, "", answer, []) is None
    queued = {"stage": stage, "material": {}, "answer": answer, "question": ""}
    assert live_check._meant(available, queued, functions) is None
    assert live_check._meant(available, {**queued, "answer": "这个函数有几个参数？"}, functions)["entry"] == "dispatch_order_job"


def test_a_question_about_the_inner_function_runs_through_its_shell():
    stage = {"id": "hands", "probe": {"path": "a.py", "symbol": "__retry_internal", "before_code": "", "after_code": ""}}
    assert live_check.subject(SHELLS, stage, "", "")["entry"] == "retry"
    assert live_check.subject(SHELLS, {"id": "hands", "probe": {"path": "a.py"}}, "", "") is None


def test_a_different_way_of_counting_is_not_a_mistake():
    """示例那句出过的错：两组都能推翻他，挑了“一共只请求了三次”那组来说，没说连不上时根本不重试。"""
    thrice = {"conditions": ["`client.get`每次都抛出`TimeoutError`"], "votes": {"breaks": 2},
              "text": "调用`client.get`、等待0.2秒、调用`client.get`、等待0.4秒、调用`client.get`，然后抛出`TimeoutError`"}
    once = {"conditions": ["`order_id`是`'A1'`", "`tries`是`3`", "`client.get`每次都抛出`ConnectionError`"], "votes": {"breaks": 1}, "text": "调用`client.get`，然后抛出`ConnectionError`"}
    assert live_check._plainest({"text": "只要请求出错，就会重试三次", "proof": [thrice, once]}) is once
    assert live_check._plainest({"text": "请求出错会直接返回空", "proof": [once, thrice]}) is thrice, "看过的人更认的那组先说"
    for claim, alike in (("会重试三次", True), ("超时会再试2次", True), ("最多重试5次", False), ("失败了会重试", False), ("一共请求四次", False)):
        assert live_check._same_count(claim, thrice) == alike


@pytest.mark.parametrize(("kind", "outcome", "expected"), [
    ("partial", "直接返回空", "大体是这样，不过有一种情形不一样：金额是0的时候，直接返回空。"),
    ("fails", "", "我真跑了一下，amount是0时，没有报错，返回None。"),
])
def test_what_he_hears(kind, outcome, expected):
    found = {"kind": kind, "altered": False, "text": "会抛异常", "when": ["amount是0"], "observed": "返回None", "scene": "金额是0的时候", "outcome": outcome}
    assert expected in live_check.line_for(found)
    assert live_check.sayable(found) and not live_check.sayable({**found, "outcome": "", "observed": "很长" * 80}), "念不出口的只写进复盘"
    for part in ({"when": ["css_result1.get查不到，返回None"]}, {"observed": "返回'order1'"}):
        assert not live_check.sayable({**found, "outcome": "", **part}), "带着替身代号的，没说成人话就不念"
    assert live_check.sayable({**found, "outcome": "", "observed": "调用hashlib.md5，然后返回None"})


@pytest.mark.parametrize(("text", "when", "observed", "expected"), [
    ("input是空字符串会抛错", ["request.input是''", "request.instructions是''"], "返回reply", "request.input是空字符串，并且request.instructions是空字符串时，没有报错，返回reply"),
    ("没有内容就返回None", ["items是[]"], "返回{}", "items是空列表时，返回空字典"),
    ("传0会报错", ["n是0"], "抛出ZeroDivisionError", "n是0时，抛出ZeroDivisionError"),
    ("读不到就返回''", ["name是'a[]'"], "返回'x{}'", "name是'a[]'时，返回'x{}'"),
])
def test_the_record_is_read_out_so_the_difference_is_heard(text, when, observed, expected):
    """没说成人话、照念执行记录时，也要听得出和他说的差在哪。"""
    found = {"kind": "fails", "altered": False, "text": text, "when": when, "observed": observed, "scene": "", "outcome": ""}
    assert expected in live_check.line_for(found)


async def test_how_he_would_change_it_is_not_run_against_the_code_as_it_is(room):
    """试面时出过的错：问“你会怎么改”，他说先提交再发消息，拿现在的代码一跑，成了“和你说的不一样”，复盘还排成头一条要补的。"""
    await room.open(check=True)
    room.served["line"] = "如果要求金额是0也留一条记录，你会怎么改？"
    await room.answer("下单之前会先查一遍缓存。")
    heard = len(room.served["asked"])
    room.served["line"] = "金额是0的时候，它会返回什么？"
    planned = await room.answer("那就金额是0也往下走，先存一条。我这样理解对吗？", says(GOES, "那就金额是0也往下走"))
    assert "真跑" not in planned["followup_question"] and len(room.served["asked"]) == heard and not await rows(live_check.LiveCheck)
    now = await room.answer(ASKS, says(ZERO, "那就直接抛异常了"))
    assert "真跑一遍" in now["followup_question"] and len(await rows(live_check.LiveCheck)) == 1, "问代码现在会怎样的照常跑"


@pytest.mark.parametrize(("question", "his"), [
    ("你说消息可能丢了。如果要求不能丢，你会怎么改？", True), ("预扣这一步，你打算怎么保证它和数据库一致？", True), ("要是重做一遍，你会先改哪里？", True),
    ("并发高了以后，这里该加什么？", True), ("这段代码怎么优化？", True), ("你会在代码里加什么逻辑来避免一直重试？", True),
    ("那这个报错在代码里是怎么处理的？", False), ("你当时是怎么改的？", False), ("先不讨论怎么改。回到当时，它超时会返回什么？", False),
    ("你能说说这里是怎么防止重复下单的吗？", False), ("提交失败的时候，消息会怎么样？", False), ("把这一行换到后面，结果会怎么变？", False), ("", False),
])
def test_a_question_about_what_he_would_do_is_told_apart(question, his):
    assert live_check.proposing(question) is his


@pytest.mark.parametrize("asks", ["给点提示吧。", "没太听懂，能换个说法吗？", "有点难，能问得简单一点吗？"], ids=["要提示", "换说法", "简单一点"])
@pytest.mark.parametrize("later", [False, True], ids=["一口气问", "下一句才问对吗"])
async def test_a_hint_that_says_what_would_you_do_still_asks_about_the_code(room, asks, later):
    """走评委那条路时出过的错：他要过提示，提示那句里带着“你会怎么做”，就当成在问打算，答应真跑的没有跑，只回了一句没有标准答案。问的一直是原题。"""
    await room.open(check=True)
    room.served["line"] = "金额是0的时候，它会返回什么？"
    await room.answer("下单之前会先查一遍缓存。")
    room.served["line"] = "想想金额是0的情况，你会怎么做？"
    if "说法" in asks:
        room.served["interaction"] = "rephrase"
    hint = await room.answer(asks)
    room.served.pop("interaction", "")
    assert "你会怎么做" in hint["followup_question"]
    if later:
        await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
        assert len(await rows(live_check.LiveCheck)) == 1, "没问对不对的，也照样去听"
    else:
        assert "真跑一遍" in (await room.answer(ASKS, says(ZERO, "那就直接抛异常了")))["followup_question"]


async def test_a_hint_does_not_turn_a_plan_into_a_claim(room):
    """反过来，原题问的是打算怎么改，提示里没带这几个字，照旧不跑。"""
    await room.open(check=True)
    room.served["line"] = "如果要求金额是0也留一条记录，你会怎么改？"
    await room.answer("下单之前会先查一遍缓存。")
    room.served["line"] = "金额是0的时候，它会返回什么？"
    await room.answer("给点提示吧。")
    planned = await room.answer("那就金额是0也往下走，先存一条。我这样理解对吗？", says(GOES, "那就金额是0也往下走"))
    assert "真跑" not in planned["followup_question"] and not await rows(live_check.LiveCheck)


async def test_a_plan_taken_for_a_claim_is_dropped_quietly(room):
    """旁听的人没分清、已经跑了的，后一步看出来他说的是打算怎么改：面试里不提，复盘里也不当成没跑出结论。"""
    room.served["words"] = {"fair": "plan"}
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    assert (await room.shown())["items"] == [] and "live_check" not in await room.answer("下单之前会先查一遍缓存。")
    assert await room.finish() == []


@pytest.mark.parametrize("fair", ["same", "unsure", ""])
async def test_he_is_not_told_he_is_wrong_over_a_quibble(room, fair):
    """大意说对了的、看不准的、没人看过的，面试里不提，复盘里也不算他说错。"""
    room.served["words"] = {"fair": fair}
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    assert [x["state"] for x in (await room.shown())["items"]] == ["quiet"]
    assert "live_check" not in await room.answer("下单之前会先查一遍缓存。")
    assert len(room.served["asked"]) == 2, "这一句不会再说，不占位子"
    assert await room.finish() == []


async def test_a_case_he_did_not_mention_is_told_as_mostly_right(room):
    """他说的是一般情形，跑出来不一样的是他没提到的特殊情形，说成大体对，不说他错。"""
    room.served["words"] = {"fair": "edge", "scene": "传进来的金额是0的时候", "outcome": "什么都不做，直接返回None"}
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    told = await room.answer("下单之前会先查一遍缓存。")
    assert "大体是这样，不过有一种情形不一样：传进来的金额是0的时候，什么都不做，直接返回None。" in told["followup_question"]
    assert told["live_check"]["kind"] == "partial"


@pytest.mark.parametrize(("fair", "kind"), [("wrong", "fails"), ("edge", "partial"), ("same", None), ("", None)])
def test_mostly_right_is_not_said_when_his_own_case_is_the_opposite(monkeypatch, fair, kind):
    """他说“连不上会重试三次”，连不上时一次都没重试。取证那边给了大体对，看过的人认定正是他说的那种情形，就不说“大体是这样”。"""
    monkeypatch.setattr(live_check, "settled", lambda *_, **__: {"kind": "partial", "text": "连不上的话会重试三次"})
    found = live_check.brief(SimpleNamespace(fair=fair, told_turn=""), None)
    assert (found and found["kind"]) == kind


@pytest.mark.parametrize(("answer", "sent"), [
    ("查订单那个函数，只要请求出错，它都会重试三次，我这样理解对吗？", "查订单那个函数，只要请求出错，它都会重试三次"),
    ("金额是0会直接抛异常。你看我这么说对不对？", "金额是0会直接抛异常"),
    ("余额不够会抛异常，没记错吧", "余额不够会抛异常"),
    ("我会让它连不上也重试三次，这样改对吗？", None), ("当时是组长定的，这个思路对吗？", None), ("金额是0会报错，还是返回None？", None),
    ("会报错，对吗？", None),  # 去掉以后太短，原样送去
])
def test_asking_whether_he_is_right_does_not_hide_what_he_said(answer, sent):
    """试面时五次里五次没听出来：末尾一句“对吗”，让整段话被当成反问。"""
    assert live_check._said(answer) == (sent or answer)


async def test_the_listener_gets_what_he_said_without_the_closing_question(room):
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了，我这样理解对吗？", says(ZERO, "那就直接抛异常了"))
    assert room.served["asked"][0]["answer"] == "金额要是0，那就直接抛异常了" and len(await rows(live_check.LiveCheck)) == 1


async def test_a_result_that_comes_too_late_stays_in_the_review(room, monkeypatch):
    monkeypatch.setattr(live_check, "LATE", -1)
    await room.open(check=True)
    await room.answer("金额要是0，那就直接抛异常了。", says(ZERO, "那就直接抛异常了"))
    assert "live_check" not in await room.answer("下单之前会先查一遍缓存。") and len(room.served["asked"]) == 2
    (item,) = await room.finish()
    assert (item["told"], item["kind"]) == (False, "fails")


def test_code_talk_is_heard_from_the_introduction_on():
    body = SimpleNamespace(answer="没对上规则的话原样返回，pluralize出来还是它自己。", source_check=False, boundary_choice=None, board=None)
    heard = [s for s in ("intro", "resume", "project", "knowledge", "motivation", "questions") if live_check.worth({"live": True}, {"id": s}, body, {})]
    assert heard == ["intro", "resume", "project", "knowledge"]
