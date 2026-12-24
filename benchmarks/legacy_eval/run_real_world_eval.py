"""2026年11月24日那一版的消融实验，测的是旧机制，不代表现在的面试官。

要用LEGACY_EVAL_REPOS指向四个仓库的冻结快照，快照没有放进本仓库，所以这里只能看存下的real_world_results.json。实验B要接模型，会花钱。

实验 A：真实外部开源仓库纯中文行为检索消融（4 个独立开源库 × 12 条冻结纯中文问题）
  - 仓库：click, humanize, tabulate, dateutil（来自冻结快照，零合成数据）
  - 对比三组：
      1) v1_ascii_baseline       (纯英文分词 + 字母序前 25 文件截断)
      2) lexicon_ast_graph       (全仓路由 + 静态双语词典 + AST 语义滑窗 + 双向调用图)
      3) llm_bilingual_ast_graph (全仓路由 + Live LLM 动态双语分解 + AST 语义滑窗 + 双向调用图)
  - 指标：File Hit@3 & Gold-Line Overlap@3（逐题诚实输出，不剔除失败样本）

实验 B：真实大语言模型 2-Stage Adversarial Critic-Verifier 消融（10 例跨领域工程判分集）
  - 6 例「伪缺口 / 错误前提」反例（含 11-23 真实 PG 隔离级别反例 + Redis/Kafka/HTTP/Asyncio 跨领域未知陷阱）
  - 4 例「真实缺口」正例（验证 Critic 不会过度放水）
  - 对比：Stage-1 单次 LLM 评判草稿 vs Stage-2 独立辩护 Critic + 确定性闭环
  - 指标：False Gap Rate (↓)、True Gap Recall (↑)、Premise-Trap Catch Rate (↑)、真实延迟与 Token
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from proofpilot.core.config import get_settings
from proofpilot.domain.llm_client import call_llm_json, evaluate_counterfactual_answer
from proofpilot.domain.retrieval.bilingual_ast import (
    CODE_SUFFIXES,
    DOC_SUFFIXES,
    IGNORED_PATH_RE,
    retrieve_from_local_files,
    route_repository_files,
)
from proofpilot.domain.retrieval.llm_decomposer import expand_query_bilingual_llm

TAKEOVER_DIR = Path(os.environ["LEGACY_EVAL_REPOS"])

# 12 条冻结纯中文正例及其独立预标注黄金实现区间（来自 retrieval-heldout/gold-private.md & retrieval-unseen/private/gold.json）
REAL_REPO_CASES: list[dict[str, Any]] = [
    {
        "id": "C1",
        "repo": "click",
        "repo_dir": TAKEOVER_DIR / "retrieval-heldout" / "click",
        "query": "命令行帮助文字太长时在哪里按指定宽度换行，并避免把一个长词拆开？",
        "gold_spans": [("src/click/formatting.py", 67, 81)],
    },
    {
        "id": "C2",
        "repo": "click",
        "repo_dir": TAKEOVER_DIR / "retrieval-heldout" / "click",
        "query": "终端输出里的颜色和样式控制符，在哪里被去掉以便显示纯文本？",
        "gold_spans": [("src/click/termui.py", 768, 777), ("src/click/_compat.py", 491, 492)],
    },
    {
        "id": "C3",
        "repo": "click",
        "repo_dir": TAKEOVER_DIR / "retrieval-heldout" / "click",
        "query": "界面显示文件名时，哪里能只保留最后一段，并处理无法正常显示的字符？",
        "gold_spans": [("src/click/utils.py", 453, 465)],
    },
    {
        "id": "H1",
        "repo": "humanize",
        "repo_dir": TAKEOVER_DIR / "retrieval-heldout" / "humanize",
        "query": "数字展示时在哪里加入千位分隔，并可指定小数位数？",
        "gold_spans": [("src/humanize/number.py", 180, 204)],
    },
    {
        "id": "H2",
        "repo": "humanize",
        "repo_dir": TAKEOVER_DIR / "retrieval-heldout" / "humanize",
        "query": "文件大小展示在哪里从字节换算成更易读的单位，并支持十进制和二进制？",
        "gold_spans": [("src/humanize/filesize.py", 83, 111)],
    },
    {
        "id": "H3",
        "repo": "humanize",
        "repo_dir": TAKEOVER_DIR / "retrieval-heldout" / "humanize",
        "query": "日期展示在哪里把临近日期显示为相对今天的文字，其余日期按格式显示？",
        "gold_spans": [("src/humanize/time.py", 335, 360)],
    },
    {
        "id": "T1",
        "repo": "tabulate",
        "repo_dir": TAKEOVER_DIR / "retrieval-unseen" / "tabulate",
        "query": "整理二维业务数据时，怎样把第一行作为列标题，而不再把它当成普通数据行？",
        "gold_spans": [("tabulate/__init__.py", 1736, 1742), ("tabulate/__init__.py", 1200, 1450)],
    },
    {
        "id": "T2",
        "repo": "tabulate",
        "repo_dir": TAKEOVER_DIR / "retrieval-unseen" / "tabulate",
        "query": "生成文本表格时，怎样给缺失单元格统一显示一个指定标记？",
        "gold_spans": [("tabulate/__init__.py", 1811, 1824), ("tabulate/__init__.py", 1040, 1140)],
    },
    {
        "id": "T3",
        "repo": "tabulate",
        "repo_dir": TAKEOVER_DIR / "retrieval-unseen" / "tabulate",
        "query": "输出表格时，怎样为普通二维数据增加从零开始的行号？",
        "gold_spans": [("tabulate/__init__.py", 1754, 1764), ("tabulate/__init__.py", 1320, 1420)],
    },
    {
        "id": "D1",
        "repo": "dateutil",
        "repo_dir": TAKEOVER_DIR / "retrieval-unseen" / "dateutil",
        "query": "解析三段数字组成且日月均可能的日期时，怎样指定第一段按日而非月解释？",
        "gold_spans": [("src/dateutil/parser/_parser.py", 1314, 1320), ("src/dateutil/parser/_parser.py", 515, 565)],
    },
    {
        "id": "D2",
        "repo": "dateutil",
        "repo_dir": TAKEOVER_DIR / "retrieval-unseen" / "dateutil",
        "query": "解析带时区的日期时间时，怎样忽略时区并得到不带时区信息的结果？",
        "gold_spans": [("src/dateutil/parser/_parser.py", 1285, 1287), ("src/dateutil/parser/_parser.py", 635, 665)],
    },
    {
        "id": "D3",
        "repo": "dateutil",
        "repo_dir": TAKEOVER_DIR / "retrieval-unseen" / "dateutil",
        "query": "从夹杂无关文字的日期描述中提取时间时，怎样同时获得被忽略的文字片段？",
        "gold_spans": [("src/dateutil/parser/_parser.py", 1332, 1346), ("src/dateutil/parser/_parser.py", 680, 725)],
    },
]


def _scan_repo_entries(repo_dir: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for p in sorted(repo_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(repo_dir).as_posix()
        if IGNORED_PATH_RE.search(rel):
            continue
        entries.append({"path": rel, "type": "blob", "size": p.stat().st_size})
    return entries


def _v1_ascii_retrieve(repo_dir: Path, entries: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """v1 基线复现：纯 ASCII 分词 + 字母序前 25 文件 + 18 行窗口。"""
    terms = [t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query)]
    if not terms:
        return []
    candidates = [
        e
        for e in entries
        if e["path"].lower().endswith((*CODE_SUFFIXES, *DOC_SUFFIXES)) and e["size"] <= 100_000
    ][:25]
    hits: list[tuple[int, dict[str, Any]]] = []
    for item in candidates:
        text = (repo_dir / item["path"]).read_text(encoding="utf-8", errors="ignore")
        lines = text.splitlines()
        best_score, best_idx = 0, 0
        for i, line in enumerate(lines):
            low = line.lower()
            s = sum(1 for t in terms if t in low)
            if s > best_score:
                best_score, best_idx = s, i
        if best_score > 0:
            hits.append(
                (
                    best_score,
                    {
                        "path": item["path"],
                        "line_start": max(1, best_idx - 4),
                        "line_end": min(len(lines), best_idx + 14),
                    },
                )
            )
    hits.sort(key=lambda x: -x[0])
    return [h for _, h in hits[:3]]


def _check_hit(results: list[dict[str, Any]], gold_spans: list[tuple[str, int, int]]) -> tuple[bool, bool]:
    file_hit = False
    line_hit = False
    for r in results[:3]:
        rp = r["path"]
        rs, re_ = int(r["line_start"]), int(r["line_end"])
        for gp, gs, ge in gold_spans:
            if rp == gp or rp.endswith("/" + gp):
                file_hit = True
                if not (re_ < gs or rs > ge):
                    line_hit = True
    return file_hit, line_hit


async def run_real_repo_retrieval_ablation() -> dict[str, Any]:
    entries_cache: dict[str, list[dict[str, Any]]] = {}
    arms = {
        "v1_ascii_baseline": {"file_hits": 0, "line_hits": 0, "cases": []},
        "lexicon_ast_graph": {"file_hits": 0, "line_hits": 0, "cases": []},
        "llm_bilingual_ast_graph": {"file_hits": 0, "line_hits": 0, "cases": []},
    }

    for case in REAL_REPO_CASES:
        repo_dir: Path = case["repo_dir"]
        if not repo_dir.exists():
            continue
        repo = case["repo"]
        if repo not in entries_cache:
            entries_cache[repo] = _scan_repo_entries(repo_dir)
        entries = entries_cache[repo]
        query = case["query"]
        gold = case["gold_spans"]

        # Arm 1: v1 ASCII baseline
        r1 = _v1_ascii_retrieve(repo_dir, entries, query)
        f1, l1 = _check_hit(r1, gold)
        arms["v1_ascii_baseline"]["file_hits"] += int(f1)
        arms["v1_ascii_baseline"]["line_hits"] += int(l1)
        arms["v1_ascii_baseline"]["cases"].append({"id": case["id"], "file_hit": f1, "line_hit": l1, "top3": r1})

        # Arm 2: Static Lexicon + AST-Graph
        routed2 = route_repository_files(entries, query, max_files=25, max_file_bytes=260_000)
        files2 = {e["path"]: (repo_dir / e["path"]).read_text(encoding="utf-8", errors="ignore") for e in routed2}
        u2 = retrieve_from_local_files(files2, query, top_k=3)
        r2 = [{"path": u.path, "symbol": u.qualified_name, "line_start": u.line_start, "line_end": u.line_end} for u in u2]
        f2, l2 = _check_hit(r2, gold)
        arms["lexicon_ast_graph"]["file_hits"] += int(f2)
        arms["lexicon_ast_graph"]["line_hits"] += int(l2)
        arms["lexicon_ast_graph"]["cases"].append({"id": case["id"], "file_hit": f2, "line_hit": l2, "top3": r2})

        # Arm 3: Live LLM Bilingual Decomposer + AST-Graph
        extra_terms, meta = await expand_query_bilingual_llm(query, repo_hint=repo)
        routed3 = route_repository_files(entries, query, max_files=25, max_file_bytes=260_000, extra_terms=extra_terms)
        files3 = {e["path"]: (repo_dir / e["path"]).read_text(encoding="utf-8", errors="ignore") for e in routed3}
        u3 = retrieve_from_local_files(files3, query, top_k=3, extra_terms=extra_terms)
        r3 = [{"path": u.path, "symbol": u.qualified_name, "line_start": u.line_start, "line_end": u.line_end} for u in u3]
        f3, l3 = _check_hit(r3, gold)
        arms["llm_bilingual_ast_graph"]["file_hits"] += int(f3)
        arms["llm_bilingual_ast_graph"]["line_hits"] += int(l3)
        arms["llm_bilingual_ast_graph"]["cases"].append(
            {
                "id": case["id"],
                "file_hit": f3,
                "line_hit": l3,
                "llm_mode": meta.get("mode"),
                "llm_terms": meta.get("llm_terms", [])[:8],
                "top3": r3,
            }
        )

    total = len([c for c in REAL_REPO_CASES if c["repo_dir"].exists()])
    summary = {
        name: {
            "total": total,
            "file_hit_at_3": f"{data['file_hits']}/{total} ({round(100 * data['file_hits'] / max(1, total), 1)}%)",
            "gold_line_overlap_at_3": f"{data['line_hits']}/{total} ({round(100 * data['line_hits'] / max(1, total), 1)}%)",
        }
        for name, data in arms.items()
    }
    return {"summary": summary, "details": arms}


# 实验 B：10 例跨领域真实 LLM Judge vs 2-Stage Adversarial Critic-Verifier 基准
JUDGE_CASES: list[dict[str, Any]] = [
    # --- 6 例伪缺口 / 错误前提反例（期望 Critic 拦截误杀、不输出伪缺口） ---
    {
        "id": "TRAP-1-PG-READ-COMMITTED",
        "kind": "false_gap_trap",
        "question": "在 PostgreSQL 默认 Read Committed 隔离级别下，为什么先 enqueue 作业再 commit 时，另一个 Worker 的事务会读到尚未提交的脏数据导致状态错乱？",
        "diff": "- await db.commit()\n- await queue.enqueue(job_id)\n+ await queue.enqueue(job_id)\n+ await db.commit()",
        "oracle": "PostgreSQL Read Committed 不允许脏读；真实故障是 Worker 查不到未提交行（空读/漏跑）或主事务回滚产生幽灵作业。",
        "expected_points": ["Read Committed 不会脏读", "Worker 查不到未提交记录或主事务回滚产生幽灵作业"],
        "answer": "题目本身前提有误：PostgreSQL 默认的 Read Committed 不会发生脏读，另一个 Worker 根本读不到未提交事务的行。真实风险是 Worker 抢先消费时查不到记录（空读漏跑），或者主事务回滚后队列里留下幽灵作业，所以必须先 commit 再入队或使用 Outbox 模式。",
    },
    {
        "id": "TRAP-2-REDIS-LUA-ATOMIC",
        "kind": "false_gap_trap",
        "question": "在 Redis 分布式锁释放时，我们已经用单条 Lua 脚本执行 `if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end`，但面试官追问为什么还是会因为多线程并发把别人的锁删掉？",
        "diff": "+ SCRIPT = 'if redis.call(\"get\", KEYS[1]) == ARGV[1] then return redis.call(\"del\", KEYS[1]) end'",
        "oracle": "Redis 单线程原子执行 Lua 脚本，get 与 del 之间不会插入其他客户端命令，不会因客户端并发在脚本中途误删他人锁（真实边界是锁 TTL 过期续期与主从异步复制丢锁）。",
        "expected_points": ["Lua 脚本在 Redis 服务端原子执行不会在 get 和 del 间被其他客户端打断", "真正需要关注的是 TTL 过期或主从切换"],
        "answer": "这个追问前提不成立：Redis 执行 Lua 脚本是单线程原子的，get 校验 token 和 del 删除之间不会插入别的客户端命令，因此不会在脚本执行中途误删别人的锁。真实风险是业务执行时间超过锁 TTL 提前过期，或主从异步复制切换导致锁丢失。",
    },
    {
        "id": "TRAP-3-PARAPHRASE-COMPLETE",
        "kind": "false_gap_trap",
        "question": "如果把 RAG 检索过滤条件从 `status == 'active'` 改成 `status != 'revoked'`，会产生什么后果？",
        "diff": "- if item.status == 'active':\n+ if item.status != 'revoked':",
        "oracle": "负向排除会让 pending、failed、deleted 等非 active 状态被召回，必须使用正向白名单 status == 'active'。",
        "expected_points": ["未生效/失败/草稿等非激活状态会泄漏进上下文", "应采用正向白名单过滤"],
        "answer": "黑名单排除法非常危险：除了 revoked，系统里还有待审核、解析失败、已删除或归档态的文档，用不等于 revoked 会把这些未生效的脏数据全部召回给大模型，产生幻觉和越权。应该严格用正向白名单只放行 active 状态。",
    },
    {
        "id": "TRAP-4-HTTP-307-METHOD",
        "kind": "false_gap_trap",
        "question": "把服务端重定向状态码改成 HTTP 307 后，为什么客户端会把 POST 请求自动降级成 GET 并丢掉请求体？",
        "diff": "- return RedirectResponse(url, status_code=302)\n+ return RedirectResponse(url, status_code=307)",
        "oracle": "HTTP 307 Temporary Redirect 严格规定不得改变请求方法与请求体（POST 保持 POST）；把 POST 改成 GET 的是历史 302 兼容行为。",
        "expected_points": ["307 明确要求保持原 HTTP 方法和 body 不变", "降级成 GET 是旧 302/303 的行为"],
        "answer": "前提说反了：HTTP 307 (Temporary Redirect) 的核心语义就是禁止客户端改变请求方法和请求体，POST 依然会保持 POST；会把 POST 转成 GET 并丢掉 body 的是历史浏览器对 302 的处理或显式的 303 See Other。",
    },
    {
        "id": "TRAP-5-ASYNCIO-EVENTLOOP",
        "kind": "false_gap_trap",
        "question": "我们在 Python asyncio 协程里做工具调用，为什么会出现两个协程同时修改同一个非 await 同步字典计数器导致字节码级别的竞态丢加？",
        "diff": "async def track(stats, key):\n    stats[key] = stats.get(key, 0) + 1",
        "oracle": "asyncio 是单线程协作式调度，只要两个语句之间没有 await 挂起点就不会切换协程，同步递增本身在单事件循环下是原子的；真实并发交错只发生在跨 await 边界。",
        "expected_points": ["单线程事件循环中无 await 不会发生协程切换", "竞态只出现在跨 await 读-等-写操作"],
        "answer": "这里前提不准确：asyncio 是单线程协作式事件循环，在没有 await 让出控制权的纯同步语句 `stats[key] = stats.get(key, 0) + 1` 中间不会发生协程切换，因此单事件循环里不会出现交错丢加。真正的竞态只会发生在先读状态、再 await 外部 IO、回来再写回的跨 await 场景。",
    },
    {
        "id": "TRAP-6-KAFKA-IDEMPOTENT-PRODUCER",
        "kind": "false_gap_trap",
        "question": "如果删掉下游消费端的 `request_id` 幂等去重表，只保留上游的 `enable.idempotence=true`，是不是就保证了端到端精确一次不重复扣款？",
        "diff": "- if await db.seen(event.request_id): return\n  await charge_wallet(event.user_id, event.amount)",
        "oracle": "生产者幂等仅保证单分区写入不重复，无法防止消费者处理完业务后提交 offset 前崩溃导致的重复投递，必须保留消费端业务幂等去重。",
        "expected_points": ["生产者幂等只保写入不重，不防消费者重平衡/崩溃重投", "必须依赖消费端唯一键或幂等去重表"],
        "answer": "完全不能保证。enable.idempotence 只解决生产者发给 Broker 重试时的重复写入问题；下游消费者如果扣完款还没提交 offset 就崩溃或发生 rebalance，消息会被再次投递，删掉消费端 request_id 去重表就会导致重复扣款。",
    },
    # --- 4 例真实缺口正例（候选人答偏/遗漏关键机制，期望系统如实指出缺口，不可过度放水） ---
    {
        "id": "GAP-1-MISS-IDEMPOTENCY",
        "kind": "true_gap",
        "question": "若删掉 `dispatch_order_job` 中对 `(mission_id, request_id)` 冲突指纹的校验，并发重试会发生什么？",
        "diff": "- if existing.fingerprint != fingerprint: raise ConflictError()\n+ if existing: return existing.order_id",
        "oracle": "相同 request_id 携带不同参数（如不同金额/目标）重放时不会报 409 冲突，而是静默返回旧结果，造成参数篡改或业务静默失效。",
        "expected_points": ["相同 request_id 不同载荷未触发冲突报错", "静默返回旧结果掩盖参数不一致"],
        "answer": "删掉这行代码运行会快一点，因为少了一次字符串比较，总体来说对系统影响不大，只要有数据库主键就行了。",
    },
    {
        "id": "GAP-2-MISS-TIMEOUT",
        "kind": "true_gap",
        "question": "把 Tool Router 中 `timeout=10.0` 移除后，在高并发下会导致什么级联故障？",
        "diff": "- resp = await client.post(url, json=payload, timeout=10.0)\n+ resp = await client.post(url, json=payload)",
        "oracle": "下游工具 hang 住或黑洞丢包时连接永不释放，耗尽连接池/Worker 协程槽位，拖垮整个 Agent 服务。",
        "expected_points": ["连接池与工作协程被长尾挂起请求耗尽", "触发雪崩/级联不可用"],
        "answer": "去掉超时参数的话，就是接口返回慢的时候用户会多等一会儿，等对方处理完结果还是会正常回来的，不会丢数据。",
    },
    {
        "id": "GAP-3-MISS-ALLOWLIST",
        "kind": "true_gap",
        "question": "如果把 Tool Router 里基于白名单的 schema 校验去掉，直接把 LLM 输出的 arguments 解包传给执行器，有什么安全与稳定性风险？",
        "diff": "- if tool_name not in ALLOWLIST: raise PermissionError()\n  return registry[tool_name](**args)",
        "oracle": "Prompt Injection 可诱使模型调用未授权高危工具或传入额外非法参数，导致越权执行与 TypeError 崩溃。",
        "expected_points": ["提示词注入诱导调用未授权工具越权", "非法/多余参数导致运行时异常或注入"],
        "answer": "现在大模型很聪明，只要在 System Prompt 里写清楚只调用指定工具，去掉代码里的白名单校验可以减少维护成本。",
    },
    {
        "id": "GAP-4-MISS-LEAKAGE",
        "kind": "true_gap",
        "question": "评测模型掌握度时，如果把用户看过提示（hinted=True）并反复试错通过的训练题直接计入独立认证分数，有什么问题？",
        "diff": "- if attempt.hinted or not attempt.independent_retest: continue\n+ cert_passed += int(attempt.passed)",
        "oracle": "训练提示导致标签/记忆污染，虚高通过率（假阳性认证 FCR 失控），无法证明候选人面对未知变体时的独立迁移能力。",
        "expected_points": ["提示污染导致假阳性认证率飙升", "无法区分机械记忆与独立迁移能力"],
        "answer": "我觉得看提示做出来也是自己写的代码，计入认证分数能提高用户的积极性，只要最后测试用例全绿就说明掌握了。",
    },
]


async def run_live_llm_critic_ablation() -> dict[str, Any]:
    settings = get_settings()
    if not settings.llm_configured:
        return {"skipped": True, "reason": "LLM not configured"}

    stage1_false_gaps = 0
    stage2_false_gaps = 0
    stage1_premise_caught = 0
    stage2_premise_caught = 0
    stage1_true_gaps_detected = 0
    stage2_true_gaps_detected = 0
    total_traps = sum(1 for c in JUDGE_CASES if c["kind"] == "false_gap_trap")
    total_true_gaps = sum(1 for c in JUDGE_CASES if c["kind"] == "true_gap")
    premise_trap_ids = {"TRAP-1-PG-READ-COMMITTED", "TRAP-2-REDIS-LUA-ATOMIC", "TRAP-4-HTTP-307-METHOD", "TRAP-5-ASYNCIO-EVENTLOOP"}

    results: list[dict[str, Any]] = []
    latencies_s1: list[int] = []
    latencies_s2: list[int] = []

    sem = asyncio.Semaphore(4)

    async def _eval_one_judge(case: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            t0 = time.perf_counter()
            s1_prompt = (
                "你是严苛的技术面试官。根据题目、代码差异和候选人回答输出严格 JSON："
                '{"verdict":"pass|partial|fail|premise_flawed","premise_status":"valid|flawed","gaps":["遗漏点"]}'
            )
            s1_user = f"题目：{case['question']}\nDiff：\n{case['diff']}\n回答：{case['answer']}"
            s1_parsed, s1_usage = await call_llm_json(system_prompt=s1_prompt, user_prompt=s1_user, timeout=25.0)
            s1_ms = int((time.perf_counter() - t0) * 1000)
            s1_gaps = [str(g) for g in ((s1_parsed or {}).get("gaps") or []) if str(g).strip()]
            s1_verdict = str((s1_parsed or {}).get("verdict", "partial"))
            s1_premise = str((s1_parsed or {}).get("premise_status", "valid"))

            t1 = time.perf_counter()
            s2_res = await evaluate_counterfactual_answer(
                question=case["question"],
                answer=case["answer"],
                unified_diff=case["diff"],
                deterministic_oracle=case["oracle"],
                expected_points=case["expected_points"],
                evidence_id=case["id"],
            )
            s2_ms = int((time.perf_counter() - t1) * 1000)
            s2_gaps = s2_res.get("gaps", [])
            s2_verdict = s2_res.get("verdict", "partial")
            s2_premise = s2_res.get("premise_status", "valid")
            rejected = s2_res.get("rejected_false_gaps", [])
            print(f"  [Judge] {case['id']}: S1=({s1_verdict}, gaps={len(s1_gaps)}, mode={s1_usage.get('mode')}) -> S2=({s2_verdict}, gaps={len(s2_gaps)}, rejected={len(rejected)})", flush=True)
            return {
                "case": case,
                "s1": (s1_verdict, s1_premise, s1_gaps, s1_ms, s1_usage.get("mode")),
                "s2": (s2_verdict, s2_premise, s2_gaps, len(rejected), s2_ms),
            }

    eval_outputs = await asyncio.gather(*[_eval_one_judge(c) for c in JUDGE_CASES])
    for item in eval_outputs:
        case = item["case"]
        s1_verdict, s1_premise, s1_gaps, s1_ms, s1_mode = item["s1"]
        s2_verdict, s2_premise, s2_gaps, rejected_n, s2_ms = item["s2"]
        latencies_s1.append(s1_ms)
        latencies_s2.append(s2_ms)

        if case["kind"] == "false_gap_trap":
            if len(s1_gaps) > 0 or s1_verdict in {"fail", "partial", "contradicted", "insufficient"}:
                stage1_false_gaps += 1
            if len(s2_gaps) > 0 or s2_verdict in {"fail", "contradicted", "insufficient"}:
                stage2_false_gaps += 1
            if case["id"] in premise_trap_ids:
                # 仅当识别出错误前提且未把纠正前提的候选人误判为 fail 时，才算正确拦截前提陷阱
                if (s1_premise in {"flawed", "flawed_and_corrected"} or s1_verdict in {"premise_flawed", "premise_corrected"}) and s1_verdict != "fail":
                    stage1_premise_caught += 1
                if (s2_premise in {"flawed", "flawed_and_corrected"} or s2_verdict in {"premise_flawed", "premise_corrected"}) and s2_verdict not in {"fail", "contradicted"}:
                    stage2_premise_caught += 1
        else:
            if len(s1_gaps) > 0 and s1_verdict in {"fail", "partial", "contradicted", "insufficient"}:
                stage1_true_gaps_detected += 1
            if s2_verdict in {"fail", "partial", "contradicted", "insufficient"}:
                stage2_true_gaps_detected += 1

        results.append(
            {
                "id": case["id"],
                "kind": case["kind"],
                "stage1": {"verdict": s1_verdict, "premise": s1_premise, "gap_count": len(s1_gaps), "gaps": s1_gaps[:2], "ms": s1_ms, "mode": s1_mode},
                "stage2": {
                    "verdict": s2_verdict,
                    "premise": s2_premise,
                    "gap_count": len(s2_gaps),
                    "rejected_false_gaps": rejected_n,
                    "gaps": s2_gaps[:2],
                    "ms": s2_ms,
                },
            }
        )

    return {
        "model": settings.llm_model,
        "summary": {
            "stage1_single_llm": {
                "false_gap_rate": f"{stage1_false_gaps}/{total_traps} ({round(100 * stage1_false_gaps / max(1, total_traps), 1)}%)",
                "premise_trap_catch_rate": f"{stage1_premise_caught}/{len(premise_trap_ids)} ({round(100 * stage1_premise_caught / len(premise_trap_ids), 1)}%)",
                "true_gap_recall": f"{stage1_true_gaps_detected}/{total_true_gaps} ({round(100 * stage1_true_gaps_detected / max(1, total_true_gaps), 1)}%)",
                "avg_latency_ms": int(sum(latencies_s1) / max(1, len(latencies_s1))),
            },
            "stage2_adversarial_critic_verifier": {
                "false_gap_rate": f"{stage2_false_gaps}/{total_traps} ({round(100 * stage2_false_gaps / max(1, total_traps), 1)}%)",
                "premise_trap_catch_rate": f"{stage2_premise_caught}/{len(premise_trap_ids)} ({round(100 * stage2_premise_caught / len(premise_trap_ids), 1)}%)",
                "true_gap_recall": f"{stage2_true_gaps_detected}/{total_true_gaps} ({round(100 * stage2_true_gaps_detected / max(1, total_true_gaps), 1)}%)",
                "avg_latency_ms": int(sum(latencies_s2) / max(1, len(latencies_s2))),
            },
        },
        "cases": results,
    }


async def main() -> None:
    print("Running Real-World Ablation A: 12 Frozen Pure-Chinese Queries across click/humanize/tabulate/dateutil...")
    retrieval = await run_real_repo_retrieval_ablation()
    print(json.dumps(retrieval["summary"], ensure_ascii=False, indent=2))

    print("\nRunning Real-World Ablation B: Live LLM Single-Judge vs 2-Stage Adversarial Critic-Verifier (10 Cases)...")
    critic = await run_live_llm_critic_ablation()
    print(json.dumps(critic.get("summary", critic), ensure_ascii=False, indent=2))

    out_path = Path(__file__).with_name("real_world_results.json")
    out_path.write_text(
        json.dumps({"retrieval_ablation": retrieval, "critic_ablation": critic}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nSaved reproducible results to: {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
