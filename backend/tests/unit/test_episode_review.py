"""整场复盘以已授权的有效原答为唯一输入。"""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from proofpilot.domain.reporting.episode_review import pack_episode
from proofpilot.domain.reporting.interview_notes import evaluate, reviewable_notes, select_answers


def answers(count=53):
    """模拟完整一场面试，保留可见题号和真实记录ID的区别。"""

    return [
        dict(
            session_id="sid",
            turn_id=f"turn-{i}",
            display_position=i,
            question=f"原题{i}？",
            answer=f"回答{i}。" * 20,
            stage_id="project" if i <= 30 else "match",
        )
        for i in range(1, count + 1)
    ]


def feedback(evidence, **changes):
    """模拟已校验的工作流结果。"""

    return {
        "strength": "你交代了原由。",
        "strength_at": "t22",
        "priority": "后半段的分歧和选型是同一件事吗？",
        "priority_at": "t19",
        "related": ["t43", "t44"],
        "next_step": "试着先讲自己的动作。",
        "example": None,
        "retrieval_used_ids": [item["id"] for item in evidence],
        "evidence_ids": [
            item["id"]
            for item in evidence
            if any(ref in item["excerpt"] for ref in ('"t19"', '"t22"', '"t43"', '"t44"'))
        ],
        **changes,
    }


async def test_cross_stage_refs_and_filtered_one_pass():
    rows = answers()
    rows[0]["retracted"] = True
    rows[1]["decision"] = {"intent": "rephrase"}
    rows[2]["next_action"] = "wait"
    rows[3]["session_id"] = "other"
    rows[5]["correction_of"] = "turn-5"
    rows[16]["challenge_receipt"] = {"session_id": "sid", "question": "仅本题的运行结果", "source_excerpt": "私有代码"}
    for row in rows[48:]:
        row["stage_id"] = "questions"
    selected = select_answers(rows, "sid")
    calls = []

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        calls.append(purpose)
        assert 1 < len(evidence) == extra["budget"]["max_tool_calls"] <= 8
        assert evidence[-1]["source_type"] == "workbench_run"
        assert "私有代码" not in str(evidence)
        assert json.loads(evidence[-1]["excerpt"])[0]["for_ref"] == "t17"
        parts = [item for block in evidence[:-1] for item in json.loads(block["excerpt"])]
        assert [item["ref"] for item in parts] == [f"t{i}" for i in range(6, 49)]
        return feedback(evidence, related=["t43", "t43", "t44"])

    note = await evaluate("m", {"session_id": "sid"}, selected, None, generate)
    assert calls == ["episode_review"]
    assert note["strength_turn"] == "turn-22" and note["priority_turn"] == "turn-19"
    assert note["related_turns"] == ["turn-43", "turn-44"] and note["example"] is None
    assert note["coverage"]["complete"] and note["coverage"]["read"] == len(note["reviewed_turns"]) == 43


def test_oversize_answer_preserves_original_text_and_marks_limited_reads():
    rows = answers(10)
    rows[0]["answer"] = '文"\n' * 2400
    original = pack_episode(rows[:1])
    parts = [item for block in original.evidence for item in json.loads(block["excerpt"])]
    assert original.coverage["complete"]
    assert all(len(item["excerpt"]) <= 3000 for item in original.evidence)
    assert "".join(item["a"] for item in parts) == rows[0]["answer"]
    assert set(original.refs.values()) == {"turn-1"} and len(original.refs) > 1
    limited = pack_episode(rows, max_blocks=1)
    assert limited.coverage == {
        "complete": False,
        "total": 10,
        "read": 1,
        "partial_turns": ["turn-1"],
        "omitted_turns": [t["turn_id"] for t in rows[1:]],
    }
    for row in rows:
        row["answer"] = "单" * 2000
    over = pack_episode(rows)
    assert not over.coverage["complete"] and over.coverage["omitted_turns"] == ["turn-9", "turn-10"]
    assert len(over.evidence) == 8


@pytest.mark.parametrize(
    "updates",
    [
        {"strength_at": "b1"},
        {"priority_at": "t54"},
        {"related": ["t54"]},
        {"retrieval_used_ids": ["b1"]},
        {"related": ["t43", "t44"]},
    ],
)
@pytest.mark.parametrize("pair", [("turn-19", "turn-44"), ("turn-44", "turn-19")])
async def test_unread_unknown_or_already_split_sources_rejected(updates, pair):
    async def generate(purpose, mission_id, instruction, evidence, **extra):
        assert '["t19","t44"]' in instruction and "turn-" not in instruction
        return feedback(evidence, **updates)

    with pytest.raises(HTTPException) as failure:
        await evaluate("m", {"session_id": "sid"}, answers(), None, generate, [pair])
    assert failure.value.status_code == 502


async def test_split_does_not_prohibit_an_independent_strength():
    async def generate(purpose, mission_id, instruction, evidence, **extra):
        return feedback(
            evidence,
            strength_at="t44",
            related=["t19", "t43"],
            priority="建议把第44问的学号拿到第19问来说。",
            next_step="你用哪个学号验证的？",
        )

    note = await evaluate("m", {"session_id": "sid"}, answers(), None, generate, [("turn-44", "turn-19")])
    assert note["strength_turn"] == "turn-44" and note["related_turns"] == ["turn-43"]
    assert "学号" not in note["priority"] + note["next_step"]
    assert "第19问" in note["priority"]


async def test_fully_split_answers_have_no_candidates_and_conflicts_are_still_rejected():
    rows = answers(3)
    pairs = [("turn-1", "turn-2"), ("turn-2", "turn-3"), ("turn-1", "turn-3")]

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        assert "只围绕选中的一道题" in instruction
        assert all(row["standalone"] for row in json.loads(evidence[0]["excerpt"]))
        return feedback(evidence, strength_at="t2", priority_at="t1", related=["t2"], evidence_ids=["b1"])

    with pytest.raises(HTTPException) as failure:
        await evaluate("m", {"session_id": "sid"}, rows, None, generate, pairs)
    assert failure.value.status_code == 502


def test_short_session_authorizes_only_distinct_active_answers_without_executions():
    """保留每道原答，但撤掉拆开的边和所有不能跨题的来源。"""
    rows = answers(7)
    rows[2]["probe_id"] = "frozen"
    rows[3]["source_check"] = {"execution": "completed"}
    rows[4]["challenge_receipt"] = {"execution": "completed"}
    rows[5]["correction_of"] = "obsolete"
    batch = pack_episode(rows, excluded_pairs=[("turn-2", "turn-1")])
    assert len(batch.refs) == 7
    assert batch.links == {("turn-1", "turn-7"), ("turn-2", "turn-7")}
    assert "obsolete" not in str(batch.evidence)
    assert "turn-" not in str(batch.evidence)


def test_real_source_turns_can_bridge_nonadjacent_long_answers_but_not_split_pairs():
    """只采纳本场有效的已保存引用，不按文本相似性猜测来源。"""
    rows = answers(44)
    rows[-1]["decision"] = {"source_turn_ids": ["turn-2", "another-session", "turn-9"]}
    batch = pack_episode(rows, excluded_pairs=[("turn-9", "turn-44")])
    assert batch.coverage["complete"] and batch.coverage["read"] == 44
    assert {a for a, b in batch.links if b == "turn-44"} == {"turn-2", "turn-42", "turn-43"}
    assert "another-session" not in str(batch.evidence)
    assert len(batch.links) <= 4 * 44


@pytest.mark.parametrize("retrying", [False, True])
async def test_only_the_selected_review_lens_is_sent_without_private_notes_or_history(retrying):
    plan = {
        "session_id": "sid",
        "review_lens": "ownership",
        "review_note": "不要传我的私人备注",
        "history": ["上一场的作答不能带入本次复盘"],
    }

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        assert "团队分工" in extra["question"]
        payload = str((instruction, evidence, extra))
        assert all(s not in payload for s in ("私人备注", "上一场的作答", "ownership"))
        return {"evidence_ids": ["r1"]} if retrying else feedback(evidence)

    retry = {"question": "原题", "answer": "重答"} if retrying else None
    await evaluate("m", plan, answers(1 if retry else 53), retry, generate)


async def test_cross_answer_advice_checks_connection_without_promoting_a_collaborator_to_lead():
    rows = answers()
    rows[18]["answer"] = "口径是我和运营一起定的。"
    rows[42]["answer"] = "SQL是我写的。"

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        assert "本次复盘重点" not in extra["question"]
        return feedback(evidence, related=["t43"], priority="你应该说你主导了口径。", example=rows[42]["answer"])

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert "一起定的" in note["priority"] and "主导" not in note["priority"]
    assert "第43问" in note["priority"] and "？" in note["priority"]
    assert note["example"] == "SQL是我写的。"


async def test_ground_long_answer_with_the_selected_sentence_and_no_new_assumptions():
    rows = answers()
    quote = "后来我把校验挪到了提交之前。"
    rows[18]["question"] = "你具体负责了导入的哪部分？"
    rows[18]["answer"] += quote
    rows[42]["answer"] = "我试了空表，页面却显示导入成功。"

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        return feedback(
            evidence, related=["t22", "t43"], priority=quote, example=rows[42]["answer"], next_step="你如何解析Excel？"
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert "第19问你说「后来我把校验挪到了提交之前」" in note["priority"]
    assert note["example"] == rows[42]["answer"]
    assert "Excel" not in note["next_step"]
    assert "第43问" in note["next_step"] and rows[18]["question"] in note["next_step"]
    assert rows[42]["answer"] in note["next_step"]


async def test_unchanged_retry_keeps_next_question_and_hides_repetition():
    first = answers(1)
    first[0]["answer"] = "我加了个判断。"
    retry = {"question": "怎样避免重复提交？", "answer": first[0]["answer"]}

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        return {"evidence_ids": ["r1"], "example": retry["answer"], "next_step": "你判断了什么条件？"}

    note = await evaluate("m", {"session_id": "sid"}, first, retry, generate)
    assert note["example"] is None and note["next_step"] == "你判断了什么条件？"


async def test_retry_retains_the_original_single_question_protocol():
    async def generate(purpose, mission_id, instruction, evidence, **extra):
        assert purpose == "session_notes" and len(evidence) == 1
        assert json.loads(evidence[0]["excerpt"])["本人重答"] == "重答内容"
        return {"evidence_ids": ["r1"], "strength": "r1里增加了例子。"}

    retry = {"question": "原题？", "answer": "重答内容", "review_turn_id": "turn-1"}
    note = await evaluate("m", {"session_id": "sid"}, answers(1), retry, generate)
    assert note["reviewed_turns"] == ["turn-1"] and note["strength"] == "第1问里增加了例子。"


@pytest.mark.parametrize(
    ("example", "keep"),
    [
        ("我核过同名新生的学号。", False),  # 单独的亮点已经拆开
        ("我还核过班级。", False),
        ("我负责写接口。", False),  # 否定不能通过截取后半句消失
        ("我把T1和T2的结果对了一遍。", True),
        ("后来我先试了空表。我把T1和T2的结果对了一遍。", True),
        ("我核过名单。我把T1和T2的结果对了一遍。", False),  # 跨题拼接
        ("我核过名单。", False),  # 与整段优先原答相同
    ],
)
async def test_example_uses_intact_sentences_from_one_relevant_answer(example, keep):
    rows = answers()
    rows[18]["answer"] = "我核过名单。"
    rows[42]["answer"] = "不是我负责写接口。后来我先试了空表。我把T1和T2的结果对了一遍。"
    rows[43]["answer"] = "我核过同名新生的学号。"

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        return feedback(evidence, strength_at="t44", related=["t43"], example=example)

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate, [("turn-44", "turn-19")])
    assert note["example"] == (example if keep else None)


@pytest.mark.parametrize("example", ["灰度是我定的。", "上线后减少了30%的问题。", "我核了[订单数]。"])
async def test_retry_does_not_teach_with_superseded_or_invented_claims(example):
    first = answers(1)
    first[0]["answer"] = "灰度是我定的。"
    retry = {"question": "做了什么？", "answer": "说错了，灰度是组长定的。我在测试环境核了订单数。"}

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        return {"evidence_ids": ["r1"], "example": example, "next_step": "核订单数时怎么比对？"}

    note = await evaluate("m", {"session_id": "sid"}, first, retry, generate)
    assert note["example"] is None and note["next_step"] == "核订单数时怎么比对？"


async def test_retry_preserves_correction_at_the_end_of_a_long_answer():
    first = answers(1)
    first[0]["answer"] = "我负责上线。" * 270
    correction = "更正一下，我只核了订单数，没跟上线。"
    retry = {"question": "做了什么？", "answer": "我负责上线。" * 350 + correction}

    async def generate(purpose, mission_id, instruction, evidence, **extra):
        excerpt = evidence[0]["excerpt"]
        assert len(excerpt) <= 3000
        assert json.loads(excerpt)["本人重答"].endswith(correction)
        assert "中间省略" in excerpt
        return {"evidence_ids": ["r1"], "example": correction}

    note = await evaluate("m", {"session_id": "sid"}, first, retry, generate)
    assert note["example"] == correction


def test_cached_feedback_does_not_keep_retracted_replaced_or_foreign_rows():
    rows = answers(5)
    rows[0]["retracted"] = True
    rows[2]["correction_of"] = "turn-2"
    rows[3]["session_id"] = "other"
    rows[4]["decision"] = {"intent": "rephrase"}
    notes = [
        SimpleNamespace(
            kind="session_notes",
            data={"session_id": "sid", "priority_turn": "turn-3", "related_turns": [row["turn_id"]]},
        )
        for row in rows
    ]
    assert list(reviewable_notes(notes, rows, "session_notes")) == [notes[2]]


async def test_earlier_answer_cannot_be_presented_as_new_information_later():
    """上一轮旧口径不能被教练包装成最后更正以后新增的细节。"""
    rows = answers(3)
    rows[0]["answer"] = "我当时以为由运营统一定口径。"
    rows[2]["answer"] = "我得更正一下，是我们一起定的。"

    async def generate(*args, **kwargs):
        return feedback(
            args[3], strength_at="t2", priority_at="t3", related=["t1"], example=rows[0]["answer"], evidence_ids=["b1"]
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert not note["related_turns"]
    assert note["example"] is None
    assert rows[0]["answer"] not in note["next_step"]


async def test_project_analogy_is_not_presented_as_an_answer_to_a_frozen_exercise():
    """避免把项目中的另一件相似故障直接推荐为原题的答案。"""
    rows = answers(3)
    rows[0].update(
        stage_id="project",
        probe_id="frozen-a",
        question="提交失败时下游会怎样？",
        answer="我只做过写入后丢响应的测试。",
    )
    rows[2]["answer"] = "重放后数据库里只有一笔。"

    async def generate(*args, **kwargs):
        return feedback(
            args[3], strength_at="t2", priority_at="t1", related=["t3"], example=rows[2]["answer"], evidence_ids=["b1"]
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert note["example"] is None
    assert not note["related_turns"]
    assert "条件" in note["next_step"] and rows[0]["question"] in note["next_step"]
    assert rows[2]["answer"] not in note["next_step"]


def insight_feedback(evidence, **changes):
    """模拟新版服务从三条原答中定位一处直接补充。"""

    proposal = dict(
        strength_at="t3",
        priority_at="t1",
        related=["t3"],
        kind="advance",
        focus_quote="做了导入",
        priority="当时说了功能名，听不出你具体改了哪一步。",
        effect="先提空表误报，就能听出为什么要把检查挪到提交前。",
        next_step="重讲导入时，先说空表遇到什么问题，再讲把校验挪到了哪一步。",
        example="校验挪到了提交前",
        evidence_ids=["b1"],
        schema_version="episode_review-v2",
    )
    return feedback(evidence, **(proposal | changes))


async def test_verified_insight_preserves_the_gap_and_why_moving_a_detail_matters():
    rows = answers(3)
    rows[0]["answer"] = "我做了导入。"
    rows[2]["answer"] = "我拿空表试了一次。校验挪到了提交前，接口是同学写的。"

    async def generate(*args, **kwargs):
        return insight_feedback(args[3])

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert note["insight"] == {
        "kind": "advance",
        "focus_quote": "我做了导入。",
        "support_turn": "turn-3",
        "support_quote": "校验挪到了提交前，接口是同学写的。",
        "effect": "先提空表误报，就能听出为什么要把检查挪到提交前。",
    }
    assert note["priority"] == "当时说了功能名，听不出你具体改了哪一步。"
    assert "空表" in note["next_step"] and note["example"] == note["insight"]["support_quote"]


@pytest.mark.parametrize(
    "override",
    [
        {"related": ["t1"]},
        {"priority_at": "t3", "related": ["t1"]},
        {"example": "我主导了整个项目。"},
        {"focus_quote": "不是原答"},
        {"kind": "correct"},
        {"kind": "retain", "related": [], "example": "旧说法"},
    ],
)
async def test_misaligned_insight_is_not_saved(override):
    rows = answers(3)
    rows[0]["answer"] = "我做了导入。"
    rows[2]["answer"] = "校验挪到了提交前。"

    async def generate(*args, **kwargs):
        return insight_feedback(args[3], **override)

    with pytest.raises(HTTPException) as rejected:
        await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert rejected.value.status_code == 502


async def test_complete_answer_needs_no_new_claim_or_supplement():
    rows = answers(1)
    rows[0]["answer"] = "不是我做了导入。"

    async def generate(*args, **kwargs):
        return insight_feedback(
            args[3],
            kind="retain",
            strength_at="t1",
            related=[],
            example=None,
            priority="已经说明你没有参与。",
            next_step="保留这句话即可。",
            effect="不会把别人的工作归给你。",
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert note["insight"]["focus_quote"] == rows[0]["answer"]
    assert note["insight"]["support_turn"] is None and note["example"] is None
    assert not note["related_turns"]


@pytest.mark.parametrize("mutation", ["withdrawn", "corrected", "edited", "foreign", "wrong_quote", "wrong_example"])
async def test_cached_insight_must_still_match_the_original_pair(mutation):
    rows = answers(3)
    rows[0]["answer"] = "我做了导入。"
    rows[2]["answer"] = "校验挪到了提交前。"

    async def generate(*args, **kwargs):
        return insight_feedback(args[3])

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    entry = SimpleNamespace(kind="session_notes", data=note)
    assert list(reviewable_notes([entry], rows, "session_notes")) == [entry]
    if mutation == "withdrawn":
        rows[2]["retracted"] = True
    elif mutation == "corrected":
        rows.append({**rows[0], "turn_id": "replacement", "correction_of": "turn-1", "answer": "其实是队友做的。"})
    elif mutation == "edited":
        rows[0]["answer"] = "我负责测试。"
    elif mutation == "foreign":
        note["insight"]["support_turn"] = "turn-2"
    elif mutation == "wrong_quote":
        note["insight"]["support_quote"] = "未授权的原话"
    else:
        note["example"] = "旧的补充"
    assert not list(reviewable_notes([entry], rows, "session_notes"))


async def test_frozen_oral_answer_must_recheck_conditions_before_reusing_example():
    rows = answers(1)
    rows[0].update(probe_id="frozen", answer="我只试过写入后丢响应。")

    async def generate(*args, **kwargs):
        return insight_feedback(
            args[3],
            kind="retain",
            strength_at="t1",
            related=[],
            example=None,
            focus_quote="写入后丢响应",
            priority="已经解释了下游。",
            next_step="保持原话即可。",
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert not note["related_turns"] and note["insight"]["kind"] == "retain"
    assert "题面条件" in note["priority"] and "操作顺序" in note["insight"]["effect"]
    assert "原题" in note["next_step"] and "保持原话" not in note["next_step"]


async def test_unsplit_comparison_keeps_the_coaching_written_for_the_two_quotes():
    """用户没有拆开的对照，保留模型针对这两句写的建议；两句仍只供核对，不作示范。"""
    from proofpilot.domain.reporting.interview_notes import _current_quotes

    rows = answers(3)
    rows[0]["answer"] = "规则是我们商量定的。"
    rows[2]["answer"] = "这笔订单是我单独标记的。"

    async def generate(*args, **kwargs):
        return insight_feedback(
            args[3],
            kind="distinguish",
            priority="商量的是规则，单独标记的是这笔订单，先说清这句说的是哪一件事。",
            focus_quote="我们商量",
            example="我单独标记",
            effect="分清规则和订单，听的人才知道哪句能代表你的决定。",
            next_step="重讲第1问，先说这是定规则时的事。",
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert note["priority"] == "商量的是规则，单独标记的是这笔订单，先说清这句说的是哪一件事。"
    assert note["next_step"] == "重讲第1问，先说这是定规则时的事。"
    assert note["insight"]["effect"] == "分清规则和订单，听的人才知道哪句能代表你的决定。"
    assert note["example"] is None
    assert note["insight"]["support_quote"] == rows[2]["answer"]
    indexed = {t["turn_id"]: t for t in rows}
    assert _current_quotes(note, indexed)
    assert not _current_quotes({**note, "example": rows[2]["answer"]}, indexed)
    assert not _current_quotes(note, {"turn-1": rows[0]})


@pytest.mark.parametrize("missing", ["strength", "priority", "next_step"])
async def test_missing_coaching_text_is_rejected_before_rendering_a_comparison(missing):
    """工作流返回残缺内容时不能保存，也不能在拼装对照时抛出内部错误。"""
    rows = answers(3)
    rows[0]["answer"] = "我做了导入。"
    rows[2]["answer"] = "我把校验挪到了提交前。"

    async def generate(*args, **kwargs):
        result = insight_feedback(args[3], kind="distinguish")
        del result[missing]
        return result

    with pytest.raises(HTTPException) as failure:
        await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert failure.value.status_code == 502


@pytest.mark.parametrize("field", ["priority", "effect", "next_step"])
@pytest.mark.parametrize("wrong", ["第2问", "[t2s1]"])
async def test_comparison_cannot_direct_the_user_to_an_unselected_answer(field, wrong):
    """两句引文合法，不代表建议可以把事实归到别的题上。"""
    rows = answers(3)
    rows[0]["answer"] = "规则是我们商量定的。"
    rows[2]["answer"] = "这笔订单是我单独标记的。"

    async def generate(*args, **kwargs):
        return insight_feedback(
            args[3],
            kind="distinguish",
            focus_quote="我们商量",
            example="我单独标记",
            **{field: f"请把{wrong}里说的决定归到你的工作里。"},
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert "第2问" not in str(note) and "归到你的工作里" not in str(note)
    assert "第1问" in note["priority"] and "第3问" in note["priority"]
    assert note["insight"]["support_quote"] == rows[2]["answer"] and note["example"] is None


def test_public_review_converts_segment_pointers_but_preserves_real_identifiers():
    from proofpilot.domain.reporting.interview_notes import _display_text

    labels = {"t2": "第2问", "t3p2": "第3问"}
    assert _display_text("把t2s1同[T3P2S4]对照。", labels) == "把第2问同第3问对照。"
    assert _display_text("dataset2s1、t2s1_column、t2s1b", labels) == "dataset2s1、t2s1_column、t2s1b"


def test_replay_checks_only_use_delivered_followups_with_real_answers():
    from proofpilot.domain.reporting.episode_review import answered_checks

    rows = answers(4)
    for i, row in enumerate(rows):
        row.update(
            decision=dict(intent="ask", wording="generated", probe="counterexample"),
            followup_question=f"原题{i + 2}？",
        )
    primary = {r["turn_id"]: f"t{i}" for i, r in enumerate(rows, 1)}

    def actual(**kwargs):
        return answered_checks(rows, pack_episode(rows, **kwargs), primary)

    assert actual() == [["t1", "t2", "变更条件"], ["t2", "t3", "变更条件"], ["t3", "t4", "变更条件"]]
    assert actual(excluded_pairs=[("turn-1", "turn-2")]) == actual()[1:]
    rows[0]["followup_question"] = "未被展示的问题？"
    assert actual()[0][0] == "t2"
    rows[2]["stage_id"] = "match"
    assert actual() == []
    rows[2]["stage_id"] = "project"
    rows[2]["display_position"], rows[3]["display_position"] = 5, 7
    assert actual() == []
    rows[2]["display_position"], rows[3]["display_position"] = 3, 4
    rows[2]["correction_of"] = "retired"
    assert actual() == []


def test_what_was_added_later_counts_for_the_question_it_belongs_to():
    """回头补的话不能只在页面上看得见，讲评却说TA没讲到。原答更正过，就跟到更正后的那条上。"""
    rows = answers(3)
    late = {"session_id": "sid", "turn_id": "late", "stage_id": "project", "question": "原题3？", "answer": "", "control": True,
            "control_text": "上一问我补充一下，请求号保留三天。", "next_action": "control", "decision": {"supplement_of": "turn-1"}}
    before, after = select_answers(rows, "sid"), select_answers([*rows, late], "sid")
    assert after[0]["answer"] == before[0]["answer"] + "\n" + late["control_text"] and after[1:] == before[1:]
    assert select_answers(after, "sid") == after and "补充" not in rows[0]["answer"]
    fixed = {**rows[0], "turn_id": "turn-1b", "correction_of": "turn-1", "answer": "更正后的回答。"}
    assert select_answers([*rows, late, fixed], "sid")[-1]["answer"] == "更正后的回答。\n" + late["control_text"]
    assert select_answers([*rows, {**late, "retracted": True}], "sid") == before


def test_review_places_run_on_exact_handback_for_full_review_and_retry_only():
    from proofpilot.domain.reporting.interview_notes import evidence_for

    rows = answers(3)
    receipt = {"session_id": "sid", "attempt_id": "x", "question": "有一项失败", "passed_count": 4, "total_count": 5}
    rows[0].update(stage_id="resume", challenge_receipt=receipt)
    rows[1].update(stage_id="code", parent_turn_id="turn-1", return_receipt_id="x")
    rows[2].update(stage_id="match")
    selected = select_answers(rows, "sid")
    batch = pack_episode(selected)
    assert json.loads(batch.evidence[-1]["excerpt"])[0]["for_ref"] == "t2"
    assert all("turn-2" not in edge for edge in batch.links)
    assert "本题执行回执" not in evidence_for([selected[0]])[0]["excerpt"]
    assert "本题执行回执" in evidence_for([selected[1]], {"question": "原题", "answer": "重答"})[0]["excerpt"]
    assert rows[0]["challenge_receipt"] is receipt and "challenge_receipt" not in rows[1]
    assert select_answers(selected, "sid") == selected
    for change in (
        {"session_id": "other"},
        {"return_receipt_id": "wrong"},
        {"parent_turn_id": "wrong"},
        {"retracted": True},
    ):
        original = select_answers([rows[0], {**rows[1], **change}], "sid")
        assert original[0]["challenge_receipt"] == receipt
        assert len(original) == 1 or not original[1].get("challenge_receipt")
    assert select_answers(rows[:1], "sid")[0]["challenge_receipt"] == receipt


async def test_split_cannot_convert_an_unresolved_pair_to_a_rehearsal_example():
    rows = answers(3)
    rows[0]["answer"] = "我只在本地跑过。"
    rows[1]["answer"] = "组长负责发布。"
    rows[2]["answer"] = "我直接在生产环境跑的。"

    async def generate(*args, **kwargs):
        return insight_feedback(
            args[3],
            kind="distinguish",
            focus_quote="只在本地",
            example="生产环境跑的",
            effect="这两次都是组长参与的发布。",
            next_step="把第二次当作你的做法。",
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate, [("turn-1", "turn-2")])
    assert note["example"] is None
    assert note["insight"]["kind"] == "distinguish"
    assert note["related_turns"] == ["turn-3"]
    assert "组长" not in note["insight"]["effect"] and "生产环境" not in note["next_step"]
    # 已拆开的对照不采纳模型的转述，只留请本人判断的那句问话。
    assert note["priority"] == "第1问和第3问说的是同一件事吗？两句话各自适用于什么情况？"
    assert "重答第1问" in note["next_step"] and "把第二次" not in note["next_step"]


async def test_positioned_review_highlights_selected_answer_instead_of_prior_negation():
    rows = answers(3)
    literal = "我负责接口回归和失败用例重放。"
    lead = "  上一版并非" + literal + "在测试变更后我接过了一部分。"
    rows[0]["answer"] = lead + literal
    offset = len(lead)

    async def generate(*args, **kwargs):
        return insight_feedback(
            args[3],
            kind="retain",
            focus_quote=literal,
            focus_offset=offset,
            related=[],
            example=None,
            schema_version="episode_review-v6",
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert note["insight"]["focus_quote"] == literal
    for bad in [None, -1, True, 0, len(lead) + 1]:
        offset = bad
        with pytest.raises(HTTPException):
            await evaluate("m", {"session_id": "sid"}, rows, None, generate)


def test_correction_chain_keeps_the_handback_id_but_never_resurrects_retired_speech():
    rows = answers(4)
    receipt = {"session_id": "sid", "attempt_id": "sub", "question": "提交已收到", "passed_count": 5}
    rows[0].update(stage_id="resume", challenge_receipt=receipt)
    rows[1].update(stage_id="code", parent_turn_id="turn-1", return_receipt_id="sub", answer="旧答")
    rows[2].update(stage_id="code", correction_of="turn-2", answer="中间更正")
    rows[3].update(stage_id="code", correction_of="turn-3", answer="最后口述")
    selected = select_answers(rows, "sid")
    assert [t["turn_id"] for t in selected] == ["turn-1", "turn-4"]
    assert selected[1]["challenge_receipt"] == receipt
    assert selected[1]["return_receipt_id"] == "sub"
    assert "challenge_receipt" not in selected[0]
    assert "return_receipt_id" not in rows[3]
    batch = pack_episode(selected)
    assert json.loads(batch.evidence[-1]["excerpt"])[0]["for_ref"] == "t4"
    assert "旧答" not in str(batch.evidence) and "中间更正" not in str(batch.evidence)
    assert select_answers(selected, "sid") == selected
    rows[2]["retracted"] = True
    assert "challenge_receipt" not in select_answers(rows, "sid")[-1]

async def test_episode_allows_no_grounded_strength():
    rows = answers(1)
    rows[0]['answer'] = '不知道。'
    async def generate(purpose, mission_id, instruction, evidence, **extra):
        return feedback(evidence, strength=None, strength_at=None, priority_at='t1', related=[], evidence_ids=['b1'])
    note = await evaluate('m', {'session_id': 'sid'}, rows, None, generate)
    assert note['strength'] is None
    assert not note.get('strength_turn')


@pytest.mark.parametrize('strength,strength_at', [(None, 't1'), ('你讲清了。', None)])
async def test_episode_rejects_unpaired_strength(strength, strength_at):
    async def generate(purpose, mission_id, instruction, evidence, **extra):
        return feedback(evidence, strength=strength, strength_at=strength_at, priority_at='t1', related=[], evidence_ids=['b1'])
    with pytest.raises(HTTPException):
        await evaluate('m', {'session_id': 'sid'}, answers(1), None, generate)


@pytest.mark.parametrize(
    "prediction,passed,match",
    [("pass", 1, False), ("fail", 2, False), ("pass", 2, True), ("fail", 1, True), ("pass", None, None)],
)
async def test_review_uses_the_recorded_choice_and_limits_what_the_run_proves(prediction, passed, match):
    """用户的勾选与草稿可以不同。只认真实回执，未完成不能当成样例失败。"""
    [row] = answers(1)
    row.update(
        decision={"intent": "source_check"}, probe_id="source-probe",
        answer="我先把两个条件分开看。",
        source_check={
            "prediction": prediction, "matches_prediction": match,
            "execution": "completed" if passed is not None else "timeout",
            "passed_count": passed, "total_count": 2, "source_hash": "sensitive-hash",
            "tests": [{"name": "private", "actual_preview": "不能发送到模型", "passed": False}],
        },
    )

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        assert "不能发送到模型" not in str(evidence) and "sensitive-hash" not in str(evidence)
        [receipt] = json.loads(evidence[-1]["excerpt"])
        assert receipt["prediction"] == prediction and receipt["matches_prediction"] is match
        return feedback(
            evidence, priority_at="t1", strength_at="t1", related=[], evidence_ids=["b1"],
            priority="你预先知道所有结果。", effect="所有输入都会通过。", next_step="把成功经验写进简历。",
            kind="retain", focus_quote=row["answer"], focus_offset=0, schema_version="episode_review-v7",
        )

    notes = await evaluate("m", {"session_id": "sid"}, [row], None, generate)
    assert notes["insight"]["focus_quote"] == row["answer"]
    assert notes["insight"]["source_receipt_bound"] is True
    assert notes["priority_turn"] == row["turn_id"]
    assert "所有输入" not in notes["insight"]["effect"] and "简历" not in notes["next_step"]
    if match is None:
        assert "未完成" in notes["priority"] and "失败" not in notes["priority"]
    else:
        assert f"通过{passed}项" in notes["priority"]
        assert ("一致" in notes["priority"]) is match
    if not match:
        assert notes["strength_turn"] is None and notes["strength"] is None


def test_inconsistent_prediction_receipt_is_not_published_as_fact():
    """互相矛盾的回执不能构成复盘证据。"""
    [row] = answers(1)
    row["source_check"] = dict(
        prediction="pass", matches_prediction=True, passed_count=1, total_count=2, execution="completed"
    )
    with pytest.raises(HTTPException) as exc:
        pack_episode([row])
    assert exc.value.status_code == 409


@pytest.mark.parametrize("visible", [False, True])
async def test_source_drill_never_requires_access_to_private_cases(visible):
    """内置题只有汇总时需要自建一对输入，不能让用户选择看不见的失败项。"""
    [row] = answers(1)
    row.update(
        decision={"intent": "source_check"}, probe_id="src",
        source_check={
            "prediction": "pass", "execution": "completed", "passed_count": 1,
            "total_count": 2, "matches_prediction": False,
            "tests": [{"passed": False, "name": "案例", "expected_preview": "1", "actual_preview": "0"}] if visible else [],
        },
    )

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        return feedback(
            evidence, priority_at="t1", strength_at=None, strength=None, related=[], evidence_ids=["b1"],
            effect="验证结果会说明问题。", kind="boundary", focus_quote=row["answer"], focus_offset=0,
            schema_version="episode_review-v7",
        )

    note = await evaluate("m", {"session_id": "sid"}, [row], None, generate)
    if visible:
        assert "未通过的样例" in note["next_step"]
    else:
        assert "未通过的样例" not in note["next_step"]
        assert "自行" in note["next_step"] and "具体" in note["insight"]["effect"]


@pytest.mark.parametrize("legacy_marker", [None, True])
def test_old_unbound_source_feedback_stays_in_storage_but_cannot_contradict_current_evidence(legacy_marker):
    """已存旧版模型结论未按回执核对时隐藏，不改原记录，也不拦截同题重答。"""
    [row] = answers(1)
    row.update(
        decision={"intent": "source_check"}, source_check={
            "prediction": "fail", "matches_prediction": True, "execution": "completed",
            "passed_count": 1, "total_count": 2, "tests": [],
        },
    )
    old = {
        "session_id": "sid", "priority_turn": row["turn_id"], "reviewed_turns": [row["turn_id"]],
        "priority": "预测全部通过，结果不同。", "insight": {"kind": "boundary", "focus_quote": row["answer"]},
    }
    if legacy_marker:
        old["insight"]["source_receipt_bound"] = True
    legacy = SimpleNamespace(kind="session_notes", data=old)
    retry = SimpleNamespace(kind="retry_notes", data={**old, "retry_id": "reanswer"})
    assert not list(reviewable_notes([legacy], [row], "session_notes"))
    assert old["priority"] == "预测全部通过，结果不同。"
    assert list(reviewable_notes([retry], [row], "retry_notes")) == [retry]


@pytest.mark.parametrize("variant", ["later", "unknown", "different", "separated", "different_probe"])
async def test_explanation_after_a_source_check_does_not_reopen_a_confirmed_step(variant):
    """只有紧邻的本场同题后续回答能改变练法，旧答与新答不能混成一次预测。"""
    first, second = answers(2)
    first.update(
        followup_question=second["question"], decision={"intent": "source_check"}, probe_id="original",
        source_check={
            "prediction": "pass", "matches_prediction": False, "execution": "completed",
            "passed_count": 1, "total_count": 2,
            "tests": [{"passed": False, "name": "A", "expected_preview": "1", "actual_preview": "0"}],
        },
    )
    if variant == "different":
        second["question"] = "谈谈另一件事？"
    if variant == "different_probe":
        second["probe_id"] = "another"
    second["answer"] = "我对了需求，边界返回失败是因为顺序不同。"
    if variant == "unknown":
        second["answer"] = "失败原因我还不知道。"
    excluded = [(first["turn_id"], second["turn_id"])] if variant == "separated" else []

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        return feedback(
            evidence, priority_at="t1", strength_at=None, strength=None, related=[], evidence_ids=["b1"],
            effect="核对。", kind="boundary", focus_quote=first["answer"], focus_offset=0,
            schema_version="episode_review-v7",
        )

    rows = [first, second]
    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate, excluded_pairs=excluded)
    entry = SimpleNamespace(kind="session_notes", data=note)
    assert list(reviewable_notes([entry], rows, "session_notes")) == [entry]
    assert note["priority_turn"] == first["turn_id"] and not note["related_turns"]
    assert ("运行前" in note["next_step"]) == (variant in {"later", "unknown"})
    if variant == "unknown":
        assert "你的解释" not in note["next_step"] and "未知" in note["next_step"]
    assert second["answer"] not in note["next_step"]


async def test_later_amendment_locates_both_quotes_without_recommending_the_superseded_claim():
    """显式关联只展示两条可核对原话，旧结论不能作为重答示范或未经更正的亮点。"""
    rows = answers(2)
    rows[0]["answer"] = "一共是四十分钟。"
    rows[1]["answer"] = "更正，归一化单步十四分钟，只测过一次。"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        return feedback(
            evidence, priority_at="t1", strength_at="t1", related=["t2"], evidence_ids=["b1"],
            kind="amend", effect="两者计时范围不同。", focus_quote=rows[0]["answer"],
            example=rows[1]["answer"], focus_offset=0, support_offset=0, schema_version="episode_review-v11",
        )

    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert note["related_turns"] == ["turn-2"]
    assert note["insight"]["support_quote"] == rows[1]["answer"]
    assert note["insight"]["focus_quote"] == rows[0]["answer"]
    assert not note["strength"] and note["example"] is None
    assert "第2问" in note["next_step"] and "第1问" in note["next_step"]
    assert "能确认的范围" in note["insight"]["effect"]
    assert rows[1]["answer"] in note["priority"]
    unsafe = {**note, "priority": "我替你确认了从没提过的结果。"}
    assert not list(reviewable_notes([SimpleNamespace(kind="session_notes", data=unsafe)], rows, "session_notes"))
    stale = {**note, "insight": {"kind": "correct", "focus_quote": rows[0]["answer"]}, "related_turns": []}
    assert not list(reviewable_notes([SimpleNamespace(kind="session_notes", data=stale)], rows, "session_notes"))
    entry = SimpleNamespace(kind="session_notes", data=note)
    assert list(reviewable_notes([entry], rows, "session_notes")) == [entry]
    with pytest.raises(HTTPException):
        await evaluate("m", {"session_id": "sid"}, rows, None, generate, excluded_pairs=[("turn-1", "turn-2")])
    rows[1]["retracted"] = True
    assert not list(reviewable_notes([entry], rows, "session_notes"))


def test_historical_retention_is_not_presented_as_current_when_later_answers_exist():
    """旧反馈未绑定后文时可查原件，不能直接把首答标成可保留的最终事实。"""
    first, later = answers(2)
    first["answer"] = "用了四十分钟。"
    later["answer"] = "我更正一下，实际是十四分钟。"
    note = {
        "session_id": "sid", "priority_turn": first["turn_id"], "reviewed_turns": [first["turn_id"], later["turn_id"]],
        "priority": "可以保留四十分钟。", "next_step": "说清任务规模。",
        "insight": {"kind": "retain", "focus_quote": first["answer"], "effect": "给出了耗时。"},
    }
    legacy = SimpleNamespace(kind="session_notes", data=note)
    archived = []
    assert not list(reviewable_notes([legacy], [first, later], "session_notes", historical=archived))
    assert archived == [note]
    assert "schema_version" not in legacy.data
    assert not list(reviewable_notes([legacy], [first, later], "session_notes"))
    archived.clear()
    assert not list(reviewable_notes([legacy], [first, {**later, "retracted": True}], "session_notes", historical=archived))
    assert not archived
    current = SimpleNamespace(kind="session_notes", data={**note, "schema_version": "episode_review-v11"})
    assert list(reviewable_notes([current], [first, later], "session_notes", historical=archived)) == [current]
    assert not archived
    final = SimpleNamespace(kind="session_notes", data={
        **note, "priority_turn": later["turn_id"], "insight": {"kind": "retain", "focus_quote": later["answer"]},
    })
    assert list(reviewable_notes([final], [first, later], "session_notes", historical=archived)) == [final]
    assert not archived


async def test_strength_uses_selected_unicode_position_even_with_repeated_text():
    first, second = answers(2)
    first["answer"] = "我只能确认读取成功。"
    second["answer"] = "📎我当时看到两行。后来更正，我当时看到两行。"
    quote = "我当时看到两行。"
    offset = second["answer"].rindex(quote)
    changes = {}

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        return feedback(
            evidence, priority_at="t1", strength_at="t2", related=[], evidence_ids=["b1"],
            effect="读成功不能证明写入。", kind="boundary", focus_quote=first["answer"],
            focus_offset=0, schema_version="episode_review-v12",
            strength_quote=quote, strength_offset=changes.get("offset", offset),
        )

    rows = [first, second]
    note = await evaluate("m", {"session_id": "sid"}, rows, None, generate)
    assert note["strength_quote"] == quote and note["strength_offset"] == offset
    entry = SimpleNamespace(kind="session_notes", data=note)
    assert list(reviewable_notes([entry], rows, "session_notes")) == [entry]
    corrupt = {**second, "answer": second["answer"][:offset] + "我不确定。"}
    assert not list(reviewable_notes([entry], [first, corrupt], "session_notes"))
    for wrong in (None, offset - 1, offset + 1, True):
        changes["offset"] = wrong
        with pytest.raises(HTTPException, match="亮点原话"):
            await evaluate("m", {"session_id": "sid"}, rows, None, generate)


@pytest.mark.parametrize("check,expected", [
    ("mechanism", "实现"), ("cause", "原因"), ("timing", "时点"), ("scope", "样本"),
    ("comparison", "条件"), ("ownership", "亲手"), ("direct", "原题"), (None, "原题"),
])
async def test_linked_observation_cannot_establish_an_unreported_cause(check, expected):
    from proofpilot.domain.reporting.interview_notes import transfer_feedback

    first, second = answers(2)
    first["answer"] = "我只看到了页面上还剩一项。"
    second["answer"] = "第二次写入返回成功，列表里没有第二条。"
    wrong = "可以直接证明服务端通过唯一约束消除了重复。"

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        return feedback(
            evidence, priority_at="t1", strength_at=None, strength=None, related=["t2"], evidence_ids=["b1"],
            kind="advance", focus_quote=first["answer"], focus_offset=0, support_offset=0,
            priority=wrong, effect=wrong, transfer_check=check, next_step="重答时请说你实现了唯一约束。",
            example=second["answer"], schema_version="episode_review-v12",
        )

    note = await evaluate("m", {"session_id": "sid"}, [first, second], None, generate)
    assert note["example"] == second["answer"]
    assert expected in note["insight"]["effect"] and wrong not in json.dumps(note, ensure_ascii=False)
    assert "唯一约束" not in note["next_step"]
    assert transfer_feedback(note) == note
    assert second["answer"] in note["priority"]
    if check == "ownership":
        assert "同事" not in note["next_step"]
    old = {"insight": {"kind": "advance", "effect": wrong}}
    assert wrong not in transfer_feedback(old)["insight"]["effect"]
    assert old["insight"]["effect"] == wrong
    receipt = {"insight": {"kind": "advance", "effect": "运行回执。", "source_receipt_bound": True}}
    assert transfer_feedback(receipt) == receipt


def test_transfer_rechecks_every_display_field_and_keeps_verified_excerpt():
    from proofpilot.domain.reporting.interview_notes import transfer_feedback

    false_claim = "直接证明是用时间戳做了去重。"
    note = {
        "priority": false_claim, "next_step": false_claim, "strength": false_claim,
        "strength_turn": "t3", "strength_quote": "保留了这两条。", "strength_offset": 2,
        "insight": {"kind": "advance", "effect": false_claim,
                    "support_quote": "导出后仍有不同时间。", "transfer_check": "mechanism"},
    }
    safe = transfer_feedback(note)
    assert false_claim not in json.dumps(safe, ensure_ascii=False)
    assert safe["strength"] == note["strength_quote"]
    assert safe["strength_turn"] == "t3" and safe["strength_offset"] == 2
    assert "换一种实现" in safe["insight"]["effect"]
    assert transfer_feedback(safe) == safe
    assert note["priority"] == false_claim
