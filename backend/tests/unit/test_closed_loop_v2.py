"""验证 ProofPilot 2.0 完整闭环：PDF/文本体检持久化 → 3 题独立复测点亮 SPRT certified → 图谱节点消绿 → 可导出报告。"""

from __future__ import annotations

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain.counterfactual.mutator import generate_counterfactual_probes, verify_mutation_kills_tests
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS


@pytest.mark.asyncio
async def test_executable_mutation_killing_proves_ast_diff_breaks_real_tests():
    """可执行变异杀伤（Executable Mutation Killing）：AST 变异后的代码在隔离沙盒里必须击穿原断言！"""
    lab = MINI_AGENT_LABS["lab-py-rag-closure-train"]
    correct_code = (
        "def filter_and_close_citations(owner_id, chunks, read_ids, draft_citations):\n"
        "    authorized = [cid for cid, owner, status in chunks if owner == owner_id and status == 'active']\n"
        "    allowed = set(authorized)\n"
        "    read_set = set(read_ids)\n"
        "    valid = []\n"
        "    seen = set()\n"
        "    for cid in draft_citations:\n"
        "        if cid in allowed and cid in read_set and cid not in seen:\n"
        "            seen.add(cid)\n"
        "            valid.append(cid)\n"
        "    return [authorized, valid]\n"
    )
    probes = generate_counterfactual_probes(
        [{"path": "rag.py", "symbol": "filter_and_close_citations", "line_start": 1, "excerpt": correct_code}],
        max_probes=1,
    )
    assert len(probes) == 1
    assert probes[0].ast_verified is True
    assert probes[0].mutation_type == "guard_weaken"
    killed = await verify_mutation_kills_tests(probes[0], lab)
    assert killed is True
    assert probes[0].mutation_killed_tests is True


@pytest.mark.asyncio
async def test_full_closed_loop_persistence_certification_green_graph_and_report(tmp_path):
    """全链路闭环验证：体检落库 -> 3道独立RAG复测通过 -> SPRT变certified -> 图谱消绿 -> 报告含改写建议。"""
    db_file = (tmp_path / "closed_loop.db").as_posix()
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{db_file}")
    await db_manager.create_tables()

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        token = (await client.post("/api/auth/demo")).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        mid = (
            await client.post(
                "/api/proofpilot/missions",
                headers=headers,
                json={"title": "全链路闭环测试", "role_id": "agent-app-dev", "daily_minutes": 60},
            )
        ).json()["id"]

        # 1. 运行 60 秒体检并持久化到 mission_id
        for endpoint, payload in [
            ("quickscan", {"resume_text": "核对源码中的返回值"}),
            ("counterfactual/evaluate", {"question": "这个修改会导致什么结果？", "answer": "结果会变化"}),
            ("labs/run", {"lab_id": "example", "source": "pass"}),
            ("reference/evaluate", {"card_id": "example", "question": "这个方案有哪些限制？", "answer": "需要复核"}),
        ]:
            response = await client.post(f"/api/studio/{endpoint}", json={**payload, "mission_id": mid})
            assert response.status_code == 401
        qs = await client.post(
            "/api/studio/quickscan",
            headers=headers,
            json={
                "mission_id": mid,
                "demo_preset": "demo-agent-platform",
                "resume_text": (
                    "- 通过异步队列和幂等键去重将接口 P99 延迟降低 45%\n"
                    "- 实现 RAG 文档权限过滤与引用闭合，防止已撤销文档泄漏\n"
                    "- 设计工具调用路由与作业提交链路"
                ),
            },
        )
        assert qs.status_code == 200
        assert len(qs.json()["counterfactual_probes"]) >= 2

        # 2. 通过 RAG 家族全部 3 道独立复测 -> 必须点亮 BORA 3.0 Wald SPRT `certified`!
        solutions = {
            "lab-py-rag-closure-retest-1": (
                "def verify_snapshot_citations(current_rev, docs, cited_ids):\n"
                "    info = {d[0]: (d[1], d[2]) for d in docs}\n"
                "    valid, stale, seen = [], [], set()\n"
                "    for cid in cited_ids:\n"
                "        if cid in seen or cid not in info:\n"
                "            continue\n"
                "        seen.add(cid)\n"
                "        rev, st = info[cid]\n"
                "        if rev == current_rev and st == 'reviewed':\n"
                "            valid.append(cid)\n"
                "        else:\n"
                "            stale.append(cid)\n"
                "    return [valid, stale]\n"
            ),
            "lab-py-rag-closure-retest-2": (
                "def propagate_revocation(revoked_ids, records):\n"
                "    bad = set(revoked_ids)\n"
                "    changed = True\n"
                "    while changed:\n"
                "        changed = False\n"
                "        for rec_id, deps in records:\n"
                "            if rec_id not in bad and any(d in bad for d in deps):\n"
                "                bad.add(rec_id)\n"
                "                changed = True\n"
                "    return [rec_id for rec_id, _ in records if rec_id in bad]\n"
            ),
            "lab-py-rag-closure-retest-3": (
                "def resolve_opaque_chunk_ids(saved_chunks, submitted_ids):\n"
                "    by_id = {c[0]: c[1] for c in saved_chunks}\n"
                "    matched, unknown, seen = [], [], set()\n"
                "    for raw in submitted_ids:\n"
                "        key = str(raw).strip()\n"
                "        if key in seen:\n"
                "            continue\n"
                "        seen.add(key)\n"
                "        if key in by_id:\n"
                "            matched.append(by_id[key])\n"
                "        else:\n"
                "            unknown.append(key)\n"
                "    return [matched, unknown]\n"
            ),
        }
        last_update = None
        for lid, code in solutions.items():
            r = await client.post("/api/studio/labs/run", headers=headers, json={"lab_id": lid, "source": code, "mission_id": mid, "hinted": False})
            assert r.status_code == 200
            assert r.json()["passed"] is True
            last_update = r.json()["skill_track_update"]

        assert last_update is not None
        assert last_update["status"] == "certified"
        assert last_update["clean_correct"] == 3

        # 3. 刷新恢复状态 -> 体检数据仍在，BORA 显示 rag=certified，图谱里已有节点消绿!
        state = (await client.get(f"/api/studio/state/{mid}", headers=headers)).json()
        assert state["scan_result"] is not None
        assert state["bora"]["skill_tracks"]["rag"]["status"] == "certified"
        assert len(state["passed_lab_ids"]) == 3

        # 4. 导出完整诊断与简历改写报告
        rep = (await client.get(f"/api/studio/report/{mid}", headers=headers)).json()
        assert "RAG 检索与引用闭合" in rep["summary"]["certified_skills"]
        assert len(rep["resume_rewrites"]) >= 1
        review = rep["source_review"]
        assert review["origin"] == "example"
        assert [row["claim"] for row in review["claims"]] == [audit["claim"] for audit in qs.json()["audits"]]
        assert all(row["claim"] in rep["markdown"] for row in review["claims"])
        assert all("url" not in span for row in review["claims"] for span in row["evidence"])
        assert "# ProofPilot 砺知" in rep["markdown"]

    await db_manager.close()


@pytest.mark.asyncio
async def test_per_claim_excerpts_use_complete_lines_from_one_pinned_file(monkeypatch):
    import base64

    from proofpilot.domain.evidence import snapshot
    from proofpilot.domain.repository_adapters import GitHubAdapter

    path = "src/scale #1.py"
    commit = "c" * 40
    lines = [
        "# license", "", "def increase(number):", "    return number + 1", "",
        "def decrease(number):",
        *[f"    number -= 1  # {'bound ' * 11}{index}" for index in range(75)],
        "    return number", "", f"def oversized(): return '{'x' * 5000}'",
    ]
    source = "\n".join(lines).encode()
    blob = "b" * 40
    root = "https://api.github.com/repos/team/project"
    handlers = {
        f"{root}/commits/HEAD": httpx.Response(200, json={"sha": commit}),
        f"{root}/git/trees/{commit}?recursive=1": httpx.Response(200, json={
            "tree": [{"path": path, "type": "blob", "sha": blob, "size": len(source)}],
            "truncated": False,
        }),
        f"{root}/git/blobs/{blob}": httpx.Response(200, json={"encoding": "base64", "content": base64.b64encode(source).decode()}),
    }
    adapter = GitHubAdapter()
    monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda request: handlers[str(request.url)])))
    monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
    claims = ["increase", "decrease", "oversized"]
    result = await snapshot("https://github.com/team/project", "increase decrease", individual_claims=claims)
    assert [audit["claim"] for audit in result["claim_audits"]] == claims
    for audit in result["claim_audits"]:
        if audit["claim"] == "oversized":
            assert all(span["symbol"] != "oversized" for span in audit["evidence"])
            continue
        span = next(s for s in audit["evidence"] if s["symbol"] == audit["claim"])
        start, end = span["line_start"], span["line_end"]
        assert start == (3 if audit["claim"] == "increase" else 6)
        assert span["excerpt"] == "\n".join(lines[start - 1 : end])
        assert span["url"] == f"https://github.com/team/project/blob/{commit}/src/scale%20%231.py#L{start}-L{end}"
        if audit["claim"] == "decrease":
            assert start < end < len(lines)
