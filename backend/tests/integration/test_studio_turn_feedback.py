"""逐轮讲评走真实接口与数据库：生成、缓存、只补做失败部分，并进入导出报告和能力表。"""

import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import guide, interview_dialogue, interview_probes
from proofpilot.domain.models import Record
from tests.unit.gap_replies import checking, gap_reply

TURN = {
    "stage_id": "project",
    "stage_title": "项目深挖",
    "host": "技术面试官",
    "summary": "",
    "verdict": "ungraded",
    "next_action": "advance",
    "decision": {"intent": "next"},
    "answer_seconds": 20,
    "end_elapsed": 0,
}
ANSWERS = [
    "我们靠等待图加心跳确认死锁，再由负责人恢复。",
    "没统计过线上的情况。",
    "先写 PREPARED 并落盘，再发请求，重启后扫描非终态记录。",
]


def fake_workflow(calls, *, skip=()):
    """按工作流服务的返回形状回放：模型只选位置，原话与偏移由服务端回填。"""

    async def generate(purpose, mission_id, instruction, evidence, **kwargs):
        if checking(kwargs):
            return gap_reply(evidence)
        calls.append(
            {
                "purpose": purpose,
                "mode": kwargs.get("mode"),
                "budget": kwargs.get("budget"),
                "question": kwargs.get("question"),
            }
        )
        rows = [row for block in evidence for row in json.loads(block["excerpt"])]
        turns = [
            {
                "at": row["ref"],
                "quote": row["a"][:10],
                "offset": 0,
                "grade": "partial" if int(row["ref"][1:]) % 2 else "clear",
                "skill": "permissions-recovery",
                "note": f"你讲了做法，没说怎么确认结果，见第{index}问。",
                    "fault": "none",
                    "premise": "",
                    "lacks": "怎么" if int(row["ref"][1:]) % 2 else "",
            }
            for index, row in enumerate(rows, 1)
            if row["ref"] not in skip
        ]
        return {
            "turns": turns,
            "points": [
                {
                    "at": rows[0]["ref"],
                    "quote": rows[0]["a"][:10],
                    "offset": 0,
                    "kind": "gap",
                    "note": "这里没给出判定依据。",
                    "practice": "先说用什么记录确认。",
                "know": "",
                "say": "",
                "variant": "",
                }
            ],
            "evidence_ids": [block["id"] for block in evidence],
            "retrieval_used_ids": [block["id"] for block in evidence],
            "usage": {"input_tokens": 120, "output_tokens": 30},
        }

    return generate


async def seed(mid, sid, plan, revision, followups=("", "", "")):
    async with db_manager.get_async_session_context() as db:
        db.add(Record(mission_id=mid, kind="interview_plan", data=plan))
        for index, (question, answer) in enumerate(
            zip(["死锁怎么检测？", "线上怎么统计？", "怎么保证不丢请求？"], ANSWERS, strict=True), 1
        ):
            row = {
                **TURN,
                "session_id": sid,
                "session_revision": revision + index,
                "question": question,
                "answer": answer,
                "followup_question": followups[index - 1],
            }
            db.add(Record(mission_id=mid, kind="counterfactual_turn", request_id=f"{sid}:turn:{index}", data=row))
        await db.commit()


def offline(monkeypatch):
    for key in (
        "BASE_URL",
        "LLM_BASE_URL",
        "API_URL",
        "API_KEY",
        "SILICONFLOW_API_KEY",
        "LLM_API_KEY",
        "MODEL",
        "LLM_MODEL",
    ):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("SANDBOX_MODE", "local")


async def opened(client):
    """登录、建两个任务、开一场，返回后面要用的几个编号。"""
    login = await client.post(
        "/api/auth/register",
        json={"username": f"turns-{uuid4().hex[:12]}", "password": "test-only-turn-feedback"},
    )
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    mission = {"title": "逐轮讲评", "role_id": "agent-app-dev", "daily_minutes": 30}
    mid = (await client.post("/api/proofpilot/missions", json=mission)).json()["id"]
    other = (await client.post("/api/proofpilot/missions", json=mission)).json()["id"]
    started = await client.post(
        f"/api/studio/interview-session/{mid}", json={"operation": "start", "expected_revision": 0, "duration_minutes": 15}
    )
    sid = started.json()["session_id"]
    plan = {
        "session_id": sid,
        "profile": {"role": "AI应用开发工程师"},
        "material": {"dossier": {"priority": "", "exclusions": "", "jd": ""}},
        "stages": [
            {"id": "project", "title": "项目深挖", "host": "技术面试官", "opening": "先聊聊你负责的部分。"}
        ],
    }
    return mid, other, sid, plan, started.json()["revision"]


@pytest.mark.asyncio
async def test_turn_feedback_is_saved_exported_and_only_failures_are_redone(tmp_path, monkeypatch):
    offline(monkeypatch)
    calls = []
    monkeypatch.setattr(interview_dialogue, "_generate", fake_workflow(calls, skip={"t2"}))
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'turn-feedback.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            mid, other, sid, plan, revision = await opened(client)
            session_path = f"/api/studio/interview-session/{mid}"
            await seed(mid, sid, plan, revision)
            path = f"/api/studio/report/{mid}/sessions/{sid}/feedback"
            early = (await client.get(f"/api/studio/report/{mid}")).json()
            tracks = early["bora"]["skill_tracks"]
            assert tracks["permissions-recovery"]["status"] == "unobserved"
            # 没结束的场次写明什么时候生成，不留空也不催用户去点。
            assert early["markdown"].count("- **作答反馈**：面试结束后生成逐轮讲评。") == len(ANSWERS)

            # 结束面试前不生成；别人看不到。
            assert (await client.post(path)).status_code == 409
            assert (await client.post(path.replace(mid, other))).status_code == 404
            finished = await client.post(
                session_path, json={"operation": "finish", "expected_revision": revision + len(ANSWERS)}
            )
            assert finished.status_code == 200, finished.text

            first = await client.post(path)
            assert first.status_code == 200, first.text
            value = first.json()
            assert calls[-1]["purpose"] == "session_feedback" and calls[-1]["mode"] == "training"
            assert "AI应用开发工程师" in calls[-1]["question"]
            assert [row["label"] for row in value["turns"]] == ["第1问", "第3问"]
            assert [row["reason"] for row in value["failures"]] == ["模型没有对这一轮给出讲评。"]
            assert len(value["failures"][0]["turns"]) == 1
            assert all(
                row["quote"] in answer for row, answer in zip(value["turns"], [ANSWERS[0], ANSWERS[2]], strict=True)
            )

            # 已有讲评直接读缓存，不再调用模型。
            count = len(calls)
            assert (await client.post(path)).json()["turns"] == value["turns"]
            assert len(calls) == count

            # 重做只送没讲评的那一问，已有讲评保留。
            monkeypatch.setattr(interview_dialogue, "_generate", fake_workflow(calls))
            redo = await client.post(path, params={"retry": "true"})
            assert redo.status_code == 200, redo.text
            merged = redo.json()
            assert len(calls) == count + 1 and merged["failures"] == []
            assert [row["label"] for row in merged["turns"]] == ["第1问", "第2问", "第3问"]
            assert [row["note"] for row in merged["turns"]][:1] == [value["turns"][0]["note"]]
            # 逐题三次、补做一次，另有两条缺口各复核一次。
            assert merged["usage"]["calls"] == 6

            async with db_manager.get_async_session_context() as db:
                saved = (await db.scalars(select(Record).where(Record.kind == "session_feedback"))).all()
                assert len(saved) == 1 and saved[0].data["turns"] == merged["turns"]
                # PostgreSQL 会按列宽拒绝过长的请求号；SQLite 不检查，所以在这里显式核对。
                assert len(saved[0].request_id) <= Record.__table__.c.request_id.type.length

            report = (await client.get(f"/api/studio/report/{mid}")).json()
            md = report["markdown"]
            assert "## 教练反馈与提升清单" in md and "### 薄弱点与提升清单" in md
            assert "**下次可以更好**" in md and "- 下次回答：先说用什么记录确认。" in md
            # 提升清单用问答的轮次编号并附原话；逐轮反馈不留空。
            assert "- 第1轮「我们靠等待图加心跳确」这里没给出判定依据。" in md
            assert md.count("- **作答反馈**：") == 3 and "讲了一部分，缺关键一步。" in md
            assert "讲清了。你讲了做法" in md and "**作答反馈**：- " not in md
            after = report["bora"]["skill_tracks"]["permissions-recovery"]
            assert after["status"] == "in_progress" and after["clean_correct"] == 0
            assert "口述讲评已计入成长轨" in md
            assert report["session_feedback"][0]["turns"] == merged["turns"]

            # 改成旧版生成的记录：照旧展示，打开和再次请求都不重新调用模型，本人点重评才调。
            async with db_manager.get_async_session_context() as db:
                row = (await db.scalars(select(Record).where(Record.kind == "session_feedback"))).one()
                old = {**row.data, "version": "feedback-v1",
                       "points": [{k: v for k, v in p.items() if k not in {"know", "say", "variant"}} for p in row.data["points"]]}
                row.data, row.request_id = old, "old-feedback"
                await db.commit()
            count = len(calls)
            report = (await client.get(f"/api/studio/report/{mid}")).json()
            shown = report["session_feedback"][0]
            assert shown["outdated"] and shown["conclusion"] is None
            assert [row["note"] for row in shown["turns"]] == [row["note"] for row in merged["turns"]]
            assert "下次回答：" not in report["session_markdown"][sid] and "今晚做：" in report["session_markdown"][sid]
            assert (await client.post(path)).json()["outdated"] and len(calls) == count

            renewed = await client.post(path, params={"renew": "true"})
            assert renewed.status_code == 200, renewed.text
            assert len(calls) > count and renewed.json()["conclusion"]["headline"]
            report = (await client.get(f"/api/studio/report/{mid}")).json()
            assert [bool(row.get("outdated")) for row in report["session_feedback"]] == [False]
    finally:
        await db_manager.close()


@pytest.mark.asyncio
async def test_what_was_left_for_the_review_is_answered_in_the_review(tmp_path, monkeypatch):
    """面试官说过“复盘时再对一遍”，复盘就得有那一句。没对成能单独再对，已有的讲评不重来。"""
    offline(monkeypatch)
    calls, looks = [], []
    monkeypatch.setattr(interview_dialogue, "_generate", fake_workflow(calls))

    async def judge(rules, facts, answer, *, short=False, careful=False):
        looks.append(answer)
        return None if len(looks) <= 2 else {"verdict": "wrong", "quote": answer[:8], "because": "心跳断了不等于出了死锁"}

    monkeypatch.setattr(interview_probes, "judge", judge)
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'owed.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
            mid, _, sid, plan, revision = await opened(client)
            await seed(mid, sid, plan, revision, (guide.UNSURE["check"][0] + "接着说。", "", ""))
            path = f"/api/studio/report/{mid}/sessions/{sid}/feedback"
            await client.post(f"/api/studio/interview-session/{mid}", json={"operation": "finish", "expected_revision": revision + len(ANSWERS)})
            first = (await client.post(path)).json()
            assert [(row["said"], row["verdict"]) for row in first["owed"]] == [(ANSWERS[0], "")] and looks == [ANSWERS[0]] * 2
            count = len(calls)
            again = (await client.post(path, params={"retry": "true"})).json()
            assert [row["text"] for row in again["owed"]] == ["单独对了两遍，都认为不成立：心跳断了不等于出了死锁。"]
            assert again["turns"] == first["turns"] and len(calls) == count
            assert (await client.post(path, params={"retry": "true"})).json()["owed"] == again["owed"] and len(looks) == 4
            assert "## 说好复盘再对的" in (await client.get(f"/api/studio/report/{mid}")).json()["session_markdown"][sid]
    finally:
        await db_manager.close()
