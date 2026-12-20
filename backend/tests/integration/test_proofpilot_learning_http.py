"""真实路由与TCP回归；身份依赖由合成用户替代，不访问共享服务。"""

import hashlib
import json
import multiprocessing
import shutil
import socket
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, HTTPException, Request

from proofpilot.api.routers.proofpilot import router
from proofpilot.core.auth import get_required_user
from proofpilot.core.db import get_db
from proofpilot.core.errors import DomainError, ResourceNotFoundError, domain_error_handler
from proofpilot.domain import learning_cards, service

pytestmark = pytest.mark.integration


def _serve(corpus, ready, stop):
    """运行独立测试服务；事件到达时主动结束服务进程。"""
    learning_cards.CORPUS = Path(corpus)
    app = FastAPI()
    app.add_exception_handler(DomainError, domain_error_handler)
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: None

    async def owned(db, mission_id, user_id):
        if mission_id not in {"training", "practice"} or user_id != "synthetic-user":
            raise ResourceNotFoundError("任务不存在")
        return SimpleNamespace(id=mission_id, status="active", mode=mission_id)

    async def records_for(db, mission_id):
        now = datetime.now(UTC)
        cards = json.loads((Path(corpus) / "cards.json").read_text(encoding="utf-8"))
        rows = []
        for card in cards:
            skill = card["skill_id"]
            rows.append(
                SimpleNamespace(
                    id=skill,
                    kind="question",
                    data={"track": "foundational", "mode": "training", "skill_id": skill},
                    created_at=now,
                )
            )
            rows.append(
                SimpleNamespace(
                    id="answer-" + skill, kind="answer", data={"question_id": skill, "mode": "training"}, created_at=now
                )
            )
        rows.append(
            SimpleNamespace(
                id="unanswered",
                kind="question",
                data={"track": "foundational", "mode": "training", "skill_id": "tool-calling"},
                created_at=now,
            )
        )
        rows.append(
            SimpleNamespace(
                id="locked",
                kind="question",
                data={"track": "foundational", "mode": "practice", "skill_id": "tool-calling"},
                created_at=now,
            )
        )
        rows.append(
            SimpleNamespace(
                id="locked-answer", kind="answer", data={"question_id": "locked", "mode": "practice"}, created_at=now
            )
        )
        rows.append(
            SimpleNamespace(
                id="non-foundational",
                kind="question",
                data={"track": "project", "mode": "training", "skill_id": "tool-calling"},
                created_at=now,
            )
        )
        rows.append(
            SimpleNamespace(
                id="project-answer",
                kind="answer",
                data={"question_id": "non-foundational", "mode": "training"},
                created_at=now,
            )
        )
        return rows

    service.owned = owned
    service.records_for = records_for

    def synthetic_user(request: Request):
        if request.headers.get("x-test-identity") == "ordinary":
            return SimpleNamespace(id="synthetic-user", department_id="synthetic-department")
        raise HTTPException(401)

    app.dependency_overrides[get_required_user] = synthetic_user
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
    threading.Thread(target=lambda: (stop.wait(), setattr(server, "should_exit", True)), daemon=True).start()
    ready.send(port)
    ready.close()
    server.run(sockets=[sock])
    sock.close()


@pytest.fixture
def learning_http(tmp_path):
    """复制检出语料并在测试结束时回收本次服务进程。"""
    source = Path(__file__).resolve().parents[3] / "corpus/agent-app-dev"
    corpus = tmp_path / "corpus"
    shutil.copytree(source, corpus)
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    stop = context.Event()
    process = context.Process(target=_serve, args=(str(corpus), child, stop))
    process.start()
    child.close()
    try:
        assert parent.poll(30), "测试服务未启动"
        port = parent.recv()
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", timeout=10, headers={"x-test-identity": "ordinary"}
        ) as client:
            yield client, corpus
    finally:
        parent.close()
        stop.set()
        process.join(timeout=10)
        if process.is_alive():
            process.terminate()
            process.join(timeout=10)
            pytest.fail("测试服务未能正常退出")
        assert process.exitcode == 0


def test_learning_card_review_scope_and_revocation(learning_http):
    """八张已审卡可读；来源或卡片变化仅影响关联卡。"""
    client, corpus = learning_http
    manifest_path = corpus / "manifest.json"
    cards_path = corpus / "cards.json"
    original = json.loads(manifest_path.read_text(encoding="utf-8"))
    cards = json.loads(cards_path.read_text(encoding="utf-8"))

    def read(skill):
        return client.get(f"/api/proofpilot/missions/training/questions/{skill}/learning-card")

    assert (
        client.get(
            "/api/proofpilot/missions/training/questions/programming-api/learning-card", headers={"x-test-identity": ""}
        ).status_code
        == 401
    )
    assert len(cards) == 8
    for original_card in cards:
        skill = original_card["skill_id"]
        response = read(skill)
        assert response.status_code == 200
        body = response.json()
        assert all(
            body[key] == original_card[key] for key in ("title", "body", "acceptable", "misconception", "attribution")
        )
        assert body["sources"] and "D:\\" not in json.dumps(body, ensure_ascii=False) and "review" not in body

    target = next(c for c in cards if c["skill_id"] == "cost-observability")
    dependency = target["sources"][-1]
    for state in ("draft", "rejected", "missing", "reviewed"):
        data = json.loads(json.dumps(original))
        if state == "missing":
            data["sources"] = [s for s in data["sources"] if s["id"] != dependency]
        else:
            next(s for s in data["sources"] if s["id"] == dependency)["review_status"] = state
        manifest_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        assert read("cost-observability").status_code == (200 if state == "reviewed" else 404)
        assert read("programming-api").status_code == 200

    for field in ("body", "sources"):
        altered = json.loads(json.dumps(cards))
        card = next(c for c in altered if c["skill_id"] == "programming-api")
        if field == "body":
            card["body"] += "修改后未经审阅。"
        else:
            card["sources"].append("logging")
        cards_path.write_text(json.dumps(altered, ensure_ascii=False), encoding="utf-8")
        assert read("programming-api").status_code == 404
        assert read("permissions-recovery").status_code == 200
    cards_path.write_text(json.dumps(cards, ensure_ascii=False), encoding="utf-8")

    modified = json.loads(json.dumps(original))
    next(s for s in modified["sources"] if s["id"] == dependency)["version"] = "new-version"
    manifest_path.write_text(json.dumps(modified, ensure_ascii=False), encoding="utf-8")
    assert read("cost-observability").status_code == 404
    assert read("programming-api").status_code == 200
    other = json.loads(json.dumps(original))
    next(s for s in other["sources"] if s["id"] == "function-calling")["review_status"] = "rejected"
    manifest_path.write_text(json.dumps(other, ensure_ascii=False), encoding="utf-8")
    assert read("programming-api").status_code == 200
    assert read("cost-observability").status_code == 200
    manifest_path.write_text(json.dumps(original), encoding="utf-8")
    bindings_path = corpus / "review-bindings.json"
    bindings = json.loads(bindings_path.read_text(encoding="utf-8"))
    del bindings["tool-calling"]
    bindings_path.write_text(json.dumps(bindings), encoding="utf-8")
    assert read("tool-calling").status_code == 404
    assert read("retrieval").status_code == 200

    for source in original["sources"]:
        source["review_status"] = "draft"
        source.pop("review", None)
    manifest_path.write_text(json.dumps(original), encoding="utf-8")
    for card in cards:
        assert read(card["skill_id"]).status_code == 404


def test_local_review_does_not_extend_product_display(learning_http):
    """仅核准内部用途，以及仅在内部核准的新卡和来源版本，都不授予产品展示。"""
    client, corpus = learning_http
    cards_path = corpus / "cards.json"
    manifest_path = corpus / "manifest.json"
    bindings_path = corpus / "review-bindings.json"
    cards = json.loads(cards_path.read_bytes())
    original = json.loads(manifest_path.read_bytes())
    bindings = json.loads(bindings_path.read_bytes())

    def read(skill):
        return client.get(f"/api/proofpilot/missions/training/questions/{skill}/learning-card")

    def digest(value):
        serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    tool = bindings["tool-calling"]
    display_scope = tool.pop("display_review", None)
    bindings_path.write_text(json.dumps(bindings), encoding="utf-8")
    assert read("tool-calling").status_code == 404
    assert read("retrieval").status_code == 200
    tool["display_review"] = display_scope
    revised = json.loads(json.dumps(cards))
    tool_card = next(card for card in revised if card["skill_id"] == "tool-calling")
    tool_card["body"] += "本地审读修订。"
    tool["card_sha256"] = digest(tool_card)
    cards_path.write_text(json.dumps(revised), encoding="utf-8")
    bindings_path.write_text(json.dumps(bindings), encoding="utf-8")
    assert read("tool-calling").status_code == 404
    assert read("retrieval").status_code == 200
    cards_path.write_text(json.dumps(cards), encoding="utf-8")
    tool["card_sha256"] = display_scope["card_sha256"]

    # 来源版本变化也需要独立的展示用途复核。
    updated_manifest = json.loads(json.dumps(original))
    source_by_id = {source["id"]: source for source in updated_manifest["sources"]}
    source_by_id["sdk-run"]["version"] = "2026-11-29"
    records = [
        {key: value for key, value in source_by_id[sid].items() if key != "review_status"}
        for sid in tool_card["sources"]
    ]
    tool["sources_sha256"] = digest(records)
    bindings_path.write_text(json.dumps(bindings), encoding="utf-8")
    manifest_path.write_text(json.dumps(updated_manifest), encoding="utf-8")
    assert read("tool-calling").status_code == 404
    assert read("retrieval").status_code == 200


def test_learning_card_requires_owned_answered_visible_question(learning_http):
    """跨任务、未答、非基础及实战锁定均不能直读。"""
    client, _ = learning_http
    root = "/api/proofpilot/missions"
    assert client.get(f"{root}/training/questions/unanswered/learning-card").status_code == 404
    assert client.get(f"{root}/training/questions/locked/learning-card").status_code == 404
    assert client.get(f"{root}/training/questions/non-foundational/learning-card").status_code == 404
    assert client.get(f"{root}/practice/questions/tool-calling/learning-card").status_code == 404
    assert client.get(f"{root}/other/questions/tool-calling/learning-card").status_code == 404
    assert client.get("/api/proofpilot/learning/cards/tool-calling").status_code == 404
    response = client.get(f"{root}/training/questions/tool-calling/learning-card")
    assert response.status_code == 200 and response.json()["skill_id"] == "tool-calling"
