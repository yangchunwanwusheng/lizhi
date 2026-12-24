"""对质的记账：结论只由真实记录和看过记录的人的表态得出，谁都不能空口说一句话错了。"""

import asyncio
import json

import pytest

from mindiff import Bench, build_bench, witness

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


@pytest.fixture(scope="module")
def pay():
    return asyncio.run(build_bench(PAY, "pay"))


def scenario(bench, **wanted):
    """按布置找情形，例如 raises="ConnectionError"。"""
    for i, row in enumerate(bench.scenarios):
        spec = row["knobs"].get("!bank.charge")
        if (spec or {}).get("raise") == wanted.get("raises") and "@before" not in row["knobs"] and "@repeat" not in row["knobs"] and not any("db.find" in k for k in row["knobs"]):
            return i
    raise AssertionError("没有这种情形")


def case(name, at, variant=""):
    return {"id": name, "scenario": at, "variant": variant}


def votes(**said):
    """星号表示仔细重看过的那一票。"""
    return {name: [{"by": "careful" if label.endswith("*") else f"{n}", "label": label.rstrip("*")} for n, label in enumerate(labels.split())] for name, labels in said.items()}


def test_records_show_every_way_the_code_can_go(pay):
    ends = {pay.outcomes[pay.scenarios[i]["base"]]["v"] for i in witness.landscape(pay)}
    assert {"KeyError", "ConnectionError", "True"} <= ends
    assert len(witness.landscape(pay, 3)) == 3


def test_a_record_is_worked_out_from_the_run_and_survives_storage(pay):
    at = scenario(pay, raises="ConnectionError")
    text = witness.told(pay, at)
    assert "`bank.charge`抛出`ConnectionError`" in text and "db.mark(" in text.split(" → ")[1]
    again = Bench(**json.loads(json.dumps(pay.dump(), ensure_ascii=False)))
    assert witness.told(again, at) == text
    with pytest.raises((KeyError, IndexError)):
        witness.told(pay, at, "nobody-9")


def test_two_different_calls_do_not_read_like_a_retry(pay):
    """写成“调用A，再调用B”时，看记录的人会当成B又调用了一次，于是以为真的重试过。"""
    text = witness.told(pay, scenario(pay, raises="TimeoutError")).split(" → ")[1]
    assert text.count("调用`") == 2 and "再" not in text, text


def test_the_lineup_only_holds_versions_that_act_differently(pay):
    at = scenario(pay, raises="ConnectionError")
    found = witness.lineup(pay, at)
    texts = [witness.told(pay, at, v) for v in found]
    assert found and witness.told(pay, at) not in texts and len(set(texts)) == len(texts)
    assert not any(word in text for text in texts for word in ("改", "版本"))  # 摆在一起看的人不知道哪条是改过的


@pytest.mark.parametrize(("view", "said", "kind"), [
    ({"verdict": "right"}, {"r1": "fits fits", "m1": "breaks breaks"}, "holds"),
    ({"verdict": "wrong", "cases": ["r1"]}, {"r1": "breaks breaks"}, "fails"),
    ({"verdict": "half", "cases": ["r2"]}, {"r1": "fits fits", "r2": "breaks breaks"}, "partial"),
    ({"verdict": "wrong", "cases": ["r1"]}, {"r1": "breaks silent"}, "ask"),
    ({"verdict": "wrong", "cases": ["r1"]}, {"r1": "breaks fits*"}, "unclear"),
    ({"verdict": "wrong", "cases": ["r1"]}, {"r1": "fits breaks*"}, "fails"),
    ({"verdict": "half", "cases": ["r2"]}, {"r1": "silent silent", "r2": "breaks breaks"}, "fails"),
    ({"verdict": "wrong", "cases": ["r1"]}, {"r1": "silent silent"}, "ask"),
    ({"verdict": "doubt", "cases": ["r2"]}, {"r1": "fits fits", "r2": "breaks breaks"}, "ask"),
    ({"verdict": "wrong", "cases": ["r1"]}, {"r1": "fits fits"}, "unclear"),
    ({"verdict": "wrong", "cases": []}, {"r1": "breaks breaks"}, "unclear"),
    ({"verdict": "wrong", "cases": ["m1"]}, {"m1": "breaks breaks"}, "unclear"),
    ({"verdict": "right"}, {"r1": "silent silent"}, "unclear"),
    ({"verdict": "right"}, {"r1": "breaks breaks", "r2": "silent silent"}, "unclear"),
], ids=["站得住", "说错了", "说大了", "一票对一票先不判错", "仔细重看说对得上就不判错", "仔细重看说对不上才判错", "没有对得上的就是说错", "没说到就问本人", "看了记录才起疑也问本人", "大家都说对得上就不判错", "说不出凭哪条就不判错", "改动版的记录不能用来判错", "没说到点子上", "只有不看代码的人说错也不判"])
def test_nobody_is_told_wrong_without_a_record_and_a_witness(view, said, kind):
    records = [case("r1", 0), case("r2", 1), case("m1", 0, "drop-1")]
    assert witness.decide(records, votes(**said), {"cases": [], "because": "", **view})["kind"] == kind


def test_the_speaker_is_asked_about_what_someone_already_doubts():
    """有人觉得对不上的先拿去问本人，大家都说原话没讲到的往后放。同样有人觉得对不上时，先问后安排的。"""
    records, view = [case("r1", 0), case("r2", 1), case("r3", 2)], {"verdict": "wrong", "cases": ["r1", "r2", "r3"], "because": ""}
    assert witness.decide(records, votes(r1="breaks silent", r2="silent silent", r3="silent"), view)["about"] == ["r1", "r3", "r2"]
    assert witness.decide(records, votes(r1="breaks silent", r2="silent silent", r3="breaks fits"), view)["about"][0] == "r3"


def test_a_careful_second_look_replaces_the_first():
    first = [{"by": "reviewer", "label": "breaks"}, {"by": "lineup", "label": "fits"}]
    assert not witness.breaks(first) and not witness.fits(first)
    again = witness.cast(first, {"by": "careful", "label": "fits"})
    assert [v["by"] for v in again] == ["lineup", "careful"] and witness.fits(again)
    assert witness.breaks(witness.cast(first, {"by": "careful", "label": "breaks"}))
    assert witness.breaks([*again, {"by": "me", "label": "breaks"}])  # 原话是什么意思，本人说了算


def test_firm_means_a_broken_version_would_be_noticed():
    records = [case("r1", 0), case("m1", 0, "drop-1"), case("m2", 1, "drop-1")]
    view = {"verdict": "right", "cases": []}
    assert witness.decide(records, votes(r1="fits fits", m1="breaks"), view)["firm"]
    assert not witness.decide(records, votes(r1="fits fits", m1="fits fits", m2="breaks breaks"), view)["firm"]  # 别的情形里看出来的不算


def test_the_fix_must_leave_what_already_fits_alone(pay):
    """说的是付款出错就记下来。改成什么错都接住，这句话就对了，付成功的情形不变样。"""
    timeout, down = scenario(pay, raises="TimeoutError"), scenario(pay, raises="ConnectionError")
    makes = [vid for vid in witness.lineup(pay, timeout, 20) if "db.mark(" in witness.told(pay, timeout, vid).split(" → ")[1]]
    assert makes
    records = [case("r1", timeout), case("r2", down), *(case(f"m{n}", timeout, vid) for n, vid in enumerate(makes))]
    said = votes(r1="breaks breaks", r2="fits fits", **{f"m{n}": "fits fits" for n in range(len(makes))})
    fixes = witness.mends(pay, records, said, ["r1"], ["r2"])
    assert fixes and fixes[0]["clean"] and "任何异常都会在这里被接住" in {f["belief"] for f in fixes}
    assert all(pay.scenarios[down]["cells"].get(f["id"], pay.scenarios[down]["base"]) == pay.scenarios[down]["base"] for f in fixes)
