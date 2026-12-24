"""口头说法对到代码写法，只在同一个项目里挑片段。"""

from proofpilot.domain.code_words import best, ranked, runner_up, written
from proofpilot.domain.interview_catalog import CodeRef


def ref(path, excerpt):
    return CodeRef(path, 1, excerpt, "c" * 40, "repository")


RETRY = ref("jobs/retry.py", "def retry_after(attempt):\n    return min(60, 2 ** attempt)")
EXPIRE = ref("auth/token.py", "def is_expired(issued_at):\n    return now() - issued_at > MAX_AGE")
HEADER = ref("files/reader.py", "class HeaderChanged(ValueError):\n    pass")


def test_spoken_chinese_finds_the_matching_piece():
    pieces = [EXPIRE, HEADER, RETRY]
    assert best(pieces, ["失败以后隔多久重试？", "越来越长。"]) is RETRY
    assert best(pieces, ["令牌过期怎么判断？", "拿现在的时间减。"]) is EXPIRE
    assert best(pieces, ["表头变了怎么办？", "直接报错。"]) is HEADER
    assert {"header", "changed"} <= written("HeaderChanged") and {"is", "expired"} <= written("is_expired")


def test_a_second_piece_is_offered_only_when_unsure():
    pieces = [EXPIRE, RETRY]
    assert runner_up(pieces, ["失败以后隔多久重试？", "上限一分钟。"], RETRY) is None
    # 一个词都对不上，说明拿不准，把另一段也给出来。
    assert ranked(pieces, ["这里你怎么想的？", "凭经验。"]) == [] and best(pieces, ["这里你怎么想的？"]) is None
    assert runner_up(pieces, ["这里你怎么想的？"], EXPIRE) is RETRY
