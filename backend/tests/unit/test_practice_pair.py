"""两次回答的焦点需要能在各自的原答中直接定位。"""

import json

import pytest
from fastapi import HTTPException

from proofpilot.domain import interview_dialogue, practice_comparison


def pair():
    return [
        practice_comparison.answer_evidence(
            "before", {"question": "你的职责？", "answer": "我们做了导出。我只验证过取消。"}
        ),
        practice_comparison.answer_evidence(
            "after", {"question": "你如何核对文件？", "answer": "我补了重放。\n队友改了接口。"}
        ),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("angle", ["parallel", "guided", "different"])
async def test_compare_uses_only_actual_spans(monkeypatch, angle):
    async def fake(*args, **kwargs):
        return dict(
            opportunity=angle,
            before_ref="上次第2段",
            after_ref="这次第1段",
            observation="这次说明了重放步骤。",
            next_question="怎么重放？",
            model="test",
            usage={},
            prompt_version="test",
            evidence_ids=["before", "after"],
            retrieval_used_ids=["before", "after"],
        )

    monkeypatch.setattr(interview_dialogue, "_generate", fake)
    value = await interview_dialogue.compare_practice("m", "verification", pair())
    assert value["before_quote"] == "我只验证过取消。"
    assert value["after_quote"] == "我补了重放。"
    assert value["comparable"] is (angle == "parallel")
    assert value["opportunity"] == angle


@pytest.mark.asyncio
@pytest.mark.parametrize("old,new", [("这次第1段", "上次第1段"), ("上次第999段", "这次第1段"), ("上次第1段", "这次第0段")])
async def test_mismatched_anchor_rejected(monkeypatch, old, new):
    async def fake(*args, **kwargs):
        return dict(
            opportunity="parallel",
            before_ref=old,
            after_ref=new,
            observation="不应显示这个。",
            next_question="怎么说？",
            model="test",
            usage={},
            prompt_version="test",
            evidence_ids=["before", "after"],
            retrieval_used_ids=["before", "after"],
        )

    monkeypatch.setattr(interview_dialogue, "_generate", fake)
    with pytest.raises(HTTPException) as error:
        await interview_dialogue.compare_practice("m", "ownership", pair())
    assert error.value.status_code == 502


def test_quotes_preserve_qualifiers_and_long_answer_budget():
    for answer in ["没做过。只听说过。", "预估1.2秒？\n那不是我测的。", "短句。" * 875]:
        ev = practice_comparison.answer_evidence("before", dict(question="谁做的？", answer=answer))
        assert len(ev["excerpt"]) <= 3000
        spans = json.loads(ev["excerpt"])["answer"]
        assert all(answer.find(quote) >= 0 for quote in spans.values())
        assert "".join(spans.values()).replace("\n", "") == answer.replace("\n", "")


@pytest.mark.parametrize("lens", ["ownership", "verification", "failure", "transfer", "tradeoff"])
def test_known_prompt_support_is_from_questions_not_answers(lens):
    from proofpilot.domain import coach

    def answers(question):
        return [
            practice_comparison.answer_evidence("before", {"question": question, "answer": "新版里我先说验证。"}),
            practice_comparison.answer_evidence("after", {"question": coach.QUESTIONS[lens], "answer": "未参与。"}),
        ]

    broad = practice_comparison.opportunities(lens, answers(coach.PROJECT_CHOICE))
    assert ("parallel" in broad) == (lens == "tradeoff")
    assert practice_comparison.opportunities(lens, answers(coach.QUESTIONS[lens])) == ("parallel",)


def test_source_probe_and_personal_story_have_different_task_conditions():
    old, new = pair()
    task = dict(question="你的职责？", answer="模拟丢包。", stage_id="project", probe_id="frozen-v1")
    frozen = practice_comparison.answer_evidence("before", task)
    assert practice_comparison.opportunities("ownership", [frozen, new]) == ("different",)
    assert practice_comparison.opportunities("ownership", [old, new]) != ("different",)


def test_correct_segment_selected_after_whitespace_and_an_earlier_negation():
    text = "🌙上一版并非我写接口。  \r\n我写接口。"
    ev = practice_comparison.answer_evidence("before", dict(question="分工？", answer=text))
    spans = json.loads(ev["excerpt"])["answer"]
    assert len(spans) == 2 and "".join(spans.values()) == text
    result = practice_comparison.anchor_quotes([ev], {"before_ref": "上次第2段"})
    assert result["before_quote"] == "我写接口。"
    assert result["before_offset"] == text.rindex("我写接口。")
