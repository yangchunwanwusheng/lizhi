"""说好复盘再对的那几句，复盘时一定有回话：两次判断一致才下结论，没对成可以再对。模型是替身。"""

import json
from types import SimpleNamespace

import httpx
import pytest

from proofpilot.domain import guide, interview_probes
from proofpilot.domain.reporting import owed
from proofpilot.domain.reporting.interview_notes import current_feedback, review_turns
from proofpilot.domain.reporting.session_export import session_markdown

PROMISE = guide.UNSURE["check"][0] + "换作是你，会怎么确认这句对不对？"
PLAN = {"session_id": "s", "stages": [{"id": "resume", "title": "简历", "host": "面试官"}]}
SAID = "超时以后先查单号，查到就不再扣款。我这样理解对吗？"


def turn(n, answer, followup="", **more):
    return {"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": f"第{n}问，支付超时了怎么办？", "answer": answer,
            "followup_question": followup or "那重试几次？", "next_action": "clarify", "decision": {"intent": "ask"}, **more}


def judges(monkeypatch, glance, careful):
    """两次判断各给什么。记下每次看到的材料。"""
    seen = []

    async def judge(rules, facts, answer, *, short=False, careful=False):
        seen.append({"rules": rules, "facts": facts, "answer": answer, "careful": careful})
        return pair[careful]

    pair = {False: glance, True: careful}
    monkeypatch.setattr(interview_probes, "judge", judge)
    return seen


def view(verdict, because=""):
    return {"verdict": verdict, "quote": "查到就不再扣款", "because": because}


def test_only_the_sentences_he_was_promised_an_answer_on():
    turns = [turn(1, "先查日志。"), turn(2, SAID, PROMISE), turn(3, "我负责退款。", "好，接着说。")]
    assert [(t["turn_id"], said) for t, said in owed.asked(turns)] == [("t2", SAID)]


def test_a_bare_is_that_right_points_at_what_he_said_before():
    asked = turn(2, "", PROMISE, control=True, control_text="我这样理解对吗？")
    assert owed.asked([turn(1, "超时以后先查单号。"), asked])[0][1] == "超时以后先查单号。"


@pytest.mark.parametrize("gone", [{"retracted": True}, {}])
def test_what_he_took_back_is_not_answered(gone):
    turns = [turn(1, SAID, PROMISE, **gone)] + ([] if gone else [turn(2, "更正一下，先查对账单。", correction_of="t1")])
    assert owed.asked(turns) == []


def test_what_was_run_later_is_left_to_the_run():
    turns = [turn(1, SAID, PROMISE)]
    assert owed.asked(turns, [{"turn_id": "t1", "kind": "holds", "quote": SAID}]) == []
    assert owed.asked(turns, [{"turn_id": "t1", "kind": "unsure", "quote": SAID}])


@pytest.mark.parametrize(("glance", "careful", "verdict", "text"), [
    (view("right"), view("right"), "right", "单独对了两遍，都认为站得住。"),
    (view("right"), view("short", "没说查不到时怎么办"), "right", "单独对了两遍，说的没有错，题目问到的还差一处：没说查不到时怎么办。"),
    (view("wrong", "查询和扣款之间仍可能重复"), view("wrong", "查完到扣款之间还会有另一次请求"), "wrong", "单独对了两遍，都认为不成立：查完到扣款之间还会有另一次请求。"),
    (view("right"), view("unclear", "看查询和扣款是不是在同一个事务里"), "unclear", "还是没法一口说准。这要看条件：查询和扣款是不是在同一个事务里。"),
    (view("right"), view("wrong", "查完到扣款之间还会有另一次请求"), "unclear", "对了两遍还是定不了。先别当成已经确认的，真跑一遍或者查官方文档最稳。"),
])
async def test_two_looks_must_agree_before_he_is_told_yes_or_no(monkeypatch, glance, careful, verdict, text):
    seen = judges(monkeypatch, glance, careful)
    (row,) = await owed.look(PLAN, [turn(1, SAID, PROMISE)])
    assert (row["turn_id"], row["said"], row["verdict"], row["text"]) == ("t1", SAID, verdict, text)
    assert [one["careful"] for one in seen] == [False, True] and all(one["answer"] == SAID and "支付超时了怎么办" in one["facts"] for one in seen)


@pytest.mark.parametrize(("said", "part"), [
    ("我先讲背景。这个数值是我试出来的。我随便选了个10秒，不让用户等太久。我这样理解对吗？就是主要看网络情况来定的？", "我随便选了个10秒，不让用户等太久。我这样理解对吗？就是主要看网络情况来定的？"),
    ("我先讲背景。超时以后先查单号，查到就不再扣款，这样行吗？后面我再补充一句。", "我先讲背景。超时以后先查单号，查到就不再扣款，这样行吗？后面我再补充一句。"),
    ("超时以后先查单号。", "超时以后先查单号。"),
])
async def test_he_sees_the_sentence_he_asked_about_and_the_judge_sees_it_all(monkeypatch, said, part):
    seen = judges(monkeypatch, view("right"), view("right"))
    (row,) = await owed.look(PLAN, [turn(1, said, PROMISE)])
    assert row["said"] == part and {one["answer"] for one in seen} == {said}


async def test_one_missing_look_is_no_answer_and_can_be_done_again(monkeypatch):
    judges(monkeypatch, view("right"), None)
    turns = [turn(1, SAID, PROMISE), turn(2, SAID, PROMISE)]
    first = await owed.look(PLAN, turns, before=[{"turn_id": "t1", "said": SAID, "verdict": "right", "text": "对过了。"}])
    assert [(row["verdict"], row["text"]) for row in first] == [("right", "对过了。"), ("", "这次没对成。")]
    seen = judges(monkeypatch, view("right"), view("right"))
    again = await owed.look(PLAN, turns, before=first)
    assert [row["verdict"] for row in again] == ["right", "right"] and len(seen) == 2


async def test_a_long_piece_of_code_still_fits_one_judgement(monkeypatch):
    """判断接口一次最多收四千字，题面代码再长也要送得进去。"""
    sent = []

    def answer(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=view("right"))

    client = httpx.AsyncClient
    monkeypatch.setattr(interview_probes.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(interview_probes, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True, jiuwen_url="http://flow", jiuwen_service_token="t"))
    found = await interview_probes.judge("只判断。", "代码：" + "x" * 6000, SAID, short=True, careful=True)
    assert found["verdict"] == "right" and len(sent[0]["facts"]) == 4000 and sent[0]["short"] and sent[0]["careful"]


def test_the_answer_goes_with_the_sentence(monkeypatch):
    row = {"turn_id": "t1", "said": SAID, "verdict": "right", "text": "单独对了两遍，都认为站得住。"}
    turns = review_turns([turn(1, SAID, PROMISE)])
    data = {"session_id": "s", "version": "feedback-v3", "turns": [], "points": [], "failures": [], "owed": [row]}
    shown = current_feedback(data, turns)
    assert shown["owed"] == [row]
    assert current_feedback(data, review_turns([turn(1, SAID, PROMISE, retracted=True)]))["owed"] == []
    text = session_markdown(profile={}, turns=turns, feedback=shown, review=[], corrections=[], retry_notes={}, online=True, waiting=None)
    assert "## 说好复盘再对的" in text and "单独对了两遍，都认为站得住。这是模型的判断，没有真跑过。" in text
