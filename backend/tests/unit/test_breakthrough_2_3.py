"""ProofPilot 2.0 突破二 & 突破三全链路验证：BORA 3.0、4 大 Python Mini-Agent 沙盒、标杆对照、QuickScan 与 Memory。"""

from __future__ import annotations

import httpx
import pytest

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain.bora import BoraActionCandidate, bora_v3_recommend, compute_skill_tracks
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS
from proofpilot.domain.sandbox_runner import execute as sandbox_execute


def test_bora_v3_dual_track_and_sprt_certification_convergence():
    """验证 BORA 3.0：提示污染不进入认证轨；4/5 干净独立复测可清晰认证（解决 v1 4/5 仍不可判定痛点）。"""
    # 1. 仅看过提示的训练/复测 -> 成长轨上升，但认证轨严格保持未认证（FCR 受控！）
    contaminated_obs = [
        {"skill_id": "rag", "kind": "training", "passed": True, "hinted": True, "admissible_retest": False},
        {"skill_id": "rag", "kind": "retest", "passed": True, "hinted": True, "admissible_retest": False},
        {"skill_id": "rag", "kind": "retest", "passed": True, "hinted": True, "admissible_retest": False},
    ]
    tracks_c = compute_skill_tracks(contaminated_obs)
    assert tracks_c["rag"].status == "in_progress"
    assert tracks_c["rag"].contaminated_count == 3
    assert tracks_c["rag"].coaching_score > 0.55

    # 2. 4/5 干净独立复测（含 1 次失败）-> SPRT 依然稳定收敛至 certified！
    clean_4_of_5 = [
        {"skill_id": "rag", "kind": "retest", "passed": True, "hinted": False, "admissible_retest": True},
        {"skill_id": "rag", "kind": "retest", "passed": True, "hinted": False, "admissible_retest": True},
        {"skill_id": "rag", "kind": "retest", "passed": False, "hinted": False, "admissible_retest": True},
        {"skill_id": "rag", "kind": "retest", "passed": True, "hinted": False, "admissible_retest": True},
        {"skill_id": "rag", "kind": "retest", "passed": True, "hinted": False, "admissible_retest": True},
    ]
    tracks_ok = compute_skill_tracks(clean_4_of_5)
    assert tracks_ok["rag"].status == "certified"

    # 3. 3/3 全对 -> 3 题即可快速收敛认证（节省时间与 Token！）
    clean_3_of_3 = clean_4_of_5[:2] + [clean_4_of_5[3]]
    assert compute_skill_tracks(clean_3_of_3)["rag"].status == "certified"

    # 4. 0/3 全错 -> 清晰判为 needs_remediation
    clean_0_of_3 = [
        {"skill_id": "tools-mcp", "kind": "retest", "passed": False, "hinted": False, "admissible_retest": True}
        for _ in range(3)
    ]
    assert compute_skill_tracks(clean_0_of_3)["tools-mcp"].status == "needs_remediation"


def test_bora_v3_anti_stalemate_prevents_getting_stuck_on_failing_family():
    """验证 BORA 3.0 防卡死退避：某题族连败时自动切换至未覆盖先修技能，不再像 v2 卡死 4 次。"""
    cands = [
        BoraActionCandidate(
            action_id="a-stuck",
            action_type="micro_lab",
            skill_id="permissions-recovery",
            family_id="fam-idem",
            title="幂等重试（已连续失败 2 次）",
            minutes=8,
            consecutive_repeats=2,
            consecutive_failures=2,
        ),
        BoraActionCandidate(
            action_id="a-prereq",
            action_type="micro_lab",
            skill_id="tools-mcp",
            family_id="fam-tool",
            title="先修：工具权限与 Schema 边界",
            minutes=8,
            consecutive_repeats=0,
            consecutive_failures=0,
        ),
    ]
    decision = bora_v3_recommend(observations=[], candidates=cands, budget_remaining={"minutes": 30, "tokens": 20000, "executions": 5})
    assert decision.selected is not None
    assert decision.selected["action_id"] == "a-prereq"


@pytest.mark.asyncio
async def test_all_three_new_python_mini_agent_labs_pass_and_reject_buggy_starters():
    """验证 3 大新增 Python Mini-Agent 故障实验：Buggy Starter 必须失败，正确修复解必须全用例通过！"""
    # 1. Tool Router Prompt Injection Guard
    t1 = MINI_AGENT_LABS["lab-py-tool-guard-train"]
    buggy1 = await sandbox_execute(t1, t1["starter"])
    assert buggy1["passed"] is False
    fixed1 = (
        "def authorize_tool_calls(session_user, allowed_tools, calls):\n"
        "    results = []\n"
        "    for call_id, tool_name, target_user_id, args_dict in calls:\n"
        "        if tool_name not in allowed_tools:\n"
        "            results.append([call_id, 'denied', 'tool_not_allowed'])\n"
        "            continue\n"
        "        if target_user_id and target_user_id != session_user:\n"
        "            results.append([call_id, 'denied', 'cross_user_injection'])\n"
        "            continue\n"
        "        if any(k.startswith('_') for k in args_dict.keys()):\n"
        "            results.append([call_id, 'denied', 'invalid_arg'])\n"
        "            continue\n"
        "        results.append([call_id, 'allowed', session_user])\n"
        "    return results\n"
    )
    ok1 = await sandbox_execute(t1, fixed1)
    assert ok1["passed"] is True

    # 2. RAG Revocation & Citation Closure
    t2 = MINI_AGENT_LABS["lab-py-rag-closure-train"]
    buggy2 = await sandbox_execute(t2, t2["starter"])
    assert buggy2["passed"] is False
    fixed2 = (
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
    ok2 = await sandbox_execute(t2, fixed2)
    assert ok2["passed"] is True

    # 3. Eval Anti-Contamination Denominator Audit
    t3 = MINI_AGENT_LABS["lab-py-eval-audit-train"]
    buggy3 = await sandbox_execute(t3, t3["starter"])
    assert buggy3["passed"] is False
    fixed3 = (
        "def audit_eval_summary(attempts):\n"
        "    clean_passed = 0\n"
        "    clean_total = 0\n"
        "    infra_failed = 0\n"
        "    contaminated = 0\n"
        "    seen = set()\n"
        "    for task_id, phase, execution, passed, hinted in attempts:\n"
        "        if execution != 'completed':\n"
        "            infra_failed += 1\n"
        "            continue\n"
        "        if phase != 'retest' or hinted or task_id in seen:\n"
        "            contaminated += 1\n"
        "            seen.add(task_id)\n"
        "            continue\n"
        "        seen.add(task_id)\n"
        "        clean_total += 1\n"
        "        if passed:\n"
        "            clean_passed += 1\n"
        "    return {'clean_passed': clean_passed, 'clean_total': clean_total, 'infra_failed': infra_failed, 'contaminated': contaminated}\n"
    )
    ok3 = await sandbox_execute(t3, fixed3)
    assert ok3["passed"] is True


@pytest.mark.asyncio
async def test_studio_quickscan_counterfactual_memory_and_bora_endpoints(tmp_path):
    """端到端验证 Studio 2.0 全部旗舰接口（QuickScan / 反事实双审 / BORA 3.0 / 标杆卡 / Memory）。"""
    db_file = (tmp_path / "studio.db").as_posix()
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{db_file}")
    await db_manager.create_tables()

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. 零登录 60 秒体检（内置样例）
        qs = await client.post(
            "/api/studio/quickscan",
            json={
                "resume_text": "- 通过异步队列和幂等去重将接口 P99 延迟降低 45%\n- 实现 RAG 文档权限过滤，确保已撤销文档不泄漏\n- 设计工具调用路由与作业提交链路",
                "demo_preset": "demo-agent-platform",
            },
        )
        assert qs.status_code == 200
        body = qs.json()
        assert body["risk_summary"]["ghost_claim"] >= 1
        assert body["risk_summary"]["paper_armor"] >= 1
        assert len(body["counterfactual_probes"]) >= 2
        assert len(body["evidence_graph"]["nodes"]) >= 4

        # 2. 标杆架构对照卡（含 JiuwenSwarm 与 openJiuwen CodeSearch 补丁）
        refs = await client.get("/api/studio/reference-cards")
        assert refs.status_code == 200
        assert any("JiuwenSwarm" in c["project"] for c in refs.json()["cards"])

        # 3. 体验登录 -> 创建任务 -> BORA 3.0 驾驶舱 + Agent Memory 读写与一键遗忘
        token = (await client.post("/api/auth/demo")).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        mid = (
            await client.post(
                "/api/proofpilot/missions",
                headers=headers,
                json={"title": "Agent 冲刺", "role_id": "agent-app-dev", "daily_minutes": 45},
            )
        ).json()["id"]

        bora = await client.get(f"/api/studio/bora/{mid}", headers=headers)
        assert bora.status_code == 200
        assert bora.json()["policy_version"] == "bora-v3-dag-voi"
        assert bora.json()["selected"] is not None

        mem_add = await client.post(
            f"/api/studio/memory/{mid}",
            headers=headers,
            json={"category": "correction", "content": "缓存模块由队友负责，我主要实现了幂等提交与工具路由"},
        )
        assert mem_add.status_code == 201
        mem_id = mem_add.json()["id"]
        assert len((await client.get(f"/api/studio/memory/{mid}", headers=headers)).json()["memories"]) == 1
        assert (await client.delete(f"/api/studio/memory/{mid}/{mem_id}", headers=headers)).status_code == 200
        assert len((await client.get(f"/api/studio/memory/{mid}", headers=headers)).json()["memories"]) == 0

    await db_manager.close()
