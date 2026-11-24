"""面试会话状态与已处理问题判定的纯逻辑回归，不依赖数据库。"""

from proofpilot.domain.contracts import interview_state, resolved_question_ids
from proofpilot.domain.projections import validate_record_links


def row(row_id, kind, **data):
    return {"id": row_id, "kind": kind, "data": data}


def test_skip_ends_waiting_with_a_distinct_state():
    """跳过必须结束等待状态，且不能伪装成已回答。"""
    records = [
        row("q1", "question", question="讲讲缓存", mode="training"),
        row("s1", "skip", question_id="q1", mode="training", outcome="skipped"),
    ]
    assert resolved_question_ids(records) == {"q1"}
    assert interview_state(records) == "skipped"


def test_unanswered_question_still_awaits():
    records = [row("q1", "question", question="讲讲缓存")]
    assert resolved_question_ids(records) == set()
    assert interview_state(records) == "awaiting_answer"


def test_answer_and_review_states_are_unchanged():
    records = [
        row("q1", "question", question="讲讲缓存"),
        row("a1", "answer", question_id="q1", text="用 LRU 缓存"),
    ]
    assert interview_state(records) == "answered"
    assert interview_state(records + [row("v1", "assessment", target_id="a1")]) == "reviewed"


def test_no_question_is_idle():
    assert interview_state([]) == "idle"
    assert interview_state([row("s1", "skip", question_id="q1")]) == "idle"


def test_skip_on_older_question_does_not_hide_new_waiting_question():
    records = [
        row("q1", "question", question="讲讲缓存"),
        row("s1", "skip", question_id="q1"),
        row("q2", "question", question="讲讲索引"),
    ]
    assert resolved_question_ids(records) == {"q1"}
    assert interview_state(records) == "awaiting_answer"


def test_dirty_records_without_question_id_are_not_resolved():
    """缺 question_id 的脏 answer/skip 不能把任何问题标记为已处理。"""
    records = [
        row("q1", "question", question="讲讲缓存"),
        row("s1", "skip", outcome="skipped"),
        row("a1", "answer", text="用 LRU 缓存"),
    ]
    assert resolved_question_ids(records) == set()
    assert None not in resolved_question_ids(records)
    assert interview_state(records) == "awaiting_answer"


def test_only_answer_and_skip_are_resolving_kinds():
    """负向对照：其余记录类型不会让问题被误判为已处理。"""
    records = [
        row("q1", "question", question="讲讲缓存"),
        row("h1", "hint", question_id="q1"),
        row("v1", "assessment", question_id="q1"),
        row("t1", "attempt", question_id="q1"),
    ]
    assert resolved_question_ids(records) == set()
    assert interview_state(records) == "awaiting_answer"


def test_record_integrity_reports_dangling_skip_reference():
    """脏 skip 与脏 answer 一样要进入引用闭合报告，不能被静默忽略。"""
    question = row("q1", "question", question="讲讲缓存")
    valid = [question, row("s1", "skip", question_id="q1")]
    assert validate_record_links(valid) == []

    dirty = [question, row("s2", "skip", question_id="missing")]
    assert any("跳过 s2 未指向本任务的问题" in problem for problem in validate_record_links(dirty))
