"""不联网、不用真实模型：角色换成替身，把每个角色实际收到的内容记下来逐条核对。代码是真的跑。"""
import asyncio
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "mock-interview-swarm/scripts/workflow.py"
sys.path.insert(0, str(ROOT))

import substitute  # noqa: E402
from openjiuwen.agent_teams.workflow.engine import MockBackend  # noqa: E402
from openjiuwen.agent_teams.workflow.engine.backends.mock import SKIP  # noqa: E402
from openjiuwen.agent_teams.workflow.engine.runner import run_workflow  # noqa: E402

NAME = "欧阳测试"
CODE = "def pay(total):\n    # 记号代码\n    return total - 20 if total > 100 else total\n"
# 每样东西里放一个只在那里出现的记号，哪个角色收到了一眼就能看出来。
MARK = {
    "岗位": "记号岗位", "简历": "记号简历", "代码": "记号代码", "说明": "记号说明", "标准": "记号标准", "打算": "记号打算",
    "回答": "满100就减20", "核对": "跑过代码", "评分": "记号评分", "建议": "记号建议", "复测": "记号复测", "重答": "记号重答",
}
ARGS = {
    "name": NAME, "job": MARK["岗位"], "resume": MARK["简历"], "code": CODE, "materials": MARK["说明"], "questions": 2,
    "rubric": [{"name": "讲清楚", "look_for": MARK["标准"]}],
}
SEES = {
    "interviewer": {"岗位", "简历", "回答"},
    "checker": {"代码", "说明", "回答"},
    "reviewer": {"标准", "回答", "核对"},
    "candidate": set(),
}
CLAIM = {"said": MARK["回答"], "kind": "code", "function": "pay", "when": "total == 100", "expect": "result == total - 20",
         "examples": [{"args": {"total": 100}}]}


class Recorder(MockBackend):
    def __init__(self, slow=None, **change):
        super().__init__()
        self.slow = slow or {}
        self.sent, self.change, self.busy, self.overlap, self.asked = [], change, set(), set(), {}

    async def run(self, prompt, opts, schema_json, *, call_key=None):
        self.busy.add(opts["label"])
        self.overlap.add(frozenset(self.busy))
        await asyncio.sleep(self.slow.get(opts["label"], 0.05))
        self.busy.discard(opts["label"])
        return await super().run(prompt, opts, schema_json, call_key=call_key)

    async def send_turn(self, session_id, prompt, opts, schema_json, **kw):
        self.busy.add(opts["label"])
        await asyncio.sleep(self.slow.get(opts["label"], 0.2))
        self.busy.discard(opts["label"])
        self.asked[opts["label"]] = set(schema_json["properties"])
        return await super().send_turn(session_id, prompt, opts, schema_json, **kw)

    def _pick_raw(self, prompt, opts, schema_json, rng):
        role = opts["label"]
        self.sent.append((role, prompt))
        if role in self.change:
            value = self.change[role]
            value = value.pop(0) if isinstance(value, list) else value
            if value is not None:
                return value
        return {
            "interviewer": {"kind": "question", "say": "第" + str(len(self.of("interviewer"))) + "问", "plan": MARK["打算"]},
            "candidate": {"said": "我是" + NAME + "，" + MARK["回答"]},
            "checker": {"claims": [CLAIM]},
            "reviewer": {"items": [{"n": n, "score": 4, "quote": MARK["回答"], "reason": MARK["评分"]} for n in range(1, 7)],
                         "point": MARK["建议"], "practice": "再说一次", "retest": MARK["复测"]},
            "practice": {"said": MARK["重答"]},
        }[role]

    def of(self, role):
        return [prompt for label, prompt in self.sent if label == role]


def play(args=ARGS, cap=2, **change):
    # 引擎同时放几个角色干活，默认是核数减2，最少1个。这里写死成4核机器的样子，免得换台机器结论就变。
    backend = Recorder(**change)
    return backend, asyncio.run(run_workflow(str(SCRIPT), args=args, backend=backend, strict=True, cap=cap))


@pytest.fixture(scope="module")
def full():
    return play()


@pytest.mark.parametrize("role", SEES)
@pytest.mark.parametrize("item", MARK)
def test_each_role_receives_only_its_own_part(full, role, item):
    text = "\n".join(full[0].of(role))
    assert text
    assert (MARK[item] in text) == (item in SEES[role])


def test_reviewer_never_receives_the_name(full):
    assert NAME in "".join(full[0].of("checker"))
    assert NAME not in "".join(full[0].of("reviewer"))


def test_interviewer_gets_the_words_to_revisit_but_not_the_verdict():
    text = "\n".join(play({**ARGS, "questions": 4}, slow={"candidate": 8})[0].of("interviewer"))
    assert re.search(r'"revisit": \[\s*"满100就减20"', text)
    assert "对不上" not in text and "这样能重现" not in text


def test_interviewer_reasons_are_neither_asked_nor_kept(full):
    assert "plan" not in SCRIPT.read_text("utf-8")
    assert MARK["打算"] not in json.dumps(full[1], ensure_ascii=False)


@pytest.mark.parametrize("item", ["代码", "标准", "评分", "复测"])
def test_practice_shows_only_the_advice(full, item):
    text = "".join(full[0].of("practice"))
    assert MARK["建议"] in text and MARK[item] not in text


def test_answer_after_advice_is_marked_and_not_scored(full):
    assert full[1]["practice"] == {"answer": MARK["重答"], "after_hint": True, "scored": False}
    assert full[1]["status"] == "complete" and "也不算独立通过" in full[1]["report"]


def test_checking_runs_while_the_person_is_answering(full):
    assert frozenset({"candidate", "checker"}) in full[0].overlap


def test_interviewer_does_not_wait_for_a_slow_check():
    backend, result = play({**ARGS, "questions": 3}, slow={"checker": 3})
    order = [role for role, _ in backend.sent]
    assert order[:order.index("checker")].count("interviewer") >= 3
    assert order.count("checker") >= 3 and result["status"] == "complete"


def test_only_one_role_at_a_time_still_finishes():
    """3核及以下的机器上引擎一次只放一个角色：下一问要等核对，但照样问完、核对完。"""
    backend, result = play({**ARGS, "questions": 3}, cap=1, slow={"checker": 1})
    order = [role for role, _ in backend.sent]
    assert order.count("interviewer") >= 3 and order.count("checker") >= 3
    assert not any({"interviewer", "checker"} <= both for both in backend.overlap)
    assert result["status"] == "complete" and not result["missing"]


def test_every_delivery_leaves_a_receipt_that_matches(full):
    sent = [("candidate" if role == "practice" else role, hashlib.sha256(p.encode()).hexdigest()[:12]) for role, p in full[0].sent]
    assert sorted((r["role"], r["mark"]) for r in full[1]["received"]) == sorted(sent)


def test_wrong_words_about_code_are_caught_by_running_it(full):
    row = full[1]["checks"][0]
    assert (row["verdict"], row["how"]) == ("对不上", "跑过代码") and "100" in row["case"]


def test_right_words_about_code_hold():
    right = {**CLAIM, "when": "total > 100", "examples": [{"args": {"total": 150}}]}
    assert play(checker={"claims": [right]})[1]["checks"][0]["verdict"] == "对得上"


def test_checker_opinion_is_ignored():
    pushed = {**CLAIM, "verdict": "对得上", "agrees": True}
    assert play(checker={"claims": [pushed]})[1]["checks"][0]["verdict"] == "对不上"


def test_expectation_cannot_be_changed_after_seeing_the_result():
    bent = {**CLAIM, "expect": "result == total"}
    result = play({**ARGS, "questions": 1}, checker=[{"claims": [CLAIM]}, {"claims": [bent]}])[1]
    assert result["checks"][0]["verdict"] == "说不准"


def test_code_that_cannot_run_is_never_called_wrong():
    lost = {**CLAIM, "function": "nothing_here"}
    assert play(checker={"claims": [lost]})[1]["checks"][0]["verdict"] == "说不准"


def test_notes_for_the_checker_do_not_reach_the_report():
    vague = {**CLAIM, "expect": "False"}
    result = play({**ARGS, "questions": 1}, checker={"claims": [vague]})[1]
    assert result["checks"][0]["verdict"] == "说不准" and "expect" not in result["report"]


def test_words_the_person_never_said_are_not_checked():
    assert play(checker={"claims": [{**CLAIM, "said": "他没说过的话"}]})[1]["checks"] == []


def test_document_claim_needs_a_real_line():
    row, args = {"said": MARK["回答"], "kind": "text", "agrees": False}, {**ARGS, "materials": "满100减10"}
    assert play(args, checker={"claims": [{**row, "source": "说明里没有这句"}]})[1]["checks"] == []
    assert play(args, checker={"claims": [{**row, "source": "满100减10"}]})[1]["checks"][0]["verdict"] == "对不上"


@pytest.mark.parametrize("agrees", [True, False])
def test_document_line_about_something_else_settles_nothing(agrees):
    args = {**ARGS, "materials": "支付模块。上线前用40笔测试单验证过。"}
    row = {"said": "没有做防重复扣款", "kind": "text", "agrees": agrees, "source": args["materials"]}
    checks = play(args, candidate={"said": row["said"]}, checker={"claims": [row]})[1]["checks"]
    assert [c["verdict"] for c in checks] == ["说不准"]


def test_only_the_half_the_document_talks_about_is_settled():
    """真实的核对员两场都把“没有做防重复扣款”和后半句一起报成对得上，说明里其实没有提到前半句。"""
    args = {**ARGS, "materials": "支付模块。上线前用40笔测试单验证过。"}
    row = {"said": "没有做防重复扣款，上线前用40笔测试单验证过。", "kind": "text", "agrees": True, "source": args["materials"]}
    check = play(args, candidate={"said": row["said"]}, checker={"claims": [row]})[1]["checks"][0]
    assert (check["said"], check["verdict"]) == ("上线前用40笔测试单验证过", "对得上")


def test_extra_backslashes_do_not_reach_the_person():
    review = {"items": [{"n": 1, "score": 3, "quote": MARK["回答"], "reason": '说了\\"满减\\"'}], "point": '少了\\"边界\\"', "practice": "再说", "retest": '遇到\\"0\\"呢'}
    result = play(reviewer=review)[1]
    assert "\\" not in result["report"] and result["point"] == '少了"边界"'


def test_question_count_is_capped():
    assert len(play({**ARGS, "code": "", "materials": "", "questions": 99})[0].of("candidate")) == 6


def test_help_does_not_use_up_a_question_and_hint_is_marked():
    moves = [None, {"kind": "clarify", "say": "换个说法"}, {"kind": "hint", "say": "想想边界"}, None, None]
    backend, result = play(interviewer=moves)
    assert len(backend.of("candidate")) == 4
    assert [s["hinted"] for s in result["scores"]] == [True, False] and "不算独立答出" in result["report"]


@pytest.mark.parametrize("quote", ["他没说过的话", "第1问"])
def test_score_without_the_persons_own_words_is_dropped(quote):
    bad = {"items": [{"n": 1, "score": 5, "quote": quote, "reason": "好"}], "point": "", "practice": "", "retest": ""}
    assert play(reviewer=bad)[1]["scores"][0]["score"] is None


def test_missing_checker_is_retried_once_then_reported():
    backend, result = play({**ARGS, "questions": 1}, checker=SKIP)
    assert len(backend.of("checker")) == 2 and result["status"] == "degraded" and "第1问的核对" in result["report"]


def test_missing_review_fails_the_run():
    assert play(reviewer=SKIP)[1]["status"] == "failed"


def test_silent_person_ends_early_without_scores():
    backend, result = play({**ARGS, "questions": 5}, candidate=SKIP)
    assert result["status"] == "failed" and len(backend.of("candidate")) == 2 and not backend.of("reviewer")


def test_given_record_skips_the_interview():
    args = {**ARGS, "record": [{"question": "做过什么", "answer": NAME + MARK["回答"]}]}
    backend, result = play(json.dumps(args, ensure_ascii=False))
    assert {role for role, _ in backend.sent} == {"checker", "reviewer"}
    assert result["scores"][0]["score"] == 4 and result["checks"][0]["verdict"] == "对不上"


def test_without_material_it_asks_for_it():
    backend, result = play({})
    assert result["status"] == "failed" and not backend.sent


def test_long_input_is_cut_and_said():
    assert "项目说明太长" in play({**ARGS, "materials": "长" * 9000})[1]["report"]


def test_leader_who_read_the_script_is_not_taken_as_finished():
    import substitute_model
    tools = [{"function": {"name": "build_team"}}]
    read = {"role": "tool", "content": SCRIPT.read_text("utf-8")}
    call = {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "swarmflow", "arguments": "{}"}}]}
    done = {"role": "user", "content": "# 这场面试的报告"}
    stages = [substitute_model.look({"tools": tools, "messages": m})[2] for m in ([read], [read, call], [read, call, done])]
    assert stages == ["start", "wait", "end"]


@pytest.mark.parametrize("who, stage, real", [
    ("leader", "start", True), ("leader", "wait", False), ("leader", "end", True), ("interviewer", "", True), ("other", "", False),
])
def test_leader_progress_never_goes_to_the_paid_model(who, stage, real):
    import substitute_model
    assert substitute_model.goes_real(who, stage) is real


def test_forwarding_stops_when_the_leader_never_starts(tmp_path):
    """组长只顾找工具、不发起编排时，每次请求约4万token，要在花掉更多之前停下。"""
    import substitute_model
    calls = []

    class Searching(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(1)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

    paid = ThreadingHTTPServer(("127.0.0.1", 0), Searching)
    threading.Thread(target=paid.serve_forever, daemon=True).start()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "REQUESTS": str(tmp_path / "r"), "REAL_KEY": "x", "REAL_MODEL": "m",
           "REAL_BASE": f"http://127.0.0.1:{paid.server_port}"}
    job = subprocess.Popen([sys.executable, "-X", "utf8", str(ROOT / "substitute_model.py")], env=env)
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": "面一场"}], "tools": [{"function": {"name": "build_team"}}]}).encode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(200):
            try:
                opener.open(f"http://127.0.0.1:{port}/chat/completions", body, timeout=20).read()
            except OSError:
                if job.poll() is not None:
                    break
                time.sleep(0.1)
        assert job.wait(10) == 3
    finally:
        job.kill()
        paid.shutdown()
    assert len(calls) == substitute_model.STARTS


def test_member_who_keeps_using_other_tools_is_not_forwarded(tmp_path):
    """0.2.11上真实的核对员曾经连着上网一百多次，每次都把越来越长的内容再发一遍。"""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "REQUESTS": str(tmp_path / "r"), "REAL_KEY": "x", "REAL_MODEL": "m", "REAL_BASE": "http://127.0.0.1:9"}
    job = subprocess.Popen([sys.executable, "-X", "utf8", str(ROOT / "substitute_model.py")], env=env)
    turns = [{"role": "user", "content": "你是核对员"}] + [{"role": "tool", "content": "网页打不开"}] * 12
    body = json.dumps({"model": "m", "messages": turns}).encode()
    opener, code = urllib.request.build_opener(urllib.request.ProxyHandler({})), None
    try:
        for _ in range(200):
            try:
                opener.open(f"http://127.0.0.1:{port}/chat/completions", body, timeout=20)
            except urllib.error.HTTPError as error:
                code = error.code
                break
            except OSError:
                time.sleep(0.1)
        assert code == 400 and job.poll() is None
    finally:
        job.kill()


def test_costly_handoff_is_left_to_the_substitute_when_too_much_is_used(monkeypatch):
    import substitute_model
    monkeypatch.setattr(substitute_model, "HANDOFF", 100)
    assert substitute_model.goes_real("leader", "end")
    monkeypatch.setitem(substitute_model.count, "tokens", 100)
    assert not substitute_model.goes_real("leader", "end") and substitute_model.goes_real("reviewer", "")


def test_the_persons_words_come_back_in_a_fixed_field(full):
    assert full[0].asked["candidate"] == full[0].asked["practice"] == {"said"}
    assert [t["text"] for t in full[1]["dialogue"] if t["who"] == "候选人"] == ["我是" + NAME + "，" + MARK["回答"]] * 2


RETRY = "def call(client, order, tries=3):\n    for i in range(tries):\n        try:\n            return client.post(order)\n        except TimeoutError:\n            if i == tries - 1:\n                raise\n"


def check_retry(said, when, expect, raises="TimeoutError"):
    row = {**CLAIM, "said": said, "function": "call", "when": when, "expect": expect, "examples": [{"raises": {"client.post": raises}}]}
    result = play({**ARGS, "code": RETRY, "questions": 1}, checker={"claims": [row]}, candidate={"said": said})[1]
    return result["checks"][0]


def test_parameter_the_person_never_mentioned_keeps_its_default():
    assert check_retry("一共调3次", "raised == 'TimeoutError'", "count('client.post') == 3")["verdict"] == "对得上"
    assert check_retry("tries传几就调几次", "raised == 'TimeoutError'", "count('client.post') == 3")["verdict"] == "对不上"


@pytest.mark.parametrize("said, times, verdict", [
    ("参数错误也会重试，一共也是调3次", 1, "说不准"), ("参数错误也会重试，一共也是调3次", 3, "对不上"),
    ("参数错误只调一次", 1, "对得上"), ("参数错误不会重试", 1, "对得上"),
])
def test_times_must_be_the_ones_the_person_said(said, times, verdict):
    assert check_retry(said, "raised == 'ValueError'", f"count('client.post') == {times}", "ValueError")["verdict"] == verdict


@pytest.mark.parametrize("said, verdict", [("间隔是固定的，每次重试都等5秒再发", "说不准"), ("没有做防重复扣款", "说不准"), ("一共调3次", "对得上")])
def test_counting_calls_proves_nothing_he_did_not_count(said, verdict):
    """真实的核对员拿“正好调了3次”去证明等了5秒、没有防重复，跑出来都是对得上，其实没有核对到。"""
    assert check_retry(said, "raised == 'TimeoutError'", "count('client.post') == 3")["verdict"] == verdict


def test_failed_second_look_leaves_it_open_and_says_so():
    result = play({**ARGS, "questions": 1}, checker=[{"claims": [CLAIM]}, SKIP])[1]
    assert result["checks"][0]["verdict"] == "说不准" and "没有再核一遍" in result["checks"][0]["basis"]


def test_the_same_words_are_listed_once(full):
    assert [c["n"] for c in full[1]["checks"]] == [1]


@pytest.mark.parametrize("when, times, verdict", [
    ("tries == 3", 3, "说不准"), ("tries == 3 and raised == 'TimeoutError'", 3, "对得上"), ("tries == 3 and raised == 'TimeoutError'", 4, "对不上"),
])
def test_loose_condition_does_not_turn_right_words_into_wrong(when, times, verdict):
    said = f"一直超时的话一共调{times}次"
    row = {**CLAIM, "said": said, "function": "call", "when": when, "expect": f"count('client.post') == {times} and raised == 'TimeoutError'",
           "examples": [{"raises": {"client.post": "TimeoutError"}}]}
    result = play({**ARGS, "code": RETRY, "questions": 1}, checker={"claims": [row]}, candidate={"said": said})[1]
    assert result["checks"][0]["verdict"] == verdict, result["checks"]


@pytest.mark.parametrize("processing, complete, rested", [
    (True, False, False), (False, True, True),  # 0.2.10
    (True, True, False),  # 0.2.11刚收到消息就这样报，这时组长还没开始想
])
def test_leader_is_not_urged_while_still_working(processing, complete, rested):
    from audit import at_rest
    assert at_rest({"is_processing": processing, "is_complete": complete}) is rested


def test_audit_says_when_the_persons_words_were_changed(tmp_path):
    from audit import audit
    result = {"status": "complete", "received": [], "checks": [], "dialogue": [{"n": 1, "who": "候选人", "text": "The"}], "practice": {"answer": "再说一次"}}
    run = {"name": "mock-interview-swarm", "phases": [{"name": "面试", "agents": []}], "result": json.dumps(result)}
    (tmp_path / "m.json").write_text(json.dumps(run), "utf-8")
    (tmp_path / "r.jsonl").write_text("", "utf-8")
    (tmp_path / "said.json").write_text(json.dumps(["一共调3次", "再说一次"]), "utf-8")
    assert audit(tmp_path / "m.json", tmp_path / "r.jsonl")[1] == ["候选人第1次的回答在转写时被改了"]


def test_forwarding_stops_at_the_first_refusal(tmp_path):
    calls = []

    class Refusing(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(1)
            self.send_response(200 if len(calls) == 1 else 402)
            self.end_headers()
            self.wfile.write(b'{"usage": {"prompt_tokens": 7, "completion_tokens": 3}}')

    paid = ThreadingHTTPServer(("127.0.0.1", 0), Refusing)
    threading.Thread(target=paid.serve_forever, daemon=True).start()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "REQUESTS": str(tmp_path / "r"), "REAL_KEY": "x", "REAL_MODEL": "m",
           "REAL_BASE": f"http://127.0.0.1:{paid.server_port}"}
    job = subprocess.Popen([sys.executable, "-X", "utf8", str(ROOT / "substitute_model.py")], env=env)
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": "你是复盘员"}]}).encode()
    opener, answers = urllib.request.build_opener(urllib.request.ProxyHandler({})), []
    try:
        for _ in range(200):
            try:
                opener.open(f"http://127.0.0.1:{port}/chat/completions", body, timeout=20).read()
                answers.append(200)
            except urllib.error.HTTPError as error:
                answers.append(error.code)
            except OSError:
                if job.poll() is not None:
                    break
                time.sleep(0.1)
        assert job.wait(10) == 3
    finally:
        job.kill()
        paid.shutdown()
    assert answers[:2] == [200, 402] and len(calls) == 2
    rows = [json.loads(line) for line in (tmp_path / "r.used").read_text("utf-8").splitlines()]
    assert [(r["status"], r["prompt_tokens"]) for r in rows] == [(200, 7), (402, 7)]


def test_audit_finds_a_leak_and_a_changed_prompt(tmp_path):
    from audit import audit
    prompt = "只有自己的内容"
    result = {"status": "complete", "received": [{"mark": hashlib.sha256(prompt.encode()).hexdigest()[:12]}], "checks": []}
    run = {"name": "mock-interview-swarm", "phases": [{"name": "面试", "agents": [{"name": "interviewer", "prompt": prompt}]}],
           "result": "result: " + json.dumps(result)}
    call = {"function": {"name": "swarmflow", "arguments": json.dumps({"script_path": "a/workflow.py", "args": json.dumps(ARGS)})}}
    rows = [{"who": "leader", "real": False, "body": {"messages": [{"role": "assistant", "tool_calls": [call]}]}},
            {"who": "interviewer", "real": False, "body": {"messages": [{"role": "user", "content": prompt}]}}]

    def check():
        (tmp_path / "m.json").write_text(json.dumps(run), "utf-8")
        (tmp_path / "r.jsonl").write_text("\n".join(map(json.dumps, rows)), "utf-8")
        return audit(tmp_path / "m.json", tmp_path / "r.jsonl")[1]

    assert check() == []
    rows[1]["body"]["messages"][0]["content"] += CODE
    run["phases"][0]["agents"][0]["prompt"] += "多了一句"
    assert any("code" in w for w in check()) and any("回执" in w for w in check())
    run["result"] = None
    assert not any("对不上" in w for w in check()) and any("没有跑完" in w for w in check())


def test_role_files_match_the_script():
    assert subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "make_roles.py"), "--check"]).returncode == 0


def test_example_runs_from_start_to_end():
    args = json.loads((ROOT / "example.json").read_text("utf-8"))
    backend = MockBackend(responder=lambda prompt, opts, schema, rng: substitute.answer(opts["label"], prompt))
    result = asyncio.run(run_workflow(str(SCRIPT), args=args, backend=backend))
    assert [c["verdict"] for c in result["checks"]] == ["对不上", "对得上", "对得上"]
    assert [s["score"] for s in result["scores"]] == [2, 4, 3]
