"""只按实际已提供、已应用的帮助提问。"""
import pytest

from proofpilot.core.config import get_settings
from proofpilot.domain.reporting.interview_notes import current_feedback, oral_observations, SKILL_LABELS
from proofpilot.domain.workbench import return_question
from proofpilot.domain.workbench_proposals import _validate_proposal


@pytest.mark.parametrize("help_counts,expected", [
    ((1, 0, 0), "文字建议"), ((0, 1, 0), "未采纳"), ((1, 1, 1), "采纳的"),
])
def test_return_matches_exposure(help_counts, expected):
    advice, offered, accepted = help_counts
    data = dict(execution="completed", total_count=3, passed_count=3, tests=[], passed=True, ai_assisted=True,
                provided_advice=advice, provided_proposals=offered, applied_proposals=accepted)
    question = return_question(data, "vibe")
    assert expected in question
    assert accepted or "助手改动" not in question


def test_invalid_advice_explains_what_was_missing():
    assert "文字建议" in _validate_proposal({}, "", None, intent="advice")["message"]


@pytest.mark.parametrize("value", ["5.0", "-1", "abc"])
def test_quota_config_identifies_invalid_setting(monkeypatch, value):
    monkeypatch.setenv("PROOFPILOT_VIBE_PROMPT_LIMIT", value)
    with pytest.raises(ValueError, match="PROOFPILOT_VIBE_PROMPT_LIMIT"):
        get_settings()


def test_duplicate_feedback_is_not_two_observations():
    turn = dict(session_id="s", turn_id="t", answer="验证请求号", stage_id="technical")
    item = dict(turn_id="t", quote="验证请求号", offset=0, grade="clear", skill=next(iter(SKILL_LABELS)))
    feedback = current_feedback({"session_id": "s", "turns": [item, dict(item)]}, [turn])
    assert len(feedback["turns"]) == len(oral_observations(feedback)) == 1
