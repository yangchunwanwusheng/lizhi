"""离线验证逐轮讲评：一问一次送审、失败写明原因、回读核对原话、成长轨只拿弱信号、导出不留空。"""

import json

import pytest
from fastapi import HTTPException

from proofpilot.domain.bora.engine import SKILL_LABELS, compute_skill_tracks
from proofpilot.domain.reporting import interview_notes as notes
from tests.unit.gap_replies import checking, gap_reply


def answer(index, text, **extra):
    return {
        "turn_id": f"id{index}",
        "session_id": "s1",
        "question": f"第{index}问怎么判断？",
        "answer": text,
        "stage_id": "project",
        "stage_title": "项目深挖",
        "verdict": "ungraded",
        **extra,
    }


PLAN = {"session_id": "s1", "profile": {"role": "AI应用开发工程师"}, "material": {}, "stages": []}


def fake_generate(seen, *, skip=(), status=None, checks=None):
    """按服务端的返回形状回放：位置换成原话，并声明读过的材料。缺口复核另记一本，默认都站得住。"""

    async def generate(purpose, mission_id, instruction, evidence, **kwargs):
        if checking(kwargs):
            if checks is not None:
                checks.append(instruction)
            return gap_reply(evidence, usage={"input_tokens": 100, "output_tokens": 20})
        seen.append({"purpose": purpose, "evidence": evidence, **kwargs})
        if status and len(seen) == 2:
            raise HTTPException(status, "模型服务繁忙，请稍后再试。")
        rows = [row for block in evidence for row in json.loads(block["excerpt"])]
        turns, points = [], []
        for row in rows:
            number = int(row["ref"][1:])
            if row["ref"] in skip:
                continue
            turns.append(
                {
                    "at": row["ref"],
                    "quote": row["a"][:8],
                    "offset": 0,
                    "grade": "partial" if number % 2 else "clear",
                    "skill": "state-memory-context" if number % 2 else "rag",
                    "note": f"你讲了做法，没说怎么确认结果，见第{number}问。",
                    "fault": "none",
                    "premise": "",
                    "lacks": "怎么判断" if number % 2 else "",
                }
            )
        points = (
            [
                {
                    "at": rows[0]["ref"],
                    "quote": rows[0]["a"][:8],
                    "offset": 0,
                    "kind": "gap",
                    "note": "这里没给出判定依据。",
                    "practice": "先说用什么记录确认。",
                "know": "",
                "say": "",
                "variant": "",
                }
            ]
            if rows
            else []
        )
        return {
            "turns": turns,
            "points": points,
            "evidence_ids": [block["id"] for block in evidence],
            "retrieval_used_ids": [block["id"] for block in evidence],
            "usage": {"input_tokens": 100, "output_tokens": 20},
        }

    return generate


@pytest.mark.asyncio
async def test_each_answer_is_reviewed_on_its_own_and_usage_is_summed():
    seen = []
    selected = [answer(i, "我们靠等待图加心跳确认，再由负责人恢复。") for i in range(1, 13)]
    value = await notes.turn_feedback("m1", PLAN, selected, "背景", fake_generate(seen), None)
    assert all(call["purpose"] == "session_feedback" for call in seen)
    assert [[row["ref"] for block in call["evidence"] for row in json.loads(block["excerpt"])] for call in seen] == [
        [f"t{i}"] for i in range(1, 13)
    ], "每次只送一问"
    # 紧挨着的上一问只作背景。
    assert "上一问" not in seen[0]["question"] and "第1问怎么判断" in seen[1]["question"]
    assert [row["turn_id"] for row in value["turns"]] == [row["turn_id"] for row in selected]
    assert value["turns"][0]["label"] == "第1问" and value["turns"][-1]["label"] == "第12问"
    # 十二问各一次，另有排在最前的三条缺口各复核一次。
    assert value["usage"] == {"calls": 15, "input_tokens": 1500, "output_tokens": 300}
    assert value["failures"] == [] and value["session_id"] == "s1" and value["version"] == notes.FEEDBACK_VERSION


@pytest.mark.asyncio
async def test_turns_the_model_skipped_get_an_explicit_reason():
    seen = []
    selected = [answer(i, "我们靠等待图加心跳确认，再由负责人恢复。") for i in range(1, 4)]
    value = await notes.turn_feedback("m1", PLAN, selected, "背景", fake_generate(seen, skip={"t2"}), None)
    assert [row["turn_id"] for row in value["turns"]] == ["id1", "id3"]
    assert value["failures"] == [{"turns": ["id2"], "reason": "模型没有对这一轮给出讲评。"}]
    assert notes.feedback_text(selected[1], value, online=True) == "讲评未生成：模型没有对这一轮给出讲评。"


@pytest.mark.asyncio
async def test_busy_service_stops_remaining_answers_and_keeps_finished_ones():
    seen = []
    selected = [answer(i, "我们靠等待图加心跳确认，再由负责人恢复。") for i in range(1, 26)]
    value = await notes.turn_feedback("m1", PLAN, selected, "背景", fake_generate(seen, status=429), None)
    assert len(seen) == notes.FEEDBACK_WIDTH and value["usage"]["calls"] == 7
    assert [row["turn_id"] for row in value["turns"]] == [f"id{i}" for i in (1, 3, 4, 5, 6, 7, 8)]
    assert {row["status"] for row in value["failures"]} == {429}
    assert [row["turns"] for row in value["failures"]] == [["id2"], *[[f"id{i}"] for i in range(9, 26)]]


@pytest.mark.asyncio
async def test_quotes_that_left_the_original_answer_reject_the_chunk():
    async def generate(purpose, mission_id, instruction, evidence, **kwargs):
        rows = [row for block in evidence for row in json.loads(block["excerpt"])]
        return {
            "turns": [
                {
                    "at": rows[0]["ref"],
                    "quote": "这句原话里没有。",
                    "offset": 0,
                    "grade": "clear",
                    "skill": "rag",
                    "note": "说清了。",
                }
            ],
            "points": [],
            "evidence_ids": [evidence[0]["id"]],
            "retrieval_used_ids": [block["id"] for block in evidence],
        }

    selected = [answer(1, "我们靠等待图加心跳确认。")]
    value = await notes.turn_feedback("m1", PLAN, selected, "背景", generate, None)
    # 引文对不上原答时整块不保存，原因随记录返回，导出时逐轮写明。
    assert value["turns"] == [] and value["points"] == []
    assert value["failures"] == [{"turns": ["id1"], "reason": "逐轮讲评与原答对不上，这一段未保存。", "status": 502}]


@pytest.mark.asyncio
async def test_redo_only_resends_turns_that_got_no_feedback():
    seen = []
    selected = [answer(i, "我们靠等待图加心跳确认，再由负责人恢复。") for i in range(1, 13)]
    first = await notes.turn_feedback("m1", PLAN, selected, "背景", fake_generate(seen, skip={"t2", "t12"}), None)
    assert len(seen) == 12 and [row["turns"] for row in first["failures"]] == [["id2"], ["id12"]]
    seen.clear()
    second = await notes.turn_feedback("m1", PLAN, selected, "背景", fake_generate(seen), None, previous=first)
    # 只重送缺讲评的两问，按本场顺序合并，用量累加。
    refs = [row["ref"] for call in seen for block in call["evidence"] for row in json.loads(block["excerpt"])]
    assert len(seen) == 2 and refs == ["t2", "t12"]
    assert [row["turn_id"] for row in second["turns"]] == [row["turn_id"] for row in selected]
    # 第一遍十二次加三次复核，补做两次。复核过的三条不再重查。
    assert second["failures"] == [] and second["usage"] == {"calls": 17, "input_tokens": 1700, "output_tokens": 340}
    assert [row["turn_id"] for row in second["points"]] == [row["turn_id"] for row in first["points"]], (
        "已有的提升清单保留；补做的两问判成讲清了，不进缺口"
    )


def test_feedback_text_never_leaves_a_turn_blank():
    graded = {"turns": [{"turn_id": "id1", "grade": "partial", "note": "没说怎么确认。"}], "points": [], "failures": []}
    assert notes.feedback_text(answer(1, "靠等待图。"), graded, online=True) == "讲了一部分，缺关键一步。没说怎么确认。"
    assert (
        notes.feedback_text(answer(2, "你慢慢想", next_action="wait"), None, online=True)
        == "澄清题意或思考停顿，不计入作答。"
    )
    assert (
        notes.feedback_text(answer(3, "你说的哪个项目", decision={"intent": "clarify_question"}), None, online=False)
        == "澄清题意或思考停顿，不计入作答。"
    )
    assert (
        notes.feedback_text(answer(4, "靠等待图。"), None, online=True) == "未生成逐轮讲评。打开本场复盘页会自动生成。"
    )
    assert notes.feedback_text(answer(4, "靠等待图。"), None, online=False) == "未生成逐轮讲评。当前未连接模型。"
    missing = {
        "turns": [],
        "points": [],
        "failures": [{"turns": ["id5"], "reason": "原答过长，超出单次讲评的读取范围。"}],
    }
    assert (
        notes.feedback_text(answer(5, "靠等待图。"), missing, online=True)
        == "讲评未生成：原答过长，超出单次讲评的读取范围。"
    )
    blank = {"turns": [], "points": [], "failures": []}
    assert notes.feedback_text(answer(6, "靠等待图。"), blank, online=True) == "讲评未生成：本场讲评没有覆盖这一轮。"
    planted = answer(7, "对，会返回None。", premise_slip=True, summary="这一问的前提是我故意说错的。实际是：会抛出KeyError。")
    assert notes.feedback_text(planted, blank, online=True) == notes.feedback_text(planted, None, online=False) == planted["summary"]


def item(turn_id, quote, **extra):
    return {"turn_id": turn_id, "quote": quote, "offset": 0, "label": "第1问", "stage": "项目深挖", **extra}


def test_current_feedback_hides_items_whose_words_changed_later():
    turns = [answer(1, "我们靠等待图加心跳确认。"), answer(2, "没有统计过。")]
    data = {
        "session_id": "s1",
        "turns": [
            item("id1", "我们靠等待图加心跳确认。", grade="clear", skill="rag", note="说清了。"),
            item("id2", "原来是这样。", grade="clear", skill="rag", note="说清了。"),
        ],
        "points": [
            item("id1", "我们靠等待图", kind="keep", note="可以复用。", practice="照这样讲。"),
            item("id9", "不存在", kind="gap", note="缺依据。", practice="补依据。"),
        ],
        "failures": [],
    }
    current = notes.current_feedback(data, turns)
    assert [row["turn_id"] for row in current["turns"]] == ["id1"]
    assert [row["turn_id"] for row in current["points"]] == ["id1"]
    assert len(data["turns"]) == 2, "回读不改历史记录"
    corrected = [{**turns[0], "answer": "更正：我们靠超时重试确认。"}]
    assert notes.current_feedback(data, corrected)["turns"] == []


def test_oral_grades_move_only_the_growth_track():
    feedback = {
        "turns": [
            item("id1", "甲", grade="clear", skill="rag", note="说清了。"),
            item("id2", "乙", grade="clear", skill="rag", note="说清了。"),
            item("id3", "丙", grade="partial", skill="rag", note="缺一步。"),
            item("id4", "丁", grade="unsure", skill="rag", note="没做过。"),
        ]
    }
    observations = notes.oral_observations(feedback)
    assert [(row["passed"], row["kind"], row["admissible_retest"]) for row in observations] == [
        (True, "oral", False),
        (True, "oral", False),
        (False, "oral", False),
    ]
    before = compute_skill_tracks([])["rag"]
    after = compute_skill_tracks(observations)["rag"]
    # 权重 0.25：成长轨只小幅移动；状态从没观察过变成进行中，认证轨的两把锁没有打开。
    assert before.coaching_score < after.coaching_score < before.coaching_score + 0.05
    assert (before.status, after.status) == ("unobserved", "in_progress")
    assert (after.clean_correct, after.clean_incorrect) == (0, 0)
    assert (after.cert_ci_low, after.cert_ci_high) == (before.cert_ci_low, before.cert_ci_high)
    assert set(SKILL_LABELS) >= {"rag", "state-memory-context"}


def test_markdown_lists_improvement_items_with_the_original_words():
    feedback = {
        "turns": [],
        "points": [
            item(
                "id1",
                "我们靠等待图加心跳确认",
                kind="keep",
                note="这句给出了可复用的检测手段。",
                practice="下次先说用什么确认。",
            ),
            item("id2", "没统计过", kind="gap", note="没说明没统计会怎样判断。", practice="先说没有数据时看哪条记录。"),
        ],
        "failures": [{"turns": ["id3"], "reason": "模型没有对这一轮给出讲评。"}],
    }
    note = {
        "session_id": "s1",
        "strength_quote": "等待图加心跳",
        "strength": "你讲了检测办法。",
        "priority": "缺恢复步骤",
        "next_step": "补上恢复动作。",
    }
    lines = "\n".join(notes.feedback_markdown(feedback, [note]))
    assert "### 薄弱点与提升清单" in lines
    assert "**值得保留**" in lines and "**下次可以更好**" in lines
    assert "- 值得保留的原话：「等待图加心跳」" in lines and "- 下一步：补上恢复动作。" in lines
    assert "- 第1问「我们靠等待图加心跳确认」这句给出了可复用的检测手段。" in lines
    assert "  - 下次回答：先说没有数据时看哪条记录。" in lines
    assert "另有部分轮次没有生成讲评：模型没有对这一轮给出讲评。" in lines
    # 报告可以换成自己的轮次编号，方便对照下面的问答。
    labelled = "\n".join(notes.feedback_markdown(feedback, [], {"id2": "第7轮"}))
    assert "- 第7轮「没统计过」没说明没统计会怎样判断。" in labelled and "- 第1问「我们靠等待图加心跳确认」" in labelled


def test_markdown_explains_when_nothing_was_generated():
    assert "本场还没有生成逐轮讲评" in "\n".join(notes.feedback_markdown(None, []))
    failed = {"turns": [], "points": [], "failures": [{"turns": ["id1"], "reason": "模型服务繁忙，请稍后再试。"}]}
    lines = "\n".join(notes.feedback_markdown(failed, []))
    assert "### 薄弱点与提升清单" in lines and "逐轮讲评没有生成：模型服务繁忙，请稍后再试。" in lines


def test_report_names_why_a_session_has_no_feedback_yet():
    from types import SimpleNamespace

    from proofpilot.api.routers.studio import _feedback_wait

    plan = SimpleNamespace(kind="interview_plan", data={"session_id": "s1", "material": {"dossier_id": "d1"}})
    newer = SimpleNamespace(kind="dossier", id="d2", data={})
    running = [{"session_id": "s1", "finished_at": None}]
    done = [{"session_id": "s1", "finished_at": "2026-12-21T08:00:00+00:00"}]
    assert _feedback_wait("s1", [plan, newer], running) == "面试结束后生成逐轮讲评。"
    assert _feedback_wait("s1", [plan, newer], done) == "档案已更新，这一场没有生成逐轮讲评。"
    assert _feedback_wait("s1", [plan, SimpleNamespace(kind="dossier", id="d1", data={})], done) is None
    # 原因写进逐轮反馈和提升清单，不提示用户去点生成。
    turn = answer(1, "靠等待图。")
    waiting = _feedback_wait("s1", [plan, newer], done)
    assert notes.feedback_text(turn, None, online=True, waiting=waiting) == "档案已更新，这一场没有生成逐轮讲评。"
    assert waiting in "\n".join(notes.feedback_markdown(None, [], waiting=waiting))
    assert notes.feedback_text(turn, None, online=True) == "未生成逐轮讲评。打开本场复盘页会自动生成。"


def test_only_feedback_in_the_current_format_feeds_the_skill_table():
    from types import SimpleNamespace

    from proofpilot.api.routers.studio import _extract_observations_from_records, _feedback_key
    from proofpilot.domain.models import Record

    turn = SimpleNamespace(
        id="id1",
        kind="counterfactual_turn",
        data={
            "session_id": "s1",
            "question": "怎么检测？",
            "answer": "靠等待图。",
            "stage_id": "project",
            "verdict": "ungraded",
        },
    )

    def stored(version):
        data = {
            "session_id": "s1",
            "version": version,
            "turns": [item("id1", "靠等待图。", grade="clear", skill="rag", note="说清了。")],
            "points": [],
            "failures": [],
        }
        return [turn, SimpleNamespace(kind="session_feedback", data=data, request_id=_feedback_key("k"))]

    assert [row["kind"] for row in _extract_observations_from_records(stored(notes.FEEDBACK_VERSION))[0]] == ["oral"]
    # 旧格式或字段不全的记录按未生成处理，不让整个报告报错。
    assert _extract_observations_from_records(stored("feedback-v0"))[0] == []
    assert notes.oral_observations({"turns": [{"grade": "weird", "skill": "rag"}, {"grade": "clear"}]}) == []
    # 缓存键要能放进 request_id 列（PostgreSQL 按 64 位截断会直接拒绝），并随讲评格式版本变化。
    limit = Record.__table__.c.request_id.type.length
    key = _feedback_key("x" * 64)
    assert len(key) == limit and key != _feedback_key("other")


@pytest.mark.asyncio
async def test_fifty_answers_preserve_order_with_bounded_workers():
    """较长场的读取有界，返回顺序不得改变原答位置。"""
    import asyncio

    seen = []
    active = peak = 0
    generate = fake_generate(seen)

    async def measured(*args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        try:
            await asyncio.sleep(.004 if len(seen) % 2 else .001)
            return await generate(*args, **kwargs)
        finally:
            active -= 1

    rows = [answer(i, "先核对原请求号和任务结果。") for i in range(1, 51)]
    result = await notes.turn_feedback("m1", PLAN, rows, "背景", measured, None)
    assert peak == notes.FEEDBACK_WIDTH and not active and result["usage"]["calls"] == 50 + 3
    assert [item["turn_id"] for item in result["turns"]] == [row["turn_id"] for row in rows]
