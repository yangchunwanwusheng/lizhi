"""同一句实测结论，在当面答复、案卷和讲评中都不能仅凭润色变成肯定。"""

from types import SimpleNamespace as Row

import pytest

from proofpilot.domain import casefile, live_check
from proofpilot.domain.reporting import grounds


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
    if expected == "holds":
        assert items["t"][0]["kind"] == "holds"
    else:
        assert items == {}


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
