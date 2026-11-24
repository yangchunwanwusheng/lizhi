"""ProofPilot Studio 2.0 旗舰接口：60 秒极速体检、反事实双审面试、BORA 3.0 驾驶舱、Mini-Agent 实验台、标杆对照与 Memory。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.domain import evidence as evidence_mod
from proofpilot.domain import memory as memory_mod
from proofpilot.domain import service
from proofpilot.domain.bora import BoraActionCandidate, bora_v3_recommend
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.counterfactual import generate_counterfactual_probes
from proofpilot.domain.llm_client import evaluate_counterfactual_answer
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS
from proofpilot.domain.reference_cards import list_reference_cards
from proofpilot.domain.retrieval import audit_claim_evidence, retrieve_from_local_files
from proofpilot.domain.sandbox_runner import execute as sandbox_execute

router = APIRouter(prefix="/studio", tags=["ProofPilot Studio 2.0"])

# 内置 2 个零网络依赖的高真实感开源标杆样例（方便评委与开源用户 1 秒体验 60 秒体检与反事实追问！）
BUILTIN_DEMO_REPOS: dict[str, dict[str, Any]] = {
    "demo-agent-platform": {
        "name": "order-agent-platform（内置真实 Agent 订单与 RAG 项目样例）",
        "repo_url": "https://github.com/proofpilot-demo/order-agent-platform",
        "commit": "a9f4c21e",
        "default_claims": [
            "基于 FastAPI + PostgreSQL + ARQ 构建订单 Agent 平台，通过异步任务队列和幂等键去重将接口 P99 延迟降低 45%",
            "实现 RAG 文档权限过滤与引用闭合机制，确保已撤销文档不会泄漏到回答上下文",
            "设计工具调用路由与作业提交链路，保障并发重试与崩溃后的状态一致性",
        ],
        "files": {
            "src/agent/worker_commit.py": (
                "async def dispatch_order_job(db, queue, order, request_id, fingerprint):\n"
                "    \"\"\"持久化订单并投递到异步 Worker 执行，校验请求幂等指纹。\"\"\"\n"
                "    existing = await db.find_receipt(order.mission_id, request_id)\n"
                "    if existing is not None:\n"
                "        if existing.fingerprint != fingerprint:\n"
                "            raise ConflictError('相同 request_id 但参数指纹不一致')\n"
                "        return existing.order_id\n"
                "    db.add(order)\n"
                "    await db.commit()\n"
                "    await queue.enqueue(order.id, timeout=15)\n"
                "    return order.id\n"
            ),
            "src/rag/retriever.py": (
                "def search_authorized_chunks(chunks, user_id, query_terms):\n"
                "    \"\"\"按归属与文档状态过滤 RAG 候选片段。\"\"\"\n"
                "    # 典型纸面防御：仅排除 revoked，漏掉 deleted/draft 态\n"
                "    candidates = [\n"
                "        c for c in chunks\n"
                "        if c['owner_id'] == user_id and c['status'] != 'revoked'\n"
                "    ]\n"
                "    scored = []\n"
                "    for c in candidates:\n"
                "        hits = sum(1 for t in query_terms if t in c['text'].lower())\n"
                "        if hits > 0:\n"
                "            scored.append((hits, c))\n"
                "    scored.sort(key=lambda pair: -pair[0])\n"
                "    return [c for _, c in scored[:5]]\n"
            ),
            "src/tools/router.py": (
                "def invoke_tool(session, tool_name, target_user_id, payload):\n"
                "    \"\"\"工具路由与权限守卫：限制单次调用超时与重试边界。\"\"\"\n"
                "    if tool_name not in session.allowed_tools:\n"
                "        raise PermissionError('工具未授权')\n"
                "    if target_user_id and target_user_id != session.user_id:\n"
                "        raise PermissionError('检测到跨用户越权调用')\n"
                "    if session.remaining_calls <= 0:\n"
                "        raise QuotaError('超出工具调用配额')\n"
                "    return session.client.post(f'/tools/{tool_name}', json=payload, timeout=10)\n"
            ),
        },
    },
    "demo-http-client": {
        "name": "py-http-transport（内置 HTTP 超时与重定向内核样例）",
        "repo_url": "https://github.com/proofpilot-demo/py-http-transport",
        "commit": "3c7baaa0",
        "default_claims": [
            "封装 HTTP 连接池适配器，精细区分连接超时与读取超时配置，避免慢响应拖垮线程池",
            "实现重定向解析与循环跳数保护，防止 301/302 重定向死循环",
        ],
        "files": {
            "src/http/adapters.py": (
                "def send_request(pool, request, timeout=None):\n"
                "    \"\"\"区分 connect/read timeout 并通过底层连接池发送 HTTP 请求。\"\"\"\n"
                "    if isinstance(timeout, tuple):\n"
                "        connect_t, read_t = timeout\n"
                "    else:\n"
                "        connect_t, read_t = timeout, timeout\n"
                "    if connect_t is not None and connect_t <= 0:\n"
                "        raise ValueError('connect timeout must be positive')\n"
                "    return pool.urlopen(request.method, request.url, timeout=(connect_t, read_t))\n"
            ),
            "src/http/redirects.py": (
                "def resolve_redirects(session, response, max_redirects=30):\n"
                "    \"\"\"追踪 301/302 Location 头并限制最大跳数。\"\"\"\n"
                "    history = []\n"
                "    while response.is_redirect:\n"
                "        if len(history) >= max_redirects:\n"
                "            raise TooManyRedirects('Exceeded max redirects')\n"
                "        next_url = response.headers.get('location')\n"
                "        if not next_url:\n"
                "            break\n"
                "        history.append(response)\n"
                "        response = session.send(next_url, timeout=15)\n"
                "    return response, history\n"
            ),
        },
    },
}


class QuickScanRequest(BaseModel):
    resume_text: str = Field(min_length=5, max_length=20000)
    repo_url: str = Field(default="", max_length=300)
    demo_preset: str | None = Field(default=None)


class CounterfactualEvalRequest(BaseModel):
    question: str = Field(min_length=5, max_length=4000)
    answer: str = Field(min_length=2, max_length=8000)
    unified_diff: str = Field(default="", max_length=8000)
    deterministic_oracle: str = Field(default="", max_length=4000)
    expected_reasoning_points: list[str] = Field(default_factory=list)
    evidence_id: str = Field(default="cf-code-1", max_length=64)


class LabRunRequest(BaseModel):
    lab_id: str = Field(min_length=2, max_length=80)
    source: str = Field(min_length=1, max_length=20000)


class MemoryCreateRequest(BaseModel):
    category: str = Field(default="correction")
    content: str = Field(min_length=2, max_length=1000)
    source_ref: str = Field(default="user_input", max_length=120)


def _split_claims(text: str) -> list[str]:
    parts = [line.strip(" -•*0123456789.、\t") for line in text.splitlines() if len(line.strip()) >= 8]
    if not parts:
        parts = [text.strip()]
    return parts[:6]


def _build_evidence_graph(audits: list[dict[str, Any]], probes: list[dict[str, Any]]) -> dict[str, Any]:
    """为前端 AntV G6 交互式证据图谱生成节点与三态关系边。"""
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_nodes: set[str] = set()

    def _add_node(nid: str, label: str, ntype: str, status: str, meta: dict[str, Any] | None = None) -> None:
        if nid in seen_nodes:
            return
        seen_nodes.add(nid)
        nodes.append({"id": nid, "label": label, "type": ntype, "status": status, "meta": meta or {}})

    for idx, audit in enumerate(audits):
        cid = f"claim-{idx + 1}"
        risk = audit["risk_type"]
        _add_node(cid, f"主张 {idx + 1}: {audit['claim'][:24]}...", "claim", risk, {"full_text": audit["claim"], "headline": audit["headline"]})
        for ev in audit.get("evidence") or []:
            fid = f"file-{ev['path']}"
            sid = f"sym-{ev['path']}:{ev['symbol']}"
            _add_node(fid, ev["path"].rsplit("/", 1)[-1], "file", "verified", {"path": ev["path"]})
            _add_node(sid, ev["symbol"], "symbol", risk, ev)
            edges.append({"source": cid, "target": sid, "relation": "paper_armor" if risk == "paper_armor" else "supports", "label": "纸面防御" if risk == "paper_armor" else "代码锚定"})
            edges.append({"source": sid, "target": fid, "relation": "defined_in", "label": f"L{ev['line_start']}-{ev['line_end']}"})

    for probe in probes:
        pid = probe["probe_id"]
        sid = f"sym-{probe['path']}:{probe['symbol']}"
        _add_node(pid, f"反事实探针: {probe['mutation_label']}", "probe", "probe", probe)
        if sid in seen_nodes:
            edges.append({"source": sid, "target": pid, "relation": "mutates", "label": "反事实变异"})

    return {"nodes": nodes, "edges": edges}


@router.get("/demos")
async def list_demos():
    """返回零门槛内置标杆样例，支持 1 秒一键体验 60 秒体检。"""
    return [
        {
            "id": key,
            "name": item["name"],
            "repo_url": item["repo_url"],
            "commit": item["commit"],
            "default_resume": "\n".join(f"- {c}" for c in item["default_claims"]),
            "file_count": len(item["files"]),
        }
        for key, item in BUILTIN_DEMO_REPOS.items()
    ]


@router.post("/quickscan")
async def run_quickscan(body: QuickScanRequest):
    """60 秒简历与代码可信度体检：零登录阻断、实时输出幽灵主张/纸面防御/反事实 Diff 追问与证据图谱。"""
    claims = _split_claims(body.resume_text)
    audits: list[dict[str, Any]] = []
    all_evidence: list[dict[str, Any]] = []

    if body.demo_preset and body.demo_preset in BUILTIN_DEMO_REPOS:
        preset = BUILTIN_DEMO_REPOS[body.demo_preset]
        files = preset["files"]
        commit = preset["commit"]
        repo_url = preset["repo_url"]
        repo_name = preset["name"]
        for claim in claims:
            units = retrieve_from_local_files(files, claim, top_k=3)
            audit = audit_claim_evidence(claim, units, has_benchmark_files=False, has_test_files=False)
            audits.append(audit.to_dict(commit=commit, repo_url=repo_url))
            for u in units:
                all_evidence.append(u.to_evidence_dict(commit=commit, repo_url=repo_url))
        retrieval_mode = "bilingual_ast_graph_v2 (builtin_demo)"
    elif body.repo_url.strip():
        try:
            snap = await evidence_mod.snapshot(body.repo_url.strip(), "\n".join(claims))
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"仓库读取失败：{exc}") from None
        repo_url = snap["url"]
        repo_name = snap["repository"]
        commit = snap["commit"]
        retrieval_mode = snap["retrieval_mode"]
        all_evidence = snap["evidence"]
        # 为每条主张分别从已获取代码片段中执行独立风险体检
        local_map = {ev["path"]: ev["excerpt"] for ev in all_evidence}
        for claim in claims:
            units = retrieve_from_local_files(local_map, claim, top_k=3)
            audit = audit_claim_evidence(claim, units, has_benchmark_files=False, has_test_files=False)
            audits.append(audit.to_dict(commit=commit, repo_url=repo_url))
    else:
        # 仅粘贴简历无仓库 -> 同样识别量化幽灵主张并给出可核验提示
        repo_url = ""
        repo_name = "未关联仓库（仅简历主张预检）"
        commit = "none"
        retrieval_mode = "resume_only_triage"
        for claim in claims:
            audit = audit_claim_evidence(claim, [], has_benchmark_files=False, has_test_files=False)
            audits.append(audit.to_dict())

    probes = [p.to_dict() for p in generate_counterfactual_probes(all_evidence, max_probes=3)]
    graph = _build_evidence_graph(audits, probes)

    risk_summary = {
        "ghost_claim": sum(1 for a in audits if a["risk_type"] == "ghost_claim"),
        "paper_armor": sum(1 for a in audits if a["risk_type"] == "paper_armor"),
        "vibe_blindspot": sum(1 for a in audits if a["risk_type"] == "vibe_blindspot"),
        "verified_implementation": sum(1 for a in audits if a["risk_type"] == "verified_implementation"),
    }
    return {
        "repository": repo_name,
        "repo_url": repo_url,
        "commit": commit,
        "retrieval_mode": retrieval_mode,
        "risk_summary": risk_summary,
        "audits": audits,
        "counterfactual_probes": probes,
        "evidence_graph": graph,
        "recommended_labs": [
            {"id": k, "title": v["title"], "skill": v["skill"], "difficulty": v["difficulty"]}
            for k, v in MINI_AGENT_LABS.items()
            if v["split"] == "train"
        ],
    }


@router.post("/counterfactual/evaluate")
async def eval_counterfactual(body: CounterfactualEvalRequest):
    """对反事实代码变异追问执行 Critic-Verifier 双审核验。"""
    return await evaluate_counterfactual_answer(
        question=body.question,
        answer=body.answer,
        unified_diff=body.unified_diff,
        deterministic_oracle=body.deterministic_oracle,
        expected_points=body.expected_reasoning_points,
        evidence_id=body.evidence_id,
    )


@router.get("/labs")
async def list_labs():
    """列出全部 Mini-Agent Python 故障修复实验与独立复测（含 Buggy Starter，隐藏标准答案与测试用例预期）。"""
    all_labs = {**MINI_AGENT_LABS}
    if "agent-python-idempotent-deliveries" in TASKS:
        all_labs["agent-python-idempotent-deliveries"] = TASKS["agent-python-idempotent-deliveries"]
    result = []
    for lab_id, spec in all_labs.items():
        result.append(
            {
                "id": lab_id,
                "title": spec["title"],
                "skill": spec["skill"],
                "skill_id": spec.get("skill_id", "permissions-recovery"),
                "family_id": spec["family_id"],
                "split": spec["split"],
                "difficulty": spec["difficulty"],
                "expected_minutes": spec["expected_minutes"],
                "independent_retest": bool(spec.get("independent_retest")),
                "prompt": spec["prompt"],
                "starter": spec.get("starter", ""),
                "hint": spec.get("hint", "") if spec["split"] == "train" else "",
                "test_count": len(spec.get("tests") or []),
            }
        )
    return {"labs": result}


@router.post("/labs/run")
async def run_lab(body: LabRunRequest):
    """在隔离沙盒中真实执行 Python Mini-Agent 故障修复代码，返回逐用例 Pass/Fail 与失败 Diff。"""
    task = MINI_AGENT_LABS.get(body.lab_id) or TASKS.get(body.lab_id)
    if task is None or task.get("kind") != "python":
        raise HTTPException(status_code=404, detail="实验题不存在")
    return await sandbox_execute(task, body.source)


@router.get("/reference-cards")
async def get_reference_cards(skill_id: str | None = None):
    """获取 openJiuwen JiuwenSwarm / Agent Core / CodeSearch / DeepSeek Harness 标杆架构对照卡。"""
    return {"cards": list_reference_cards(skill_id)}


@router.get("/bora/{mission_id}")
async def bora_v3_cockpit(mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """获取任务的 BORA 3.0 实时双轨驾驶舱（8 域先修 DAG + 成长轨 + SPRT 认证轨 + VoI/Cost 决策）。"""
    mission = await service.owned(db, mission_id, user.id)
    detail_data = await service.detail(db, mission)
    records = detail_data.get("records") or []

    observations: list[dict[str, Any]] = []
    seen_tasks: set[str] = set()
    for rec in records:
        if rec["kind"] == "attempt":
            d = rec["data"]
            tid = d.get("task_id", "")
            seen_tasks.add(tid)
            task_meta = MINI_AGENT_LABS.get(tid) or TASKS.get(tid) or {}
            observations.append(
                {
                    "skill_id": task_meta.get("skill_id") or "permissions-recovery",
                    "kind": "retest" if d.get("independent_retest") else "training",
                    "passed": bool(d.get("passed")),
                    "admissible_retest": bool(d.get("independent_retest")) and d.get("execution") == "completed",
                    "hinted": bool(d.get("hint_level", 0)),
                    "difficulty": d.get("difficulty", "intermediate"),
                }
            )
        elif rec["kind"] == "assessment":
            d = rec["data"]
            observations.append(
                {
                    "skill_id": d.get("skill_id") or "tools-mcp",
                    "kind": "counterfactual",
                    "passed": d.get("verdict") in {"supported", "premise_corrected"},
                    "admissible_retest": False,
                    "hinted": False,
                }
            )

    candidates: list[BoraActionCandidate] = []
    for lab_id, spec in MINI_AGENT_LABS.items():
        if lab_id in seen_tasks and spec["split"] == "retest":
            continue
        candidates.append(
            BoraActionCandidate(
                action_id=f"lab:{lab_id}",
                action_type="independent_retest" if spec["split"] == "retest" else "micro_lab",
                skill_id=spec["skill_id"],
                family_id=spec["family_id"],
                title=spec["title"],
                minutes=spec["expected_minutes"],
                est_tokens=0,
                est_executions=1,
                is_clean_retest=bool(spec["independent_retest"]),
                task_id=lab_id,
            )
        )
    for card in list_reference_cards():
        candidates.append(
            BoraActionCandidate(
                action_id=f"ref:{card['id']}",
                action_type="reference_compare",
                skill_id=card["skill_id"],
                family_id=f"compare-{card['skill_id']}",
                title=f"标杆对照 · {card['title']}",
                minutes=5,
                est_tokens=2200,
                est_executions=0,
                metadata={"card_id": card["id"], "project": card["project"]},
            )
        )

    plan_budget = detail_data.get("plan") or {}
    remaining = {
        "minutes": int(plan_budget.get("remaining_minutes", mission.daily_minutes)),
        "tokens": 40_000,
        "executions": 12,
    }
    decision = bora_v3_recommend(observations=observations, candidates=candidates, budget_remaining=remaining)
    return decision.to_dict()


@router.get("/memory/{mission_id}")
async def get_mission_memories(mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    await service.owned(db, mission_id, user.id)
    return {"memories": await memory_mod.list_memories(db, user.id, mission_id)}


@router.post("/memory/{mission_id}", status_code=201)
async def create_mission_memory(
    mission_id: str,
    body: MemoryCreateRequest,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    await service.owned(db, mission_id, user.id)
    return await memory_mod.add_memory(
        db,
        user_id=user.id,
        mission_id=mission_id,
        category=body.category,
        content=body.content,
        source_ref=body.source_ref,
    )


@router.delete("/memory/{mission_id}/{memory_id}")
async def delete_mission_memory(
    mission_id: str,
    memory_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    await service.owned(db, mission_id, user.id)
    ok = await memory_mod.forget_memory(db, user_id=user.id, mission_id=mission_id, memory_id=memory_id)
    if not ok:
        raise HTTPException(status_code=404, detail="记忆条目不存在")
    return {"forgotten": True, "id": memory_id}
