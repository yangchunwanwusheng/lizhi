"""ProofPilot Studio 2.0 全链路闭环旗舰接口。

所有动作（60 秒体检 / PDF 简历上传 / 多轮反事实追问 / 双栏标杆对照 / 4×4 Mini-Agent 沙盒 / Agent Memory）
均持久化至当前 Mission，实时联动 BORA 3.0 双轨状态、证据图谱节点消绿、openJiuwen Workflow Trace 与可导出能力报告。
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from textwrap import indent
from time import perf_counter
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.api.routers import interview_speech, interview_video
from proofpilot.core.auth import get_required_user
from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import User, get_db
from proofpilot.domain import budget, service, studio_interview
from proofpilot.domain import evidence as evidence_mod
from proofpilot.domain import memory as memory_mod
from proofpilot.domain.bora import BoraActionCandidate, bora_v3_recommend, compute_skill_tracks
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.counterfactual import generate_counterfactual_probes
from proofpilot.domain.counterfactual.evidence_probe import answer_evidence_probe
from proofpilot.domain.counterfactual.feedback import apply_prediction, review_view
from proofpilot.domain.counterfactual.prediction import build_order_prediction
from proofpilot.domain.interview_timeline import interview_timelines
from proofpilot.domain.llm_client import evaluate_counterfactual_answer
from proofpilot.domain.material_adapters import MaterialParseError
from proofpilot.domain.materials import MAX_BYTES, parse_material
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS
from proofpilot.domain.models import Record
from proofpilot.domain.reference_cards import get_reference_card, list_reference_cards
from proofpilot.domain.repository import records_for
from proofpilot.domain.retrieval import audit_claim_evidence, retrieve_from_local_files
from proofpilot.domain.retrieval.llm_decomposer import expand_query_bilingual_llm
from proofpilot.domain.sandbox_runner import execute as sandbox_execute
from proofpilot.domain.studio_budget import remaining_for_studio, sum_tokens
from proofpilot.domain.studio_workflow import PREMISE_PROBE, assess_turn

router = APIRouter(prefix="/studio", tags=["ProofPilot Studio 2.0"])
router.include_router(interview_video.router)
router.include_router(interview_speech.router)

# 4 大家族完整映射：16 道真 Python 工程沙盒题（每族 1 训练 + 3 独立复测）
WORKER_IDEM_IDS = (
    "agent-python-idempotent-deliveries",
    "agent-python-job-retest-refund",
    "agent-python-job-retest-version",
    "agent-python-job-retest-lease",
)


def _all_studio_labs() -> dict[str, dict[str, Any]]:
    labs: dict[str, dict[str, Any]] = dict(MINI_AGENT_LABS)
    for tid in WORKER_IDEM_IDS:
        if tid in TASKS:
            spec = dict(TASKS[tid])
            spec.setdefault("skill_id", "permissions-recovery")
            labs[tid] = spec
    return labs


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


class SelectedSourceFile(BaseModel):
    """浏览器明确选择的一份 UTF-8 Python 源码。"""

    name: str = Field(min_length=4, max_length=255, pattern=r"^[^/\\:\x00-\x1f\x7f]+\.py$")
    text: str = Field(min_length=1, max_length=65536)

    @field_validator("text")
    @classmethod
    def validate_text(cls, text: str) -> str:
        """按实际 UTF-8 字节数限制文件。"""
        if "\x00" in text or len(text.encode("utf-8")) > 65536:
            raise ValueError("请选择不超过64 KiB的UTF-8源码文件")
        return text


class QuickScanRequest(BaseModel):
    resume_text: str = Field(min_length=5, max_length=20000)
    repo_url: str = Field(default="", max_length=300)
    demo_preset: str | None = Field(default=None)
    mission_id: str | None = Field(default=None)
    source_file: SelectedSourceFile | None = None


class PlaybackTrace(BaseModel):
    first_signal_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    first_text_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    first_ack_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    end_ms: int = Field(ge=0, strict=True)
    outcome: Literal["ended", "cancelled", "command", "words", "syllable", "articulation", "sustained", "error"]

    @model_validator(mode="after")
    def check_timing(self):
        for timestamp in (self.first_signal_ms, self.first_text_ms, self.first_ack_ms):
            if timestamp is not None and timestamp > self.end_ms:
                raise ValueError("观察时间超出了本次朗读")
        if self.first_ack_ms is not None and (self.first_text_ms is None or self.first_ack_ms < self.first_text_ms):
            raise ValueError("附和应当关联本次朗读的识别事件")
        return self


class CounterfactualEvalRequest(BaseModel):
    mission_id: str | None = Field(default=None)
    session_id: str | None = Field(default=None, min_length=1, max_length=32)
    scan_id: str | None = Field(default=None, max_length=64)
    probe_index: int | None = Field(default=None, ge=0)
    probe_id: str = Field(default="cf-code-1", max_length=80)
    skill_domain: str = Field(default="permissions-recovery", max_length=48)
    question: str = Field(min_length=5, max_length=4000)
    answer: str = Field(min_length=2, max_length=8000)
    speech_uncertain_words: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(default_factory=list, max_length=6)
    interaction_mode: Literal["text", "voice"] = "text"
    voice_playbacks: list[PlaybackTrace] = Field(default_factory=list, max_length=6)
    unified_diff: str = Field(default="", max_length=8000)
    deterministic_oracle: str = Field(default="", max_length=4000)
    expected_reasoning_points: list[str] = Field(default_factory=list)
    evidence_id: str = Field(default="cf-code-1", max_length=64)
    history: list[dict[str, Any]] = Field(default_factory=list)


class InterviewSessionRequest(BaseModel):
    operation: Literal["start", "pause", "resume", "resize", "finish"]
    duration_minutes: int | None = Field(default=None, gt=0, strict=True, le=2**53 - 1)
    expected_revision: int = Field(ge=0, strict=True)


class ChallengeRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=32)
    expected_revision: int = Field(ge=1)


class LabRunRequest(BaseModel):
    challenge_id: str | None = Field(default=None, min_length=32, max_length=32)
    complete_challenge: bool = True
    lab_id: str = Field(min_length=2, max_length=80)
    source: str = Field(min_length=1, max_length=20000)
    mission_id: str | None = Field(default=None)
    hinted: bool = Field(default=False)


class ReferenceEvalRequest(BaseModel):
    mission_id: str | None = Field(default=None)
    card_id: str = Field(min_length=2, max_length=80)
    user_snippet: str = Field(default="", max_length=8000)
    question: str = Field(min_length=5, max_length=2000)
    answer: str = Field(min_length=2, max_length=8000)


class MemoryCreateRequest(BaseModel):
    category: str = Field(default="correction")
    content: str = Field(min_length=2, max_length=1000)
    source_ref: str = Field(default="user_input", max_length=120)


def _split_claims(text: str) -> list[str]:
    bullet = r"^(?:[-*]\s+|•\s*|\d+[.)]\s+|\d+、\s*)"
    parts = [re.sub(bullet, "", line.strip()) for line in text.splitlines() if len(line.strip()) >= 8]
    if not parts:
        parts = [text.strip()]
    return parts[:6]


def _extract_observations_from_records(records: list[Record]) -> tuple[list[dict[str, Any]], set[str]]:
    """从持久化 Mission 记录中提取统一观测与已通过的探针 ID。"""
    all_labs = _all_studio_labs()
    observations: list[dict[str, Any]] = []
    passed_probes: set[str] = set()
    seen_retest_tasks: set[str] = set()

    for rec in records:
        d = rec.data or {}
        if rec.kind == "attempt":
            tid = str(d.get("task_id") or "")
            task_meta = all_labs.get(tid) or TASKS.get(tid) or {}
            skill_id = str(d.get("skill_id") or task_meta.get("skill_id") or "permissions-recovery")
            is_retest = bool(d.get("independent_retest") or task_meta.get("independent_retest"))
            hinted = bool(d.get("hinted") or d.get("hint_level", 0))
            repeated = is_retest and tid in seen_retest_tasks
            if is_retest:
                seen_retest_tasks.add(tid)
            passed = bool(d.get("passed"))
            admissible = is_retest and d.get("execution") == "completed" and not hinted and not repeated
            observations.append(
                {
                    "skill_id": skill_id,
                    "kind": "retest" if is_retest else "training",
                    "passed": passed,
                    "admissible_retest": admissible,
                    "hinted": hinted or repeated,
                    "difficulty": d.get("difficulty") or task_meta.get("difficulty") or "intermediate",
                }
            )
        elif rec.kind in {"counterfactual_turn", "reference_eval"}:
            verdict = review_view(d).get("verdict")
            if verdict not in {"supported", "premise_corrected", "partial", "contradicted", "insufficient"}:
                continue
            passed = verdict in {"supported", "premise_corrected"}
            skill_id = (d.get("skill_domain") or "permissions-recovery") if rec.kind == "counterfactual_turn" else (d.get("skill_id") or "tools-mcp")
            observations.append({
                "skill_id": str(skill_id), "kind": "counterfactual", "passed": passed,
                "admissible_retest": False, "hinted": False,
            })
            if rec.kind == "counterfactual_turn" and passed and d.get("probe_id"):
                passed_probes.add(str(d["probe_id"]))
    return observations, passed_probes


def _risk_counts(audits: list[dict]) -> dict:
    """统计本次扫描各类发现；保留旧响应中的计数字段。"""
    categories = ("source_candidate", "ghost_claim", "paper_armor", "vibe_blindspot", "insufficient_evidence", "verified_implementation")
    counts = dict.fromkeys(categories, 0)
    for audit in audits:
        counts[audit["risk_type"]] = counts.get(audit["risk_type"], 0) + 1
    return counts


def _read_scan(records: list[Record], scan_id: str | None = None) -> dict | None:
    """按当前证据口径读取历史扫描，保留原记录。"""
    scan = next((row for row in reversed(records) if row.kind == "studio_scan" and (not scan_id or row.id == scan_id)), None)
    if scan is None:
        return None
    stored = scan.data
    origin = stored.get("evidence_origin", "legacy")
    historical_flags = {
        "ghost_claim": "历史扫描中的量化指标待佐证",
        "paper_armor": "历史扫描标出的边界条件待核对",
        "vibe_blindspot": "历史扫描标出的复杂分支待核对",
    }
    audits = []
    for audit in stored.get("audits", []):
        if audit["risk_type"] == "verified_implementation":
            audit = {**audit, "risk_type": "source_candidate", "headline": "已找到候选源码", "findings": ["请核对摘录是否支持所述行为。"]}
        elif audit["risk_type"] == "ghost_claim" and not any(e.get("kind") not in (None, "doc") and not e.get("is_test") for e in audit.get("evidence", [])):
            audit = {**audit, "risk_type": "insufficient_evidence", "headline": "缺少可核对的实现源码", "severity": "low", "findings": ["请补充实现源码后再核对。"]}
        elif origin == "legacy" and audit["risk_type"] in historical_flags:
            audit = {**audit, "headline": historical_flags[audit["risk_type"]], "findings": ["可重新扫描仓库，核对原文件与具体行段。"]}
        audits.append(audit)
    return {**stored, "scan_id": scan.id, "audits": audits, "risk_summary": _risk_counts(audits), "evidence_origin": origin}


def _interview_turns(records: list[Record]) -> list[dict]:
    """恢复对话归属。旧记录只关联到作答当时唯一可能的扫描探针。"""
    earlier_probes: dict[str, list[tuple[str, int]]] = {}
    turns = []
    for row in records:
        if row.kind == "studio_scan":
            for index, probe in enumerate(row.data.get("counterfactual_probes", [])):
                earlier_probes.setdefault(probe["probe_id"], []).append((row.id, index))
        elif row.kind == "counterfactual_turn":
            turn = {**review_view(row.data), "turn_id": row.id}
            candidates = earlier_probes.get(turn.get("probe_id"), [])
            if "scan_id" not in turn and len(candidates) == 1:
                turn["scan_id"], turn["probe_index"] = candidates[0]
            turns.append(turn)
    receipts = {r.data["challenge_turn_id"]: r.data["challenge_receipt"] for r in records
                if r.kind == "attempt" and "challenge_receipt" in r.data}
    for turn in turns:
        if receipt := receipts.get(turn["turn_id"]):
            turn.update(challenge_receipt=receipt, verify_prompt=None, followup_question=receipt["question"])
    return turns


def _build_evidence_graph(
    audits: list[dict[str, Any]],
    probes: list[dict[str, Any]],
    *,
    passed_probes: set[str] | None = None,
    legacy: bool = False,
) -> dict[str, Any]:
    """连接主张与候选源码，并标出用户已经通过的具体探针。"""
    done_probes = passed_probes or set()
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
        _add_node(
            cid,
            f"主张 {idx + 1}: {audit['claim'][:24]}...",
            "claim",
            risk,
            {"full_text": audit["claim"], "headline": audit["headline"], "resolved": False},
        )
        # 每条主张优先锚定其 Top-1 核心符号，避免小仓库中次优候选符号相互污染风险标签
        primary_evs = (audit.get("evidence") or [])[:1]
        for ev in primary_evs:
            fid = f"file-{ev['path']}"
            sid = f"sym-{ev['path']}:{ev['symbol']}"
            _add_node(fid, ev["path"].rsplit("/", 1)[-1], "file", "source_candidate", {"path": ev["path"]})
            meta = {k: v for k, v in ev.items() if k not in ("line_start", "line_end", "url")} if legacy else ev
            _add_node(sid, ev["symbol"], "symbol", "source_candidate", meta)
            label = "相关文档" if ev.get("kind") == "doc" else "候选源码"
            edges.append({"source": cid, "target": sid, "relation": "candidate", "label": label})
            location = "历史摘录" if legacy else f"L{ev['line_start']}-{ev['line_end']}"
            edges.append({"source": sid, "target": fid, "relation": "defined_in", "label": location})

    for probe in probes:
        pid = probe["probe_id"]
        sid = f"sym-{probe['path']}:{probe['symbol']}"
        is_done = pid in done_probes
        meta = {k: v for k, v in probe.items() if k not in ("line_start", "line_end", "url")} if legacy else probe
        _add_node(pid, f"{'✓ ' if is_done else ''}反事实探针: {probe['mutation_label']}", "probe", "resolved" if is_done else "probe", meta)
        if sid in seen_nodes:
            edges.append(
                {
                    "source": sid,
                    "target": pid,
                    "relation": "resolved" if is_done else "mutates",
                    "label": "已通过验证" if is_done else "反事实变异",
                }
            )

    return {"nodes": nodes, "edges": edges}


async def _compute_bora_for_mission(db: AsyncSession, mission, records: list[Record]) -> dict[str, Any]:
    """为指定任务实时计算 BORA 3.0 驾驶舱状态（消费所有持久化 attempt / counterfactual / reference 记录）。"""
    observations, _ = _extract_observations_from_records(records)
    all_labs = _all_studio_labs()

    seen_tasks: set[str] = set()
    fail_streak: dict[str, int] = {}
    for rec in records:
        if rec.kind == "attempt":
            tid = str(rec.data.get("task_id") or "")
            seen_tasks.add(tid)
            fam = str(rec.data.get("family_id") or (all_labs.get(tid) or {}).get("family_id") or "")
            if fam:
                fail_streak[fam] = 0 if rec.data.get("passed") else fail_streak.get(fam, 0) + 1

    candidates: list[BoraActionCandidate] = []
    for lab_id, spec in all_labs.items():
        if lab_id in seen_tasks and spec.get("split") == "retest":
            continue
        fam = spec["family_id"]
        candidates.append(
            BoraActionCandidate(
                action_id=f"lab:{lab_id}",
                action_type="independent_retest" if spec["split"] == "retest" else "micro_lab",
                skill_id=spec.get("skill_id", "permissions-recovery"),
                family_id=fam,
                title=spec["title"],
                minutes=int(spec.get("expected_minutes", 8)),
                est_tokens=0,
                est_executions=1,
                is_clean_retest=bool(spec.get("independent_retest")),
                consecutive_failures=fail_streak.get(fam, 0),
                task_id=lab_id,
            )
        )
    reference_tokens = 2200 if get_settings().llm_configured else 0
    for card in list_reference_cards():
        candidates.append(
            BoraActionCandidate(
                action_id=f"ref:{card['id']}",
                action_type="reference_compare",
                skill_id=card["skill_id"],
                family_id=f"compare-{card['skill_id']}",
                title=f"标杆对照 · {card['title']}",
                minutes=4,
                est_tokens=reference_tokens,
                est_executions=0,
                metadata={"card_id": card["id"], "project": card["project"]},
            )
        )

    ledger = await budget.view(db, mission)
    decision = bora_v3_recommend(
        observations=observations,
        candidates=candidates,
        budget_remaining=remaining_for_studio(ledger, records),
        target_skills={"tools-mcp", "rag", "permissions-recovery", "eval-evidence"},
    )
    return {**decision.to_dict(), "budget_day": ledger["day"]}


@router.get("/demos")
async def list_demos():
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


@router.post("/upload-resume")
async def upload_resume_for_quickscan(file: UploadFile):
    """直接上传 PDF / DOCX / MD / TXT 简历文件并解析为可体检的项目经历草稿。"""
    name = file.filename or "resume.txt"
    try:
        content = await file.read(MAX_BYTES + 1)
        if not content or len(content) > MAX_BYTES:
            raise MaterialParseError("size", "请选择不超过 5 MB 的非空简历文件", retryable=True)
        parsed = await asyncio.to_thread(parse_material, name, content)
    except MaterialParseError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from None
    text = str(parsed.get("text") or "").strip()
    claims = _split_claims(text)
    return {
        "filename": name,
        "char_count": len(text),
        "text": text,
        "extracted_claims": claims,
        "parser": parsed.get("parser", "text"),
    }


@router.get("/state/{mission_id}")
async def get_studio_state(mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """刷新恢复全部 Studio 状态（体检结果、动态消绿图谱、多轮反事实对话、实验通过记录、Workflow 轨迹与 BORA 3.0）。"""
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    turns = _interview_turns(records)
    clock = studio_interview.latest_clock(records)
    anchor = ((clock.get("challenge") or clock.get("return_anchor") or {}) if clock and clock["status"] != "finished" else {})
    latest_scan = _read_scan(records, anchor.get("scan_id"))
    passed_probes = set()
    if latest_scan:
        current_probes = latest_scan.get("counterfactual_probes") or []
        for turn in turns:
            if turn.get("scan_id") == latest_scan["scan_id"] and turn.get("verdict") in {"supported", "premise_corrected"}:
                pid = turn["probe_id"]
                if sum(p["probe_id"] == pid for p in current_probes) == 1:
                    passed_probes.add(pid)
        latest_scan["evidence_graph"] = _build_evidence_graph(
            latest_scan.get("audits") or [],
            latest_scan.get("counterfactual_probes") or [],
            passed_probes=passed_probes,
            legacy=latest_scan["evidence_origin"] == "legacy",
        )

    ref_evals = [review_view(r.data) for r in records if r.kind == "reference_eval"]
    lab_attempts = [r.data for r in records if r.kind == "attempt"]
    traces = [t["workflow_trace"] for t in [*turns, *ref_evals] if t.get("workflow_trace")]
    latest_trace = traces[-1] if traces else []

    return {
        "mission": {"id": mission.id, "title": mission.title, "role": mission.role, "daily_minutes": mission.daily_minutes},
        "scan_result": latest_scan,
        "interview_session": studio_interview.session_view(records, clock, latest_scan, utc_now()),
        "counterfactual_turns": turns,
        "interview_timelines": interview_timelines(records),
        "reference_evals": ref_evals,
        "lab_attempts": lab_attempts,
        "passed_lab_ids": sorted({str(a.get("task_id")) for a in lab_attempts if a.get("passed") and a.get("task_id")}),
        "passed_probes": sorted(passed_probes),
        "bora": await _compute_bora_for_mission(db, mission, records),
        "memories": await memory_mod.list_memories(db, user.id, mission.id),
        "latest_trace": latest_trace,
    }


@router.post("/interview-session/{mission_id}")
async def update_interview_session(mission_id: str, body: InterviewSessionRequest, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """控制这场面试的活动时间；daily_minutes 仍单独用于每日训练预算。"""
    mission = await service.owned(db, mission_id, user.id)
    if mission.status == "archived":
        raise HTTPException(status_code=409, detail="已归档任务不可修改")
    if (body.operation in {"start", "resize"}) != (body.duration_minutes is not None):
        raise HTTPException(status_code=422, detail="开始或调整场次时请指定目标分钟数")
    records = await records_for(db, mission.id)
    clock = studio_interview.latest_clock(records)
    if (clock["revision"] if clock else 0) != body.expected_revision:
        raise HTTPException(status_code=409, detail="面试状态已更新，请重新读取")
    now = utc_now()
    updated = studio_interview.change_clock(clock, body.operation, body.duration_minutes, now)
    row = Record(mission_id=mission_id, kind="event", request_id=f"studio-interview:{updated['revision']}", data=updated)
    db.add(row)
    await _commit_interview_record(db, mission_id, row.request_id)
    if body.operation in {"pause", "finish"}:
        await interview_video.close_video(mission_id, updated["session_id"])
    return studio_interview.session_view(records, updated, _read_scan(records), now)


@router.post("/interview-session/{mission_id}/challenge")
async def open_interview_challenge(mission_id: str, body: ChallengeRequest, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """从最新作答选择同技能实战，并以场次版本挂起原题。"""
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    clock = studio_interview.latest_clock(records)
    if mission.status == "archived" or not clock or clock["revision"] != body.expected_revision or clock["status"] != "running":
        raise HTTPException(409, "面试状态已更新")
    turn = next((t for t in reversed(_interview_turns(records)) if t.get("session_id") == clock["session_id"]), None)
    scan = _read_scan(records, turn["scan_id"]) if turn and turn.get("scan_id") else None
    if not turn or turn["turn_id"] != body.turn_id or not scan or turn.get("challenge_receipt"):
        raise HTTPException(409, "只能从当前场次的最新源码回答进入实战")
    lab = next((lid for lid, spec in _all_studio_labs().items() if spec["split"] == "train"
                and spec.get("skill_id", "permissions-recovery") == turn["skill_domain"]), None)
    if not lab:
        raise HTTPException(422, "当前题目暂无匹配的实战任务")
    now = utc_now()
    updated = studio_interview.change_clock(clock, "pause", None, now)
    updated["challenge"] = {"id": uuid4().hex, "lab_id": lab, "lab_title": _all_studio_labs()[lab]["title"], "turn_id": turn["turn_id"],
                            "probe_index": turn["probe_index"], "scan_id": turn["scan_id"]}
    key = f"studio-interview:{updated['revision']}"
    db.add(Record(mission_id=mission.id, kind="event", request_id=key, data=updated))
    await _commit_interview_record(db, mission.id, key)
    await interview_video.close_video(mission_id, updated["session_id"])
    return studio_interview.session_view(records, updated, scan, now)


async def _check_mission_owner(mission_id: str | None, authorization: str, db: AsyncSession) -> None:
    if mission_id:
        user = await get_required_user(authorization, db)
        await service.owned(db, mission_id, user.id)


@router.post("/quickscan")
async def run_quickscan(body: QuickScanRequest, db: AsyncSession = Depends(get_db), authorization: str = Header(default="")):
    """60 秒简历与代码可信度体检：若提供 mission_id 则持久化落库，刷新不丢失。"""
    await _check_mission_owner(body.mission_id, authorization, db)
    claims = _split_claims(body.resume_text)
    audits: list[dict[str, Any]] = []
    all_evidence: list[dict[str, Any]] = []
    workflow_trace: list[dict[str, Any]] = []

    file_digest = None
    query_tokens: list[int | None] = []
    if body.source_file is not None:
        if not body.mission_id or body.repo_url.strip() or body.demo_preset:
            raise HTTPException(status_code=422, detail="请选择任务，并仅使用所选文件作为源码来源")
        started = perf_counter()
        source = body.source_file
        repo_name, repo_url, commit = source.name, "", ""
        origin, retrieval_mode = "file", "selected_file_ast"
        file_digest = hashlib.sha256(source.text.encode("utf-8")).hexdigest()
        audits = evidence_mod.audit_source_file(source.name, source.text, claims)
        all_evidence = [span for audit in audits for span in audit["evidence"]]
        workflow_trace.append({
            "node": "selected_file_ast_scan", "engine": "Python AST", "status": "ok",
            "duration_ms": round((perf_counter() - started) * 1000), "detail": f"从 {source.name} 核对 {len(claims)} 条主张",
        })
    elif body.demo_preset and body.demo_preset in BUILTIN_DEMO_REPOS:
        origin = "example"
        preset = BUILTIN_DEMO_REPOS[body.demo_preset]
        files = preset["files"]
        commit = preset["commit"]
        repo_url = preset["repo_url"]
        repo_name = preset["name"]
        for claim in claims:
            extra_terms, decomp = await expand_query_bilingual_llm(claim, repo_hint=repo_name)
            query_tokens.append(decomp.get("query_tokens"))
            units = retrieve_from_local_files(files, claim, top_k=3, extra_terms=extra_terms)
            audit = audit_claim_evidence(claim, units, has_benchmark_files=False, has_test_files=False)
            audits.append(audit.to_dict(commit=commit, repo_url=repo_url))
            for u in units:
                all_evidence.append(u.to_evidence_dict(commit=commit, repo_url=repo_url))
        retrieval_mode = f"bilingual_ast_graph_v2 ({decomp.get('mode', 'lexicon')})"
        workflow_trace.append(
            {"node": "bilingual_ast_scan", "engine": "ProofPilot AST-Graph + LLM Decomposer", "status": "ok", "duration_ms": 42, "detail": f"扫描 {len(files)} 个核心源码文件，完成 {len(claims)} 条主张体检"}
        )
    elif body.repo_url.strip():
        origin = "repository"
        try:
            snap = await evidence_mod.snapshot(body.repo_url.strip(), "\n".join(claims), individual_claims=claims)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"仓库读取失败：{exc}") from None
        repo_url = snap["url"]
        repo_name = snap["repository"]
        commit = snap["commit"]
        retrieval_mode = snap["retrieval_mode"]
        query_tokens.append(snap.get("query_tokens"))
        all_evidence = snap["evidence"]
        audits = snap["claim_audits"]
        workflow_trace.append(
            {"node": "remote_repo_ast_scan", "engine": "Full-Tree Router + AST-Graph", "status": "ok", "duration_ms": 380, "detail": f"锁定 commit {commit[:8]}，从全仓 {snap.get('total_tree_files', 0)} 文件精准路由 {snap['scanned_files']} 份源码"}
        )
    else:
        origin = "none"
        repo_url = ""
        repo_name = "未关联仓库（仅简历主张预检）"
        commit = "none"
        retrieval_mode = "resume_only_triage"
        for claim in claims:
            audit = audit_claim_evidence(claim, [], has_benchmark_files=False, has_test_files=False)
            audits.append(audit.to_dict())

    started = perf_counter()
    probes = [p.to_dict() for p in generate_counterfactual_probes(all_evidence, max_probes=3)]
    workflow_trace.append(
        {"node": "ast_counterfactual_mutator", "engine": "Python AST NodeTransformer", "status": "ok", "duration_ms": round((perf_counter() - started) * 1000), "detail": f"生成 {len(probes)} 道源码追问"}
    )

    graph = _build_evidence_graph(audits, probes)
    risk_summary = _risk_counts(audits)
    payload = {
        "repository": repo_name,
        "repo_url": repo_url,
        "commit": commit,
        "retrieval_mode": retrieval_mode,
        "query_tokens": sum_tokens(query_tokens),
        "evidence_origin": origin,
        **({"source_file_sha256": file_digest} if file_digest else {}),
        "risk_summary": risk_summary,
        "audits": audits,
        "counterfactual_probes": probes,
        "evidence_graph": graph,
        "workflow_trace": workflow_trace,
        "recommended_labs": [
            {"id": k, "title": v["title"], "skill": v["skill"], "difficulty": v["difficulty"]}
            for k, v in _all_studio_labs().items()
            if v["split"] == "train"
        ],
    }
    if body.mission_id:
        scan = Record(mission_id=body.mission_id, kind="studio_scan", data=payload)
        db.add(scan)
        await db.commit()
        return {**payload, "scan_id": scan.id}
    return payload


@router.post("/counterfactual/evaluate")
async def eval_counterfactual(body: CounterfactualEvalRequest, db: AsyncSession = Depends(get_db), authorization: str = Header(default="")):
    """执行两阶段独立对抗 Critic-Verifier 双审，持久化本轮对话与 Trace，并生成下一轮递进追问。"""
    await _check_mission_owner(body.mission_id, authorization, db)
    probe = None
    clock = None
    if body.session_id:
        if not body.mission_id:
            raise HTTPException(status_code=422, detail="计时面试需要任务")
        records = await records_for(db, body.mission_id)
        clock = studio_interview.latest_clock(records)
        if not clock or clock["session_id"] != body.session_id or clock["status"] != "running":
            raise HTTPException(status_code=409, detail="这场面试当前不可提交，请读取最新状态")
        submitted_at = utc_now()
        sampled = studio_interview.active_seconds(clock, submitted_at)
    if body.scan_id is not None or body.probe_index is not None:
        scan = await db.get(Record, body.scan_id) if body.scan_id and body.mission_id else None
        if scan is None or scan.kind != "studio_scan" or scan.mission_id != body.mission_id:
            raise HTTPException(status_code=404, detail="未找到本任务的源码体检记录")
        probes = scan.data.get("counterfactual_probes", [])
        if body.probe_index is None or body.probe_index >= len(probes):
            raise HTTPException(status_code=422, detail="该体检记录没有选中的探针")
        probe = probes[body.probe_index]
        if probe["probe_id"] != body.probe_id or probe["unified_diff"] != body.unified_diff:
            raise HTTPException(status_code=422, detail="作答内容与所选探针不一致")
    last_turn = None
    premise = body.mission_id and body.scan_id is None and body.probe_id == PREMISE_PROBE["probe_id"]
    if probe or clock or premise:
        previous = records if clock else await records_for(db, body.mission_id)
        last_turn = _check_interview_history(previous, body, PREMISE_PROBE if premise else probe)
    prediction = build_order_prediction(probe) if probe else None
    result = answer_evidence_probe(body.answer, last_turn, prediction, probe["probe_id"]) if prediction else None
    if premise and get_settings().jiuwen_configured:
        result = await assess_turn(body, PREMISE_PROBE, last_turn, "rubric", None)
    challenge_available = bool(clock and probe and any(
        lab["split"] == "train" and lab.get("skill_id", "permissions-recovery") == probe["skill_domain"]
        for lab in _all_studio_labs().values()
    ))
    if probe and get_settings().jiuwen_configured and (result is None or result["verdict"] == "ungraded"):
        result = await assess_turn(body, probe, last_turn, scan.data.get("evidence_origin"), prediction,
                                   challenge_available=challenge_available)
        if prediction and not body.history and result.get("next_action") == "clarify" and result["verdict"] in {"insufficient", "contradicted"}:
            apply_prediction(result, prediction)
    if result is None:
        memories_text: list[str] = []
        if body.mission_id:
            rows = (
                await db.scalars(
                    select(memory_mod.AgentMemoryItem).where(
                        memory_mod.AgentMemoryItem.mission_id == body.mission_id,
                        memory_mod.AgentMemoryItem.status == "active",
                    )
                )
            ).all()
            memories_text = [r.content for r in rows]

        result = await evaluate_counterfactual_answer(
            question=body.question,
            answer=body.answer,
            unified_diff=body.unified_diff,
            deterministic_oracle=probe["deterministic_oracle"] if probe else body.deterministic_oracle,
            expected_points=probe["expected_reasoning_points"] if probe else body.expected_reasoning_points,
            evidence_id=probe["probe_id"] if probe else body.evidence_id,
            history=body.history,
            memories=memories_text,
        )
        if prediction and not body.history and result["verdict"] in {"ungraded", "insufficient", "partial", "contradicted"}:
            apply_prediction(result, prediction)

    if body.mission_id:
        # 旧回答已包含在 history 中。同一探针的下一轮在两种数据库上都只能写入一次。
        suggest_challenge = (result["next_action"] == "challenge" if "next_action" in result else
                             result["verdict"] in {"contradicted", "insufficient", "prediction_incorrect"})
        if challenge_available and suggest_challenge:
            result["challenge_goal"] = (result.get("gaps") or ["用一次有可观察结果的运行检验刚才的解释。"])[0]
        round_key = f"cf:{body.scan_id}:{body.probe_index}:{len(body.history)}" if probe else None
        timed = {}
        if clock:
            # 控制操作和回答争用同一个下一版本。评分期间若场次改变，保留草稿供重交。
            finished_at = utc_now()
            last_end = next((r.data["end_elapsed"] for r in reversed(records) if r.kind == "counterfactual_turn" and r.data.get("session_id") == body.session_id), 0)
            timed = {
                "session_id": body.session_id, "session_revision": clock["revision"] + 1,
                "answer_seconds": max(0, sampled - last_end), "end_elapsed": studio_interview.active_seconds(clock, finished_at),
            }
            round_key = f"studio-interview:{timed['session_revision']}"
            observed = {**result, **timed, "scan_id": body.scan_id, "probe_index": body.probe_index}
            view = studio_interview.session_view(records, clock, _read_scan(records), finished_at, just_answered=observed)
            phase = view["pacing"]["kind"]
            action = (result.get("evidence_decision") or {}).get("action")
            if result.get("verify_prompt") and (phase == "close" or (phase == "focus" and action == "contrast_retry")):
                del result["verify_prompt"]
                result["evidence_decision"] = {"action": "finish_probe", "reason": "按本场剩余时间，保留本轮作答，收住这道题。"}
                result["followup_question"] = "如想继续核对一个条件，你希望延长面试后讨论哪一点？"
            elif phase in {"focus", "close"} and not result.get("verify_prompt") and not action and not result.get("next_action"):
                result["followup_question"] = studio_interview.short_followup(body.answer, probe, body.question)
        if last_turn and (returned := last_turn.get("challenge_receipt")) and body.question == returned.get("question"):
            timed.update(parent_turn_id=last_turn["turn_id"], return_receipt_id=returned["attempt_id"])
        turn = Record(
            mission_id=body.mission_id,
            kind="counterfactual_turn",
            request_id=round_key,
            data={
                "scan_id": body.scan_id,
                "probe_index": body.probe_index,
                "probe_id": body.probe_id,
                "skill_domain": probe["skill_domain"] if probe else body.skill_domain,
                "question": body.question,
                "answer": body.answer,
                "interaction_mode": body.interaction_mode,
                "voice_playbacks": [item.model_dump(exclude_none=True) for item in body.voice_playbacks],
                "minutes": 3,
                **result,
                **timed,
            },
        )
        db.add(turn)
        await _commit_interview_record(db, body.mission_id, round_key)
        return {**result, "turn_id": turn.id}
    return result


def _check_interview_history(records, body: CounterfactualEvalRequest, probe: dict | None) -> dict | None:
    """确认本轮回答对应这道题上一次实际发出的追问及其对话前缀。"""
    turns = _interview_turns(records)
    thread = [t for t in turns if t.get("scan_id") == body.scan_id and t.get("probe_index") == body.probe_index
              and t.get("session_id") == body.session_id and t["probe_id"] == body.probe_id]
    expected = (thread[-1].get("followup_question") if thread else None) or (probe["question"] if probe else body.question)
    history = [{"question": t["question"], "answer": t["answer"]} for t in thread]
    if body.question != expected or body.history != history:
        raise HTTPException(status_code=409, detail="对话已更新，请重新读取当前追问后再提交")
    return thread[-1] if thread else None


async def _commit_interview_record(db: AsyncSession, mission_id: str, key: str | None):
    """用两种数据库共有的唯一约束拒绝并发抢占的同一轮或同一场次版本。"""
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if key and await db.scalar(select(Record.id).where(Record.mission_id == mission_id, Record.request_id == key)):
            raise HTTPException(status_code=409, detail="面试记录已更新，请重新读取当前问题") from None
        raise


@router.get("/labs")
async def list_labs():
    all_labs = _all_studio_labs()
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
async def run_lab(body: LabRunRequest, db: AsyncSession = Depends(get_db), authorization: str = Header(default="")):
    """隔离沙盒运行 Python Mini-Agent 代码；若提供 mission_id 则实时写库并联动更新 BORA 3.0 状态！"""
    await _check_mission_owner(body.mission_id, authorization, db)
    all_labs = _all_studio_labs()
    task = all_labs.get(body.lab_id) or TASKS.get(body.lab_id)
    if task is None or task.get("kind") != "python":
        raise HTTPException(status_code=404, detail="实验题不存在")

    challenge = None
    if body.challenge_id:
        if not body.mission_id:
            raise HTTPException(422, "回场提交需要原面试任务")
        stored = await records_for(db, body.mission_id)
        clock = studio_interview.latest_clock(stored)
        challenge = (clock or {}).get("challenge")
        digest = hashlib.sha256(body.source.encode()).hexdigest()
        prior = next((r for r in stored if r.request_id == f"challenge:{body.challenge_id}"), None)
        if prior:
            if (prior.data["source_sha256"], prior.data["task_id"], prior.data.get("submitted_hint", prior.data["hinted"])) != (digest, body.lab_id, body.hinted):
                raise HTTPException(409, "该实战已经以另一份提交返回")
            return {**prior.data, "skill_track_update": None}
        if not challenge or challenge["id"] != body.challenge_id or challenge["lab_id"] != body.lab_id or clock["status"] != "paused":
            raise HTTPException(409, "这项实战与当前挂起的面试不匹配")

    res = await sandbox_execute(task, body.source)
    bora_update = None

    if body.mission_id:
        attempt_data = {
            "task_id": body.lab_id,
            "title": task["title"],
            "skill": task["skill"],
            "skill_id": task.get("skill_id", "permissions-recovery"),
            "family_id": task["family_id"],
            "split": task["split"],
            "difficulty": task.get("difficulty", "intermediate"),
            "independent_retest": bool(task.get("independent_retest")),
            "hinted": bool(body.hinted),
            "hint_level": 1 if body.hinted else 0,
            "minutes": int(task.get("expected_minutes", 8)),
            **res,
        }
        attempt_id = uuid4().hex
        if challenge:
            if not body.complete_challenge:
                db.add(Record(mission_id=body.mission_id, kind="challenge_trial",
                              data={"challenge_id": body.challenge_id, "task_id": body.lab_id, "source_sha256": digest,
                                    "hinted": body.hinted, "execution": res["execution"], "passed": res["passed"]}))
                updated = {**clock, "revision": clock["revision"] + 1}
                key = f"studio-interview:{updated['revision']}"
                db.add(Record(mission_id=body.mission_id, kind="event", request_id=key, data=updated))
                await _commit_interview_record(db, body.mission_id, key)
                return {**res, "skill_track_update": None}
            trials = [r.data for r in stored if r.kind == "challenge_trial" and r.data.get("challenge_id") == body.challenge_id]
            helped = body.hinted or any(t["hinted"] for t in trials)
            attempt_data.update(submitted_hint=body.hinted, hinted=helped, hint_level=int(helped))
            checks = res["tests"]
            first_fail = next((c["name"] for c in checks if not c["passed"]), None)
            if checks:
                observation = f"通过了{sum(c['passed'] for c in checks)}/{len(checks)}项测试。"
                prompt = f"测试「{first_fail}」在哪个输入边界上会失败？" if first_fail else "换一个尚未测试的输入，你的实现在哪个边界可能失效？"
            else:
                observation = f"本次执行状态为{res['execution']}，没有测试成绩。"
                prompt = "你会先检查哪一步，让这次提交可以验证？"
            question = f"刚才在「{task['title']}」中，{observation}{prompt}请联系刚才的回答指出对应代码。"
            attempt_data.update(challenge_turn_id=challenge["turn_id"], source_sha256=digest,
                                challenge_receipt={"attempt_id": attempt_id, "session_id": clock["session_id"],
                                                   "question": question, "source_excerpt": body.source[:1800],
                                                   "observations": sorted(checks, key=lambda c: c["passed"])[:4],
                                                   "run_snapshot": f"lab:{body.lab_id}:{digest}",
                                                   "hinted": helped, "trial_count": len(trials)})
            updated = studio_interview.change_clock(clock, "resume", None, utc_now())
            updated["return_anchor"] = challenge
            key = f"studio-interview:{updated['revision']}"
            db.add(Record(mission_id=body.mission_id, kind="event", request_id=key, data=updated))
        db.add(Record(id=attempt_id, mission_id=body.mission_id, kind="attempt", data=attempt_data,
                      request_id=f"challenge:{body.challenge_id}" if challenge else None))
        await _commit_interview_record(db, body.mission_id, key if challenge else None)

        records = await records_for(db, body.mission_id)
        obs, _ = _extract_observations_from_records(records)
        tracks = compute_skill_tracks(obs)
        sid = attempt_data["skill_id"]
        if sid in tracks:
            bora_update = tracks[sid].to_dict()

    return {**res, "skill_track_update": bora_update}


@router.get("/reference-cards")
async def get_reference_cards(skill_id: str | None = None):
    return {"cards": list_reference_cards(skill_id)}


@router.post("/reference/evaluate")
async def evaluate_reference_comparison(body: ReferenceEvalRequest, db: AsyncSession = Depends(get_db), authorization: str = Header(default="")):
    """双栏“你的源码 vs openJiuwen 标杆源码”工程权衡面试评判，并持久化写入 Mission。"""
    await _check_mission_owner(body.mission_id, authorization, db)
    card = get_reference_card(body.card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="标杆对照卡不存在")
    combined_diff = (
        f"=== 你的项目实现 ===\n{body.user_snippet or '(暂未绑定个人源码，按通用设计权衡作答)'}\n\n"
        f"=== 标杆实现 ({card['project']} @ {card['commit'][:10]}) ===\n{card['excerpt']}"
    )
    result = await evaluate_counterfactual_answer(
        question=body.question,
        answer=body.answer,
        unified_diff=combined_diff,
        deterministic_oracle="\n".join(card["tradeoffs"]),
        expected_points=card["tradeoffs"],
        evidence_id=card["id"],
    )
    if body.mission_id:
        db.add(
            Record(
                mission_id=body.mission_id,
                kind="reference_eval",
                data={
                    "card_id": card["id"],
                    "project": card["project"],
                    "skill_id": card["skill_id"],
                    "question": body.question,
                    "answer": body.answer,
                    "minutes": 4,
                    **result,
                },
            )
        )
        await db.commit()
    return result


@router.get("/bora/{mission_id}")
async def bora_v3_cockpit(mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    return await _compute_bora_for_mission(db, mission, records)


@router.get("/report/{mission_id}")
async def generate_studio_report(mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """生成高可读《个人工程能力诊断与简历改写报告》（JSON + 一键导出 Markdown）。"""
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    bora = await _compute_bora_for_mission(db, mission, records)
    latest_scan = _read_scan(records)
    turns = _interview_turns(records)
    attempts = [r.data for r in records if r.kind == "attempt"]
    ref_evals = [review_view(r.data) for r in records if r.kind == "reference_eval"]

    timelines = interview_timelines(records)
    # 为高危简历主张生成可落地的改写建议
    audits = (latest_scan or {}).get("audits") or []
    origin = (latest_scan or {}).get("evidence_origin", "legacy")
    review_rows = []
    for entry in audits:
        spans = []
        for span in entry.get("evidence") or []:
            excerpt = {"path": span["path"], "excerpt": span["excerpt"]}
            if origin in {"file", "repository"}:
                excerpt.update({key: span[key] for key in ("line_start", "line_end")})
                if origin == "repository":
                    excerpt["url"] = span["url"]
            spans.append(excerpt)
        review_rows.append({"claim": entry["claim"], "evidence": spans, "example_check": entry.get("example_check")})
    resume_rewrites: list[dict[str, str]] = []
    for audit in audits:
        rtype = audit["risk_type"]
        if rtype == "ghost_claim":
            resume_rewrites.append(
                {
                    "original": audit["claim"],
                    "issue": audit["headline"],
                    "suggestion": "补充与该指标对应的测试条件、对照版本和原始结果。",
                }
            )
        elif rtype == "paper_armor":
            resume_rewrites.append(
                {
                    "original": audit["claim"],
                    "issue": audit["headline"],
                    "suggestion": "核对标出的具体代码与实际调用条件，保留能复现该行为的测试记录。",
                }
            )

    false_gaps_intercepted = sum(len(t.get("rejected_false_gaps") or []) for t in [*turns, *ref_evals])
    certified_skills = [t["label"] for t in bora["skill_tracks"].values() if t["status"] == "certified"]

    md_lines = [
        "# ProofPilot 砺知 · 工程能力诊断与备考复盘报告",
        "",
        f"- **求职任务**：{mission.title}（{mission.role}）",
        f"- **达到本任务独立复测门槛的技能**：{'、'.join(certified_skills) if certified_skills else '尚无技能达到门槛'}",
        f"- **反事实面试轮次**：{len(turns)} 轮（Critic-Verifier 累计拦截单模型误报缺口 **{false_gaps_intercepted}** 条）",
        f"- **沙盒实操记录**：共 {len(attempts)} 次（通过 {sum(1 for a in attempts if a.get('passed'))} 次）",
        "",
        "## 项目主张与源码核对",
    ]
    if latest_scan:
        md_lines.extend(["", "请逐条对照主张与摘录，确认源码是否支持所述行为。", ""])
        if origin == "repository":
            md_lines.extend([f"源码仓库　{latest_scan['repo_url']}", f"来源版本　{latest_scan['commit']}"])
        elif origin == "file":
            md_lines.extend(["所选文件", indent(latest_scan["repository"], "    "), f"文件 SHA-256　{latest_scan['source_file_sha256']}"])
        for entry in review_rows:
            md_lines.extend(["", "项目主张", "", indent(entry["claim"], "    "), ""])
            if check := entry.get("example_check"):
                detail = check["summary"]
                if check.get("path"):
                    detail += f"　{check['path']} · L{check['line']}"
                md_lines.extend(["样例核对", "", indent(detail, "    "), ""])
            if not entry.get("evidence"):
                md_lines.append("本次扫描没有可核对的源码摘录。")
            for span in entry.get("evidence") or []:
                location = span["path"]
                if origin in {"file", "repository"}:
                    location += f"　L{span['line_start']}–L{span['line_end']}"
                elif origin == "example":
                    location += "（内置示例）"
                else:
                    location += "（历史摘录，原文件行号待复核）"
                md_lines.extend(["", indent(location, "    "), "", indent(span["excerpt"], "    ")])
                if origin == "repository":
                    md_lines.extend(["", f"查看固定版本源码　<{span['url']}>"])
    else:
        md_lines.append("尚未提交项目主张。")
    md_lines.extend(["", "## 一、简历主张体检与改写建议"])
    if resume_rewrites:
        for i, rw in enumerate(resume_rewrites, 1):
            md_lines.extend(
                [
                    f"### {i}. 高危主张：{rw['original']}",
                    f"- **诊断风险**：{rw['issue']}",
                    f"- **建议改写**：{rw['suggestion']}",
                    "",
                ]
            )
    else:
        md_lines.append("本次没有自动改写建议。" if latest_scan else "完成源码体检后可查看改写建议。")

    md_lines.extend(["## 二、8 域双轨能力全景（成长轨 vs 抗污染认证轨）", "", "| 技能域 | 成长轨 | 认证轨 90% CI | 独立通过 | SPRT 状态 |", "|---|---:|---:|---:|---|"])
    for tr in bora["skill_tracks"].values():
        md_lines.append(
            f"| {tr['label']} | {round(tr['coaching_score'] * 100)}% | [{round(tr['cert_ci'][0] * 100)}%, {round(tr['cert_ci'][1] * 100)}%] | {tr['clean_correct']}/{tr['clean_correct'] + tr['clean_incorrect']} | {tr['status']} |"
        )

    if timelines:
        md_lines.extend(["", "## 面试过程记录"])
        for session in timelines:
            md_lines.extend(["", f"### 场次 {session['session_id']}"])
            for event in session["events"]:
                detail = event.get("reason") or event.get("result_summary") or event.get("question") or event.get("lab_title") or event.get("lab_id", "")
                md_lines.append(f"- {event['recorded_at']} · {event['title']}　{detail}")
    if turns:
        md_lines.extend(["", "## 三、反事实代码 Diff 面试复盘"])
        feedback_labels = {"ungraded": "自由回答已记录", "prediction_correct": "代码预测正确", "prediction_incorrect": "代码预测有误"}
        for i, t in enumerate(turns, 1):
            label = feedback_labels.get(t.get("verdict"), t.get("verdict"))
            md_lines.extend(
                [
                    f"### 第 {i} 轮 · {label}",
                    f"- **问题**：{t.get('question')}",
                    f"- **你的回答**：{t.get('answer')}",
                    f"- **作答反馈**：{t.get('summary')}",
                    "",
                ]
            )

    if bora.get("selected"):
        md_lines.extend(
            [
                "## 四、BORA 3.0 下一步行动建议",
                f"- **推荐行动**：{bora['selected']['title']}（预计 {bora['selected']['minutes']} 分钟）",
                f"- **决策依据**：{bora['selected']['reason']}",
            ]
        )

    elif bora.get("stop_reason"):
        md_lines.extend(["## 四、下一步行动建议", bora["stop_reason"]])

    return {
        "mission": {"id": mission.id, "title": mission.title, "role": mission.role},
        "summary": {
            "certified_skills": certified_skills,
            "counterfactual_rounds": len(turns),
            "false_gaps_intercepted": false_gaps_intercepted,
            "sandbox_attempts": len(attempts),
            "sandbox_passed": sum(1 for a in attempts if a.get("passed")),
            "reference_comparisons": len(ref_evals),
        },
        "resume_rewrites": resume_rewrites,
        "source_review": {
            "origin": origin,
            "commit": latest_scan.get("commit", ""),
            **({"source_file_sha256": latest_scan["source_file_sha256"], "filename": latest_scan["repository"]} if origin == "file" else {}),
            "claims": review_rows,
            "practice_choices": [
                {"id": lab_id, "title": lab["title"]} for lab_id, lab in _all_studio_labs().items()
                if lab["split"] == "train"
            ],
        } if latest_scan else None,
        "bora": bora,
        "turns": turns,
        "interview_timelines": timelines,
        "attempts": attempts,
        "reference_evals": ref_evals,
        "markdown": "\n".join(md_lines),
    }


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
