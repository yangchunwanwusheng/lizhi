"""引文必须能在原话里定位。拼接两处可以，改写和编造不行。"""

from proofpilot.domain.quotes import locate

LINES = [("a", "平均翻一条要八分钟。我把关键词检索和向量检索都做了。"), ("b", "同样的故障，查一条大概一分钟。")]


def text_of(spans):
    lines = dict(LINES)
    return [lines[s["line"]][s["start"]: s["end"]] for s in spans]


def test_punctuation_and_case_do_not_matter():
    assert text_of(locate("平均翻一条要八分钟,我把关键词检索", LINES)) == ["平均翻一条要八分钟。我把关键词检索"]
    assert locate("我用REDIS缓存", [("x", "后来我用 Redis 缓存了结果")])


def test_two_places_joined_by_dots_are_both_located():
    assert text_of(locate("平均翻一条要八分钟……查一条大概一分钟", LINES)) == ["平均翻一条要八分钟", "查一条大概一分钟"]
    assert {s["line"] for s in locate("平均翻一条要八分钟...查一条大概一分钟", LINES)} == {"a", "b"}


def test_made_up_or_mostly_rewritten_quotes_are_refused():
    assert locate("从八分钟降到一分钟，提速八倍", LINES) == []
    assert locate("我把关键词检索……准确率提升到百分之九十五以上", LINES) == []
    assert locate("都做", LINES) == []
    assert locate("", LINES) == []
