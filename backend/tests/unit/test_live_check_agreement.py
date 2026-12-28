"""同一句实测结论，在当面答复、案卷和讲评中都不能仅凭润色变成肯定。"""

from types import SimpleNamespace as Row

import pytest

from proofpilot.domain import casefile, live_check
from proofpilot.domain.reporting import grounds, interview_notes

ASSIGN_TICKET = '''
def assign_ticket(ticket, workers, load, now, max_load=3):
    """给一张报修单挑一位师傅，没人合适就返回None。"""
    if ticket.get("status") == "closed":
        return None
    skill = ticket.get("skill") or "general"
    candidates = []
    for worker in workers:
        if skill not in worker["skills"]:
            continue
        if load.get(worker["id"], 0) >= max_load:
            continue
        if worker.get("off_until", 0) > now:
            continue
        candidates.append(worker)
    if not candidates:
        return None
    urgent = ticket.get("urgent", False)

    def rank(worker):
        current = load.get(worker["id"], 0)
        distance = abs(worker["building"] - ticket["building"])
        if urgent:
            return (distance, current)
        return (current, distance)

    best = min(candidates, key=rank)
    load[best["id"]] = load.get(best["id"], 0) + 1
    ticket["assignee"] = best["id"]
    ticket["status"] = "assigned"
    return best["id"]
'''


async def test_next_call_uses_the_prior_state():
    question = "如果 max_load 还是 3，这个师傅被选中后 load 变成 4，下一张同楼栋的急单进来时，他还会进候选名单吗？"
    answer = "而且那个load是函数里直接加一的，所以选中以后他就到4了，下一张单才会被挡住。"
    turn = {"turn_id": "t", "question": question, "answer": answer}
    row, said = checked(claim="下一张单进来时他会被挡住")
    row.entry, row.quote, row.fair = "assign_ticket", "下一张单才会被挡住", "wrong"
    proof = said.log["results"]["p"]["proof"][0]
    workers = [{"skills": ["general"], "building": 1, "id": "id1"}]
    for start, expected in ((0, "id1"), (3, None)):
        namespace = {}
        exec(ASSIGN_TICKET.replace(">= max_load", "> max_load"), namespace)
        assign = namespace["assign_ticket"]
        load = {"id1": start} if start else {}
        proof["conditions"] = [f"load一开始是{load}", "max_load是3", "now是4"]
        assert assign({"building": 0}, workers, load, 4) == "id1"
        before = f"这时load是{load}"
        assert load == {"id1": start + 1}
        assert assign({"building": 0, "urgent": True}, workers, load, 4) == expected
        proof["view"] = {"before": [before]}
        proof["text"] = f"第1次返回'id1'，{before}。最后一次返回{expected}，传入的load变成{load}"
        db = checks_db([(row, said)])
        ran = await grounds.heard(db, "s", [turn])
        if start == 3:
            row.claim = row.quote = "下一张单还能选中他"
            opposite = {**turn, "answer": answer.replace("下一张单才会被挡住", row.quote)}
            assert (await grounds.heard(db, "s", [opposite]))[0]["kind"] == "fails"
            continue
        assert ran[0]["kind"] == "unsure"
        assert await live_check.report(db, "s", [turn]) == []
        grade = {"turn_id": "t", "grade": "clear", "note": "你讲了边界。"}
        assert interview_notes._against_run([grade], [], [[turn]], ran) == []
        assert "没能用代码核对" in grade["note"] and not grade["ran_against"] and grade["grade"] == "clear"


@pytest.mark.parametrize("limit,kind", [(2, "unsure"), (3, "fails")])
async def test_limits_must_match_inputs(limit, kind):
    row, said = checked(claim="会放行", observed="返回3")
    row.fair = "wrong"
    said.log["results"]["p"]["proof"][0]["conditions"] = [f"`limit`是`{limit}`", "count是3"]
    turn = {"turn_id": "t", "answer": "上限改成3的话，会放行。"}
    ran = await grounds.heard(checks_db([(row, said)]), "s", [turn])
    assert ran[0]["kind"] == kind

    turn["answer"] = "如果 enabled 设为 False 的话，会放行。"
    said.log["results"]["p"]["proof"][0]["conditions"] = ["enabled是True", "archived是False"]
    assert (await grounds.heard(checks_db([(row, said)]), "s", [turn]))[0]["kind"] == "unsure"


def test_stale_proof_is_inconclusive():
    answer = "他已经到4了，下一次就不会选他。"
    turn = {"turn_id": "t", "session_id": "s", "answer": answer, "question": "下一次呢？"}
    grade = {"turn_id": "t", "grade": "clear", "quote": answer, "offset": 0, "ran_against": True,
             "note": "你把结果说反了。你说的“下一次就不会选他”，当场跑过，结果不是这样：从零开始还会选他。"}
    saved = {"session_id": "s", "version": interview_notes.FEEDBACK_VERSION, "turns": [grade],
             "points": [{**grade, "checked": True, "ran": True, "kind": "gap"}]}
    got = interview_notes.current_feedback(saved, [turn])
    assert not got["points"] and "没能用代码核对" in got["turns"][0]["note"]
    assert "说反" not in got["turns"][0]["note"]
    assert not got["turns"][0]["ran_against"] and got["turns"][0]["grade"] == "clear"


def checked(kind="fails", *, fits=0, claim="金额为零会抛出异常", observed="返回None"):
    row = Row(id="c", turn_id="t", session_id="s", mission_id="m", told_turn="t2", answer_turn="", entry="charge", altered=False,
              quote=claim, claim=claim, scene="", outcome="", fair="same")
    part = {"kind": kind, "text": claim, "fits": fits, "proof": [{"conditions": ["金额为零"], "text": observed}]}
    said = Row(id="d", board_id="b", state="done", log={"results": {"p": part}})
    return row, said


def checks_db(rows, *, plan=None, boards=()):
    async def execute(_):
        return rows

    async def scalar(_):
        return plan

    async def scalars(_):
        return boards

    return Row(execute=execute, scalar=scalar, scalars=scalars)


def test_a_counterexample_cannot_become_confirmation_by_changing_the_wording():
    row, said = checked()
    row.fair = "wrong"
    assert live_check._reply_to("t", [(row, said)], False)["kind"] == "fails"
    row.fair = "same"
    assert live_check._reply_to("t", [(row, said)], False)["kind"] == "unsure"
    assert live_check.brief(row, said) is None


@pytest.mark.parametrize(("kind", "fits", "expected"), [
    ("fails", 0, "unsure"), ("fails", 2, "unsure"), ("partial", 2, "unsure"), ("ask", 0, "unsure"),
    ("ask", 2, "holds"), ("unclear", 0, "unsure"), ("holds", 2, "holds"),
])
async def test_agreement_needs_support_in_each_surface(kind, fits, expected):
    row, said = checked(kind, fits=fits)
    turns = [{"turn_id": "t", "answer": row.quote}]

    db = checks_db([(row, said)])
    assert live_check._reply_to("t", [(row, said)], False)["kind"] == expected
    assert (await grounds.heard(db, "s", turns))[0]["kind"] == expected
    items = await casefile._checks(db, "m", {}, [], turns)
    shown = await live_check.report(db, "s", turns, outdated=True)
    if expected == "holds":
        assert items["t"][0]["kind"] == shown[0]["kind"] == "holds"
    else:
        assert items == {} and shown == []


@pytest.mark.parametrize("other", ["fails", "unclear"])
def test_a_mixed_result_does_not_confirm_the_rest_of_the_claim(other):
    row, said = checked("ask", fits=2)
    said.log["results"]["other"] = checked(other)[1].log["results"]["p"]
    assert live_check._reply_to("t", [(row, said)], False)["kind"] == "unsure"


def test_counting_the_first_attempt_differently_does_not_invalidate_a_retry_claim():
    calls = "、".join(["调用`client.get`"] * 3)
    row, said = checked(claim="失败会重试三次", observed=calls)
    assert live_check._reply_to("t", [(row, said)], False)["kind"] == "holds"
    said.log["results"]["p"]["proof"].append({"conditions": ["连不上"], "text": "调用`client.get`"})
    assert live_check._reply_to("t", [(row, said)], False)["kind"] == "unsure"


@pytest.mark.parametrize("claim", ["重试三次后返回空", "失败不会重试三次", "失败不重试三次", "从未重试三次", "返回None并重试三次"])
def test_a_matching_count_alone_cannot_confirm_a_different_claim(claim):
    row, said = checked(claim=claim, observed="、".join(["调用`client.get`"] * 3))
    assert live_check._reply_to("t", [(row, said)], False)["kind"] == "unsure"


async def test_distinguish_pending_questions_even_when_the_first_check_was_inconclusive(monkeypatch):
    async def empty(*_):
        return []

    async def usable(*_):
        return set(), ["t1", "t2"]

    monkeypatch.setattr(live_check, "_rows", empty)
    monkeypatch.setattr(live_check, "_usable", usable)
    heard = [{"turn_id": "t1", "answer": "fetch_order失败时会一直重试，我说得对吗？"}, {"turn_id": "t2", "answer": "后面那句"}]
    ready = (await live_check.standing(None, "s", heard, set(), owed=["t1", "t2"], mission_id="m", material={}))["ready"]
    line = live_check.line_for(ready)
    assert "fetch_order失败时会一直重试" in line and "没跑出结论" in line and "后面那句" not in line


def test_checks_name_missing_inputs():
    row, said = checked(claim="第二次会直接返回")
    row.claim = "擅自改写的结论"
    row.fair = "wrong"
    said.log["results"]["p"]["proof"][0]["conditions"] = ["other是8"]
    turn = {"answer": "第二次调用时ticket_id是8，第二次会直接返回。"}
    ready = live_check._reply_to("t", [(row, said)], False, turn)
    line = live_check.line_for(ready)
    assert ready["kind"] == "unsure" and "第二次会直接返回" in line and "ticket_id" in line
    assert "擅自改写" not in line and "不算对" in line and "不算错" in line


def test_timeouts_quote_the_claim():
    row, said = checked()
    said.state, said.why, said.log = "failed", "timeout", {}
    ready = live_check._reply_to("t", [(row, said)], False, {"answer": row.quote + "，对吗？"})
    line = live_check.line_for(ready)
    assert ready["kind"] == "unsure" and row.quote in line and "超时" in line


@pytest.mark.parametrize("state", ["done", "failed"])
async def test_no_verdict_cannot_be_called_agreement(state):
    row, said = checked()
    said.state, said.log = state, {}
    assert (await grounds.heard(checks_db([(row, said)]), "s", [{"turn_id": "t"}]))[0]["kind"] == "unsure"


@pytest.mark.parametrize("state", ["muted", "withdrawn"])
async def test_review_does_not_restore_a_check_when_only_its_code_is_disabled(monkeypatch, state):
    """保留同一答、同名函数和同一扫描里的其他文件，只有停用的那段代码不能给讲评作证。"""
    row, said = checked("ask", fits=2)
    turns = [{"turn_id": "t", "answer": row.quote}]
    piece = {"path": "charge.py", "line": 3, "excerpt": "def charge(amount): ..."}
    material = {"origin": "repository", "scan_id": "scan", "dossier": {"projects": [{"id": "p1", "name": "订单台", "contribution": "扣款"}]},
                "project_sources": {"p-p1": {"scan_id": "scan", "version": "c1", "pieces": [piece]}}}
    board = Row(id=said.board_id, origin={"refs": ["scan"], "path": piece["path"]})
    db = checks_db([(row, said)], plan={"material": material}, boards=[board])
    choice = Row(state="on")

    async def scanned(*_):
        return [{"scan_id": "scan", "entry": row.entry, "path": path, "line": 3, "lines": 2}
                for path in (piece["path"], "other.py")]

    async def choices(*_):
        return {casefile.code_id("p-p1", Row(**piece)): choice}

    monkeypatch.setattr(live_check, "_scanned", scanned)
    monkeypatch.setattr(casefile, "choices_for", choices)
    assert await live_check.report(db, "s", turns) == []
    assert (await grounds.heard(db, "s", turns))[0]["kind"] == "holds"
    choice.state = state
    assert await grounds.heard(db, "s", turns) == []
    board.origin["path"] = "other.py"
    assert (await grounds.heard(db, "s", turns))[0]["kind"] == "holds"
    assert await grounds.heard(db, "s", [{**turns[0], "muted": True}]) == []
    assert await grounds.heard(db, "s", [{"turn_id": "t", "first_said": row.quote, "answer": "改口了"}]) == []
