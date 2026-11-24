"""ProofPilot 2.0 突破一核心验证：双语 AST 检索、幽灵主张体检、反事实代码变异与 Critic-Verifier 双审。"""

from __future__ import annotations

from proofpilot.domain.counterfactual import generate_counterfactual_probes, verify_assessment_with_evidence
from proofpilot.domain.retrieval import audit_claim_evidence, retrieve_from_local_files, route_repository_files


def test_bilingual_ast_retrieval_solves_pure_chinese_query_and_preserves_branch_condition():
    """纯中文描述无需英文函数名也能命中实现，且完整保留前置分支条件（不截断第 198 行）。"""
    repo_files = {
        "README.md": "# Demo Repo\nInstall with pip install demo.\n",
        ".github/workflows/ci.yml": "name: CI\non: [push]\n",
        "src/demo/formatting.py": (
            "def intcomma(value, ndigits=None):\n"
            "    \"\"\"Convert an integer to a string containing commas every three digits.\"\"\"\n"
            "    if ndigits is not None:\n"
            "        orig = f'{float(value):.{ndigits}f}'\n"
            "    else:\n"
            "        orig = str(value)\n"
            "    return orig\n"
        ),
        "src/demo/commands.py": (
            "async def remove_dependents(db, rows, removed):\n"
            "    changed = True\n"
            "    while changed:\n"
            "        changed = False\n"
            "        for row in rows:\n"
            "            refs = set(row.data.get('evidence_ids', []))\n"
            "            if row.id not in removed and refs.intersection(removed):\n"
            "                removed.add(row.id)\n"
            "                changed = True\n"
            "    for row in rows:\n"
            "        if row.id in removed:\n"
            "            await db.delete(row)\n"
        ),
    }
    # 纯中文查询 1：无任何英文函数名
    hits1 = retrieve_from_local_files(repo_files, "移除来源时会递归清理依赖它的历史回答记录", top_k=3)
    assert hits1
    assert hits1[0].path == "src/demo/commands.py"
    assert hits1[0].symbol == "remove_dependents"
    assert "while changed:" in hits1[0].code

    # 纯中文查询 2：千分位数字格式化，必须完整保留前置 if ndigits 分支
    hits2 = retrieve_from_local_files(repo_files, "把数字按千分位加逗号格式化，并按小数位数控制精度", top_k=3)
    assert hits2
    assert hits2[0].symbol == "intcomma"
    assert "if ndigits is not None:" in hits2[0].code


def test_full_tree_router_does_not_drop_late_alphabetical_core_files():
    """打破按字母前 25 文件截断：排在第 70 位的核心源码必须进入精读列表。"""
    entries = [{"path": f"docs/guide_{i:03d}.md", "type": "blob", "size": 2000} for i in range(65)]
    entries.append({"path": "src/click/termui.py", "type": "blob", "size": 18000})
    entries.append({"path": "src/click/formatting.py", "type": "blob", "size": 12000})
    routed = route_repository_files(entries, "当输出不是终端时自动去除 ANSI 颜色转义码", max_files=10)
    paths = [item["path"] for item in routed]
    assert "src/click/termui.py" in paths[:3]


def test_claim_auditor_flags_ghost_claim_and_paper_armor():
    """体检器准确识别量化幽灵主张与纸面防御（如负向状态过滤）。"""
    units = retrieve_from_local_files(
        {
            "src/rag/filter.py": (
                "def list_active_docs(docs):\n"
                "    # 危险：只排除 revoked，漏掉 deleted 和 draft\n"
                "    return [d for d in docs if d['status'] != 'revoked']\n"
            )
        },
        "实现 RAG 检索过滤，确保已撤销文档不泄漏",
        top_k=3,
    )
    armor_audit = audit_claim_evidence("实现 RAG 检索过滤，确保已撤销文档不泄漏", units, has_benchmark_files=False)
    assert armor_audit.risk_type == "paper_armor"
    assert armor_audit.paper_armor_signals

    ghost_audit = audit_claim_evidence("通过 RAG 检索缓存优化将 P99 延迟降低 40%", units, has_benchmark_files=False)
    assert ghost_audit.risk_type == "ghost_claim"
    assert "40%" in ghost_audit.headline


def test_counterfactual_mutator_generates_actionable_git_diff_and_oracle():
    """反事实变异引擎针对真实提交/投递代码自动生成红绿 Diff 与确定性因果锚点。"""
    evidence = [
        {
            "path": "src/worker/jobs.py",
            "symbol": "submit_order_job",
            "line_start": 40,
            "excerpt": (
                "async def submit_order_job(db, queue, order):\n"
                "    db.add(order)\n"
                "    await db.commit()\n"
                "    await queue.enqueue(order.id)\n"
                "    return order.id\n"
            ),
        },
        {
            "path": "src/rag/retriever.py",
            "symbol": "authorized_chunks",
            "line_start": 12,
            "excerpt": (
                "def authorized_chunks(chunks):\n"
                "    return [c for c in chunks if c.status == 'active']\n"
            ),
        },
    ]
    probes = generate_counterfactual_probes(evidence, max_probes=3)
    assert len(probes) == 2
    assert probes[0].mutation_type == "order_swap"
    assert "+    await queue.enqueue(order.id)" in probes[0].unified_diff
    assert "-    await queue.enqueue(order.id)" in probes[0].unified_diff
    assert probes[1].mutation_type == "guard_weaken"
    assert "status != 'revoked'" in probes[1].after_code


def test_critic_verifier_fixes_nov23_false_gap_regression_cases():
    """直接复现并攻克 2026-11-23 验收暴露的两类单模型误判顽疾！"""
    # 反例 1：错误事务前提（答者正确纠正 Read Committed 下需等原事务提交后再回读）
    res1 = verify_assessment_with_evidence(
        question="请解释并发冲突请求如何在原事务提交前直接复用已生成的订单结果？",
        answer="在 PostgreSQL Read Committed 隔离级别下，原事务未提交前另一连接查不到未提交行；唯一键冲突方会等待原事务提交后再回读结果。",
        draft={
            "verdict": "partial",
            "summary": "答者未解释如何在原事务提交前复用订单。",
            "strengths": ["提到了唯一键等待"],
            "gaps": ["未说明如何在原事务提交前直接复用订单结果"],
            "evidence_ids": ["ev-1"],
            "next_step": "补充提交前读取方案",
        },
        authorized_evidence_ids={"ev-1"},
    )
    assert res1.verdict == "premise_corrected"
    assert res1.premise_status == "flawed_and_corrected"
    assert res1.verified_gaps == []
    assert len(res1.rejected_false_gaps) == 1
    assert res1.next_step == ""

    # 反例 2：答者原话已明确说明参数指纹区分冲突，单模型仍误报遗漏
    res2 = verify_assessment_with_evidence(
        question="收到相同 request_id 的请求时如何区分合法重放与参数冲突？",
        answer="我们会计算请求载荷的参数指纹 fingerprint，相同键且指纹一致返回原结果，参数不同则直接返回 409 拒绝冲突。",
        draft={
            "verdict": "partial",
            "summary": "回答基本清晰，但有缺漏。",
            "strengths": ["提到了幂等键"],
            "gaps": ["未说明如何区分相同键但不同参数的冲突请求"],
            "evidence_ids": ["ev-2"],
            "next_step": "补充参数比对逻辑",
        },
        authorized_evidence_ids={"ev-2"},
    )
    assert res2.verified_gaps == []
    assert len(res2.rejected_false_gaps) == 1
    assert res2.next_step == ""
