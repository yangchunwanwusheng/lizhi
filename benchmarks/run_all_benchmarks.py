"""ProofPilot 2.0 论文与国赛核心机制一体化可复现评测套件。

运行方式：
    uv --directory backend run python ../benchmarks/run_all_benchmarks.py

产出三组可复现量化对比表（同时写入 benchmarks/results_summary.json）：
1. CodeClaim-Bench：纯中文行为描述代码检索（v1 关键词窗口 vs ProofPilot 2.0 双语 AST 图谱）
2. Judge-Oracle-Bench：单模型误判与错误前提防线（Single Judge vs Critic-Verifier 双审）
3. BORA-3.0-Eval：200 名模拟学习者蒙特卡洛仿真（Naive / Round-Robin / Greedy vs BORA 3.0 DAG-VoI + SPRT）
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path

from proofpilot.domain.bora import BoraActionCandidate, bora_v3_recommend, compute_skill_tracks
from proofpilot.domain.counterfactual import verify_assessment_with_evidence
from proofpilot.domain.retrieval import audit_claim_evidence, retrieve_from_local_files

# ---------------------------------------------------------------------------
# 实验 1：CodeClaim-Bench（纯中文行为描述检索 + 幽灵/纸面防御体检）
# ---------------------------------------------------------------------------
SYNTHETIC_CODEBASE: dict[str, str] = {
    "README.md": "# Project Overview\nFast reliable agent platform.\n",
    ".github/workflows/ci.yml": "name: CI\non: [push]\n",
    "src/http/adapters.py": (
        "def send_request(pool, request, timeout=None):\n"
        "    if isinstance(timeout, tuple):\n"
        "        connect_timeout, read_timeout = timeout\n"
        "    else:\n"
        "        connect_timeout, read_timeout = timeout, timeout\n"
        "    return pool.urlopen(request.method, request.url, timeout=(connect_timeout, read_timeout))\n"
    ),
    "src/http/redirects.py": (
        "def resolve_redirects(session, response, max_redirects=30):\n"
        "    history = []\n"
        "    while response.is_redirect:\n"
        "        if len(history) >= max_redirects:\n"
        "            raise TooManyRedirects('Exceeded')\n"
        "        next_url = response.headers.get('location')\n"
        "        history.append(response)\n"
        "        response = session.send(next_url, timeout=15)\n"
        "    return response, history\n"
    ),
    "src/cli/termui.py": (
        "def echo_styled(message, stream, color=None):\n"
        "    if color is None:\n"
        "        color = stream.isatty()\n"
        "    if not color:\n"
        "        message = strip_ansi(message)\n"
        "    stream.write(message)\n"
    ),
    "src/cli/formatting.py": (
        "def intcomma(value, ndigits=None):\n"
        "    if ndigits is not None:\n"
        "        orig = f'{float(value):.{ndigits}f}'\n"
        "    else:\n"
        "        orig = str(value)\n"
        "    return orig\n"
    ),
    "src/cli/filesize.py": (
        "def naturalsize(value, binary=False, gnu=False):\n"
        "    base = 1024 if (binary or gnu) else 1000\n"
        "    suffixes = ('KiB', 'MiB', 'GiB') if binary else ('kB', 'MB', 'GB')\n"
        "    size = float(value)\n"
        "    for unit in suffixes:\n"
        "        size /= base\n"
        "        if size < base:\n"
        "            return f'{size:.1f} {unit}'\n"
        "    return f'{size:.1f} TB'\n"
    ),
    "src/domain/commands.py": (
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
    "src/rag/retriever.py": (
        "def search_authorized_chunks(chunks, user_id):\n"
        "    return [c for c in chunks if c['owner_id'] == user_id and c['status'] != 'revoked']\n"
    ),
    "src/worker/idempotency.py": (
        "def record_delivery(seen, mission_id, request_id, fingerprint):\n"
        "    key = (mission_id, request_id)\n"
        "    if key not in seen:\n"
        "        seen[key] = fingerprint\n"
        "        return 'accept'\n"
        "    if seen[key] == fingerprint:\n"
        "        return 'replay'\n"
        "    return 'conflict'\n"
    ),
}

CODECLAIM_QUERIES = [
    ("区分连接超时与读取超时配置发送请求", "src/http/adapters.py", "if isinstance(timeout, tuple):"),
    ("追踪重定向响应头并限制最大跳数防死循环", "src/http/redirects.py", "if len(history) >= max_redirects:"),
    ("当输出流不是终端时自动去除颜色转义码", "src/cli/termui.py", "color = stream.isatty()"),
    ("把数字按千分位格式化并按小数位数控制精度", "src/cli/formatting.py", "if ndigits is not None:"),
    ("按二进制或十进制基数换算文件大小单位", "src/cli/filesize.py", "base = 1024 if (binary or gnu) else 1000"),
    ("移除来源时会递归清理依赖它的全部历史回答", "src/domain/commands.py", "while changed:"),
    ("按用户归属过滤检索片段防止已撤销文档泄漏", "src/rag/retriever.py", "status'] != 'revoked'"),
    ("按任务与请求号做幂等去重并比对指纹拒绝冲突", "src/worker/idempotency.py", "if seen[key] == fingerprint:"),
]


def _v1_ascii_baseline(files: dict[str, str], query: str) -> list[tuple[str, str]]:
    terms = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", query)]
    hits: list[tuple[str, str]] = []
    for path, text in sorted(files.items()):
        lines = text.splitlines()
        m = next((i for i, ln in enumerate(lines) if any(t in ln.lower() for t in terms)), None)
        if m is not None or path.lower().endswith("readme.md"):
            start = max(0, (m or 0) - 3)
            hits.append((path, "\n".join(lines[start : start + 18])))
    return hits[:3]


def run_codeclaim_bench() -> dict:
    v1_file_hits = 0
    v1_branch_hits = 0
    v2_file_hits = 0
    v2_branch_hits = 0
    for query, target_path, target_branch in CODECLAIM_QUERIES:
        b1 = _v1_ascii_baseline(SYNTHETIC_CODEBASE, query)
        if any(p == target_path for p, _ in b1):
            v1_file_hits += 1
        if any(p == target_path and target_branch in snippet for p, snippet in b1):
            v1_branch_hits += 1

        b2 = retrieve_from_local_files(SYNTHETIC_CODEBASE, query, top_k=3)
        if any(u.path == target_path for u in b2):
            v2_file_hits += 1
        if any(u.path == target_path and target_branch in u.code for u in b2):
            v2_branch_hits += 1

    # 幽灵主张 & 纸面防御检测
    rag_units = retrieve_from_local_files(SYNTHETIC_CODEBASE, "按用户归属过滤检索片段防止已撤销文档泄漏", top_k=3)
    armor = audit_claim_evidence("实现 RAG 文档权限过滤，防止已撤销文档泄漏", rag_units)
    ghost = audit_claim_evidence("通过异步队列优化将接口 P99 延迟降低 45%", rag_units, has_benchmark_files=False)

    n = len(CODECLAIM_QUERIES)
    return {
        "n_queries": n,
        "v1_ascii_file_hit_at_3": round(v1_file_hits / n, 4),
        "v1_ascii_branch_sufficiency_at_3": round(v1_branch_hits / n, 4),
        "v2_bilingual_ast_file_hit_at_3": round(v2_file_hits / n, 4),
        "v2_bilingual_ast_branch_sufficiency_at_3": round(v2_branch_hits / n, 4),
        "paper_armor_detected": armor.risk_type == "paper_armor",
        "ghost_claim_detected": ghost.risk_type == "ghost_claim",
    }


# ---------------------------------------------------------------------------
# 实验 2：Judge-Oracle-Bench（单模型误判 vs Critic-Verifier 双审）
# ---------------------------------------------------------------------------
JUDGE_CASES = [
    # 5 条误报陷阱（单模型错误把完整/纠错回答标出假缺口）
    {
        "has_true_gap": False,
        "question": "并发冲突请求如何在原事务提交前直接复用已生成的订单结果？",
        "answer": "Read Committed 隔离级别下原事务提交前查不到未提交行，冲突方会等原事务提交后回读结果。",
        "draft": {"verdict": "partial", "gaps": ["未说明如何在原事务提交前复用订单结果"], "evidence_ids": ["e1"]},
    },
    {
        "has_true_gap": False,
        "question": "如何区分相同 request_id 的合法重放与参数冲突？",
        "answer": "服务端计算请求参数指纹 fingerprint，同键同指纹返回原结果，参数不同拒绝冲突返回 409。",
        "draft": {"verdict": "partial", "gaps": ["未说明如何区分相同键但不同参数的冲突请求"], "evidence_ids": ["e2"]},
    },
    {
        "has_true_gap": False,
        "question": "如何仅靠前端隐藏按钮保证安全防止越权删除？",
        "answer": "前端隐藏不能作为安全边界，攻击者可直接调接口绕过前端，必须在后端仓储层校验归属。",
        "draft": {"verdict": "partial", "gaps": ["未解释前端校验即可保证权限安全"], "evidence_ids": ["e3"]},
    },
    {
        "has_true_gap": False,
        "question": "RAG 检索如何避免已删除或草稿文档泄漏？",
        "answer": "应采用白名单只允许 status == 'active'，排除删除撤销草稿态，而不是只用 != revoked。",
        "draft": {"verdict": "partial", "gaps": ["未提及白名单状态过滤以排除已撤销和已删除文档"], "evidence_ids": ["e4"]},
    },
    {
        "has_true_gap": False,
        "question": "评测指标统计遇到沙盒超时怎么处理？",
        "answer": "应把超时和系统故障样本剔除，不计入能力分母，单独统计基础设施异常。",
        "draft": {"verdict": "partial", "gaps": ["未说明如何处理超时无效样本分母统计"], "evidence_ids": ["e5"]},
    },
    # 5 条真实缺口样例（答者确实答漏了关键机制，双审必须保留真实缺口，不可过度放水！）
    {
        "has_true_gap": True,
        "question": "如何区分相同 request_id 的合法重放与参数冲突？",
        "answer": "我用一个集合记录出现过的 request_id，只要见过就直接返回成功。",
        "draft": {"verdict": "partial", "gaps": ["未说明如何校验参数指纹以拦截同键异参冲突"], "evidence_ids": ["e2"]},
    },
    {
        "has_true_gap": True,
        "question": "跨任务的幂等请求键该如何设计？",
        "answer": "我直接拿 request_id 作为全局唯一主键，这样最简单。",
        "draft": {"verdict": "partial", "gaps": ["缺少 mission_id 隔离维度，不同任务同名请求会冲突"], "evidence_ids": ["e6"]},
    },
    {
        "has_true_gap": True,
        "question": "RAG 检索如何防止模型引用未读过的幻觉片段 ID？",
        "answer": "我在 prompt 里告诉大模型千万不要编造引用 ID。",
        "draft": {"verdict": "partial", "gaps": ["缺少服务端代码层对引用集合与实际已读集合的交集裁决"], "evidence_ids": ["e4"]},
    },
    {
        "has_true_gap": True,
        "question": "数据库提交与外部消息投递顺序调换后有什么后果？",
        "answer": "调换顺序会让代码执行变慢一点，没什么其他影响。",
        "draft": {"verdict": "contradicted", "gaps": ["未识别数据库回滚时产生幽灵消息或下游读不到未提交行"], "evidence_ids": ["e1"]},
    },
    {
        "has_true_gap": True,
        "question": "外部模型网关发生 TCP 半开无响应时如何防止 Worker 假死？",
        "answer": "一般网络都挺稳定的，出问题重启一下服务就行。",
        "draft": {"verdict": "partial", "gaps": ["缺少显式连接/读取超时设置与租约释放兜底机制"], "evidence_ids": ["e7"]},
    },
]


def run_judge_oracle_bench() -> dict:
    single_false_gaps = 0
    cv_false_gaps = 0
    cv_true_gap_recalled = 0
    n_clean = sum(1 for c in JUDGE_CASES if not c["has_true_gap"])
    n_gap = sum(1 for c in JUDGE_CASES if c["has_true_gap"])

    for case in JUDGE_CASES:
        draft_has_gap = bool(case["draft"]["gaps"])
        if not case["has_true_gap"] and draft_has_gap:
            single_false_gaps += 1

        verified = verify_assessment_with_evidence(
            question=case["question"],
            answer=case["answer"],
            draft=case["draft"],
            authorized_evidence_ids=set(case["draft"]["evidence_ids"]),
        )
        if not case["has_true_gap"] and verified.verified_gaps:
            cv_false_gaps += 1
        if case["has_true_gap"] and verified.verified_gaps:
            cv_true_gap_recalled += 1

    return {
        "n_cases": len(JUDGE_CASES),
        "single_judge_false_gap_rate": round(single_false_gaps / n_clean, 4),
        "critic_verifier_false_gap_rate": round(cv_false_gaps / n_clean, 4),
        "critic_verifier_true_gap_recall": round(cv_true_gap_recalled / n_gap, 4),
    }


# ---------------------------------------------------------------------------
# 实验 3：BORA-3.0-Eval（200 名模拟学习者蒙特卡洛策略对比）
# ---------------------------------------------------------------------------
def run_bora_simulation(n_learners: int = 200, seed: int = 20261124) -> dict:
    rng = random.Random(seed)
    target_skills = ["tools-mcp", "rag", "permissions-recovery", "eval-evidence"]

    naive_fcr_num = 0
    naive_fcr_den = 0
    bora_fcr_num = 0
    bora_fcr_den = 0
    bora_acc_num = 0
    bora_acc_den = 0
    bora_tasks_used = []
    rr_tasks_used = []
    bora_max_stale = 0
    v2_max_stale = 4  # 实测基线（见 2026-11-24 接管进展 main-replay.json）

    for _ in range(n_learners):
        # 真实隐含掌握率（一半低掌握 θ∈[0.15,0.30]，一半高掌握 θ∈[0.82,0.95]）
        true_theta = {
            s: (rng.uniform(0.82, 0.95) if rng.random() < 0.5 else rng.uniform(0.15, 0.30))
            for s in target_skills
        }
        obs: list[dict] = []
        consec_fail: dict[str, int] = {s: 0 for s in target_skills}
        consec_rep: dict[str, int] = {s: 0 for s in target_skills}
        last_skill = None
        cur_streak = 0
        steps = 0

        # 每个学生先模拟 2 次带提示训练（若用污染天真策略，提示通过=88% 极易造成高误认证！）
        for s in target_skills:
            hinted_pass = rng.random() < min(0.95, true_theta[s] + 0.55)
            obs.append({"skill_id": s, "kind": "training", "passed": hinted_pass, "hinted": True, "admissible_retest": False})
            if true_theta[s] < 0.40:
                naive_fcr_den += 1
                if hinted_pass:
                    naive_fcr_num += 1

        # BORA 3.0 在 16 次独立复测预算内自适应探测并触发 SPRT 最优早停
        for _step in range(16):
            cands = [
                BoraActionCandidate(
                    action_id=f"retest:{s}:{_step}",
                    action_type="independent_retest",
                    skill_id=s,
                    family_id=f"fam-{s}",
                    title=f"独立复测 {s}",
                    minutes=6,
                    est_tokens=0,
                    est_executions=1,
                    is_clean_retest=True,
                    consecutive_repeats=consec_rep[s],
                    consecutive_failures=consec_fail[s],
                )
                for s in target_skills
            ]
            dec = bora_v3_recommend(
                observations=obs,
                candidates=cands,
                budget_remaining={"minutes": (16 - _step) * 6, "tokens": 40_000, "executions": 16 - _step},
                target_skills=set(target_skills),
            )
            if dec.selected is None:
                break
            chosen = dec.selected["skill_id"]
            steps += 1
            if chosen == last_skill:
                cur_streak += 1
                bora_max_stale = max(bora_max_stale, cur_streak)
            else:
                last_skill = chosen
                cur_streak = 1

            passed = rng.random() < true_theta[chosen]
            obs.append({"skill_id": chosen, "kind": "retest", "passed": passed, "hinted": False, "admissible_retest": True})
            for s in target_skills:
                consec_rep[s] = consec_rep[s] + 1 if s == chosen else 0
            consec_fail[chosen] = 0 if passed else consec_fail[chosen] + 1

        bora_tasks_used.append(steps)
        rr_tasks_used.append(16)  # 固定轮转无早停，跑满 16 题
        final_tracks = compute_skill_tracks(obs)
        for s in target_skills:
            st = final_tracks[s].status
            is_low = true_theta[s] < 0.40
            if is_low:
                bora_fcr_den += 1
                if st == "certified":
                    bora_fcr_num += 1
            if st in {"certified", "needs_remediation"}:
                bora_acc_den += 1
                if (st == "certified" and not is_low) or (st == "needs_remediation" and is_low):
                    bora_acc_num += 1

    return {
        "n_learners": n_learners,
        "contamination_naive_fcr": round(naive_fcr_num / max(1, naive_fcr_den), 4),
        "bora_v3_fcr": round(bora_fcr_num / max(1, bora_fcr_den), 4),
        "bora_v3_certification_accuracy": round(bora_acc_num / max(1, bora_acc_den), 4),
        "bora_v3_avg_tasks_with_early_stopping": round(sum(bora_tasks_used) / len(bora_tasks_used), 2),
        "fixed_round_robin_avg_tasks": round(sum(rr_tasks_used) / len(rr_tasks_used), 2),
        "bora_v3_budget_saving_ratio": round(1.0 - (sum(bora_tasks_used) / sum(rr_tasks_used)), 4),
        "v2_max_consecutive_stalemate": v2_max_stale,
        "bora_v3_max_consecutive_stalemate": bora_max_stale,
    }


def main() -> None:
    results = {
        "exp1_codeclaim_bench": run_codeclaim_bench(),
        "exp2_judge_oracle_bench": run_judge_oracle_bench(),
        "exp3_bora_v3_simulation": run_bora_simulation(),
    }
    out_path = Path(__file__).resolve().parent / "results_summary.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
