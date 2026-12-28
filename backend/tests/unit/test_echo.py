"""每件事丢在哪一步、前后有没有变化，都由代码判定。"""

from proofpilot.domain import echo

LINES = [{"id": 0, "who": "them", "text": "你负责哪部分，规划是谁做的？"}, {"id": 1, "who": "me", "text": "写作部分是我做的，规划是队友做的，成本降到四毛。"}]
POINT = [{"id": "p1", "text": "规划是队友做的"}]


def test_sample_points_match_what_the_speaker_actually_said():
    expected = {
        "agent": ["partly", "full", "no"],
        "rag": ["full", "no", "no"],
        "lora": ["full", "no", "no"],
    }
    for sample in echo.samples():
        record = sample["recorded"]
        rows = echo.picture(record)["rows"]
        assert sample["points"] == [row["text"] for row in rows] == [q["truth"] for q in record["log"]["questions"]]
        assert [row["said"] for row in rows] == expected[sample["name"]]
        for row, check in zip(rows, record["log"]["check"], strict=True):
            assert check["id"] == row["id"]
            if row["said"] == "no":
                assert row["stage"] == "unsaid" and not row["spans"] and not check["quote"]
            else:
                assert row["spans"] and check["quote"] in sample["text"]


def log(said="full", quote="规划是队友做的", choices=("A", "A", "A"), states=("full", "full", "full"), basis="规划是队友做的"):
    who = list(echo.LISTENERS)
    return {
        "check": [{"id": "p1", "said": said, "quote": quote}], "key": {w: {"p1": {"A": "truth", "B": "wrong0", "C": "wrong1"}} for w in who},
        "notes": {w: {"lines": [{"say": "TA说规划是队友做的", "quote": ""}], "puzzled": ""} for w in who},
        "heard": {w: [{"id": "p1", "choice": c, "quote": basis}] for w, c in zip(who, choices, strict=True)},
        "carried": {w: [{"id": "p1", "quote": "" if s == "no" else "规划是队友做的", "carried": s, "lost": "没说谁做的"}] for w, s in zip(who, states, strict=True)},
    }


def stage(disputes=(), **given):
    return echo.judge(LINES, POINT, log(**given), disputes)[0]


def test_each_step_has_its_own_verdict():
    assert stage()["stage"] == "landed"
    assert stage(states=("full", "partly", "no"))["stage"] == "thinned"
    assert stage(states=("no", "no", "no"))["stage"] == "dropped"
    assert stage(choices=("A", "none", "none"), states=("no", "no", "no"))["stage"] == "unclear"
    assert stage(said="no", quote="", choices=("none",) * 3, states=("no",) * 3)["stage"] == "unsaid"


def test_quotes_that_cannot_be_found_do_not_count():
    row = stage(quote="我一个人做了规划", basis="这句没人说过啊", states=("full", "no", "no"))
    assert row["said"] is None and set(row["heard"].values()) == {"void"} and row["stage"] == "unclear"
    # 面试官的话不能当成本人说过
    assert stage(quote="规划是谁做的")["said"] is None


def test_opposite_meaning_needs_two_signals_and_can_be_disputed():
    assert stage(states=("reversed", "full", "full"))["stage"] == "landed"
    assert stage(choices=("B", "A", "A"), states=("reversed", "no", "no"))["stage"] == "reversed"
    assert stage(states=("reversed", "reversed", "no"))["stage"] == "reversed"
    marks = [{"point": "p1", "listener": w} for w in ("lead", "hr")]
    assert stage(marks, states=("reversed", "reversed", "full"))["stage"] != "reversed"


def test_one_listener_more_or_less_is_not_a_change():
    two, three, none = stage(states=("full", "full", "no")), stage(), stage(choices=("none",) * 3, states=("no",) * 3)
    assert echo.compare(two, three) == "same" and echo.compare(three, two) == "same"
    assert echo.compare(none, three) == "better" and echo.compare(three, none) == "worse"
    assert echo.compare(None, three) == "same"


def test_pasted_talk_is_split_by_speaker():
    rows = echo.split_lines("面试官：做了什么？\n候选人：做了重排。\n还测了两百条。\n\nQ: 结果呢\nA：好了很多")
    assert [r["who"] for r in rows] == ["them", "me", "me", "them", "me"]
    assert echo.split_lines("直接讲一段")[0]["who"] == "me"


def test_unknown_events_do_not_enter_the_record():
    assert echo.fold({}, {"event": "note", "listener": "boss", "lines": []}) == {}
    assert echo.fold({"a": 1}, {"event": "???"}) == {"a": 1}
    assert echo.fold({}, {"event": "lost", "step": "quiz", "why": "TimeoutError"}) == {"lost": ["quiz"]}


def test_overstatement_is_shown_only_when_it_points_at_a_sentence():
    row = {"lines": LINES, "log": {**log(), "added": {"lead": [
        {"say": "规划是队友做的", "claim": "甲", "quote": "规划是队友做的"}, {"say": "TA主导了整个平台", "claim": "乙", "quote": ""}]}}}
    first = echo._notes(row)[0]
    assert [o["claim"] for o in first["over"]] == ["甲"] and first["over"][0]["at"] == [0]
