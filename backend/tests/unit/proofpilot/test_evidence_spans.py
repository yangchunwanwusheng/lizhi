"""证据片段范围必须对应实际返回的文本。"""

from proofpilot.domain.evidence import EXCERPT_LIMIT, _excerpt


def test_character_limit_does_not_claim_unreturned_lines():
    """长行截断后不能仍宣称后面的十几行已经进入证据。"""
    result = _excerpt(["x" * (EXCERPT_LIMIT + 100), "not included"], 0, "sample.py")
    assert result is not None
    start, end, content = result
    assert start == end == 1
    assert len(content) == EXCERPT_LIMIT


def test_empty_file_does_not_create_an_evidence_span():
    """空 README 没有可引用的原文。"""
    assert _excerpt([], None, "README.md") is None


def test_excerpt_preserves_real_line_offset():
    """命中前的上下文与行号来自同一范围。"""
    result = _excerpt([str(index) for index in range(30)], 10, "sample.py")
    assert result is not None
    start, end, content = result
    assert start == 8
    assert end == 25
    assert content.splitlines() == [str(index) for index in range(7, 25)]
