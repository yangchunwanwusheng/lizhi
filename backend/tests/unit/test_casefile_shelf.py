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
