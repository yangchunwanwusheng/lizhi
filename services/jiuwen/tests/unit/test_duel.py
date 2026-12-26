"""对质里各人的分工：读代码的起疑，程序真的跑，没看代码的表态。谁都不能单独说人家错，一句没核完也不影响其他句。"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mindiff.claims import build_bench, perform
from openjiuwen.core.runner.runner import Runner

from agents import duel, readers, worker
from agents.ask import Unusable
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
CLAIM = "付款出任何错都会标记订单"
WHY = "读代码的人给的理由"


def fails_with(error):
    return ("run_it", {"means": "付款出错也标记", "expect": "看有没有标记", "examples": [{"args": {"order_id": 1}, "mock_returns": {"db.find": {"id": 1}}, "mock_raises": {"bank.charge": error}}]})


def says(verdict, because="看过真实结果"):
    return ("tell", {"verdict": verdict, "because": because, "cases": "刚跑的"})


def marked(text):
    """没看代码的替身：付款出了错，就看后面有没有标记订单。"""
    before, after = text.split(" → ")
    return "silent" if "bank.charge`抛出" not in before and "bank.charge`一直没有响应" not in before else "fits" if "db.mark(" in after else "breaks"


@pytest.fixture(scope="module")
def bench():
    return asyncio.run(build_bench(PAY, "pay"))


@pytest.fixture
def staff(monkeypatch):
    """替身：审读员照read下判断，检查员照plan安排输入、说出看法，复核员照look表态。记下每个人各看到了什么。"""
    seen = {"asks": [], "hears": [], "read": lambda user: "half", "plan": [[fails_with("TimeoutError"), says("half")]], "look": marked, "wishes": [], "parts": None}

    async def hear(self, opinion="", feedback=""):
        self.view = None
        seen["hears"].append(feedback or self._ask() + opinion)
        for tool, call in seen["plan"][min(len(seen["hears"]), len(seen["plan"])) - 1]:
            given = {**call, **({"cases": self.tries[-1]["cases"]} if call.get("cases") == "刚跑的" else {})}
            said = await getattr(self, tool)(**given)
            if tool == "tell" and self.view is None:
                seen["asked back"] = said
                await self.tell(**{**given, **seen.get("on second thought", {})})
        return self.view

    async def ask(system, user, shape, think=0, **_):
        name = shape.__name__
        seen["asks"].append((name, system, user, think))
        listed = [line.split("：", 1) for line in user.split("记录：\n" if name == "Opinion" else "表现：\n")[-1].splitlines()] if name in {"Opinion", "Review", "Pointed"} else []
        if name == "Parts":
            return shape(items=seen["parts"](user) if seen["parts"] else [{"n": n, "text": "", "look": "调用几次", "about": ""} for n, _ in enumerate(user.splitlines(), 1)])
        if name == "Opinion":
            verdict = seen["read"](user)
            if isinstance(verdict, Exception):
                raise verdict
            return shape(should="标记订单", because=WHY, verdict=verdict,
                         cases=[key for key, *text in listed if text and " → " in text[0] and seen["look"](text[0]) == "breaks" and not seen.get("forgets")])
        if name == "Wishes":
            return shape(inputs=seen["wishes"])
        if name == "Pointed":
            setting = user.split("情形：")[1].split("\n")[0]
            labels = {key: seen["look"](f"{setting} → {text}") for key, text in listed}
            return shape(covers="包括", inside="silent" not in labels.values(), should="标记", against=[key for key, label in labels.items() if label == "breaks"])
        return shape(items=[{"id": key, "covers": "包括", "should": "标记", "saw": "没有标记", "label": seen["look"](text)} for key, text in listed])

    monkeypatch.setattr(worker, "config_from_env", config)
    monkeypatch.setattr(duel.Checker, "hear", hear)
    monkeypatch.setattr(readers, "ask", ask)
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


def last(events, name):
    return next(e for e in reversed(events) if e["event"] == name)


def records(events):
    return {x["id"]: x for e in events if e["event"] in {"cases", "dig"} for x in e["items"]}


def test_calling_it_wrong_takes_a_suspicion_a_real_run_and_a_blind_witness(bench, staff):
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    rule, known = events[-1], records(events)
    assert kinds(events)[:3] == ["study", "try", "cases"] and rule["event"] == "ruling"
    assert rule["kind"] in {"partial", "fails"} and rule["proof"] and "TimeoutError" in known[rule["proof"][0]]["text"] and not known[rule["proof"][0]]["variant"]
    blind = [(system, user) for name, system, user, _ in staff["asks"] if name in {"Review", "Pointed"}]
    assert blind and not any("async def" in system + user or WHY in system + user for system, user in blind), "复核员看不到代码，也不知道别人怎么想"
    assert {"label", "by"} <= {k for e in events if e["event"] == "review" for x in (*e["items"], e) for k in x}


def test_the_real_record_hides_among_altered_versions(bench, staff):
    """辨认时不说哪条是真的，编号里也看不出来。"""
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    shown = next(e["items"] for e in events if e["event"] == "cases" and any(x["variant"] for x in e["items"]))
    assert {bool(x["variant"]) for x in shown} == {True, False} and all(set(x) == {"id", "scenario", "variant", "text"} for x in shown)
    mixed = next(user for name, _, user, _ in staff["asks"] if name == "Pointed")
    rows = mixed.split("表现：\n")[1].splitlines()
    assert [r[0] for r in rows] == [chr(65 + n) for n in range(len(rows))] and len(rows) >= 2 and "~" not in mixed and "改动" not in mixed


def test_a_sound_sentence_holds_and_a_broken_version_would_be_noticed(bench, staff):
    staff["read"], staff["plan"] = lambda user: "right", [[fails_with("ConnectionError"), says("right")]]
    rule = play(lambda r: duel.run(r, claim="付款连不上时会标记订单", bench=bench))[-1]
    assert (rule["kind"], rule["firm"], rule["proof"]) == ("holds", True, [])


def test_doubt_raised_only_by_the_records_is_put_to_the_speaker(bench, staff):
    """读代码的人本来认为对，看到记录才起疑的，实测对错各半。不判错，请本人说清楚话的意思。"""
    staff["read"] = lambda user: "half" if "真实运行记录" in user else "right"
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    assert events[-1]["kind"] == "ask" and events[-1]["view"]["verdict"] == "doubt" and "TimeoutError" in records(events)[events[-1]["about"][0]]["text"]
    assert any("没看代码的复核员觉得对不上" in user for name, _, user, _ in staff["asks"] if name == "Opinion")
    staff["read"] = lambda user: "right"  # 对着记录想过，仍然认为对
    assert play(lambda r: duel.run(r, claim=CLAIM, bench=bench))[-1]["kind"] not in {"fails", "partial"}


def test_the_checker_alone_cannot_overturn_the_readers(bench, staff):
    staff["read"], staff["look"] = lambda user: "right", lambda text: "fits"
    rule = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))[-1]
    assert rule["kind"] == "holds" and not any("真实运行记录" in user for *_, user, _ in staff["asks"]), "没有别人觉得对不上，就不用重想"


def test_a_suspicion_the_run_does_not_bear_out_is_dropped(bench, staff):
    staff["read"] = lambda user: "right" if "真实运行记录" in user else "wrong"
    staff["plan"] = [[fails_with("ConnectionError"), says("right")]]
    events = play(lambda r: duel.run(r, claim="付款连不上时会标记订单", bench=bench))
    assert events[0]["verdict"] == "wrong" and last(events, "tell")["by"] == "reader" and events[-1]["kind"] == "holds"


def test_a_verdict_that_contradicts_the_colleague_is_confirmed_once(bench, staff):
    """理由写着原话说反了，结论却填了right，把“同事说得对”当成了“原话对”。问一次就改过来。"""
    staff.update({"read": lambda user: "wrong", "plan": [[fails_with("TimeoutError"), says("right", "真实结果没有标记，原话说反了")]], "on second thought": {"verdict": "wrong"}})
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    assert "不是同事的意见" in staff["asked back"] and events[-1]["kind"] == "fails"
    assert not any("真实运行记录" in user for name, _, user, _ in staff["asks"] if name == "Opinion"), "改过来了就不用请审读员重想"


def test_readers_who_name_no_record_are_backed_by_what_the_blind_witnesses_saw(bench, staff):
    """审读员对着记录说它不对，却没写是哪几条。没看代码的人都觉得对不上的那几条就是凭据。"""
    staff.update({"read": lambda user: "wrong", "plan": [[fails_with("TimeoutError"), says("right")]], "forgets": True})
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    assert last(events, "tell")["by"] == "reader" and events[-1]["kind"] == "fails"
    assert "TimeoutError" in records(events)[events[-1]["proof"][0]]["text"]
    staff["look"] = lambda text: "silent"
    assert play(lambda r: duel.run(r, claim=CLAIM, bench=bench))[-1]["kind"] not in {"fails", "partial"}, "没人觉得对不上，就不能判错"


def test_an_unconvinced_witness_gets_a_plainer_case_before_anyone_is_asked(bench, staff):
    staff["look"] = lambda text: "silent"
    events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    assert events[-1]["kind"] == "ask" and len(staff["hears"]) == 2 and "更直白" in staff["hears"][1]
    assert any(think for name, *_, think in staff["asks"] if name == "Review"), "先请复核员想清楚再看一遍"


def test_two_readers_who_agree_are_enough(bench, staff):
    order = iter(["right", "half", "right"])
    staff["read"] = lambda user: next(order)
    assert asyncio.run(readers.panel("原话", bench))["verdict"] == "right"
    order = iter([RuntimeError("断线"), "wrong", "half"])
    assert asyncio.run(readers.panel("原话", bench))["verdict"] in {"wrong", "half"}, "少一位不影响"
    order = iter(["right", Unusable("没答完"), "half"])
    assert asyncio.run(readers.panel("原话", bench))["verdict"] == "right", "说法不一时先当它站得住，让试跑去挑毛病"
    staff["read"] = lambda user: RuntimeError("断线")
    with pytest.raises(RuntimeError):
        asyncio.run(readers.panel("原话", bench))


def test_what_running_cannot_show_is_left_alone(bench, staff):
    staff["read"] = lambda user: "unseen"
    events = play(lambda r: duel.run(r, claim="写得很稳", bench=bench))
    assert kinds(events) == ["study", "unchecked"] and events[1]["said"] == WHY and not staff["hears"]


def test_the_challenger_digs_at_the_same_time(bench, staff):
    """挑刺员想出来的几组也真的跑，结果和别人的说法一起交给检查员。"""
    staff["wishes"], staff["plan"] = [fails_with("TimeoutError")[1]["examples"][0]], [[fails_with("ConnectionError"), says("right")]]
    heard, real = [], duel.Checker.run_it

    async def listen(self, **call):
        heard.append(await real(self, **call))
        return heard[-1]

    staff["plan"][0][0] = ("listen", staff["plan"][0][0][1])
    duel.Checker.listen = listen
    try:
        events = play(lambda r: duel.run(r, claim=CLAIM, bench=bench))
    finally:
        del duel.Checker.listen
    dug = last(events, "dig")
    assert "TimeoutError" in dug["items"][0]["text"] and "专门挑刺" in heard[0] and "没看代码的复核员觉得对不上" in heard[0]


def test_constants_and_helpers_are_shown_with_the_function():
    """真实项目里上限、超时多半写成常量，看不到它就没法核“超过三次不让试”。"""
    bench = asyncio.run(build_bench("import time\nLIMIT = 3\nUNUSED = 9\n\ndef key(user):\n    return 'try:' + user\n\ndef allow(store, user):\n    return store.incr(key(user)) <= LIMIT\n", "allow"))
    shown = readers.code(bench)
    assert "LIMIT = 3" in shown and "return 'try:' + user" in shown and "UNUSED" not in shown and shown.endswith("TA介绍的是allow。")
    assert readers.code(asyncio.run(build_bench(PAY, "pay"))) == f"代码：\n{PAY.strip()}"


def test_reviewers_know_the_usual_settings():
    bench = asyncio.run(build_bench("def cut(text: str, size=500, *, overlap: int = 50) -> list[str]:\n    return [text[i:i + size] for i in range(0, len(text), size - overlap)]\n", "cut"))
    assert readers.signature(bench) == "cut(text, size=500, overlap=50) -> list[str]"


def test_each_sentence_is_followed_separately(bench, staff):
    """照TA自己断的句来分。拆成半句丢了上文，说对的话也会被听错。"""
    staff["parts"] = lambda user: [{"n": 1, "text": "", "look": "调用几次", "about": ""}, {"n": 2, "text": "", "look": "", "about": "评价"}, {"n": 3, "text": "", "look": "", "about": "口头语"}]
    events = play(lambda r: duel.trial(r, claim="付款出任何错，都会标记订单。写得很稳！嗯。", bench=bench))
    assert [(p["text"], p["checkable"], p["about"]) for p in events[0]["items"]] == [("付款出任何错，都会标记订单", True, ""), ("写得很稳！", False, "评价")]
    assert {e["part"] for e in events[1:]} == {"s1"} and kinds(events)[-1] == "settled"
    assert "async def" not in staff["asks"][0][1] + staff["asks"][0][2], "看不到代码，不会照着代码替人改口"


def test_only_a_long_sentence_may_be_taken_apart(staff):
    long = "先去库里找订单，找不到就抛异常，找到了就去扣款，连不上的时候把订单标成未知再抛出去，扣款成功就把订单标成已付款，最后返回真"
    staff["parts"] = lambda user: [{"n": n, "text": f"第{k}件事。", "look": "返回值", "about": ""} for n in (1, 2) for k in (1, 2)]
    rows = asyncio.run(readers.split(f"查不到订单就抛异常；{long}。"))
    assert [r["text"] for r in rows] == ["查不到订单就抛异常", "第1件事", "第2件事"] and "2（长）" in staff["asks"][0][2]
    staff["parts"] = lambda user: []
    assert [r["checkable"] for r in asyncio.run(readers.split("漏答的句子，照样要核。"))] == [True]


def test_too_many_sentences_are_told_so(bench, staff):
    staff["read"] = lambda user: "unseen"
    events = play(lambda r: duel.trial(r, claim="".join(f"第{n}句话说得很明白。" for n in range(duel.MOST + 2)), bench=bench))
    late = [e for e in events if e["event"] == "unchecked" and "一次最多核" in e["said"]]
    assert [e["part"] for e in late] == [f"s{duel.MOST + 1}", f"s{duel.MOST + 2}"] and kinds(events).count("settled") == duel.MOST + 2


def test_one_lost_sentence_reports_only_its_class(bench, staff, monkeypatch):
    async def down(*_, **__):
        raise TimeoutError("PRIVATE_BODY")

    monkeypatch.setattr(duel, "review", down)
    events = play(lambda r: duel.trial(r, claim=CLAIM, bench=bench))
    assert events[-2:] == [{"part": "s1", "event": "lost", "why": "TimeoutError"}, {"part": "s1", "event": "settled"}]
    assert "PRIVATE" not in json.dumps(events)


def test_a_sentence_that_takes_too_long_is_given_up(bench, staff, monkeypatch):
    async def forever(*_, **__):
        await asyncio.sleep(60)

    monkeypatch.setattr(duel, "review", forever)
    monkeypatch.setattr(duel, "SPAN", 3)
    events = play(lambda r: duel.trial(r, claim=CLAIM, bench=bench))
    assert last(events, "lost") == {"part": "s1", "event": "lost", "why": "TimeoutError"}


def test_inputs_are_run_by_whoever_holds_the_sandbox(bench, staff):
    """智能体服务自己不执行用户的代码。它交出设计好的输入，凭据对上了才并进来。"""
    waiting = {}

    def lab(ticket):
        waiting[ticket] = asyncio.get_running_loop().create_future()
        return waiting[ticket]

    async def go():
        runner = Runner()
        await runner.start()
        try:
            events = []
            async for e in duel.trial(runner, claim=CLAIM, bench=bench, lab=lab):
                events.append(e)
                if e["event"] == "lab":
                    waiting[e["ticket"]].set_result(await duel.perform(bench, e["rows"]))
            return events
        finally:
            await runner.stop()

    events = asyncio.run(go())
    assert last(events, "ruling")["labs"] == list(waiting) and last(events, "ruling")["kind"] in {"partial", "fails"}


def test_real_agent_is_bound_to_two_tools_and_a_budget(bench, monkeypatch):
    monkeypatch.setattr(worker, "config_from_env", config)

    async def go():
        runner = Runner()
        await runner.start()
        try:
            async with duel.Checker(runner, CLAIM, bench, limit=2) as checker:
                assert "代码：" in checker._ask() and "bank.charge" in checker._ask()
                assert "先调用run_it" in await checker.tell("觉得不对", [], "wrong") and checker.view is None, "没有真实结果，不能说人家错"
                assert "没有跑成" in await checker.run_it("写错名字", "", None, [{"mock_raises": {"bank.refund": "TimeoutError"}}])
                known = len(checker.seen)
                shown = await checker.run_it(**fails_with("TimeoutError")[1])
                assert f"{known + 1}：" in shown and "TimeoutError" in shown and checker.tries[-1]["cases"] == [known + 1]
                assert await checker.tell("超时没有标记", [known + 1, 999], "half") == "已经说出看法" and checker.view["cases"] == [known + 1]
                assert await checker.run_it(**fails_with("ConnectionError")[1]) == "已经说出看法", "有了看法就不再接着试"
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


def test_a_function_with_only_one_outcome_is_judged_on_that_one(staff):
    """没有参数、也不读外面的东西。检查员安排了改不动的常量，照样跑那唯一的一种，各人都知道没有别的情形。"""
    bench = asyncio.run(build_bench('KINDS = ("a", "b")\n\n\ndef kinds():\n    return [k.upper() for k in KINDS if k]\n', "kinds", live=True))
    staff["read"], staff["look"] = lambda user: "right", lambda text: "fits" if "['A', 'B']" in text else "breaks"
    staff["plan"] = [[("run_it", {"means": "都是大写", "expect": "大写", "examples": [{"args": {"KINDS": ["z"]}}]}), says("right")]]
    ruled = last(play(lambda r: duel.run(r, claim="返回的都是大写", bench=bench)), "ruling")
    assert ruled["kind"] == "holds" and "每次运行都是同一个结果" in staff["hears"][0]
    assert any("每次运行都是同一个结果" in user for name, _, user, _ in staff["asks"] if name == "Review")


def test_what_can_be_arranged_is_spelled_out():
    """探查时没走到的外部调用、函数外面读的环境变量，都告诉检查员。"""
    source = 'import os\nfrom .config import RETRIES, store\n\nHOST = os.getenv("API_HOST", "x")\n\n\ndef fetch(key):\n    if RETRIES > 2:\n        return HOST\n    return store.get(key)\n'
    checker = duel.Checker.__new__(duel.Checker)
    checker.quote, checker.bench, checker.seen = "原话", asyncio.run(build_bench(source, "fetch", live=True)), []
    asked = checker._ask()
    assert all(name in asked for name in ("RETRIES", "store.get", "os.environ['API_HOST']")) and "无" not in asked.split("出现过的取值")[0]


def test_what_could_not_be_arranged_is_said_with_the_result():
    """摆得上的照样跑，没摆上的要让检查员知道，不能把没有它的结果当成有它的。挑刺的同事写错名字，那一组就不跑。"""
    bench = asyncio.run(build_bench("def cut(text, limit):\n    return text[:limit]\n", "cut", live=True))
    checker = duel.Checker.__new__(duel.Checker)

    async def lab(rows):
        return "t1", await perform(bench, rows)

    checker.bench, checker.seen, checker.view, checker.tries, checker.labs, checker.aside, checker.lab, checker.show = bench, [], None, [], [], None, lab, lambda *_: None
    wish = {"args": {"text": "abcdef", "limit": 2, "strict_mode": True}}
    shown = asyncio.run(checker.run_it("开了严格模式", "", None, [wish]))
    assert "'ab'" in shown and "strict_mode没有摆上" in shown and "不能算数" in shown
    assert asyncio.run(checker.attempt([wish], strict=True))[0] == []
    assert "没有摆上" not in asyncio.run(checker.run_it("平常", "", None, [{"args": {"text": "abcdef", "limit": 3}}]))
