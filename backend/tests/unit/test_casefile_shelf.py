"""一问可以给的材料清单：状态和归属先筛完，装不装得下不归这里管。"""

from types import SimpleNamespace

from proofpilot.domain.casefile import Case, Item, code_id


def item(key, text, kind="past", **more):
    return Item(key, kind, key, text, say=text, **more)


CODE = SimpleNamespace(path="jobs/retry.py", excerpt="def retry(): ...", locator="x")
ITEMS = (
    item("past:a", "问：上限多少？ 他答：七次。", project_id="p1", at="2026-12-01T08:00:00Z"), item("past:b", "停用的一答", state="muted"),
    item("past:c", "更正前的一答", state="corrected"), item("past:d", "别的项目的一答", project_id="p2"), item("past:e", "不带项目的一答"),
    item(code_id("p1", CODE), "def retry(): ...", "code", project_id="p1"), item("note:1", "请多问设计。", "profile"),
    Item("job:jd", "job", "招聘信息", "会写后端。懂重试。"),
)


def shelf(evidence=("job", "cv", "reply"), locators=None, **target):
    who = SimpleNamespace(**{"project_id": "p1", "name": "订单台", "corrected": False, "code": (CODE,), **target})
    return Case(ITEMS).shelf(who, [{"id": key} for key in evidence], locators or {})


def texts(found):
    return [row["text"] for row in found.rows]


def test_only_what_is_usable_and_belongs_here_is_offered():
    found = shelf()
    assert texts(found) == ["问：上限多少？ 他答：七次。", "不带项目的一答", "def retry(): ...", "请多问设计。", "会写后端。", "懂重试。"]
    assert [row["id"] for row in found.rows if row.get("must")] == ["note:1"] and found.rows[0]["label"] == "往期 2026-12-01"
    assert [e["id"] for e in found.evidence()] == ["code_more", "case"]
    # 分工刚更正过，旧场次里关于这个项目的说法不再给，不带项目的照给。
    assert "不带项目的一答" in texts(shelf(corrected=True)) and "问：上限多少？ 他答：七次。" not in texts(shelf(corrected=True))


def test_code_is_not_given_twice_and_not_when_the_model_is_the_one_asking_for_it():
    assert "def retry(): ..." not in texts(shelf(locators={"code": "x"}))
    assert "def retry(): ..." not in texts(shelf(evidence=("job", "cv", "reply", "code_alt1")))


def test_what_was_given_is_filled_back_without_the_interviewers_own_words():
    found = shelf()
    evidence = [{"id": "job", "excerpt": '{"岗位":"后端","JD":"会写后端。懂重试。"}'}, *found.evidence()]
    found.unfold(evidence, {"rows": ["past:a", "job:jd#1"]})
    read = {e["id"]: e["excerpt"] for e in evidence}
    assert read["case"] == "七次。" and read["job"] == '{"岗位":"后端"}\n懂重试。'


POSTING = (
    Item("job:role", "job", "应聘岗位", "后端开发实习生"),
    Item("job:jd", "job", "招聘信息", "负责交易消息队列。会写后端。"),
    Item("job:context", "job", "公司背景", "公司为零售商提供运营服务。"),
)


def cited(items, line="", basis="", rows=("job:jd#0", "job:context#0")):
    who = SimpleNamespace(project_id="p1", name="订单台", corrected=False, code=())
    found = Case(items).shelf(who, [{"id": key} for key in ("job", "cv", "reply")], {})
    told = found.receipt({"given": ["job"], "rows": list(rows)}, [{"id": "job"}], {}, ["job"], basis, line)
    return [row["id"] for row in told["case_refs"]]


def test_the_part_of_the_posting_that_was_used_is_the_one_shown():
    """引的是招聘信息，本子上就写招聘信息，不看两份材料谁排在后面。"""
    for items in (POSTING, POSTING[::-1]):
        for rows in (("job:jd#0", "job:context#0"), ("job:context#0", "job:jd#0")):
            assert cited(items, basis="负责交易消息队列", rows=rows) == ["job:jd"]
            assert cited(items, "岗位要管交易消息队列，积压的时候你先看什么？", rows=rows) == ["job:jd"]
            assert cited(items, "给零售商提供运营服务，你会先看哪个指标？", rows=rows) == ["job:context"]
            # 认不出引的是哪一份，算招聘信息，不挂到公司背景上。
            assert cited(items, "缓存丢了怎么办？", "先查缓存", rows) == ["job:jd"]
    assert cited(POSTING, "你先查什么？", rows=("job:context#0",)) == ["job:context"]
    assert cited(POSTING, "你先查什么？", rows=()) == ["job:role"]
    assert cited(POSTING, "你先查什么？", "后端开发实习生") == ["job:role"]
