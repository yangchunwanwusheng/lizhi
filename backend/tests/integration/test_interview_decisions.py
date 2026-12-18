"""逐场约束换题授权、追问依据、冻结时钟与原始方案。"""

from types import SimpleNamespace

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.api.routers import studio
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue as dialogue


def test_resolved_disputed_and_waiting_points_are_not_reused():
    def turn(key, **overrides):
        return {"session_id": "s", "turn_id": key, "gaps": ["待核实"], **overrides}

    records = [
        turn("original"),
        turn("replacement", correction_of="original"),
        turn("retracted", retracted=True),
        turn("waiting", next_action="wait"),
        turn("other", session_id="outside"),
        turn("next", decision={"reference": "replacement", "link": "continues"}),
        turn("unrelated"),
        turn("resolved", decision={"reference": "next", "link": "addressed"}, gaps=[]),
    ]
    assert [t["turn_id"] for t in dialogue.pending_points(records, "s")] == ["unrelated"]


def test_next_task_exposes_its_public_scenario_only():
    item = {
        "title": "登记请求",
        "skill": "任务管理",
        "prompt": "背景：响应可能丢失。\n任务：修改函数。",
        "hidden_tests": ["不可公开的断言"],
    }
    detail = dialogue._exercise_detail(item)
    assert "响应可能丢失" in detail and "修改函数" not in detail and "不可公开" not in detail
    assert dialogue._exercise_detail({"title": "登记请求", "prompt": "assert private_test()"}) == "登记请求"


@pytest.mark.parametrize(
    ("mode", "prior", "spent", "oral", "uncertain", "correction", "expected"),
    [
        ("vibe", {}, 120, False, [], None, "available"),
        ("code", {}, 270, False, [], None, "time"),
        ("knowledge", {}, 0, False, [], None, "discussion"),
        ("code", {}, 0, True, [], None, "oral"),
        ("vibe", {"challenge_declined": True}, 0, False, [], None, "oral"),
        ("code", {"oral_only": True}, 0, False, [], None, "oral"),
        ("code", {"challenge_left": True}, 0, False, [], None, "oral"),
        ("code", {"challenge_receipt": {"attempt_id": "a"}}, 0, False, [], None, "completed"),
        ("code", {}, 0, False, ["标注"], None, "confirm"),
        ("code", {}, 0, False, [], "original", "confirm"),
    ],
)
def test_scope_and_time_only_limit_invitations(mode, prior, spent, oral, uncertain, correction, expected):
    body = SimpleNamespace(oral_only=oral, speech_uncertain_words=uncertain, correction_of=correction)
    assert (
        dialogue._practice_gate({"id": mode}, [prior], body, {"spent_seconds": spent, "budget_seconds": 300})
        == expected
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("adopt", [True, False])
async def test_optional_exercise_keeps_original_plan_and_latest_turn_binding(tmp_path, monkeypatch, adopt):
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    await db_manager.create_tables()
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "synthetic")

    async def generated(purpose, mission, instruction, evidence, **params):
        options = [item for item in params["candidates"] if item.get("track") == "exercise"]
        assert options and all(studio._all_studio_labs()[o["action"]]["split"] == "train" for o in options)
        return dict(
            intent="answer",
            need="measurement",
            anchor="分母",
            exercise="lab-py-eval-audit-train",
            link="independent",
            summary="说明了分母。",
            next_step="怎样核对？",
            unresolved="分母如何确定？",
            reason="验证分母",
            next_action="clarify",
            evidence_ids=["role"],
        )

    monkeypatch.setattr(dialogue, "_generate", generated)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            token = (await client.post("/api/auth/demo")).json()["access_token"]
            client.headers["Authorization"] = "Bearer " + token
            mid = (
                await client.post(
                    "/api/proofpilot/missions",
                    json={"title": "决策验证", "role_id": "agent-app-dev", "daily_minutes": 30},
                )
            ).json()["id"]
            path = f"/api/studio/interview-session/{mid}"
            body = dict(
                profile={"role": "AI应用开发"},
                minutes=15,
                stages=[{"id": "knowledge", "minutes": 5}, {"id": "code", "minutes": 10}],
            )
            initial = (
                await client.post(
                    path, json=dict(operation="start", duration_minutes=15, expected_revision=0, plan=body)
                )
            ).json()
            original = initial["agenda"]["plan"]["stages"][1]["lab_id"]
            answers = []
            for rev in (1, 2):
                result = await client.post(
                    path + "/answer",
                    json=dict(session_id=initial["session_id"], expected_revision=rev, answer="我需要核对分母。"),
                )
                assert result.status_code == 200, result.text
                answers.append(result.json())
            switch = dict(operation="next", expected_revision=3)
            assert (await client.post(path, json={**switch, "adapt_from": answers[0]["turn_id"]})).status_code == 409
            if adopt:
                switch["adapt_from"] = answers[1]["turn_id"]
            current = (await client.post(path, json=switch)).json()
            assert not current["challenge"]
            restored = (await client.get(f"/api/studio/state/{mid}")).json()
            assert restored["interview_session"]["agenda"]["plan"] == current["agenda"]["plan"]
            selected = current["agenda"]["plan"]["stages"][1]
            assert selected["lab_id"] == ("lab-py-eval-audit-train" if adopt else original)
            assert selected.get("origin_turn_id") == (answers[-1]["turn_id"] if adopt else None)
            assert restored["interview_timelines"][0]["plan"]["stages"][1]["lab_id"] == original
            assert (await client.post(path, json=switch)).status_code == 409
    finally:
        await db_manager.close()


def _statement(key, answer, **overrides):
    return {
        "session_id": "s",
        "turn_id": key,
        "stage_id": "intro",
        "stage_title": "自我介绍",
        "answer": answer,
        "retained_quote": answer,
        "next_action": "clarify",
        "decision": {"intent": "answer"},
        **overrides,
    }


def test_only_active_own_quotes_can_be_compared():
    turns = [
        _statement("old", "我是独自完成的。"),
        _statement("corrected", "我参与了设计。", correction_of="old", decision={"intent": "correct"}),
        _statement("bad", "标注由同事完成。", retained_quote="标注由我完成"),
        _statement("withdrawn", "还要确认。", retracted=True),
        _statement("other", "前五命中50条", session_id="other"),
        _statement("unclear", "工单", speech_uncertain_words=["工单"]),
        _statement("wait", "我想想", next_action="wait"),
        _statement("a", "我选择了倒排索引。"),
        _statement("b", "我只参与了评测。"),
        _statement("c", "标注是我做的。"),
    ]
    active = dialogue.prior_statements(turns, "s", 3)
    assert [t["turn_id"] for t in active.values()] == ["c", "b", "corrected"]
    assert dialogue.prior_statements(turns, "s", 0) == {}
    assert [t["turn_id"] for t in dialogue.prior_statements(turns[:-3], "s", 3).values()] == ["corrected"]


def test_resolving_a_difference_retires_both_prior_fragments():
    first = _statement("first", "前五是60题")
    second = _statement(
        "second", "前五是80题", evidence_ids=["statement1"], decision={"intent": "answer", "need": "reconcile"}
    )
    dialogue._link_statements(second, {"statement1": first}, False)
    assert second["decision"]["comparison"] == {
        "turn_id": "first",
        "quote": "前五是60题",
        "stage_title": "自我介绍",
    }
    third = _statement(
        "latest", "80题是前十，前五是60题。", decision={"link": "addressed", "reference": "second", "intent": "correct"}
    )
    active = dialogue.prior_statements([first, second, third], "s", 3)
    assert list(active.values()) == [third]


@pytest.mark.parametrize("ids", [["role"], ["forged"], ["statement1", "statement2"]])
def test_ambiguous_or_missing_origin_does_not_assert_a_dispute(ids):
    turn = _statement("t", "前五是80题", evidence_ids=ids, decision={"intent": "answer", "need": "reconcile"})
    dialogue._link_statements(turn, {"statement1": _statement("a", "60"), "statement2": _statement("b", "70")}, False)
    assert "comparison" not in turn["decision"]
    assert turn["decision"]["need"] == "scope" and "前五" not in turn["next_step"]


@pytest.mark.parametrize(
    ("kind", "topic", "quote", "source", "expected"),
    [
        ("fact", "hiring", "招聘50名实习生", "unknown", "还不能确定"),
        ("fact", "mentoring", "", "unknown", "导师"),
        ("example", "pay", "", "unknown", "还不能确定"),
        ("example", "onboarding", "", "hypothetical", "如果由我来安排"),
        ("fact", "mentoring", "入职首月有导师指导", "posting", "入职首月有导师指导"),
    ],
)
def test_employer_facts_must_be_quoted_from_the_posting(kind, topic, quote, source, expected):
    response = {
        "next_action": "answer",
        "evidence_ids": ["role"],
        "employer_kind": kind,
        "employer_topic": topic,
        "employer_quote": quote,
        "next_step": "公司承诺录取并保证涨薪。",
    }
    dialogue._employer_answer(response, "入职首月有导师指导，负责知识库维护。", False)
    assert response["reply_source"] == source
    assert "保证" not in response["next_step"] and expected in response["next_step"]
    assert "招聘50名" not in response["next_step"]
