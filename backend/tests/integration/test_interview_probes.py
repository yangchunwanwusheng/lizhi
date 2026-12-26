"""错位进计划、面试官故意说错一次。合成身份、临时 SQLite、本机 ASGI；代码真实执行，只替换模型。"""

import asyncio
import json

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import duel, gaps, interview_probes, interview_revisit, interview_slip
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain.reporting.interview_notes import select_answers

JD = "负责智能体工具调用与异常恢复。" * 20
SOURCE = '''def create_order(store, client, order_id):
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
WHEN = ["`store.get`查不到，返回`None`", "`client.post`每次都抛出`TimeoutError`"]
ACTUAL = "会重试一次，第二次超时直接抛给调用方"
THOUGHT = "超时会被接住然后返回空"
PROJECTS = [{"name": "订单台", "contribution": "我负责订单提交和超时重试。", "stack": "Python", "result": "", "quote": ""}]


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "synthetic")
    for name in ("DASHSCOPE_API_KEY", "BASE_URL", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'probes.db').as_posix()}")
    await db_manager.create_tables()

    async def generate(purpose, mission, instruction, evidence, **extra):
        actions = [c["action"] for c in extra["candidates"] if c.get("eligible")]
        action = "observe" if "observe" in actions else actions[0]
        number = len(extra.get("history") or ()) + 1
        return {"action": action, "line": f"第{number}轮，页面没收到结果时用户会看到什么提示？", "evidence_ids": ["reply"],
                "engine": "openjiuwen", "sdk_version": "stub", "workflow_trace": [], "usage": {"elapsed_ms": 1}}

    monkeypatch.setattr(dialogue, "_generate", generate)
    verdicts: list = []

    async def judge(rules, facts, answer, *, short=False):
        return verdicts.pop(0) if verdicts else {"verdict": "unclear", "quote": ""}

    monkeypatch.setattr(interview_probes, "judge", judge)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/") as c:
            c.headers["Authorization"] = "Bearer " + (await c.post("auth/demo")).json()["access_token"]
            c.verdicts, c.seen = verdicts, []
            yield c
    finally:
        await db_manager.close()


class Run:
    """一场面试。浏览器能拿到的每份返回都记在 seen 里。"""

    def __init__(self, client):
        self.client, self.seen, self.revision, self.count = client, client.seen, 1, 0

    async def get(self, path):
        response = await self.client.get(path)
        assert response.status_code == 200, response.text
        self.seen.append(response.text)
        return response.json()

    async def post(self, path, body):
        response = await self.client.post(path, json=body)
        assert response.status_code == 200, response.text
        self.seen.append(response.text)
        return response.json()

    async def setup(self, *, code=True, gap_rows=1):
        self.mid = (await self.client.post("proofpilot/missions", json={
            "title": "特殊提问", "role_id": "agent-app-dev", "daily_minutes": 30})).json()["id"]
        dossier = {"role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD, "projects": PROJECTS}
        saved = await self.client.put(f"studio/dossiers/{self.mid}", json=dossier)
        assert saved.status_code == 200, saved.text
        if code:
            opened = await self.client.post("duel/boards", json={
                "entry": "create_order", "source": SOURCE, "mission_id": self.mid, "title": "create_order"})
            assert opened.status_code == 200, opened.text
        async with db_manager.get_async_session_context() as db:
            me = (await self.client.get("auth/me")).json()["id"]
            self.gaps = [(await gaps.record(
                db, user_id=me, mission_id=self.mid, kind="code", thought=THOUGHT, actual=ACTUAL, key=f"catch:{n}",
                source={"type": "mind", "id": f"m{n}", "title": f"create_order_{n}", "refs": []},
                evidence=[{"when": WHEN, "said": THOUGHT, "real": ACTUAL}])).id for n in range(gap_rows)]
            await db.commit()
        self.body = {
            "profile": {"role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD},
            "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"},
            "dossier_id": saved.json()["id"], "minutes": 15,
        }
        return await self.post(f"studio/interview-plan/{self.mid}", self.body)

    async def start(self, **choices):
        plan = {**self.body, "stages": [{"id": "resume", "minutes": 8}, {"id": "questions", "minutes": 7}], **choices}
        session = await self.post(f"studio/interview-session/{self.mid}", {
            "operation": "start", "duration_minutes": 15, "expected_revision": 0, "plan": plan})
        self.sid = session["session_id"]
        await asyncio.gather(*interview_probes._tasks)
        return session

    async def answer(self, text):
        self.count += 1
        turn = await self.post(f"studio/interview-session/{self.mid}/answer", {
            "session_id": self.sid, "expected_revision": self.revision, "answer": text,
            "client_submission_id": f"{self.count:032x}"})
        self.revision = turn["session_revision"]
        return turn

    async def finish(self):
        await self.post(f"studio/interview-session/{self.mid}", {"operation": "finish", "expected_revision": self.revision})
        return await self.get(f"studio/report/{self.mid}")

    async def row(self):
        async with db_manager.get_async_session_context() as db:
            return await db.scalar(select(interview_probes.Probes).where(interview_probes.Probes.session_id == self.sid))

    async def gap(self, index=0):
        async with db_manager.get_async_session_context() as db:
            return await db.get(gaps.Gap, self.gaps[index])

    def browser(self):
        """不含错位清单自己的接口；那是本人已经看过结论的记录。"""
        return "\n".join(self.seen).replace("\\`", "").replace("`", "")


async def test_revisit_then_slip_caught_without_leaking_the_answer(client):
    run = Run(client)
    preview = await run.setup()
    assert preview["probes"]["slip"]["available"]
    listed = preview["probes"]["revisits"]
    assert [x["gap_id"] for x in listed] == run.gaps and ACTUAL not in json.dumps(preview, ensure_ascii=False)
    await run.start(revisit=run.gaps, slip=True)
    slip = (await run.row()).data["slip"]
    assert slip["status"] == "ready"
    await run.get(f"studio/state/{run.mid}")
    await run.get(f"studio/report/{run.mid}")

    turn = await run.answer("我负责超时重试，提交前先查缓存。")
    question = turn["followup_question"]
    assert question.startswith("回到「create_order_0」") and "接下来会做什么" in question
    assert ACTUAL not in question and THOUGHT not in question
    assert slip["claim"] not in run.browser() and slip["fact"] not in run.browser()

    client.verdicts.append({"verdict": "wrong", "quote": "返回空"})
    turn = await run.answer("超时了就接住，返回空。")
    assert turn["followup_question"] != question and slip["claim"] not in turn["followup_question"]
    gap = await run.gap()
    assert gap.history[-1]["event"] == "slipped" and gap.step == 0
    assert slip["claim"] not in run.browser()

    turn = await run.answer("重试之后还失败就交给上层处理。")
    assert turn["followup_question"] == slip["line"]
    assert turn["decision"]["intent"] == "ask" and "slip" not in json.dumps(turn, ensure_ascii=False)
    await run.get(f"studio/state/{run.mid}")
    await run.get(f"studio/report/{run.mid}")
    seen = run.browser()
    assert slip["claim"] in seen and slip["fact"] not in seen and "premise_slip" not in seen

    turn = await run.answer("不对，不是这样的。")
    assert turn["followup_question"].startswith("你说得对，这处是我说错了") and slip["observed"].rsplit("，然后", 1)[-1] in turn["followup_question"]
    report = await run.finish()
    found = report["probes"][run.sid]
    assert found["slip"]["caught"] and found["slip"]["fact"] == slip["fact"]
    assert found["revisits"][0]["verdict"] == "wrong" and found["revisits"][0]["said"] == "返回空"
    assert found["revisits"][0]["gap"]["actual"] == ACTUAL


async def test_missed_slip_is_not_corrected_on_the_spot_and_not_reviewed_as_an_answer(client):
    run = Run(client)
    await run.setup(gap_rows=0)
    await run.start(slip=True)
    slip = (await run.row()).data["slip"]
    asked = await run.answer("我负责超时重试，提交前先查缓存。")
    assert asked["followup_question"] == slip["line"]
    client.verdicts.append({"verdict": "wrong", "quote": "对"})
    turn = await run.answer("对，我们就是这么处理的。")
    assert "说错" not in turn["followup_question"] and slip["fact"] not in turn["followup_question"]
    during = await run.get(f"studio/report/{run.mid}")
    assert during["probes"] == {} and slip["fact"] not in run.browser()
    report = await run.finish()
    found = report["probes"][run.sid]["slip"]
    assert found["asked"] and not found["caught"] and found["turn_id"] == turn["turn_id"]
    flagged = [t for t in report["turns"] if t.get("premise_slip")]
    assert [t["turn_id"] for t in flagged] == [turn["turn_id"]] and "故意说错" in flagged[0]["summary"]
    assert [t["turn_id"] for t in select_answers(report["turns"], run.sid)] == [asked["turn_id"]]


async def test_dispute_button_counts_as_catching_it_and_rephrase_keeps_the_sentence(client):
    run = Run(client)
    await run.setup(gap_rows=0)
    await run.start(slip=True)
    slip = (await run.row()).data["slip"]
    await run.answer("我负责超时重试，提交前先查缓存。")
    for number, action in enumerate(("rephrase", "dispute"), 1):
        turn = await run.post(f"studio/interview-session/{run.mid}/control", {
            "session_id": run.sid, "expected_revision": run.revision, "action": action,
            "client_submission_id": f"{900 + number:032x}"})
        run.revision = turn["session_revision"]
        assert turn["followup_question"] == (slip["line"] if action == "rephrase" else "好，哪里和实际不一样？说说看。")
    turn = await run.answer("超时第二次会直接抛出去。")
    assert turn["question"] == slip["line"] and turn["followup_question"].startswith("你说得对")


async def test_a_hint_never_backs_up_the_false_sentence(client):
    """前提是故意说错的，提示只请他对着代码核一遍；核完指出来，照样算他发现的。"""
    run = Run(client)
    await run.setup(gap_rows=0)
    await run.start(slip=True)
    slip = (await run.row()).data["slip"]
    assert (await run.answer("我负责超时重试，提交前先查缓存。"))["followup_question"] == slip["line"]
    button = await run.post(f"studio/interview-session/{run.mid}/control", {
        "session_id": run.sid, "expected_revision": run.revision, "action": "hint", "client_submission_id": f"{950:032x}"})
    run.revision = button["session_revision"]
    hint = await run.answer("给点提示吧。")
    for turn in (button, hint):
        assert "站不站得住" in turn["followup_question"] and slip["claim"] not in turn["followup_question"]
        assert turn["control"] and turn["decision"]["help"]["level"] == 1
    client.verdicts.append({"verdict": "right", "quote": "会直接抛出去"})
    turn = await run.answer("我对了一遍，第二次还超时会直接抛出去。")
    assert turn["followup_question"].startswith("你说得对") and turn["assisted"]
    assert (await run.finish())["probes"][run.sid]["slip"]["caught"]


async def test_asking_for_a_harder_one_is_kept_for_the_next_question(client):
    """故意说错的那一问换不了难易。题面一字不动，他的要求记下来，下一问起照着来；点按钮和开口说一样。"""
    for spoken in (False, True):
        run = Run(client)
        await run.setup(gap_rows=0)
        await run.start(slip=True)
        slip = (await run.row()).data["slip"]
        await run.answer("我负责超时重试，提交前先查缓存。")
        if spoken:
            turn = await run.answer("难一点吧。")
        else:
            turn = await run.post(f"studio/interview-session/{run.mid}/control", {
                "session_id": run.sid, "expected_revision": run.revision, "action": "harder", "client_submission_id": f"{960:032x}"})
            run.revision = turn["session_revision"]
        assert turn["control"] and turn["followup_question"] == slip["line"] and turn["decision"]["pace"] == "harder"
        client.verdicts.append({"verdict": "right", "quote": "会直接抛出去"})
        turn = await run.answer("我对了一遍，第二次还超时会直接抛出去。")
        assert turn["followup_question"].startswith("你说得对") and turn["decision"]["tempo"]["gear"] == "deep"


async def test_right_answer_is_noted_once_and_is_not_a_passed_retest(client):
    run = Run(client)
    await run.setup(code=False)
    await run.start(revisit=run.gaps)
    before = await run.gap()
    await run.answer("我负责超时重试，提交前先查缓存。")
    client.verdicts.append({"verdict": "right", "quote": "抛给调用方"})
    await run.answer("重试一次，还超时就抛给调用方。")
    after = await run.gap()
    assert (after.state, after.step, after.due_at, after.seen) == (before.state, before.step, before.due_at, before.seen)
    assert [h["event"] for h in after.history].count("interview_right") == 1


async def test_nothing_happens_unless_the_person_was_told_and_kept_it_on(client):
    run = Run(client)
    await run.setup()
    await run.start()
    assert await run.row() is None
    for text in ("我负责超时重试。", "提交前先查缓存。", "失败就交给上层。"):
        turn = await run.answer(text)
        assert not turn["followup_question"].startswith(("回到「", "我看了你的"))
    report = await run.finish()
    assert report["probes"] == {}


async def test_cancelled_items_stay_out_and_missing_code_is_said_plainly(client):
    run = Run(client)
    preview = await run.setup(code=False, gap_rows=4)
    assert len(preview["probes"]["revisits"]) == 3
    assert preview["probes"]["slip"] == {**preview["probes"]["slip"], "available": False,
                                         "reason": "这份投递里还没有能真实执行的代码。"}
    kept = preview["probes"]["revisits"][1]["gap_id"]
    await run.start(revisit=[kept], slip=True)
    data = (await run.row()).data
    assert [x["gap_id"] for x in data["revisit"]] == [kept] and data["slip"] == {"status": "unavailable"}


async def test_withdrawn_material_voids_the_sentence_and_deleted_gap_is_dropped(client):
    run = Run(client)
    await run.setup()
    await run.start(revisit=run.gaps, slip=True)
    async with db_manager.get_async_session_context() as db:
        await db.execute(delete(gaps.Gap))
        await db.execute(delete(duel.Board))
        await db.commit()
    for text in ("我负责超时重试。", "提交前先查缓存。"):
        turn = await run.answer(text)
        assert not turn["followup_question"].startswith(("回到「", "我看了你的"))
    report = await run.finish()
    assert report["probes"][run.sid] == {"revisits": [], "slip": {"asked": False}}


async def test_voice_preparation_waits_for_the_real_submit_when_a_special_question_may_be_next(client):
    async def prepared(slip):
        run = Run(client)
        await run.setup(gap_rows=0, code=slip)
        await run.start(slip=slip)
        response = await client.post(f"studio/interview-session/{run.mid}/prepare-answer", json={
            "session_id": run.sid, "expected_revision": 1, "answer": "我负责超时重试。", "interaction_mode": "voice",
            "client_submission_id": "a" * 32})
        assert response.status_code == 202, response.text
        return response.json()["prepared"]

    assert await prepared(False) is True
    client.seen.clear()
    assert await prepared(True) is False


async def test_forget_removes_the_stored_sentence_with_its_source(client):
    run = Run(client)
    await run.setup(gap_rows=0)
    await run.start(slip=True)
    async with db_manager.get_async_session_context() as db:
        row = await db.get(interview_probes.Probes, run.sid)
        row.data = {**row.data, "slip": {**row.data["slip"], "refs": ["withdrawn-scan"]}}
        await db.flush()
        await interview_probes.forget(db, mission_id=run.mid, refs={"withdrawn-scan"})
        await db.commit()
    assert (await run.row()).data["slip"] is None


@pytest.mark.parametrize(("minutes", "expected"), [(3, 1), (9, 1), (10, 2), (15, 3), (60, 3)])
def test_at_most_one_revisit_per_five_minutes(minutes, expected):
    assert interview_revisit.cap(minutes) == expected


def test_question_never_carries_the_answer_or_the_old_belief():
    row = gaps.Gap(kind="code", thought=THOUGHT, actual=ACTUAL, source={"title": "下单"}, evidence=[{"when": WHEN}])
    line = interview_revisit.question_for(row)
    assert "如果store.get查不到" in line and ACTUAL not in line and THOUGHT not in line
    row.evidence = [{"when": [ACTUAL]}]
    assert interview_revisit.question_for(row) == ""
    row.evidence = []
    assert interview_revisit.question_for(row) == ""
    assert interview_revisit.brief(gaps.Gap(kind="retell", thought="想让人记住的话", source={"title": "经历"}))["thought"] == ""


def test_short_interview_only_asks_slip_when_a_technical_stage_fits():
    assert interview_slip.fits([{"id": "knowledge", "minutes": 2}, {"id": "questions", "minutes": 1}])
    assert not interview_slip.fits([{"id": "project", "minutes": 5}, {"id": "questions", "minutes": 1}])
    assert not interview_slip.fits([{"id": "intro", "minutes": 1}, {"id": "project", "minutes": 2}])
    assert not interview_slip.fits([{"id": "intro", "minutes": 2}, {"id": "questions", "minutes": 1}])
    assert interview_revisit.stages_for("code", ["intro", "resume", "knowledge"]) == ["knowledge"]
    assert interview_revisit.stages_for("code", ["intro", "resume", "project"]) == ["resume"]
    assert interview_revisit.stages_for("retell", ["intro", "project"]) == ["intro"]


@pytest.mark.parametrize(("text", "hit"), [
    ("不对吧", True), ("你说错了", True), ("恰恰相反", True), ("对，没错", False), ("你没说错", False), ("对不对我不确定", False),
    ("这里我们当时讨论过很多次，不是这样设计的话会有重复下单的问题，所以后来加了幂等键和状态对账", False),
])
def test_without_a_model_only_blunt_short_replies_count(text, hit):
    assert bool(interview_slip.blunt(text)) is hit


async def test_a_quote_not_in_the_answer_means_unclear(monkeypatch):
    class Reply:
        def raise_for_status(self):
            return None

        def json(self):
            return {"verdict": "right", "quote": "他从没说过这句"}

    async def post(*_, **__):
        return Reply()

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "synthetic")
    assert await interview_probes.judge("规则", "事实", "我会重试一次") == {"verdict": "unclear", "quote": ""}
