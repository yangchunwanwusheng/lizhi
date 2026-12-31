"""ProofPilot Studio 2.0 全链路闭环旗舰接口。

所有动作（60 秒体检 / PDF 简历上传 / 多轮反事实追问 / 双栏标杆对照 / 4×4 Mini-Agent 沙盒 / Agent Memory）
均持久化至当前 Mission，实时联动 BORA 3.0 双轨状态、证据图谱节点消绿、openJiuwen Workflow Trace 与可导出能力报告。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from contextlib import nullcontext
from datetime import datetime
from functools import partial
from importlib import resources
from textwrap import indent
from time import perf_counter
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.api.routers import interview_speech, interview_video
from proofpilot.core.auth import get_required_user
from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import User, get_db
from proofpilot.domain import (
    approach,
    boundary_dialogue,
    budget,
    casefile,
    coach,
    guide,
    interview_basis,
    interview_catalog,
    interview_context,
    interview_control,
    interview_dialogue,
    interview_forecast,
    interview_plan,
    interview_probes,
    interview_runs,
    interview_sessions,
    live_check,
    live_dialogue,
    memory_mirror,
    mind_sources,
    observation_demo,
    prep,
    service,
    source_practice,
    studio_interview,
    tempo,
    tryout,
)
from proofpilot.domain import evidence as evidence_mod
from proofpilot.domain import memory as memory_mod
from proofpilot.domain.answer_preparation import PreparedAnswers, Submission
from proofpilot.domain.bora import BoraActionCandidate, bora_v3_recommend, compute_skill_tracks
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.counterfactual import generate_counterfactual_probes
from proofpilot.domain.counterfactual.contrast import choose_contrast
from proofpilot.domain.counterfactual.evidence_probe import answer_evidence_probe
from proofpilot.domain.counterfactual.feedback import apply_prediction, review_view
from proofpilot.domain.counterfactual.prediction import build_order_prediction
from proofpilot.domain.counterfactual.retry_probe import answer_retry_probe, retry_task, revise_topic
from proofpilot.domain.interview_slot import interview_slot
from proofpilot.domain.interview_timeline import (
    answer_positions,
    merged_turn_ids,
    retracted_turn_ids,
)
from proofpilot.domain.live_context import spoken_question
from proofpilot.domain.llm_client import evaluate_counterfactual_answer
from proofpilot.domain.material_adapters import MAX_BYTES_MB, MaterialParseError
from proofpilot.domain.material_lineage import scan_sources
from proofpilot.domain.materials import MAX_BYTES, parse_material
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS
from proofpilot.domain.models import Record
from proofpilot.domain.reference_cards import get_reference_card, list_reference_cards
from proofpilot.domain.reporting import grounds
from proofpilot.domain.reporting.interview_notes import (
    FEEDBACK_VERSION,
    SOURCE_REVIEW_VERSION,
    current_feedback,
    declined_answer,
    feedback_markdown,
    feedback_text,
    oral_observations,
    review_turns,
    reviewable_notes,
    saved_feedback,
    select_answers,
    transfer_feedback,
)
from proofpilot.domain.reporting.practice import attach_drills
from proofpilot.domain.reporting.reading import reading_for
from proofpilot.domain.reporting.session_export import question_notes, session_markdown
from proofpilot.domain.reporting.studio_review import (
    assisted_families,
    elective_retest,
    growth_attempts,
    learning_actions,
    practice_prompt,
    practice_status,
    project_review,
    rehearsal_answers,
    related_lab,
)
from proofpilot.domain.repository import lock_challenge_issue, previously_issued_tasks, records_for
from proofpilot.domain.repository_adapters import PlatformError, RateLimitedError
from proofpilot.domain.repository_reads import read_as
from proofpilot.domain.retrieval import audit_claim_evidence, retrieve_from_local_files
from proofpilot.domain.retrieval.llm_decomposer import expand_query_bilingual_llm
from proofpilot.domain.sandbox_runner import execute as sandbox_execute
from proofpilot.domain.studio_budget import remaining_for_studio, sum_tokens
from proofpilot.domain.studio_workflow import PREMISE_PROBE, assess_turn
from proofpilot.domain.workbench_proposals import recover_expired
from proofpilot.domain.workbench_repository import lock_mission_write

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
                "    \"\"\"工具路由与权限守卫：只放行授权范围内、配额未用完的调用。\"\"\"\n"
                "    if tool_name not in session.allowed_tools:\n"
                "        raise PermissionError('工具未授权')\n"
                "    if target_user_id and target_user_id != session.user_id:\n"
                "        raise PermissionError('检测到跨用户越权调用')\n"
                "    if session.remaining_calls <= 0:\n"
                "        raise QuotaError('超出工具调用配额')\n"
                "    return session.client.post(f'/tools/{tool_name}', json=payload, timeout=10)\n"
            ),
            # 和录像里被当场核对的是同一段，照着录像说同一句话，听到的也该是同一个结果。
            "src/tools/orders.py": (resources.files("proofpilot.domain") / "recorded" / "retry.py").read_text(encoding="utf-8"),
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
    material_ids: list[str] | None = Field(default=None, max_length=32)
    model_terms: bool = True
    resume_text: str = Field(min_length=5, max_length=20000)
    repo_url: str = Field(default="", max_length=300)
    demo_preset: str | None = Field(default=None)
    mission_id: str | None = Field(default=None)
    source_file: SelectedSourceFile | None = None


class PlaybackTrace(BaseModel):
    completed_chars: int | None = Field(default=None, ge=0, le=10000, strict=True)
    first_signal_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    first_text_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    first_ack_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    first_playback_match_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    reference_blocks: Annotated[int, Field(ge=0, strict=True)] | None = None
    reduced_blocks: Annotated[int, Field(ge=0, strict=True)] | None = None
    intent_frames: Annotated[int, Field(ge=1, strict=True)] | None = None
    peak_intent_milli: Annotated[int, Field(ge=0, le=1000, strict=True)] | None = None
    end_ms: int = Field(ge=0, strict=True)
    outcome: Literal["ended", "cancelled", "command", "words", "syllable", "articulation", "sustained", "intent", "reply", "error"]

    @model_validator(mode="after")
    def check_timing(self):
        if (self.intent_frames is None) != (self.peak_intent_milli is None):
            raise ValueError("声学模型片段数与峰值须同时提供")
        if self.outcome == "intent" and (not self.intent_frames or self.intent_frames < 2 or self.peak_intent_milli < 850):
            raise ValueError("快速让话需有连续两次声学观察和足够的峰值")
        if self.reduced_blocks is not None and (self.reference_blocks is None or self.reduced_blocks > self.reference_blocks):
            raise ValueError("抑制块数不能超过有效参考块数")
        for timestamp in (self.first_signal_ms, self.first_text_ms, self.first_ack_ms, self.first_playback_match_ms):
            if timestamp is not None and timestamp > self.end_ms:
                raise ValueError("观察时间超出了本次朗读")
        for timestamp in (self.first_ack_ms, self.first_playback_match_ms):
            if timestamp is not None and (self.first_text_ms is None or timestamp < self.first_text_ms):
                raise ValueError("附和与播报重合片段应当关联本次朗读的识别事件")
        return self


class CounterfactualEvalRequest(BaseModel):
    client_submission_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    retry_topic: str | None = Field(default=None, min_length=1, max_length=40)
    expected_revision: int | None = Field(default=None, ge=1, strict=True)
    rule_response: Literal["confirm", "correct"] | None = None
    contrast_mode: Literal["direct", "adaptive"] = "direct"
    allow_retry_invitation: bool = Field(default=False, strict=True)
    allow_prediction_invitation: bool = Field(default=False, strict=True)
    contrast_prediction: str | None = Field(default=None, min_length=1, max_length=120)
    mission_id: str | None = Field(default=None)
    session_id: str | None = Field(default=None, min_length=1, max_length=32)
    scan_id: str | None = Field(default=None, max_length=64)
    probe_index: int | None = Field(default=None, ge=0)
    probe_id: str = Field(default="cf-code-1", max_length=80)
    skill_domain: str = Field(default="permissions-recovery", max_length=48)
    question: str = Field(min_length=5, max_length=4000)
    answer: str = Field(min_length=2, max_length=8000)
    speech_uncertain_words: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(default_factory=list, max_length=6)
    interaction_mode: Literal["text", "voice", "video"] = "text"
    voice_playbacks: list[PlaybackTrace] = Field(default_factory=list, max_length=6)
    unified_diff: str = Field(default="", max_length=8000)
    deterministic_oracle: str = Field(default="", max_length=4000)
    expected_reasoning_points: list[str] = Field(default_factory=list)
    evidence_id: str = Field(default="cf-code-1", max_length=64)
    history: list[dict[str, Any]] = Field(default_factory=list)


class InterviewSessionRequest(BaseModel):
    adapt_from: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    operation: Literal["start", "pause", "resume", "resize", "next", "finish"]
    # 删掉最近一场后，新开的一场可能用到同样的版本号。带上场次，留在旧标签页里的“结束”就不会作用到新的一场。
    session_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    plan: interview_plan.ConfirmedPlan | None = None
    duration_minutes: int | None = Field(default=None, gt=0, strict=True, le=2**53 - 1)
    expected_revision: int = Field(ge=0, strict=True)


class ChallengeRequest(BaseModel):
    workbench: bool = False
    mode: Literal["code", "vibe"] | None = None
    turn_id: str = Field(min_length=1, max_length=32)
    expected_revision: int = Field(ge=1)
    decision: Literal["enter", "decline"] = "enter"


class SourceCheck(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    snapshot:str=Field(pattern=r"^suite:[a-f0-9]{64}$")
    prediction:Literal["pass","fail"]
    consent:bool

    @field_validator("consent")
    @classmethod
    def consent_for_this_run(cls,value):
        if value is not True:
            raise ValueError("请确认本次运行")
        return value


class StageAnswer(BaseModel):
    boundary_choice: boundary_dialogue.Choice | None = None
    source_check: SourceCheck | None = None
    concise_questions: bool = Field(default=False, strict=True)
    final_segment_chars: int | None = Field(default=None, ge=1, lt=8000, strict=True)
    client_submission_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    session_id: str = Field(min_length=32, max_length=32)
    expected_revision: int = Field(ge=1, strict=True)
    answer: str = Field(min_length=1, max_length=8000, pattern=r"\S")
    correction_of: str | None = Field(default=None, min_length=32, max_length=32)
    # 上一句被当成现场操作时，本人改回作答：指向那条操作记录。
    reclaim_of: str | None = Field(default=None, min_length=32, max_length=32)
    # 交卷之后、面试官开口之前又接着说：指向刚才那一答，本次正文是说完整的整段。
    continues: str | None = Field(default=None, min_length=32, max_length=32)
    # 本人在转写里改动过前半句，正文可以不再以那一答的原话开头。
    revised: Literal[True] | None = None
    interaction_mode: Literal["text", "voice", "video"] = "text"
    voice_playbacks: list[PlaybackTrace] = Field(default_factory=list, max_length=6)
    speech_uncertain_words: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=6
    )
    board: str = Field(default="", max_length=2500)
    oral_only: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_final_segment(self):
        """只允许用最后一段听写的字符数切分已有的本轮原话。"""
        if self.boundary_choice and (
            self.source_check or self.correction_of or self.oral_only or self.board or self.speech_uncertain_words
            or self.final_segment_chars is not None or not self.client_submission_id
            or self.answer != "核对本轮解释"
        ):
            raise ValueError("边界核对与口述回答请分开提交。")
        if self.final_segment_chars is not None and (
            self.interaction_mode == "text" or self.final_segment_chars >= len(self.answer)
        ):
            raise ValueError("听写末段必须是本次语音或视频回答的一部分")
        return self


class StageControl(BaseModel):
    """显式控制事件：澄清、重听、等待、更正分工、换项目、换方向。不含回答正文，不计有效答。"""

    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=32, max_length=32)
    expected_revision: int = Field(ge=1, strict=True)
    client_submission_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    action: Literal[
        "clarify_scope", "clarify_goal", "repeat", "rephrase", "correct_role", "switch_project", "use_repository", "wait", "change_topic", "dispute",
        "hint", "easier", "harder",
    ]
    question_id: str | None = Field(default=None, min_length=8, max_length=64)
    ownership: Literal["teammate", "excluded"] | None = None
    responsibility: str | None = Field(None, min_length=2, max_length=800, pattern=r"\S")
    repository_scan: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    project_index: int | None = Field(default=None, ge=0, le=7, strict=True)
    interaction_mode: Literal["text", "voice", "video"] = "text"
    voice_playbacks: list[PlaybackTrace] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def check_payload(self):
        """按钮只能带本动作允许的字段；更正分工必须说明是队友负责还是暂不讨论。"""
        if (self.action == "correct_role") != (self.ownership is not None):
            raise ValueError("只有更正分工需要说明是队友负责还是暂不讨论")
        if (self.action == "use_repository") != (self.repository_scan is not None):
            raise ValueError("确认引用时必须指定已读的仓库版本。")
        if self.responsibility and self.ownership != "teammate":
            raise ValueError("只有明确更正分工时才能补充本人职责")
        if self.action == "switch_project" and self.project_index is None:
            raise ValueError("请选择要谈的项目")
        if self.action not in {"correct_role", "switch_project"} and self.project_index is not None:
            raise ValueError("只有换项目或更正分工可以指定项目")
        return self


class CodingRequest(BaseModel):
    challenge_id: str = Field(min_length=32, max_length=32)
    prompt: str = Field(min_length=2, max_length=1200, pattern=r"\S")
    source: str = Field(max_length=12000)
    expected_revision: int = Field(ge=1, strict=True)


class LabRunRequest(BaseModel):
    request_id: str | None = Field(default=None,pattern=r"^[0-9a-f]{32}$")
    challenge_id: str | None = Field(default=None, min_length=32, max_length=32)
    complete_challenge: bool = True
    lab_id: str = Field(min_length=2, max_length=80)
    source: str = Field(min_length=1, max_length=20000)
    mission_id: str | None = Field(default=None)
    hinted: bool = Field(default=False)
    review_turn_id: str | None = Field(default=None, max_length=64)
    elective_retest: bool = False


class ReviewAnswerRequest(BaseModel):
    """接收用户针对报告问题写下的复练答案。"""

    answer: str = Field(min_length=2, max_length=8000)
    request_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    interaction_mode: Literal["text","voice"]="text"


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


def _extract_observations_from_records(records: list[Record], choices=None) -> tuple[list[dict[str, Any]], set[str]]:
    """从持久化 Mission 记录中提取统一观测与已通过的探针 ID。choices是本人在案卷里的选择，停用、撤回和更正前的回答不进成长轨。"""
    choices = choices or {}
    all_labs = _all_studio_labs()
    observations: list[dict[str, Any]] = []
    passed_probes: set[str] = set()
    seen_retest_tasks: set[str] = set()
    retracted = retracted_turn_ids(records)
    growth = growth_attempts(records)

    for rec in records:
        d = rec.data or {}
        if rec.kind == "attempt":
            if rec.id not in growth:
                continue
            d = growth[rec.id]
            if d.get("family_id") == "project-example":
                continue
            tid = str(d.get("task_id") or "")
            task_meta = all_labs.get(tid) or TASKS.get(tid) or {}
            skill_id = str(d.get("skill_id") or task_meta.get("skill_id") or "permissions-recovery")
            is_retest, hinted, repeated = practice_status(d, task_meta, seen_retest_tasks)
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
            if d.get("case_decision"):
                # A proposal to check a prediction is not an independent skill observation.
                continue
            if retracted and rec.kind == "counterfactual_turn" and (d.get("session_id"), rec.id) in retracted:
                continue
            if casefile.ruling(choices, rec.id) != ("on", ""):
                continue  # 当时的判定是照原话下的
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
    # 口述讲评每场只取最新一份；原答后来被更正或撤回的条目，回读时已被丢弃。旧格式的记录按未生成处理。
    feedback = {
        rec.data.get("session_id"): rec.data
        for rec in records
        if rec.kind == "session_feedback" and rec.data.get("version") == FEEDBACK_VERSION
    }
    if feedback:
        turns = _reviewed(records, choices)
        for data in feedback.values():
            observations.extend(oral_observations(current_feedback(data, turns)))
    return observations, passed_probes


def _risk_counts(audits: list[dict]) -> dict:
    """统计本次扫描各类发现；保留旧响应中的计数字段。"""
    categories = ("source_candidate", "ghost_claim", "paper_armor", "vibe_blindspot", "insufficient_evidence", "verified_implementation")
    counts = dict.fromkeys(categories, 0)
    for audit in audits:
        counts[audit["risk_type"]] = counts.get(audit["risk_type"], 0) + 1
    return counts


def _profile_scan(records):
    """新版以最后确认的档案绑定为准，不使用同投递最后一次试扫。"""
    profile = next((r.data for r in reversed(records) if r.kind == "dossier"), None)
    if profile is None:
        return _read_scan(records)
    if not profile.get("scan_id"):
        return None
    scan = _read_scan(records, profile["scan_id"])
    if scan and scan.get("evidence_origin") == "example" and not profile.get("example"):
        return None
    return scan


def _read_scan(records: list[Record], scan_id: str | None = None) -> dict | None:
    """按当前证据口径读取历史扫描，保留原记录。"""
    scan = next((row for row in reversed(records) if row.kind == "studio_scan" and (row.id == scan_id if scan_id else not row.data.get("intake_job"))), None)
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
    shown = {k: v for k, v in stored.items() if k != "functions"}
    return {**shown, "scan_id": scan.id, "audits": audits, "risk_summary": _risk_counts(audits), "evidence_origin": origin}


def _interview_turns(records: list[Record]) -> list[dict]:
    """恢复对话归属。旧记录只关联到作答当时唯一可能的扫描探针。"""
    earlier_probes: dict[str, list[tuple[str, int]]] = {}
    merged = merged_turn_ids(records)
    turns = []
    for row in records:
        if row.kind == "studio_scan":
            for index, probe in enumerate(row.data.get("counterfactual_probes", [])):
                earlier_probes.setdefault(probe["probe_id"], []).append((row.id, index))
        elif row.kind == "counterfactual_turn" and row.id not in merged:
            turn = {**review_view(row.data), "turn_id": row.id}
            candidates = earlier_probes.get(turn.get("probe_id"), [])
            if "scan_id" not in turn and len(candidates) == 1:
                turn["scan_id"], turn["probe_index"] = candidates[0]
            turns.append(turn)
    projected = interview_runs.project(records)
    receipts = {r.data["challenge_turn_id"]: projected[r.id] for r in records
                if r.kind == "attempt" and r.id in projected and r.data.get("challenge_turn_id")}
    left = {r.data["left_turn_id"] for r in records if r.kind == "event" and r.data.get("left_turn_id")}
    declined = {r.data["declined_turn_id"] for r in records
                if r.kind == "event" and r.data.get("declined_turn_id")}
    retracted = retracted_turn_ids(records)
    # 改回作答后，原先那条现场操作整条作废，它带来的换题和换项目一起撤销。
    retracted |= {(t.get("session_id"), t["reclaim_of"]) for t in turns if t.get("reclaim_of")}
    for turn in turns:
        if (turn.get("session_id"), turn["turn_id"]) in retracted:
            turn["retracted"] = True
        if turn["turn_id"] in left:
            turn.update(challenge_left=True, followup_question="已回到原题，没有提交实战。你会怎样口头验证刚才的判断？")
        if turn["turn_id"] in declined:
            turn.update(challenge_declined=True, followup_question=source_practice.ORAL_QUESTION)
            if (turn.get("move_to") or turn.get("stage_id")) in interview_plan.PRACTICAL:
                turn["followup_question"] = "这次只口答。请举一个输入，说明你会怎样判断结果是否符合预期。"
            if decision := turn.get("case_decision"):
                turn["followup_question"] = f"先不运行。只看 {decision['call']}，哪个条件会改变你的预测？"
            elif (turn.get("evidence_decision") or {}).get("action") == "retry_result":
                turn["followup_question"] = "按刚才的顺序口头推演。最后一次投递之前，已保存的任务、请求号和指纹分别是什么？"
        if receipt := receipts.get(turn["turn_id"]):
            turn.pop("rule_offer", None)
            turn.update(challenge_receipt=receipt, verify_prompt=None, followup_question=receipt["question"])
    positions = answer_positions(turns)
    replacements = {(t.get("session_id"), t["correction_of"]): t["turn_id"]
                    for t in turns if t.get("correction_of") and not t.get("retracted")}
    for turn in turns:
        turn["answer_position"] = positions.get(turn["turn_id"])
        if replaced_by := replacements.get((turn.get("session_id"), turn["turn_id"])):
            turn["corrected_by"] = replaced_by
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
        _add_node(pid, f"{'✓ ' if is_done else ''}代码追问: {probe['mutation_label']}", "probe", "resolved" if is_done else "probe", meta)
        if sid in seen_nodes:
            edges.append(
                {
                    "source": sid,
                    "target": pid,
                    "relation": "resolved" if is_done else "mutates",
                    "label": "已通过验证" if is_done else "改写对比",
                }
            )

    return {"nodes": nodes, "edges": edges}


async def _compute_bora_for_mission(db: AsyncSession, mission, records: list[Record]) -> dict[str, Any]:
    """为指定任务实时计算 BORA 3.0 驾驶舱状态（消费所有持久化 attempt / counterfactual / reference 记录）。"""
    observations, _ = _extract_observations_from_records(records, await casefile.choices_for(db, mission.id))
    all_labs = _all_studio_labs()

    seen_tasks = await previously_issued_tasks(db, mission)
    seen_tasks.update(r.data.get("task_id") for r in records if r.kind == "hint"
                      or (r.kind == "event" and r.data.get("action") == "issue_challenge"))
    fail_streak: dict[str, int] = {}
    for attempt in growth_attempts(records).values():
        tid = str(attempt.get("task_id") or "")
        seen_tasks.add(tid)
        fam = str(attempt.get("family_id") or (all_labs.get(tid) or {}).get("family_id") or "")
        if fam:
            fail_streak[fam] = 0 if attempt.get("passed") else fail_streak.get(fam, 0) + 1

    candidates: list[BoraActionCandidate] = []
    aided = assisted_families(records, all_labs)
    for lab_id, spec in all_labs.items():
        if (lab_id in seen_tasks or spec.get("family_id") in aided) and spec.get("split") == "retest":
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


@router.get("/reading-example")
async def reading_example():
    """匿名可看的教学示范，使用真实精读投影，不创建账户和面试记录。"""
    session = {"session_id": "sample", "finished_at": "sample",
               "plan": {"session_id": "sample", "profile": {"role": "前端开发"}, "material": {"origin": "example"}}}
    cases = [
        ("提交订单时页面超时，用户能再点一次吗？", "页面超时，上一笔一定没提交，我会直接再发一次。"),
        ("报表助手返回了生成成功的截图，任务就完成了吗？", "我看到截图就认为报表可以交付了。"),
        ("怎么知道检索到了正确版本？", "我会先看检索返回的文件名。"),
    ]
    turns = [{"turn_id": str(i), "session_id": "sample", "stage_id": "design", "stage_title": "情境讨论",
              "question": question, "answer": answer} for i, (question, answer) in enumerate(cases, 1)]
    return reading_for(session, turns)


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
async def upload_resume_for_quickscan(file: UploadFile, user: User = Depends(get_required_user)):
    """登录用户上传 PDF / DOCX / MD / TXT 简历文件并解析为可体检的项目经历草稿。"""
    name = file.filename or "resume.txt"
    try:
        content = await file.read(MAX_BYTES + 1)
        if not content or len(content) > MAX_BYTES:
            raise MaterialParseError("size", f"请选择不超过 {MAX_BYTES_MB} MB 的非空简历文件", retryable=True)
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
    await recover_expired(db, user.id, mission_id)
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    choices, original = await casefile.choices_for(db, mission_id), _interview_turns(records)
    turns = casefile.shown_turns(records, original, choices)
    clock = studio_interview.latest_clock(records)
    anchor = ((clock.get("challenge") or clock.get("return_anchor") or {}) if clock and clock["status"] != "finished" else {})
    if clock and clock["status"] != "finished" and (plan := interview_plan.plan_for(records, clock)):
        anchor = plan["material"]
    latest_scan = _read_scan(records, anchor.get("scan_id")) if anchor.get("scan_id") else None
    if not anchor:
        latest_scan = _profile_scan(records)
    passed_probes = set()
    if latest_scan:
        latest_scan["audits"] = casefile.standing(latest_scan.get("audits") or [], records, choices)
        latest_scan = casefile.shown_scan(latest_scan, records, choices)
        current_probes = latest_scan.get("counterfactual_probes") or []
        for turn in turns:
            if turn.get("retracted") or turn.get("muted"):
                continue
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
    lab_catalog = _all_studio_labs()
    growth = growth_attempts(records)
    lab_attempts = [
        {**growth.get(r.id, r.data), "counts_for_growth": r.id in growth} for r in records
        if r.kind == "attempt" and (
            r.data.get("source_channel") != "workbench" or r.data.get("task_id") in lab_catalog
        )
    ]
    traces = [t["workflow_trace"] for t in [*turns, *ref_evals] if t.get("workflow_trace")]
    latest_trace = traces[-1] if traces else []
    # 面完的场次，别处引了他撤回的话也盖住。正在面的这一场，屏幕上要显示原题，只拿掉他那一答。
    veil = casefile.hushed(original, choices, records, mission.jd or "")
    running = clock["session_id"] if clock and clock["status"] != "finished" else None
    timelines = casefile.timelines(records, turns, choices)
    view = casefile.shown_session(studio_interview.session_view(records, clock, latest_scan, utc_now()), choices)

    return {
        "mission": {"id": mission.id, "title": mission.title, "role": mission.role, "jd": mission.jd, "daily_minutes": mission.daily_minutes},
        "scan_result": latest_scan,
        "interview_session": view if running else veil(view),
        "counterfactual_turns": [t if t.get("session_id") == running and running else veil(t) for t in turns],
        "interview_timelines": [s if s["session_id"] == running else veil(s) for s in timelines],
        "reference_evals": ref_evals,
        "lab_attempts": lab_attempts,
        "passed_lab_ids": sorted({str(a.get("task_id")) for a in lab_attempts if a["counts_for_growth"] and a.get("passed") and a.get("task_id")}),
        "passed_probes": sorted(passed_probes),
        "bora": await _compute_bora_for_mission(db, mission, records),
        "memories": await memory_mod.list_memories(db, user.id, mission.id),
        "latest_trace": latest_trace,
    }


def _selected_material(records, scan_id):
    """只能选择本任务内的扫描；不选择则仅按岗位面试。"""
    if not scan_id:
        return None
    scan = _read_scan(records, scan_id)
    if not scan:
        raise HTTPException(409, "这份项目材料无法读取，请重新选择。")
    return scan


@router.get("/dossier-corrections/{mission_id}")
async def dossier_corrections(mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """面试里更正过、档案还没跟上的分工。档案改过之后自然不再列出。"""
    await service.owned(db, mission_id, user.id)
    return _open_corrections(await records_for(db, mission_id), await casefile.choices_for(db, mission_id))


def _open_corrections(records, choices) -> list[dict]:
    saved = next((r.data for r in reversed(records) if r.kind == "dossier"), {})
    current = {p.get("id"): p for p in saved.get("projects", ())}
    turns = casefile.spoken(_interview_turns(records), choices)  # 停用、撤回的那一答顺口改的分工，也不再提
    pending = {}
    for plan in (r.data for r in records if r.kind == "interview_plan"):
        catalog = interview_catalog.catalog_for(plan, turns, plan.get("session_id"))
        if catalog.scan_origin == "example":
            continue
        opened = ((plan.get("material") or {}).get("dossier") or {}).get("projects", ())
        for project, before in zip(catalog.projects, opened, strict=False):
            now = current.get(before.get("id"))
            if not project.corrected or not now or now.get("contribution") != before.get("contribution"):
                continue
            if project.ownership == "confirmed" and project.contribution in {"", now.get("contribution")}:
                continue
            pending[before["id"]] = {"id": before["id"], "name": project.name, "duty": project.contribution,
                                     "ownership": project.ownership}
    return list(pending.values())


@router.post("/interview-plan/{mission_id}")
async def preview_interview_plan(mission_id: str, body: interview_plan.PlanningInput, personalize: bool = False,
                                 user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """本地生成候选环节，只有主动选择智能推荐才调用模型。"""
    owner = user.id  # 出题途中会回滚一次，之后不能再读user
    mission = await service.owned(db, mission_id, owner)
    if mission.status == "archived":
        raise HTTPException(409, "已归档任务不可修改")
    records = await records_for(db, mission_id)
    scan = _selected_material(records, body.scan_id)
    if body.review_from and personalize:
        raise HTTPException(409,"原题加练保留已选题面，不能重新出题。")
    context = await interview_context.prepare(db, mission_id, body, records)
    if context and personalize:
        raise HTTPException(422,"已选择专用面试内容，请不要同时使用智能推荐。")
    source = interview_plan.planning_material(body, scan, await casefile.kept(db, mission_id, records))
    rulings = await casefile.choices_for(db, mission_id)
    choices, view, seen = interview_plan.settled_catalog(body, source, scan, _all_studio_labs(), rulings)
    if body.live and not body.review_from:
        from proofpilot.domain import interview_objectives
        objectives = interview_objectives.plan_objectives(view.profile.model_dump(), seen, body.minutes)
        interview_objectives.bind(choices, objectives, preserve_opening=bool(context), english=body.profile.language == "en")
    if "lens" in context:
        for option in choices:
            if option["id"] in coach.ORAL:
                option["reason"] = "围绕本次专项方向练习。"
    proposal = None
    output = {}
    learned: dict = {}
    if body.live and not body.review_from:
        await approach.bind(db, owner, learned, mission_id=mission_id, material=source)
    if personalize:
        before = casefile.snapshot(rulings)
        await db.rollback()
        proposal = await interview_dialogue.propose(mission_id, view, seen, choices)
        current = await lock_mission_write(db, mission_id, owner)
        fresh = await records_for(db, mission_id)
        if current.status == "archived" or await casefile.changed(db, mission_id, before) or interview_plan.planning_material(
            body, _selected_material(fresh, body.scan_id), await casefile.kept(db, mission_id, fresh)
        ) != source:
            raise HTTPException(409, "推荐过程中材料发生变化，请重新核对。")
        target = next((item for item in choices if item["id"] == proposal["focus"]
                       and item["id"] not in interview_plan.PRACTICAL | {"project"}), None)
        if target is None:
            raise HTTPException(502, "面试建议超出了可选环节。")
        interview_plan.apply_suggestion(target, proposal)
        row = Record(mission_id=mission_id, kind="interview_proposal",
                     data={**proposal, "profile": body.profile.model_dump(), "material": source, "settled": seen})
        db.add(row)
        await db.commit()
        output = {"proposal_id": row.id, "focus": target["id"], "workflow_trace": proposal["workflow_trace"],
                  "usage": proposal["usage"], "model": proposal["model"]}
    if body.live and not body.review_from and not context:
        output["probes"] = await interview_probes.preview(
            db, owner, mission_id, source, body.minutes, body.profile.language)
    return {
        **output, "material": source, "options": choices,
        "stages": tempo.adjust(interview_plan.recommend(view, seen, choices, proposal), approach.bound(learned).value("minutes")),
        "ai_available": get_settings().jiuwen_configured, **approach.announced(learned),
    }


async def _session_receipt(db, mission_id, records, updated, scan, now):
    view = studio_interview.session_view(records, updated, scan, now)
    return casefile.shown_session(view, await casefile.choices_for(db, mission_id))


@router.post("/interview-session/{mission_id}")
async def update_interview_session(mission_id: str, body: InterviewSessionRequest, request:Request, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """控制这场面试的活动时间；daily_minutes 仍单独用于每日训练预算。"""
    owner = user.id
    state=getattr(request.app.state,"workflow_state",None)
    if body.operation=="start" and body.plan and body.plan.live and state in {"starting","slow","unavailable"}:
        raise HTTPException(503,"面试官服务还没准备好，档案已保留，可以继续编辑。")
    mission = await lock_mission_write(db, mission_id, user.id)
    if mission.status == "archived":
        raise HTTPException(status_code=409, detail="已归档任务不可修改")
    if (body.operation in {"start", "resize"}) != (body.duration_minutes is not None):
        raise HTTPException(status_code=422, detail="开始或调整场次时请指定目标分钟数")
    records = await records_for(db, mission.id)
    clock = studio_interview.latest_clock(records)
    if (clock["revision"] if clock else 0) != body.expected_revision or body.session_id not in {None, (clock or {}).get("session_id")}:
        raise HTTPException(status_code=409, detail="面试状态已更新，请重新读取")
    now = utc_now()
    plan = interview_plan.plan_for(records, clock) if body.operation != "start" else None
    if body.plan and (body.operation != "start" or body.plan.minutes != body.duration_minutes):
        raise HTTPException(422, "仅在开场时接受与总时长一致的面试方案。")
    if body.adapt_from and body.operation != "next":
        raise HTTPException(422, "只能在进入下一环节时采用实战建议。")
    if body.operation == "next":
        if not plan:
            raise HTTPException(409, "当前没有分阶段的面试。")
        turns = _interview_turns(records)
        updated = interview_plan.move_stage(clock, plan, studio_interview.active_seconds(clock, now), turns)
        if body.adapt_from:
            updated["exercise_choices"] = interview_plan.choose_exercise(
                plan, clock, turns, body.adapt_from, _all_studio_labs()
            )
        if plan.get("live"):
            # 转环节的第一问也照他现在的选择来：刚停用的项目不点名，换一个或者问不点名的题。
            case = await casefile.open_case(db, owner, mission_id, plan, records, turns)
            desk = await prep.ready(db, case.plan, clock, case)
            staged, acting = prep.dress(case.plan, case.stage(interview_plan.current_stage(plan, clock)), {"prep": desk, "index": clock["stage_index"]}, list(case.turns))
            entered = staged["stages"][updated["stage_index"]]
            entered = {**entered, **(updated.get("exercise_choices") or {}).get(entered["id"], {})}
            english = plan["profile"].get("language") == "en"
            if live_dialogue.can_invite(entered):
                turn_id = uuid4().hex
                entry = live_dialogue.manual_invitation(acting, entered, turns, updated, turn_id, english)
                db.add(Record(id=turn_id, mission_id=mission_id, kind="counterfactual_turn", data=entry))
                lead_in, line = entry["lead_in"], entry["followup_question"]
                updated["handoff"] = {"stage_id": entered["id"], "line": line, "lead_in": lead_in,
                                      "invitation": True, "turn_id": turn_id}
            else:
                lead_in, line = live_dialogue.move_along(acting, entered, english)
                updated["handoff"] = {"stage_id": entered["id"], "line": line, "lead_in": lead_in}
            updated["prep"] = prep.settle(clock, desk, staged, entered["id"], line, lead_in)
    else:
        updated = studio_interview.change_clock(clock, body.operation, body.duration_minutes, now)
    if body.plan:
        scan = _selected_material(records, body.plan.scan_id)
        plan = interview_plan.build_plan(body.plan, scan, _all_studio_labs(), await casefile.kept(db, mission_id, records), await casefile.choices_for(db, mission_id))
        context = await interview_context.prepare(db, mission_id, body.plan, records, starting=True)
        interview_context.bind(plan, body.plan, context)
        plan["session_id"] = updated["session_id"]
        proposed = [r.data.get("focus") for r in records if r.id == body.plan.proposal_id]
        if plan.get("live"):
            await approach.bind(db, owner, plan, mission_id=mission_id)
        snapshot = Record(mission_id=mission_id, kind="interview_plan", data=plan)
        db.add(snapshot)
        records.append(snapshot)
        updated.update(stage_index=0, stage_start=0, stage_history=[])
    building = bool(body.plan and body.plan.live and not body.plan.review_from and not context) and (
        await interview_probes.open_session(
            db, owner, mission_id, updated["session_id"], plan, body.plan.revisit, body.plan.slip, body.plan.check))
    if body.operation == "resume" and clock.get("challenge"):
        updated["left_turn_id"] = clock["challenge"]["turn_id"]
    if body.operation == "finish":
        if plan:
            updated = interview_plan.move_stage(updated, plan, updated["elapsed_seconds"], _interview_turns(records), finishing=True)
        await interview_probes.reveal(db, updated["session_id"])
        updated["transfer_forecasts"] = interview_forecast.freeze(
            updated["session_id"], records, _all_studio_labs(), await previously_issued_tasks(db, mission),
        )
    row = Record(mission_id=mission_id, kind="event", request_id=f"studio-interview:{updated['revision']}", data=updated)
    db.add(row)
    await _commit_interview_record(db, mission_id, row.request_id)
    request.app.state.prepared_answers.invalidate(owner, mission_id, updated["revision"])
    if building:
        interview_probes.prepare_later(updated["session_id"], plan["material"])
    if body.plan and not body.plan.review_from and not context:
        # 他做自我介绍的时候备课。本人点选的项目、看过的推荐题面都不改。
        prep.begin(owner, mission_id, updated["session_id"], plan,
                   chosen=[s.id for s in body.plan.stages if s.project_index is not None], skip=proposed)
    if body.operation == "finish" and plan and plan.get("live"):
        approach.learn_later(owner, mission_id, updated["session_id"])
    if body.operation in {"pause", "finish"}:
        interview_video.release_video(mission_id, updated["session_id"])
    scan = _selected_material(records, plan["material"]["scan_id"]) if plan else _read_scan(records)
    return await _session_receipt(db, mission_id, records, updated, scan, now)


class CancelPreparation(BaseModel):
    """取消仅需草稿身份，不再上传已撤回的内容。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    session_id: str = Field(min_length=32, max_length=32)
    expected_revision: int = Field(ge=1)
    client_submission_id: str = Field(pattern=r"^[0-9a-f]{32}$")


@router.post("/interview-session/{mission_id}/prepare-answer/cancel")
async def cancel_preparation(mission_id: str, body: CancelPreparation, request: Request,
                             user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """取消未正式认领的准备任务。迟到的取消不会撤回已提交的回答。"""
    await service.owned(db, mission_id, user.id)
    key = Submission(user.id, mission_id, body.session_id, body.expected_revision, body.client_submission_id)
    return {"cancelled": request.app.state.prepared_answers.cancel(key)}


@router.post("/interview-session/{mission_id}/prepare-answer", status_code=202)
async def prepare_answer(mission_id: str, body: StageAnswer, request: Request,
                         user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """用户开启提前准备后受理终稿。不返回问题，不写记录，不推进面试。"""
    mission = await service.owned(db, mission_id, user.id)
    if body.interaction_mode not in {"voice", "video"} or not body.client_submission_id or body.source_check or body.boundary_choice or body.correction_of:
        return {"prepared": False}
    return await _answer_stage(mission, body, db, request.app.state.prepared_answers, prepare_only=True)


@router.post("/interview-session/{mission_id}/answer")
async def answer_stage(mission_id: str, body: StageAnswer, request: Request, user: User = Depends(get_required_user),
                       db: AsyncSession = Depends(get_db), x_require_prepared: bool = Header(False)):
    """按场次版本接续实际问句。断线重发同一轮只回读已保存的结果。"""
    mission = await service.owned(db, mission_id, user.id)
    with interview_slot(mission_id, body.session_id):
        return await _answer_stage(mission, body, db, request.app.state.prepared_answers,
                                   require_prepared=x_require_prepared)


async def _replay_receipt(db, mission_id, records, prior):
    """重发只回读原轮次，原话和引过它的追问按当前案卷显示。"""
    receipt = {**prior.data, "turn_id": prior.id}
    choices = await casefile.choices_for(db, mission_id)
    if not choices:
        return receipt
    turns = _interview_turns(records)
    [shown] = casefile.shown_turns(records, [receipt], choices)
    if shown.get("muted"):
        shown = casefile.emptied(shown)
    shown.pop("first_said", None)
    return casefile.veiled(turns, choices, records, sid=receipt.get("session_id"))(shown)


async def _answer_stage(mission, body: StageAnswer, db: AsyncSession, preparations: PreparedAnswers,
                        *, prepare_only=False, require_prepared=False):
    mission_id = mission.id
    records = await records_for(db, mission_id)
    key = f"studio-interview:{body.expected_revision + 1}"
    # 旧客户端保持原摘要，新客户端按这次提交的标识区分不同窗口里的同文作答。
    exclude = {name for name in ("client_submission_id","source_check","final_segment_chars","boundary_choice","reclaim_of","continues","revised")
               if getattr(body,name) is None}
    # 可选播报进度未发送时，保持旧客户端断线重发的请求摘要不变。
    exclude = {name: True for name in exclude}
    gaps = {i: {"completed_chars"} for i, trace in enumerate(body.voice_playbacks)
            if trace.completed_chars is None}
    if gaps:
        exclude["voice_playbacks"] = gaps
    digest = hashlib.sha256(body.model_dump_json(exclude=exclude).encode()).hexdigest()
    prior = next((r for r in records if r.request_id == key), None)
    if prior and prior.kind == "counterfactual_turn" and prior.data.get("submission_hash") == digest:
        if prepare_only:
            return {"prepared": False}
        prior_plan = next((r.data for r in records if r.kind == "interview_plan"
                           and r.data.get("session_id") == prior.data.get("session_id")), None)
        if prior_plan and (prior_plan.get("context_selection") or body.boundary_choice):
            await interview_context.current(db, mission_id, prior_plan, records)
        return await _replay_receipt(db, mission_id, records, prior)
    clock = studio_interview.latest_clock(records)
    reopened = bool(body.continues and clock and (clock.get("handoff") or {}).get("turn_id") == body.continues)
    if reopened:
        clock = studio_interview.reopen_stage(records, clock, body.continues)
    plan = interview_plan.plan_for(records, clock)
    if (mission.status == "archived" or not plan or clock["session_id"] != body.session_id
            or clock["revision"] != body.expected_revision or clock["status"] != "running"):
        raise HTTPException(409, "面试状态已更新，请核对当前题目。")
    context = await interview_context.current(db, mission_id, plan, records)
    if context:
        plan = {**plan, "context": context}
    stage = interview_plan.current_stage(plan, clock)
    if stage["id"] == "project" and not plan.get("live"):
        raise HTTPException(409, "项目深挖请使用已绑定的源码题。")
    turns = _interview_turns(records)
    reclaimed, joined = None, body.reclaim_of or body.continues
    if joined and casefile.ruling(await casefile.choices_for(db, mission_id), joined) != ("on", ""):
        # 并进新的一条就换了编号，他在案卷里的选择跟不过去，旧话又会冒出来。
        raise HTTPException(409, "你在案卷里动过刚才那一答，不能再接在它后面。请单独说这一句。")
    if body.reclaim_of:
        reclaimed = next((t for t in reversed(turns) if t.get("session_id") == body.session_id and not t.get("retracted")), None)
        if (not plan.get("live") or not reclaimed or reclaimed["turn_id"] != body.reclaim_of
                or reclaimed.get("control_text") != body.answer or reclaimed.get("stage_id") != stage["id"]
                or stage["id"] == "questions" or body.correction_of or body.source_check or body.boundary_choice):
            raise HTTPException(409, "只能把本环节刚才那句话改回回答。")
        turns = [t for t in turns if t["turn_id"] != body.reclaim_of]
    continued = None
    if body.continues:
        continued = next((t for t in reversed(turns) if t.get("session_id") == body.session_id and not t.get("retracted")), {})
        said = continued.get("control_text") or continued.get("answer") or ""
        if (not plan.get("live") or continued.get("turn_id") != body.continues or continued.get("stage_id") != stage["id"]
                or not said or body.answer == said or not (body.revised or body.answer.startswith(said))
                or body.correction_of or body.reclaim_of or body.source_check or body.boundary_choice
                or any(continued.get(k) for k in ("challenge_receipt", "challenge_left", "challenge_declined",
                                                  "source_check", "boundary_of"))):
            raise HTTPException(409, "刚才那一答已经有了新进展，请核对当前题目。")
        turns = [t for t in turns if t["turn_id"] != body.continues]
        # 接着说的是一次更正，或是改回作答的话，合并后的整段仍按原来的关系处理。
        body = body.model_copy(update={k: continued.get(k) for k in ("correction_of", "reclaim_of")})
    if plan.get("live"):
        last = interview_dialogue.last_live_turn(turns, body.session_id, stage)
    else:
        last = next((t for t in reversed(turns) if t.get("session_id") == body.session_id
                     and t.get("stage_id") == stage["id"]), None)
        if not last and stage.get("entry_turn_id"):
            last = next((t for t in turns if t["turn_id"] == stage["entry_turn_id"]
                         and t.get("session_id") == body.session_id), None)
    question = (reclaimed or continued or {}).get("question") or (last["followup_question"] if last else stage["opening"])
    if body.correction_of and plan.get("live"):
        corrected=next((t for t in turns if t["turn_id"]==body.correction_of and t.get("session_id")==body.session_id),None)
        if not corrected or corrected.get("control") or corrected.get("stage_id")!=stage["id"] or corrected.get("challenge_receipt") or corrected.get("source_check"):
            raise HTTPException(409,"只可更正当前环节未绑定实战的回答。")
        question=corrected["question"]
    sampled = studio_interview.active_seconds(clock, utc_now())
    pace = interview_plan.stage_progress(clock, plan, int(sampled), turns)
    exercises = interview_plan.upcoming_exercises(plan, clock["stage_index"], _all_studio_labs())
    timing = {**pace, "elapsed": sampled}
    owner = mission.user_id
    submission = Submission(owner, mission_id, body.session_id, body.expected_revision, body.client_submission_id or "")
    if plan.get("evidence_mode") == "bounded":
        if prepare_only:
            return {"prepared": False}

        async def reserve_selection():
            """一次获批占一个名额。供应商失败或缺失回执不返还，避免并发超用。"""
            await db.rollback()
            locked = await lock_mission_write(db, mission_id, owner)
            recent = await records_for(db, mission_id)
            current = studio_interview.latest_clock(recent)
            if (locked.status == "archived" or not current or current["session_id"] != body.session_id
                    or current["revision"] != body.expected_revision or current["status"] != "running"
                    or await interview_context.current(db, mission_id, plan, recent) != context):
                raise HTTPException(409, "场次或授权已变化，未发起代码取证。")
            reserved = [r for r in recent if r.kind == "evidence_selection"
                        and r.data.get("session_id") == body.session_id]
            if len(reserved) >= 2 or any(r.data.get("revision") == body.expected_revision for r in reserved):
                await db.rollback()
                return False
            db.add(Record(mission_id=mission_id, kind="evidence_selection",
                          request_id=f"select:{body.session_id}:{body.expected_revision}",
                          data={"session_id": body.session_id, "revision": body.expected_revision}))
            await db.commit()
            return True

        timing["reserve_selection"] = reserve_selection
    if plan.get("live"):
        timing["approach"] = approach.at(plan, turns)
        # 本人在案卷页停用、更正或撤回的，从这一问起就按改过的材料来。
        case = timing["case"] = await casefile.open_case(db, owner, mission_id, plan, records, turns)
        frozen, plan, stage, turns = plan["material"], case.plan, case.stage(stage), list(case.turns)
    else:
        case = timing["case"] = await casefile.plain_case(db, mission_id, plan, records, turns)
        turns = list(case.turns)
    if plan.get("live"):
        _, asked_id, _ = interview_control.current_question(turns, body.session_id, stage)
        timing["probes"] = await interview_probes.snapshot(
            db, body.session_id, turns, asked_id, frozen, last_stage=clock["stage_index"] + 1 == len(plan["stages"]),
            stage_id=stage["id"], replacing=body.continues)
        await interview_probes.promise(db, timing["probes"], mission_id, stage, turns, question, body)
    staged, acting = plan, stage
    if plan.get("live"):
        # 备课只换这一轮用的题面，冻结的计划不动。
        timing["prep"] = await prep.ready(db, plan, clock, timing["case"])
        staged, acting = prep.dress(plan, stage, timing, turns, body.answer)
    # 后台任务仅捕获只读问答快照，不持有请求、数据库会话或ORM对象。
    generate = partial(interview_dialogue.respond, mission_id, staged, acting, turns, question, body, timing, exercises)
    prepared = None
    if require_prepared and not preparations.waiting(submission):
        # 即使确认先到，也不能让迟到的准备在用户获知失效后启动。
        preparations.cancel(submission)
        raise HTTPException(409, "提前准备的内容已失效，请核对回答后重新提交。",
                            headers={"X-Preparation-State": "missing"})
    if prepare_only and interview_probes.busy(timing.get("probes"), stage):
        return {"prepared": False}
    if prepare_only or preparations.waiting(submission):
        actions = live_dialogue.preparation_actions(plan, stage, turns, body, timing, last, starting=prepare_only)
        if prepare_only and not actions:
            return {"prepared": False}
        # 场次内容、授权、已播进度和允许动作都要一致。剩余秒数只是提示，正式落库按提交时钟。
        signature = hashlib.sha256(json.dumps(
            [digest, plan, question, clock["stage_index"], actions,
             [t for t in turns if t.get("session_id") == body.session_id],
             # 提示级别和快慢由上面的轮次推出来，面法冻结在计划里。案卷另有选择，要单独比对。
             repr(timing.get("case"))],
            sort_keys=True, ensure_ascii=False,
        ).encode()).hexdigest()
        if prepare_only:
            return {"prepared": preparations.start(submission, signature, generate)}
        prepared = preparations.claim(submission, signature)
    elif submission.submission_id:
        # 即使确认先到，也要阻止网络中迟到的准备再次启动推理。
        preparations.claim(submission, "")
    if body.boundary_choice:
        choice = body.boundary_choice
        if not last or not plan.get("live") or not plan["material"].get("dossier_id") or stage["id"] != "project":
            raise HTTPException(409, "本场没有可确认的边界解释。")
        await db.rollback()
        locked = await lock_mission_write(db, mission_id, owner)
        recent = await records_for(db, mission_id)
        current = studio_interview.latest_clock(recent)
        if (not current or locked.status == "archived" or current["status"] != "running"
                or current["session_id"] != body.session_id or current["revision"] != body.expected_revision
                or current.get("challenge") or await interview_context.current(db, mission_id, plan, recent) != context):
            raise HTTPException(409, "当前题目或档案已变化，未执行。")
        scan = _selected_material(recent, plan["material"]["scan_id"])
        probe = boundary_dialogue.original_probe(plan, stage, scan)
        active = casefile.spoken(_interview_turns(recent), await casefile.choices_for(db, mission_id))
        prior_turn = interview_dialogue.last_live_turn(active, body.session_id, stage)
        if not prior_turn or prior_turn.get("scan_id") != scan["scan_id"] or prior_turn.get("oral_only"):
            raise HTTPException(409, "只讨论或已换题时不执行原先的检查。")
        action, decision = boundary_dialogue.resolve(probe, prior_turn, choice, active)
        run_id = None
        if action == "verify_boundary":
            # 先持久认领本轮唯一的授权。响应丢失时只读回已保存的结果，未决记录不能再执行。
            token = "boundary:" + choice.source_turn
            if any(r.request_id == token for r in recent):
                raise HTTPException(409, "这次检查已有运行申请，请核对进度或继续口述。")
            run_id = uuid4().hex
            db.add(Record(id=run_id, kind="boundary_run", request_id=token, mission_id=mission_id, data={
                "session_id": body.session_id, "source_turn_id": choice.source_turn, "status": "reserved",
                "source_hash": scan["source_file_sha256"], "original_snapshot": probe["assessment_snapshot"],
                "check_snapshot": boundary_dialogue.check_snapshot(probe, prior_turn["rule_offer"], choice.prediction),
                "submission_hash": digest,
            }))
            await db.commit()
        data = await boundary_dialogue.followup(probe, prior_turn, choice, action, decision, run_id)
        data.update(question=question, stage_id=stage["id"], stage_title=stage["title"],
                    host=stage["host"], interaction_mode=body.interaction_mode)
    elif body.source_check:
        if (not plan.get("live") or stage["id"]!="project" or body.correction_of
            or any(t.get("session_id")==body.session_id and t.get("stage_id")=="project" for t in turns)):
            raise HTTPException(409,"只能在本场的源码原题上首次核对预测。")
        scan=_selected_material(records,plan["material"]["scan_id"])
        data=await source_practice.check_original(plan,stage,scan,question,body,_all_studio_labs())
    elif prepared is not None:
        try:
            # 不把HTTP断线传播给准备任务。只在本请求的副本上补写回执与提交时间。
            data = dict(await asyncio.shield(prepared))
        except HTTPException as exc:
            # 只标明原任务已失败且尚未落库。网关生成的错误、状态冲突不开放新提交。
            if exc.status_code not in (429, 502, 503, 504):
                raise
            raise HTTPException(exc.status_code, exc.detail,
                                headers={**(exc.headers or {}), "X-Preparation-State": "failed"}) from exc
        except asyncio.CancelledError:
            if not prepared.cancelled():
                raise
            raise HTTPException(409, "提前准备已取消，请核对当前面试状态。") from None
        except Exception as exc:
            # 仅限已认领、尚无持久化副作用的任务。不要把上游内容和用户原话写入错误。
            logging.getLogger(__name__).error("提前准备失败 (%s)", type(exc).__name__)
            raise HTTPException(502, "提前准备未能完成，请核对当前回答。",
                                headers={"X-Preparation-State": "failed"}) from None
    else:
        data = await generate()
    effects = data.pop("_probe", None)
    if plan["material"].get("dossier_id"):
        lab = _all_studio_labs().get(stage.get("lab_id"), {})
        # 只沿本题回填结构化题域，口述内容和岗位名称都不能把本轮归到其它实战。
        domain = lab.get("skill_id") or (stage.get("probe") or {}).get("skill_domain")
        if domain and not data.get("source_check") and stage["id"] not in {"match", "questions"}:
            data["skill_domain"] = domain
    data.update(session_id=body.session_id, session_revision=body.expected_revision + 1, submission_hash=digest,
                answer_seconds=0 if data.get("control") else max(0, sampled - (last["end_elapsed"] if last else clock["stage_start"])),
                end_elapsed=studio_interview.active_seconds(clock, utc_now()))
    lead_in = data.pop("lead_in", "")
    if body.voice_playbacks:
        data["voice_playbacks"] = [x.model_dump(exclude_none=True) for x in body.voice_playbacks]
    if body.client_submission_id:
        data["client_submission_id"] = body.client_submission_id
    if body.reclaim_of:
        data["reclaim_of"] = body.reclaim_of
    if body.continues:
        data["continues"] = body.continues
    refreshed = await _still_current(db, mission_id, owner, body.session_id, body.expected_revision)
    if await interview_context.current(db, mission_id, plan, refreshed) != context:
        raise HTTPException(409, "训练设置已更新，请重新提交本轮。")
    if await casefile.changed(db, mission_id, timing["case"]):
        raise HTTPException(409, "你刚改过案卷里的内容，这一问要按新的来。请重新提交。")
    if body.boundary_choice and run_id:
        reservation = next((r for r in refreshed if r.kind == "boundary_run" and r.id == run_id), None)
        if not reservation or reservation.data["submission_hash"] != digest or reservation.data["status"] != "reserved":
            raise HTTPException(409, "核对依据已失效，未保存本次结论。")
        reservation.data = {**reservation.data, "status": data["boundary_status"]}
    if (not body.boundary_choice and not body.source_check and not body.correction_of
            and plan.get("live") and plan["material"].get("dossier_id") and stage["id"] == "project"
            and (stage.get("probe") or {}).get("mutation_type") == "project_example"
            and not data.get("oral_only") and not body.oral_only and not body.speech_uncertain_words
            and not any(t.get("session_id") == body.session_id and t.get("rule_offer") for t in turns)):
        scan = _selected_material(refreshed, plan["material"]["scan_id"])
        probe = boundary_dialogue.original_probe(plan, stage, scan)
        boundary_dialogue.attach(data, probe)
    turn_id = uuid4().hex
    if plan.get("live"):
        # 已答题和新题各自有标识。旧记录仍按承载轮 ID 回读。
        _, answered_id, _ = interview_control.current_question(turns, body.session_id, stage)
        if body.correction_of:
            answered_id = corrected.get("question_id") or corrected["turn_id"]
        elif reclaimed:
            answered_id = reclaimed.get("question_id") or answered_id
        data["question_id"] = answered_id
        same = (data.get("control") and (data.get("decision") or {}).get("intent") != "pivot") or (
            data.get("next_action") == "wait" or (data.get("decision") or {}).get("intent") == "rephrase")
        data["next_question_id"] = answered_id if same and not data.get("boundary_of") else turn_id
        standing = guide.standing(turns, body.session_id, stage["id"])
        same_matter = {answered_id} if body.correction_of else {*standing.ids, standing.asked_id or answered_id}  # 为了带他想原题换过的几种问法都算这道题
        helped = guide.assistance(turns, body.session_id, same_matter)
        if body.correction_of:
            helped = max(helped, (corrected.get("assisted") or {}).get("level", 0))
        if helped and data.get("answer") and not data.get("control") and data.get("next_action") != "wait":
            # 提示之后答出来的，复盘里要写明，不算独立答对。
            data["assisted"] = {"level": helped}
            if (effects or {}).get("judged"):
                effects["judged"] = {**effects["judged"], "assisted": True}
        guide.stamp(data, turns, corrected if body.correction_of else None)
        _note_tempo(data, plan, turns, turn_id)
        tryout.mark(data, timing.get("approach"), turns)
    row = Record(id=turn_id, mission_id=mission_id, kind="counterfactual_turn", request_id=key, data=data)
    db.add(row)
    if effects or body.continues:
        await interview_probes.commit(db, body.session_id, effects or {}, turn_id=turn_id,
                                      next_question_id=data.get("next_question_id") or turn_id, replacing=body.continues)
    if reopened and not data.get("move_to"):
        # 说完整之后不再转场，把场次留在原来的环节。
        db.add(Record(mission_id=mission_id, kind="event", request_id=f"studio-interview:{data['session_revision'] + 1}",
                      data={**clock, "revision": data["session_revision"] + 1}))
    # 发言和转场同一事务，掉线时按原提交号恢复，不丢失新问题。
    if plan.get("live") and data.get("move_to"):
        advanced = interview_plan.move_stage(
            {**clock, "revision": data["session_revision"]}, plan, data["end_elapsed"],
            [*turns, {**data, "turn_id": turn_id}], skip_to=data["decision"].get("skip_to"))
        if plan["stages"][advanced["stage_index"]]["id"] != data["move_to"]:
            raise HTTPException(409, "环节已变化，请刷新计划。")
        advanced["handoff"] = {"stage_id": data["move_to"], "line": data["followup_question"], "lead_in": lead_in,
                               "turn_id": turn_id, "invitation": data["next_action"] == "challenge"}
        advanced["prep"] = prep.settle(clock, timing["prep"], staged, data["move_to"], data["followup_question"], lead_in)
        db.add(Record(mission_id=mission_id, kind="event", request_id=f"studio-interview:{advanced['revision']}",
                      data=advanced))
    await _commit_interview_record(db, mission_id, key)
    preparations.invalidate(owner, mission_id, body.expected_revision + 1)
    interview_probes.follow(timing.get("probes"), plan, stage, question, body, data, user_id=owner, mission_id=mission_id, turn_id=turn_id)
    return {**data, "turn_id": turn_id}


def _note_tempo(data, plan, turns, turn_id):
    """这一轮之后是快是慢，连同依据的是哪两次回答，记在这一轮上。"""
    now = tempo.state([*turns, {**data, "turn_id": turn_id}], data["session_id"], approach.bound(plan).value("level", 2))
    data["decision"] = {**(data.get("decision") or {}), "tempo": now.record()}


@router.get("/reference-demo/delivery")
async def delivery_comparison(
    response: Response, fault: Literal["between", "after", "lost", "none"] = "between",
    user: User = Depends(get_required_user),
):
    """相同订单和故障时点，实测三种写入顺序。只允许内置方案。"""
    from proofpilot.domain.reporting.delivery_lab import compare_delivery

    response.headers["Cache-Control"] = "private, no-store"
    return compare_delivery(fault)


@router.get("/observation-demo/{example}")
async def observation_example(
    example: Literal["shipping", "stock"], response: Response, user: User = Depends(get_required_user),
    boundary: bool = True, implementation: Literal["original", "alternative"] = "original",
    condition: Literal["matched", "different_version", "missing_receipt"] = "matched",
):
    """仅运行内置例子，永不提交用户作答。"""
    response.headers["Cache-Control"] = "private, no-store"
    return await observation_demo.observe(example, boundary=boundary, implementation=implementation, condition=condition)


class DemoSelection(BaseModel):
    """固定场次内的教学条件，禁止客户端写入观察值或成绩。"""
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    boundary: bool = Field(True, strict=True)
    implementation: Literal["original", "alternative"] = "original"
    condition: Literal["matched", "different_version", "missing_receipt"] = "matched"


@router.put("/interview-session/{mission_id}/observation-demo/{example}")
async def session_observation(mission_id: str, example: Literal["shipping", "stock"], body: DemoSelection,
                              user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """教学回执与作答分开。先校验归属，再在事务外运行，按请求号去重。"""
    owner = user.id
    mission = await service.owned(db, mission_id, owner)

    def opened(rows):
        return any(r.kind == "interview_plan" and r.data.get("session_id") == body.session_id for r in rows)

    records = await records_for(db, mission_id)
    if mission.status == "archived" or not opened(records):
        raise HTTPException(409, "本场记录已不可用。")
    key = "example:" + body.request_id
    options = body.model_dump(exclude={"session_id", "request_id"})
    identity = {"session_id": body.session_id, "example": example, **options}

    def replay(previous):
        if previous.kind != "observation" or previous.data.get("selection") != identity:
            raise HTTPException(409, "本次编号已用于其他条件。")
        return previous.data["result"]

    if prior := next((r for r in records if r.request_id == key), None):
        return replay(prior)
    await db.rollback()
    result = await observation_demo.observe(example, **options)
    current = await lock_mission_write(db, mission_id, owner)
    records = await records_for(db, mission_id)
    if current.status == "archived" or not opened(records):
        raise HTTPException(409, "本场记录已不可用，未保存示例。")
    if prior := next((r for r in records if r.request_id == key), None):
        return replay(prior)
    db.add(Record(mission_id=mission_id, request_id=key, kind="observation",
                  data={"session_id": body.session_id, "selection": identity, "result": result}))
    await db.commit()
    return result


@router.get("/interview-session/{mission_id}/basis")
async def interview_basis_card(
    mission_id: str, session_id: str, expected_revision: int, response: Response,
    user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db),
):
    """现场查看依据只读当前用户的已冻结材料，不写轮次，不调用生成服务。"""
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission_id)
    clock = studio_interview.latest_clock(records)
    if (mission.status == "archived" or not clock or clock.get("session_id") != session_id
            or clock.get("revision") != expected_revision or clock.get("status") != "running"
            or clock.get("challenge")):
        raise HTTPException(409, "面试状态已变化，请先核对进度。")
    plan = interview_plan.plan_for(records, clock)
    if not plan or not plan.get("live"):
        raise HTTPException(409, "当前场次没有实时题卡。")
    await interview_context.current(db, mission_id, plan, records)
    stage = interview_plan.current_stage(plan, clock)
    response.headers["Cache-Control"] = "private, no-store"
    shown, turns = await casefile.view(db, mission_id, plan, _interview_turns(records))
    card = interview_basis.explain(shown, stage, turns)
    return {**card, **await prep.because(db, mission.user_id, mission_id, clock, plan, records, _interview_turns(records), card["question_id"])}


@router.post("/interview-session/{mission_id}/control")
async def control_stage(mission_id: str, body: StageControl, request: Request, user: User = Depends(get_required_user),
                        db: AsyncSession = Depends(get_db)):
    """显式控制事件走确定性路径：除换说法外不调用模型，不制造回答，按提交键回读同一回执。"""
    mission = await service.owned(db, mission_id, user.id)
    with interview_slot(mission_id, body.session_id):
        return await _control_stage(mission, body, db, request.app.state.prepared_answers)


async def _control_stage(mission, body: StageControl, db: AsyncSession, preparations: PreparedAnswers):
    mission_id = mission.id
    records = await records_for(db, mission_id)
    key = f"studio-interview:{body.expected_revision + 1}"
    owner = mission.user_id
    # 播报进度只是提示，重发同一控制时不含它也能回读原回执。
    omitted = {"voice_playbacks"}
    if body.responsibility is None:
        omitted.add("responsibility")
    if body.repository_scan is None:
        omitted.add("repository_scan")
    digest = hashlib.sha256(("control:" + body.model_dump_json(exclude=omitted)).encode()).hexdigest()
    prior = next((r for r in records if r.request_id == key), None)
    if prior and prior.kind == "counterfactual_turn" and prior.data.get("submission_hash") == digest:
        original = next((r.data for r in records if r.kind == "interview_plan" and r.data.get("session_id") == body.session_id), None)
        if not original or mission.status == "archived":
            raise HTTPException(409, "原场次已不可用。")
        await interview_context.current(db, mission_id, original, records)
        return await _replay_receipt(db, mission_id, records, prior)
    clock = studio_interview.latest_clock(records)
    plan = interview_plan.plan_for(records, clock)
    if (mission.status == "archived" or not plan or clock["session_id"] != body.session_id
            or clock["revision"] != body.expected_revision or clock["status"] != "running" or clock.get("challenge")):
        raise HTTPException(409, "面试状态已更新，请核对当前题目。")
    if not plan.get("live"):
        raise HTTPException(409, "当前面试不支持现场控制。")
    context = await interview_context.current(db, mission_id, plan, records)
    stage = interview_plan.current_stage(plan, clock)
    if body.action == "switch_project" and stage.get("probe"):
        raise HTTPException(409, "源码推演绑定了本题代码，不能切换到其他项目。")
    if stage["id"] == "questions" and body.action != "wait":
        # 反问环节由候选人提问：没有可澄清、重听或更换的题面，按钮只能选本题允许的动作。
        raise HTTPException(409, "现在是你的反问时间，直接提问就行。")
    case = await casefile.open_case(db, owner, mission_id, plan, records, _interview_turns(records))
    plan, turns = case.plan, list(case.turns)
    question, question_id, last = interview_control.current_question(turns, body.session_id, stage)
    if body.question_id and body.question_id != question_id:
        # 题目已经切换：晚到的旧控制包不影响新题。
        raise HTTPException(409, "题目已经变化，请看当前题再操作。")
    heard = ""
    if body.voice_playbacks:
        # 首题还没有轮次记录，已播前缀只来自本次请求的播报进度。
        heard = spoken_question(question, body.voice_playbacks, (last or {}).get("heard_chars"))
    # 首题没有上一轮；只要本次播报没到题尾就算没念完，0 字也如实记录。
    unfinished = bool(body.voice_playbacks) and heard != question
    catalog = interview_catalog.catalog_for(plan, turns, body.session_id)
    target = interview_control.validate_target(body, catalog, interview_catalog.target_for(catalog, stage))
    said, spoken = interview_control.SPOKEN.get(body.action), {}
    desk = await prep.ready(db, plan, clock, case)
    staged, acting = prep.dress(plan, stage, {"prep": desk, "index": clock["stage_index"]}, turns)
    bluff = said and await interview_probes.asking(db, body.session_id, question_id, slip=True)
    english = plan["profile"].get("language") == "en"
    words = said and StageAnswer(session_id=body.session_id, expected_revision=body.expected_revision, interaction_mode=body.interaction_mode,
                                 answer=said[english])
    if bluff and body.action == "hint":
        spoken = live_dialogue.cross_check(words, stage, question, catalog, target, policy=plan.get("interaction_policy", "host-v1"), english=english)
    elif bluff:
        spoken = live_dialogue.keep_pace(words, stage, question, catalog, target, body.action, policy=plan.get("interaction_policy", "host-v1"), english=english)
    elif said:
        # 点按钮和开口说是一回事，走同一条路，也只调一次面试官。
        sampled = studio_interview.active_seconds(clock, utc_now())
        ready = {**staged, "context": context} if context else staged
        timing = {**interview_plan.stage_progress(clock, plan, int(sampled), turns), "elapsed": sampled,
                  "approach": approach.at(plan, turns), "case": case}
        spoken = await interview_dialogue.respond(mission_id, ready, acting, turns, question, words, timing, {})
        if not spoken.get("control"):
            raise HTTPException(502, "这一步没有接上，题目保持不变，可以再点一次。")
    decision = {
        "intent": body.action, "wording": "control", "need": "none", "gate": "discussion", "control": True,
        "project_id": target.project_id if target else None,
        "source_version": (target.version if target else catalog.source_version)[:40],
    }
    next_action, wording, reason, move_to, switch, lead_in = "control", "control", None, None, None, ""
    trace = {}  # 只有换说法调用模型：引擎、用量与追踪取自实际结果。
    if body.action in {"clarify_scope", "switch_project"}:
        if body.action == "switch_project":
            switch = {"project_id": target.project_id}
            line = interview_control.switched_question(target, stage)
            next_action, wording = "clarify", "stage_prompt"
        else:
            line = interview_control.scope_line(catalog, target, stage, unfinished)
    elif body.action == "clarify_goal":
        line = interview_control.goal_line(stage, catalog, last)
    elif body.action == "repeat":
        line, wording, reason = question, "stage_prompt", "interrupted_question"
    elif body.action == "rephrase" and (special := await interview_probes.reworded(
            db, body.session_id, turns, question_id, question, plan["material"], stage["id"])):
        # 特殊提问不交给模型改写，换了字就可能变了意思。
        line, wording, reason = special, "stage_prompt", "interrupted_question"
    elif said:
        # 正在问的这道不能换难易，原样再问一遍。
        line, wording = spoken.get("followup_question") or question, "stage_prompt"
    elif body.action == "dispute":
        line = "好，哪里和实际不一样？说说看。"
    elif body.action == "wait":
        line, next_action, wording = interview_control.wait_line(plan["profile"].get("language")), "wait", "stage_prompt"
    elif body.action == "use_repository":
        record = next((r for r in records if r.id == body.repository_scan and r.kind == "studio_scan"), None)
        if not target or target.ownership != "confirmed" or stage.get("probe") or catalog.scan_origin == "example":
            raise HTTPException(409, "请先确认个人项目，不能改写本题的冻结源码。")
        if not record or not (projection := interview_catalog.pinned_source(record)) or not projection["pieces"]:
            raise HTTPException(409, "尚无可用的同版行段。")
        links = (plan["material"].get("dossier") or {}).get("links", [])
        if not any(link.rstrip("/").removesuffix(".git").replace("gitcode.com/", "atomgit.com/") ==
                   record.data["repo_url"].rstrip("/").removesuffix(".git") for link in links):
            raise HTTPException(409, "仓库不在本场已确认材料中。")
        decision["confirmed_source"] = {"project_id": target.project_id, "scan_id": record.id}
        line = f"下一问会参考「{target.name}」的{projection['version'][:8]}版本。当前题目和之前的回答不变。"
    elif body.action == "correct_role":
        switch = {"project_id": target.project_id, "ownership": body.ownership} if target else None
        line = interview_control.role_line(target, body.ownership, stage)
        if body.responsibility:
            if not target or stage.get("probe"):
                raise HTTPException(409, "请先明确项目，源码原题不能改写分工。")
            switch = interview_control.responsibility_change(target, body.responsibility.strip())
            line = interview_control.revised_question(target, switch["responsibility"])
            next_action, wording = "clarify", "stage_prompt"
            decision["reason"] = "按本人更正后的分工重设考察范围。"
    elif body.action == "change_topic":
        # 源码题只有一段代码，换方向就是离开这道题。
        topic, prompt = (None, None) if stage.get("probe") else live_dialogue.next_topic(
            {**stage, "profile": plan["profile"]}, live_dialogue.active_records(turns, body.session_id), question, english=english)
        following = staged["stages"][clock["stage_index"] + 1 : clock["stage_index"] + 2]
        if prompt:
            line, next_action, wording, question_id = live_dialogue.switch_to(prompt, english), "clarify", "agenda", None
            decision.update(intent="pivot", topic=topic)
        elif following:
            lead_in, line = live_dialogue.move_along(stage, following[0], english)
            move_to, next_action, wording = following[0]["id"], "advance", "stage_prompt"
            if live_dialogue.can_invite(following[0]):
                next_action = "challenge"
        else:
            line = "这个环节就到这里。还有什么想补充的吗？"
    else:
        line, trace = await interview_control.rephrase_line(
            case.guard(interview_dialogue._generate), mission_id, plan, stage, question, catalog, target)
        next_action, decision["intent"] = "clarify", "rephrase"
        wording, reason = trace.pop("wording"), trace.pop("reason", None)
    if switch:
        decision["project_switch"] = switch
    decision["wording"] = wording
    if reason:
        decision["wording_reason"] = reason
    line = guide.honest(line) or guide.CONTINUE[english]
    lead_in = guide.honest(lead_in)
    data = {
        "engine": trace.get("engine", "control"), "workflow_trace": trace.get("workflow_trace", []),
        "usage": trace.get("usage", {"mode": "control"}), "evidence_ids": trace.get("evidence_ids", []),
        # 按钮不是发言：answer 留空，各处按“非空回答才算作答”的既有规则自动排除；操作名另存供界面显示。
        "answer": "", "control_label": interview_control.LABELS[body.action],
        "question": question, "question_id": question_id, "followup_question": line, "next_step": line,
        "stage_id": stage["id"], "stage_title": stage["title"], "host": stage["host"], "next_action": next_action,
        "interaction_mode": body.interaction_mode, "oral_only": False, "control": True, "decision": decision,
        "verdict": "ungraded", "premise_status": "unchecked", "uncertainty": "现场控制事件，不计作答。",
        "summary": "", "strengths": [], "gaps": [], "quote_alignments": [], "rejected_false_gaps": [],
    }
    if spoken:
        spoken.pop("control_text", None)
        lead_in, move_to = spoken.pop("lead_in", ""), spoken.get("move_to")
        data.update(spoken, control_label=interview_control.LABELS[body.action])
        if spoken["decision"].get("intent") == "pivot":
            question_id = None
    if body.voice_playbacks:
        data["voice_playbacks"] = [x.model_dump(exclude_none=True) for x in body.voice_playbacks]
        if unfinished:
            data["heard_chars"] = len(heard)
    data.update(
        session_id=body.session_id, session_revision=body.expected_revision + 1, submission_hash=digest,
        client_submission_id=body.client_submission_id, answer_seconds=0,
        end_elapsed=studio_interview.active_seconds(clock, utc_now()),
    )
    turn_id = uuid4().hex
    if spoken or body.action == "rephrase" and wording != "stage_prompt":
        await db.rollback()
        locked = await lock_mission_write(db, mission_id, owner)
        refreshed = await records_for(db, mission_id)
        current = studio_interview.latest_clock(refreshed)
        if (locked.status == "archived" or not current or current["session_id"] != body.session_id
                or current["revision"] != body.expected_revision
                or await interview_context.current(db, mission_id, plan, refreshed) != context):
            raise HTTPException(409, "档案或题目已经变化，请重新核对。")
        if await casefile.changed(db, mission_id, case):
            raise HTTPException(409, "你刚改过案卷里的内容，这一步要按新的来。请再点一次。")
    if question_id is None:
        data["question_id"] = turn_id  # 换题才生成新题号；澄清、重听、等待沿用原题号
    guide.stamp(data, turns)
    _note_tempo(data, plan, turns, turn_id)
    if move_to:
        data["move_to"] = move_to
        if data["next_action"] == "challenge":
            data.update(challenge_mode=move_to, challenge_goal=line, next_question_id=turn_id)
    tryout.mark(data, approach.at(plan, turns), turns)
    row = Record(id=turn_id, mission_id=mission_id, kind="counterfactual_turn", request_id=key, data=data)
    db.add(row)
    if move_to:
        advanced = interview_plan.move_stage(
            {**clock, "revision": data["session_revision"]}, plan, data["end_elapsed"],
            [*turns, {**data, "turn_id": turn_id}])
        if plan["stages"][advanced["stage_index"]]["id"] != move_to:
            raise HTTPException(409, "环节已变化，请刷新计划。")
        advanced["handoff"] = {"stage_id": move_to, "line": line, "lead_in": lead_in, "turn_id": turn_id,
                               "invitation": data["next_action"] == "challenge"}
        advanced["prep"] = prep.settle(clock, desk, staged, move_to, line, lead_in)
        db.add(Record(mission_id=mission_id, kind="event", request_id=f"studio-interview:{advanced['revision']}", data=advanced))
    await _commit_interview_record(db, mission_id, key)
    # 控制改变了本题上下文：作废未提交的预备请求，但不增加作答序号。
    preparations.invalidate(owner, mission_id, body.expected_revision + 1)
    return {**data, "turn_id": row.id}


@router.post("/interview-session/{mission_id}/challenge")
async def open_interview_challenge(mission_id: str, body: ChallengeRequest, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """从最新作答选择同技能实战，并以场次版本挂起原题。"""
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    clock = studio_interview.latest_clock(records)
    if mission.status == "archived" or not clock or clock["revision"] != body.expected_revision or clock["status"] != "running":
        raise HTTPException(409, "面试状态已更新")
    turn = next((t for t in reversed(_interview_turns(records)) if t.get("session_id") == clock["session_id"]), None)
    plan = interview_plan.plan_for(records, clock)
    stage = interview_plan.current_stage(plan, clock) if plan else None
    if (not turn or turn["turn_id"] != body.turn_id or turn.get("challenge_receipt")
            or (stage and stage["id"] != turn.get("stage_id") and stage.get("entry_turn_id") != turn["turn_id"])):
        raise HTTPException(409, "只能从当前环节的最新回答进入实战")
    labs = _all_studio_labs()
    mode = body.mode or "code"
    if plan and plan.get("live") and stage["id"] not in interview_plan.PRACTICAL:
        raise HTTPException(409, "当前环节没有已确认的实战。")
    if stage and stage["id"] in interview_plan.PRACTICAL:
        if ((body.mode and body.mode != stage["id"]) or turn.get("next_action") != "challenge"
                or turn.get("challenge_declined") or turn.get("challenge_left") or turn.get("oral_only")):
            raise HTTPException(409, "本轮没有对应的实战邀请。")
        mode = stage["id"]
        scan = _selected_material(records, plan["material"]["scan_id"])
        probe = {"lab_id": stage["lab_id"]}
    else:
        scan = _selected_material(records, turn.get("scan_id"))
        if not scan or turn.get("probe_index") is None:
            raise HTTPException(409, "本环节只进行口头讨论。")
        if plan:
            modes = interview_plan.available_practice(plan)
            mode = body.mode or (modes[0] if modes else None)
            if not mode or mode not in modes:
                raise HTTPException(409, "本场没有选择此实战模式。")
        elif body.mode == "vibe":
            raise HTTPException(409, "请在面试方案中选择Vibe Coding。")
        probe = scan["counterfactual_probes"][turn["probe_index"]]
    decision = turn.get("case_decision")
    if decision and decision["action"] != "verify_boundary":
        raise HTTPException(409, "先说明这次预测的依据，再决定是否需要实战。")
    if decision:
        task = source_practice.focused_task(probe, decision)
        if source_practice.run_snapshot(probe["lab_id"], task, probe["before_code"]) != turn["assessment_snapshot"]:
            raise HTTPException(409, "边界检查条件已变化，请刷新面试。")
        probe = {**probe, "project_task": task, "practice_goal": task["prompt"]}
    if "project_task" in probe:
        labs[probe["lab_id"]] = probe["project_task"]
    retry = turn.get("evidence_decision") or {}
    retry_check = retry.get("action") in {"retry_probe", "retry_result"}
    if retry_check:
        lab, task = retry_task(retry["condition"])
        labs[lab] = task
        probe = {**probe, "practice_goal": turn.get("challenge_goal") or retry["reason"]}
    else:
        lab = probe.get("lab_id") or next((lid for lid, spec in labs.items() if spec["split"] == "train"
                                          and spec.get("skill_id", "permissions-recovery") == turn["skill_domain"]), None)
    if lab not in labs or labs[lab]["split"] != "train":
        raise HTTPException(422, "当前题目暂无匹配的实战任务")
    now = utc_now()
    invited = turn.get("next_action") == "challenge" and not turn.get("challenge_declined")
    if body.decision == "decline":
        if not invited:
            raise HTTPException(409, "这轮没有待回应的实战邀请")
        updated = {**clock, "revision": clock["revision"] + 1, "declined_turn_id": turn["turn_id"]}
        key = f"studio-interview:{updated['revision']}"
        db.add(Record(mission_id=mission.id, kind="event", request_id=key, data=updated))
        await _commit_interview_record(db, mission.id, key)
        return await _session_receipt(db, mission_id, records, updated, scan, now)
    updated = studio_interview.change_clock(clock, "pause", None, now)
    updated["challenge"] = {"id": uuid4().hex, "lab_id": lab, "lab_title": labs[lab]["title"], "turn_id": turn["turn_id"],
                            "origin": "interviewer" if invited else "candidate",
                            "goal": probe.get("practice_goal") or turn.get("challenge_goal") or f"练习{labs[lab]['title']}，不能裁决原仓库的行为。",
                            "probe_index": turn.get("probe_index"), "scan_id": turn.get("scan_id"), "mode": mode,
                            "stage_id": turn.get("stage_id"), "opened_at": now.isoformat()}
    if body.workbench:
        from proofpilot.domain.workbench import attach_interview
        if not stage or stage["id"] not in interview_plan.PRACTICAL:
            raise HTTPException(422, "项目专属验证请进入源码实战。")
        updated["challenge"]["workbench"] = True
        updated["challenge"]["stage_id"] = stage["id"]
        if plan.get("live"):
            elapsed = int(updated["elapsed_seconds"])
            pace = interview_plan.stage_progress(clock, plan, elapsed, _interview_turns(records))
            updated["challenge"].update(counts_in_session=True, available_seconds=max(
                0, min(clock["duration_minutes"] * 60 - elapsed, pace["budget_seconds"] - pace["spent_seconds"])))
        attach_interview(db, mission_id, updated)
    if probe.get("lab_id") and "before_code" in probe:
        updated["challenge"]["source"] = probe["before_code"]
    if retry_check:
        updated["challenge"].update(focus_test=labs[lab]["focus_test"], retry_focus=retry["condition"],
                                    project_lab=_lab_view(lab, labs[lab]))
    if "project_task" in probe:
        updated["challenge"]["project_lab"] = _lab_view(lab, labs[lab])
        if decision:
            updated["challenge"]["focused_case"] = decision
    key = f"studio-interview:{updated['revision']}"
    db.add(Record(mission_id=mission.id, kind="event", request_id=key, data=updated))
    await _commit_interview_record(db, mission.id, key)
    interview_video.release_video(mission_id, updated["session_id"])
    return await _session_receipt(db, mission_id, records, updated, scan, now)


async def _check_mission_owner(mission_id: str | None, authorization: str, db: AsyncSession):
    if mission_id:
        user = await get_required_user(authorization, db)
        return await service.owned(db, mission_id, user.id)


@router.post("/quickscan")
async def run_quickscan(body: QuickScanRequest, db: AsyncSession = Depends(get_db), authorization: str = Header(default="")):
    """60 秒简历与代码可信度体检：若提供 mission_id 则持久化落库，刷新不丢失。"""
    mission = await _check_mission_owner(body.mission_id, authorization, db)
    if mission and mission.status == "archived":
        raise HTTPException(409, "已归档投递不能扫描。")
    owner = mission.user_id if mission else None
    revision = mission.material_revision if mission else None
    bindings = await scan_sources(db, mission, body.material_ids, body.resume_text) if mission and not body.demo_preset else {}
    await db.rollback()
    payload = await _scan_payload(body, owner)
    if body.mission_id:
        locked = await lock_mission_write(db, body.mission_id, owner)
        if locked.status == "archived":
            raise HTTPException(409, "投递已归档，未保存扫描。")
        if locked.material_revision != revision:
            raise HTTPException(409, "扫描期间材料已变化，请核对后重新读取。")
        scan = Record(mission_id=body.mission_id, kind="studio_scan", data={**payload, "scan_sources": bindings})
        db.add(scan)
        await db.commit()
        payload = {**payload, "scan_id": scan.id}
    return {k: v for k, v in payload.items() if k != "functions"}


async def _scan_payload(body, owner):
    """文件、示例、公开仓库共用的只读扫描入口。"""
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
        askable = mind_sources.pick({source.name: source.text})
        all_evidence = [span for audit in audits for span in audit["evidence"]]
        workflow_trace.append({
            "node": "selected_file_ast_scan", "engine": "Python AST", "status": "ok",
            "duration_ms": round((perf_counter() - started) * 1000), "detail": f"从 {source.name} 核对 {len(claims)} 条主张",
        })
    elif body.demo_preset and body.demo_preset in BUILTIN_DEMO_REPOS:
        origin = "example"
        started = perf_counter()
        preset = BUILTIN_DEMO_REPOS[body.demo_preset]
        files = preset["files"]
        askable = mind_sources.pick(files)
        commit = preset["commit"]
        repo_url = preset["repo_url"]
        repo_name = preset["name"]
        for claim in claims:
            extra_terms, decomp = [], {"mode": "lexicon", "query_tokens": 0}
            if body.model_terms:
                extra_terms, decomp = await expand_query_bilingual_llm(claim, repo_hint=repo_name)
            query_tokens.append(decomp.get("query_tokens"))
            units = retrieve_from_local_files(files, claim, top_k=3, extra_terms=extra_terms)
            audit = audit_claim_evidence(claim, units, has_benchmark_files=False, has_test_files=False)
            audits.append(audit.to_dict(commit=commit, repo_url=repo_url))
            for u in units:
                all_evidence.append(u.to_evidence_dict(commit=commit, repo_url=repo_url))
        retrieval_mode = f"bilingual_ast_graph_v2 ({decomp.get('mode', 'lexicon')})"
        workflow_trace.append(
            {"node": "bilingual_ast_scan", "engine": "ProofPilot AST-Graph + LLM Decomposer", "status": "ok", "duration_ms": round((perf_counter() - started) * 1000), "detail": f"扫描 {len(files)} 个核心源码文件，完成 {len(claims)} 条主张体检"}
        )
    elif body.repo_url.strip():
        origin = "repository"
        started = perf_counter()
        try:
            evidence_mod.repository_identity(body.repo_url.strip())
        except ValueError:
            raise HTTPException(422, "请填写公开仓库的HTTPS根地址，不要附带凭据、参数或文件路径。") from None
        try:
            with read_as(owner):
                snap = await evidence_mod.snapshot(body.repo_url.strip(), "\n".join(claims), individual_claims=claims,
                                                   **({} if body.model_terms else {"model_terms": False}))
        except RateLimitedError as exc:
            headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
            raise HTTPException(429, str(exc), headers=headers) from None
        except PlatformError as exc:
            raise HTTPException(422, f"仓库读取失败：{exc}") from None
        except Exception as exc:
            logging.getLogger(__name__).warning("Repository scan error: %s", type(exc).__name__)
            raise HTTPException(502, "仓库读取未完成，未保存结果。请稍后重试或选择本机文件。") from None
        repo_url = snap["url"]
        repo_name = snap["repository"]
        commit = snap["commit"]
        retrieval_mode = snap["retrieval_mode"]
        query_tokens.append(snap.get("query_tokens"))
        all_evidence = snap["evidence"]
        audits = snap["claim_audits"]
        askable = snap["functions"]
        workflow_trace.append(
            {"node": "remote_repo_ast_scan", "engine": "Full-Tree Router + AST-Graph", "status": "ok",
             "duration_ms": round((perf_counter() - started) * 1000),
             "detail": f"固定版本 {commit[:8]}，已读取 {snap['scanned_files']} 个文件。" + snap.get("scope", "")}
        )
    else:
        origin = "none"
        askable = []
        repo_url = ""
        repo_name = "未关联仓库（仅简历主张预检）"
        commit = "none"
        retrieval_mode = "resume_only_triage"
        for claim in claims:
            audit = audit_claim_evidence(claim, [], has_benchmark_files=False, has_test_files=False)
            audits.append(audit.to_dict())

    started = perf_counter()
    probes = [p.to_dict() for p in generate_counterfactual_probes(all_evidence, max_probes=3)]
    if body.source_file:
        file = body.source_file
        project = source_practice.project_probe(file.name, file.text, body.resume_text.splitlines())
        original = project or source_practice.make_probe(file.name, file.text, _all_studio_labs())
        if original:
            probes.insert(0, original)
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
        **({"functions": askable} if askable else {}),
        **({"read_scope": {k: snap[k] for k in ("candidate_files", "scanned_files", "truncated", "unread_files", "scope")
                           if k in snap}} if origin == "repository" else {}),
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
    return payload


@router.get("/repositories/search/public")
async def repository_candidates(name: str, user: User = Depends(get_required_user)):
    """显式按名称查询公开候选。"""
    from proofpilot.domain.repository_queue import candidates

    return await candidates(name.strip())


class RepositoryBatch(BaseModel):
    """只给公开仓库传送读取请求。主张留在本机参与符号匹配。"""
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    urls: list[str] = Field(min_length=1, max_length=8)
    claim: str = Field(min_length=5, max_length=8000)
    material_ids: list[str] | None = Field(default=None, max_length=32)


async def _build_repository(owner, url, claim):
    """后台读取不自动触发生成模型。"""
    return await _scan_payload(QuickScanRequest(resume_text=claim, repo_url=url, model_terms=False), owner)


@router.post("/repositories/{mission_id}/prepare")
async def prepare_repositories(mission_id: str, body: RepositoryBatch, request: Request,
                               user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """提交多仓读取批次，无需等待最慢的仓库。"""
    return await request.app.state.repositories.submit(
        db, mission_id, user.id, body.urls, body.claim, body.request_id, _build_repository, material_ids=body.material_ids)


@router.get("/repositories/{mission_id}")
async def list_repositories(mission_id: str, request: Request,
                            user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """只返回本投递已提交的公开版本和读取范围。"""
    return await request.app.state.repositories.list(db, mission_id, user.id, _build_repository)


@router.post("/repositories/{mission_id}/{job_id}/cancel")
async def cancel_repository(mission_id: str, job_id: str, request: Request,
                            user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """以持久状态裁决取消与完成之间的竞争。"""
    return await request.app.state.repositories.cancel(db, mission_id, user.id, job_id)


@router.get("/repositories/{mission_id}/snapshot/{scan_id}")
async def repository_preview(mission_id: str, scan_id: str,
                             user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """查看某个确定的快照不会改变档案。"""
    mission = await service.owned(db, mission_id, user.id)
    if mission.status == "archived":
        raise HTTPException(409, "投递已归档。")
    scan = _selected_material(await records_for(db, mission.id), scan_id)
    if not scan or scan["evidence_origin"] != "repository":
        raise HTTPException(404, "找不到这份仓库快照。")
    return scan


@router.post("/counterfactual/evaluate")
async def eval_counterfactual(body: CounterfactualEvalRequest, db: AsyncSession = Depends(get_db), authorization: str = Header(default="")):
    """执行两阶段独立对抗 Critic-Verifier 双审，持久化本轮对话与 Trace，并生成下一轮递进追问。"""
    mission = await _check_mission_owner(body.mission_id, authorization, db)
    if mission and mission.status == "archived":
        raise HTTPException(409, "已归档任务不可修改")
    with interview_slot(body.mission_id, body.session_id) if body.mission_id and body.session_id else nullcontext():
        return await _evaluate_answer(body, db, mission and mission.user_id)


async def _evaluate_answer(body: CounterfactualEvalRequest, db: AsyncSession, owner: int | None):
    probe = None
    clock = None
    stage = None
    context = {}
    practice_allowed = True
    if body.session_id:
        if not body.mission_id:
            raise HTTPException(status_code=422, detail="计时面试需要任务")
        records = await records_for(db, body.mission_id)
        clock = studio_interview.latest_clock(records)
        if not clock or clock["session_id"] != body.session_id or clock["status"] != "running":
            raise HTTPException(status_code=409, detail="这场面试当前不可提交，请读取最新状态")
        if body.expected_revision is not None and body.expected_revision != clock["revision"]:
            raise HTTPException(409, "场次已更新，请先核对最近一次作答。")
        if active_plan := interview_plan.plan_for(records, clock):
            stage = interview_plan.current_stage(active_plan, clock)
            if (stage["id"] != "project" or not body.scan_id or body.scan_id != active_plan["material"]["scan_id"]
                    or body.expected_revision != clock["revision"]):
                raise HTTPException(409, "当前环节或项目版本已变化，请重新读取面试。")
            practice_allowed = bool(interview_plan.available_practice(active_plan))
            told = await casefile.plain_case(db, body.mission_id, active_plan, records, _interview_turns(records))
            context["stage_context"] = {
                "instructions": interview_plan.stage_context(active_plan, stage),
                "history": told.veil(interview_plan.recent_history(told.turns, body.session_id, stage["id"])),
            }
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
    last_turn, asked, before = None, body, None
    premise = body.mission_id and body.scan_id is None and body.probe_id == PREMISE_PROBE["probe_id"]
    if probe or clock or premise:
        previous = records if clock else await records_for(db, body.mission_id)
        choices = await casefile.choices_for(db, body.mission_id)
        last_turn, thread = _check_interview_history(previous, body, PREMISE_PROBE if premise else probe, choices)
        before = casefile.snapshot(choices)
        veil = casefile.veiled(_interview_turns(previous), choices, previous, probe or {}).without(body.answer)
        asked = body.model_copy(update={"history": veil([{"question": t["question"], "answer": t["answer"]} for t in thread if not t.get("muted")])})
    check = None
    offer = (last_turn or {}).get("rule_offer")
    if body.allow_prediction_invitation and (
        not clock or not practice_allowed or not probe or not probe.get("lab_id")
        or last_turn or body.answer.strip() not in source_practice.PREDICTIONS
        or body.retry_topic or body.allow_retry_invitation or body.speech_uncertain_words
    ):
        raise HTTPException(409, "仅能为本场已选的项目首轮预测允许实战建议。")
    if body.contrast_mode == "adaptive" and (not offer or body.contrast_prediction is None
                                             or not get_settings().jiuwen_configured):
        raise HTTPException(409, "当前没有可交给面试官选择的新输入。")
    if body.rule_response is not None and not offer:
        raise HTTPException(409, "本轮没有待确认的复述。")
    if offer and body.contrast_prediction is None and re.fullmatch(
        r"(?:嗯+|对的?|是的?|没错|不对|不是|是这个意思|复述准确|我来更正|[，。！？、,.!?\s])+",
        body.answer,
    ):
        raise HTTPException(422, "已保留这道题。请补充你的推理、预测或更正，单独确认复述不计分。")
    if body.contrast_prediction is not None and offer:
        if (body.rule_response != "confirm" or not clock or not probe or not probe.get("project_task")
                or last_turn.get("assessment_snapshot") != probe.get("assessment_snapshot")):
            raise HTTPException(409, "仅能在确认本轮复述后核对原函数。")
        try:
            if body.contrast_mode == "adaptive":
                available = (practice_allowed and sampled < clock["duration_minutes"] * 60 * 0.9
                             and not any(w in body.answer for w in body.speech_uncertain_words)
                             and not last_turn.get("challenge_declined"))
                plan = source_practice.plan_prediction(probe, last_turn, body.contrast_prediction, available=available)
                last_turn = {**last_turn, "pending_case": plan}
            else:
                check = await source_practice.check_rule_prediction(probe, last_turn, body.contrast_prediction)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if check:
            last_turn = {**last_turn, "new_input_check": check}
    elif body.contrast_prediction is not None:
        receipt = (last_turn or {}).get("challenge_receipt")
        if (not clock or not probe or not probe.get("project_task") or not receipt or not receipt.get("contrast")
                or receipt["run_snapshot"] != probe.get("assessment_snapshot") or body.question != receipt["question"]):
            raise HTTPException(409, "本轮没有可验证的新输入，请刷新面试记录。")
        try:
            check = await source_practice.run_contrast(probe, receipt, body.contrast_prediction)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        last_turn = {**last_turn, "new_input_check": check}
    prediction = build_order_prediction(probe) if probe else None
    result = None
    if body.retry_topic:
        if prediction and clock and last_turn and not body.allow_retry_invitation:
            result = revise_topic(last_turn, body.retry_topic, body.answer, probe["probe_id"])
        if not result:
            raise HTTPException(409, "当前轮次没有对应的重试条件，请重新读取原题。")
    elif prediction and clock and last_turn:
        result = answer_retry_probe(
            body.answer, last_turn, probe["probe_id"],
            allow_invite=(practice_allowed and body.allow_retry_invitation and sampled < clock["duration_minutes"] * 60 * 0.9
                          and not any(word in body.answer for word in body.speech_uncertain_words)),
        )
    if body.allow_retry_invitation and result is None:
        raise HTTPException(409, "仅能为本轮已选定的投递预测允许实战建议。")
    if prediction and result is None:
        result = answer_evidence_probe(body.answer, last_turn, prediction, probe["probe_id"])
    if premise and get_settings().jiuwen_configured:
        result = await assess_turn(body, PREMISE_PROBE, last_turn, "rubric", None)
    challenge_available = bool(practice_allowed and clock and probe and (probe.get("project_task") or any(
        lab["split"] == "train" and lab.get("skill_id", "permissions-recovery") == probe["skill_domain"]
        for lab in _all_studio_labs().values()
    )))
    if probe and not body.retry_topic and get_settings().jiuwen_configured and (result is None or result["verdict"] == "ungraded"):
        result = await assess_turn(asked, probe, last_turn, scan.data.get("evidence_origin"), prediction,
                                   challenge_available=challenge_available, **context)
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
            history=asked.history,
            memories=memories_text,
        )
        if prediction and not body.history and result["verdict"] in {"ungraded", "insufficient", "partial", "contradicted"}:
            apply_prediction(result, prediction)

    if body.mission_id:
        # 旧回答已包含在 history 中。同一探针的下一轮在两种数据库上都只能写入一次。
        if challenge_available and result.get("next_action") == "challenge" and not result.get("challenge_goal"):
            result["challenge_goal"] = probe.get("practice_goal") or (result.get("gaps") or ["用一次有可观察结果的运行检验刚才的解释。"])[0]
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
            if body.client_submission_id:
                timed["client_submission_id"] = body.client_submission_id
            if body.allow_prediction_invitation:
                timed["allow_prediction_invitation"] = True
            round_key = f"studio-interview:{timed['session_revision']}"
            if stage:
                timed.update(stage_id=stage["id"], stage_title=stage["title"], host=stage["host"])
                timed["answer_seconds"] = max(0, sampled - max(last_end, clock["stage_start"]))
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
        if check:
            result["new_input_check"] = check
        if offer:
            result["rule_response"] = body.rule_response or "unconfirmed"
            timed["parent_turn_id"] = last_turn["turn_id"]
        if last_turn and (returned := last_turn.get("challenge_receipt")) and body.question == returned.get("question"):
            timed.update(parent_turn_id=last_turn["turn_id"], return_receipt_id=returned["attempt_id"])
        if clock:
            await _still_current(db, body.mission_id, owner, body.session_id, clock["revision"])
        if before and await casefile.changed(db, body.mission_id, before):
            raise HTTPException(409, "你刚改过案卷里的内容，这一问要按新的来。请重新提交。")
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


def _check_interview_history(records, body: CounterfactualEvalRequest, probe: dict | None, choices) -> tuple[dict | None, list[dict]]:
    """确认本轮回答对应这道题上一次实际发出的追问及其对话前缀。给出上一轮和这道题的整段经过，都按他在案卷里的选择叠过。"""
    turns = casefile.spoken(_interview_turns(records), choices)
    thread = [t for t in turns if t.get("scan_id") == body.scan_id and t.get("probe_index") == body.probe_index
              and t.get("session_id") == body.session_id and t["probe_id"] == body.probe_id]
    expected = (thread[-1].get("followup_question") if thread else None) or (probe["question"] if probe else body.question)
    history = [{"question": t["question"], "answer": t["answer"]} for t in thread]
    if body.question != expected or body.history != history:
        raise HTTPException(status_code=409, detail="对话已更新，请重新读取当前追问后再提交")
    if thread and all(t.get("deferred_verdict") and not t.get("challenge_receipt")
                      and not t.get("challenge_declined") and not t.get("new_input_check") for t in thread):
        return {**thread[-1], "awaiting_first_answer": True}, thread
    last = thread[-1] if thread else None
    return casefile.emptied(last) if last and last.get("muted") else last, thread


async def _still_current(db: AsyncSession, mission_id: str, owner: int, sid: str, revision: int) -> list[Record]:
    """等完模型或沙盒，写库前上锁再核对一次，返回最新记录。场次可能已经结束或删掉。
    不能只比版本号：删掉一场以后，新开的一场会接着用它的版本号。"""
    await db.rollback()
    mission = await lock_mission_write(db, mission_id, owner)
    records = await records_for(db, mission_id)
    clock = studio_interview.latest_clock(records)
    if mission.status == "archived" or not clock or (clock["session_id"], clock["revision"]) != (sid, revision):
        raise HTTPException(409, "面试记录已更新，请重新读取当前问题")
    return records


async def _commit_interview_record(db: AsyncSession, mission_id: str, key: str | None):
    """用两种数据库共有的唯一约束拒绝并发抢占的同一轮或同一场次版本。"""
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if key and await db.scalar(select(Record.id).where(Record.mission_id == mission_id, Record.request_id == key)):
            raise HTTPException(status_code=409, detail="面试记录已更新，请重新读取当前问题") from None
        raise


@router.post("/interview-session/{mission_id}/coding-help")
async def ask_coding_assistant(mission_id: str, body: CodingRequest, user: User = Depends(get_required_user),
                               db: AsyncSession = Depends(get_db)):
    """仅Vibe实战可调用助手。记录辅助事实，不能自动执行生成内容。"""
    mission = await service.owned(db, mission_id, user.id)
    with interview_slot(mission_id, body.challenge_id):
        return await _assist(mission, body, db)


async def _assist(mission, body: CodingRequest, db: AsyncSession):
    mission_id = mission.id
    records = await records_for(db, mission_id)
    clock = studio_interview.latest_clock(records)
    challenge = (clock or {}).get("challenge")
    if (mission.status == "archived" or not challenge or challenge["id"] != body.challenge_id
            or challenge.get("mode") != "vibe" or clock["revision"] != body.expected_revision):
        raise HTTPException(409, "请在当前Vibe Coding实战中请求协作。")
    task = _all_studio_labs().get(challenge["lab_id"])
    if challenge.get("retry_focus"):
        _, task = retry_task(challenge["retry_focus"])
    elif challenge.get("project_lab"):
        scan = _selected_material(records, challenge["scan_id"])
        probe = scan["counterfactual_probes"][challenge["probe_index"]]
        task = probe["project_task"]
        if focus := challenge.get("focused_case"):
            task = source_practice.focused_task(probe, focus)
    if not task or task["split"] != "train":
        raise HTTPException(409, "本题不可请求协作。")
    owner = mission.user_id
    reply = await interview_dialogue.coding_help(mission_id, clock, task, body)
    await _still_current(db, mission_id, owner, clock["session_id"], clock["revision"])
    updated = {**clock, "revision": clock["revision"] + 1}
    key = f"studio-interview:{updated['revision']}"
    db.add(Record(mission_id=mission_id, kind="event", request_id=key, data=updated))
    db.add(Record(mission_id=mission_id, kind="coding_help", data={
        **reply, "session_id": clock["session_id"], "challenge_id": body.challenge_id,
        "turn_id": challenge["turn_id"], "prompt": body.prompt,
        "source_sha256": hashlib.sha256(body.source.encode()).hexdigest(),
    }))
    await _commit_interview_record(db, mission_id, key)
    return reply


@router.get("/labs")
async def list_labs():
    return {"labs": [_lab_view(lab_id, task) for lab_id, task in _all_studio_labs().items()]}


def _lab_view(lab_id: str, spec: dict) -> dict:
    """只向工作台提供题面与公开字段，执行条件由原场记录恢复。"""
    return {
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


@router.post("/labs/run")
async def run_lab(body: LabRunRequest, db: AsyncSession = Depends(get_db), authorization: str = Header(default="")):
    """隔离沙盒运行 Python Mini-Agent 代码；若提供 mission_id 则实时写库并联动更新 BORA 3.0 状态！"""
    mission = await _check_mission_owner(body.mission_id, authorization, db)
    if mission and mission.status == "archived":
        raise HTTPException(409, "已归档任务不可修改")
    if body.request_id and not (body.mission_id and body.review_turn_id and not body.challenge_id):
        raise HTTPException(422,"复测保存标识需要关联原答。")
    identity=body.challenge_id or ("retest:"+body.request_id if body.request_id else None)
    with interview_slot(body.mission_id, identity) if body.mission_id and identity else nullcontext():
        return await _run_lab(mission, body, db)


async def _run_lab(mission, body: LabRunRequest, db: AsyncSession):
    all_labs = _all_studio_labs()
    task = all_labs.get(body.lab_id) or TASKS.get(body.lab_id)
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
        if challenge.get("retry_focus"):
            task_id, task = retry_task(challenge["retry_focus"])
            if task_id != challenge["lab_id"]:
                raise HTTPException(409, "投递检查条件已变化，请返回面试。")
        elif challenge.get("project_lab"):
            scan = _read_scan(stored, challenge["scan_id"])
            probe = scan["counterfactual_probes"][challenge["probe_index"]]
            task = probe["project_task"]
            if focus := challenge.get("focused_case"):
                task = source_practice.focused_task(probe, focus)

    if task is None or task.get("kind") != "python":
        raise HTTPException(status_code=404, detail="实验题不存在")
    forecast_link = {}
    if mission and task.get("independent_retest") and not challenge:
        # Capture the committed finish event before running any checks. A finish
        # that races the sandbox cannot claim this run as a future observation.
        history = await records_for(db, mission.id)
        finish = next((r for r in reversed(history)
                       if r.kind == "event" and r.data.get("action") == "studio_interview"), None)
        if finish and any(plan["lab_id"] == body.lab_id for plan in finish.data.get("transfer_forecasts", [])):
            forecast_link = {
                "forecast_event": finish.id,
                "task_digest": interview_forecast.task_digest(body.lab_id, task),
            }

    if body.elective_retest and (not body.review_turn_id or body.hinted):
        raise HTTPException(422, "自选复测需要原答，且不能使用提示。")
    if body.review_turn_id and challenge:
        raise HTTPException(422, "面试实战不能同时登记为复练。")
    review_key = "retest:" + body.request_id if body.request_id else None
    if review_key:
        prior = await db.scalar(select(Record).filter_by(mission_id=body.mission_id, request_id=review_key))
        if prior:
            return _replayed_retest(prior, body)
    if body.review_turn_id:
        turn = await _review_turn(db, body.mission_id, body.review_turn_id)
        records = await records_for(db, body.mission_id)
        _validate_retest_source(records, turn, body, all_labs, task, await casefile.choices_for(db, body.mission_id))

    res = await sandbox_execute(task, body.source)
    bora_update = None

    if challenge:
        await _still_current(db, body.mission_id, mission.user_id, clock["session_id"], clock["revision"])
    if mission and not challenge and (task.get("independent_retest") or body.review_turn_id):
        # 所有关联原答的执行结果都必须在提交前复核，复测额外固定跨投递暴露顺序。
        owner_id = mission.user_id
        await db.rollback()
        mission = await lock_mission_write(db, body.mission_id, owner_id)
        if task.get("independent_retest"):
            await lock_challenge_issue(db, owner_id, body.lab_id)
        if mission.status == "archived":
            raise HTTPException(409, "已归档任务不可修改")
        refreshed = await records_for(db, body.mission_id)
        # 并发重放可能在执行沙盒期间先提交；已提交的相同请求保留原回执。
        if review_key:
            prior = next((r for r in refreshed if r.request_id == review_key), None)
            if prior:
                return _replayed_retest(prior, body)
        if body.review_turn_id:
            turn = next((r for r in refreshed if r.id == body.review_turn_id and r.kind == "counterfactual_turn"), None)
            _validate_retest_source(refreshed, turn, body, all_labs, task, await casefile.choices_for(db, body.mission_id))
        if task.get("independent_retest"):
            forecast_link["seen_elsewhere"] = body.lab_id in await previously_issued_tasks(db, mission)
            family = task.get("family_id")
            forecast_link["family_hint_exposed"] = bool(family and family in assisted_families(refreshed, all_labs))

    if body.mission_id:
        attempt_data = {
            **forecast_link,
            "task_id": body.lab_id,
            "title": task["title"],
            "skill": task["skill"],
            "skill_id": task.get("skill_id", "permissions-recovery"),
            "family_id": task["family_id"],
            "split": task["split"],
            "phase": "retest" if task.get("independent_retest") else "training",
            "grade_version": task.get("grade_version") or interview_forecast.task_digest(body.lab_id, task),
            "assisted": bool(body.hinted),
            "difficulty": task.get("difficulty", "intermediate"),
            "independent_retest": bool(task.get("independent_retest")),
            "hinted": bool(body.hinted),
            "hint_level": 1 if body.hinted else 0,
            "minutes": int(task.get("expected_minutes", 8)),
            **res,
        }
        if body.review_turn_id:
            attempt_data.update(review_turn_id=body.review_turn_id, submitted_source=body.source)
            if body.elective_retest:
                attempt_data["elective_retest"] = True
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
            assistance = [r.id for r in stored if r.kind == "coding_help" and r.data.get("challenge_id") == body.challenge_id]
            helped = body.hinted or bool(assistance) or any(t["hinted"] for t in trials)
            attempt_data.update(submitted_hint=body.hinted, hinted=helped, assisted=helped, hint_level=int(helped))
            checks = res["tests"]
            first_fail = next((c["name"] for c in checks if not c["passed"]), None)
            if checks:
                observation = f"通过了{sum(c['passed'] for c in checks)}/{len(checks)}项测试。"
                prompt = f"测试「{first_fail}」在哪个输入边界上会失败？" if first_fail else "换一个尚未测试的输入，你的实现在哪个边界可能失效？"
                if challenge.get("project_lab") and not challenge.get("retry_focus"):
                    index = next((i for i, check in enumerate(checks) if not check["passed"]), 0)
                    case = task["tests"][index]
                    args = ", ".join(repr(v) for v in case["input"])
                    prompt = (f"{task['function']}({args[:140]})得到{checks[index]['actual_preview']}，"
                              f"样例预期为{checks[index]['expected_preview']}。哪个分支决定了这次结果？")
            else:
                observation = f"本次执行状态为{res['execution']}，没有测试成绩。"
                prompt = "你会先检查哪一步，让这次提交可以验证？"
            contrast = None
            if (challenge.get("project_lab") and not challenge.get("focused_case") and not challenge.get("retry_focus")
                    and res["execution"] == "completed" and res["passed"]
                    and body.source == challenge["source"]
                    and source_practice.run_snapshot(body.lab_id, task, body.source) == probe["assessment_snapshot"]):
                contrast = choose_contrast(body.source, task)
                if contrast:
                    prompt = (f"这些样例还不能区分几种边界写法。把输入换成{task['function']}({contrast['input']!r})，"
                              "你预测会返回什么？哪个条件决定了结果？")
            question = f"刚才在「{task['title']}」中，{observation}{prompt}请联系刚才的回答指出对应代码。"
            focused_test = None
            if challenge.get("focus_test") and res["execution"] == "completed":
                focused_test = next((c for c in checks if c["name"] == challenge["focus_test"]), None)
                if focused_test:
                    status = "通过" if focused_test["passed"] else "未通过"
                    question = (f"刚才{observation}我们要核对的「{focused_test['name']}」{status}。"
                                "请指出哪一步状态变化解释了这个结果。它能说明原项目的哪个条件，还有什么不能证明？")
            attempt_data.update(challenge_turn_id=challenge["turn_id"], source_sha256=digest,
                                challenge_receipt={"attempt_id": attempt_id, "session_id": clock["session_id"],
                                                   "question": question, "source_excerpt": body.source[:1800],
                                                   "observations": sorted(checks, key=lambda c: c["passed"])[:4],
                                                   "run_snapshot": f"lab:{body.lab_id}:{digest}",
                                                   "hinted": helped, "trial_count": len(trials),
                                                   "mode": challenge.get("mode", "code"), "assistance": assistance,
                                                   "stage_id": challenge.get("stage_id")})
            if focused_test:
                receipt = attempt_data["challenge_receipt"]
                receipt["focus_test"] = focused_test
                receipt["run_snapshot"] = source_practice.run_snapshot(body.lab_id, task, body.source)
                receipt["observations"] = [focused_test, *[c for c in receipt["observations"] if c != focused_test][:3]]
            if "source" in challenge:
                completed = res["execution"] == "completed" and len(checks) == len(task["tests"])
                if focus := challenge.get("focused_case"):
                    attempt_data["challenge_receipt"]["focused_case"] = focus
                    if completed:
                        actual = checks[0]["actual_preview"]
                        prefix = "原函数" if body.source == challenge["source"] else "修改后的函数"
                        question = (f"{prefix}实测 {focus['call']} 返回 {actual}，你之前预测 {focus['predicted']}。"
                                    "哪一步条件决定这个结果？你会怎样修正或保留刚才的规则？")
                        attempt_data["challenge_receipt"]["question"] = question
                if contrast:
                    attempt_data["challenge_receipt"]["contrast"] = contrast
                attempt_data["challenge_receipt"].update(
                    run_snapshot=source_practice.run_snapshot(body.lab_id, task, body.source),
                    suite_passed=res["passed"] if completed else None,
                )
            returned_at = utc_now()
            if opened := challenge.get("opened_at"):
                seconds = (returned_at - datetime.fromisoformat(opened)).total_seconds()
                attempt_data["challenge_receipt"]["practice_seconds"] = max(0, int(seconds))
            updated = studio_interview.change_clock(clock, "resume", None, returned_at)
            updated["return_anchor"] = challenge
            key = f"studio-interview:{updated['revision']}"
            db.add(Record(mission_id=body.mission_id, kind="event", request_id=key, data=updated))
        db.add(Record(id=attempt_id, mission_id=body.mission_id, kind="attempt", data=attempt_data,
                      request_id=f"challenge:{body.challenge_id}" if challenge else review_key))
        await _commit_interview_record(db, body.mission_id, key if challenge else review_key)

        records = await records_for(db, body.mission_id)
        obs, _ = _extract_observations_from_records(records, await casefile.choices_for(db, body.mission_id))
        tracks = compute_skill_tracks(obs)
        sid = attempt_data["skill_id"]
        if sid in tracks:
            bora_update = tracks[sid].to_dict()

    return {**res, "skill_track_update": bora_update}


def _require_active_review_turn(records, turn, choices=None):
    """更正、停用或撤回的原答不能再作为新复练的来源。"""
    if turn is None or casefile.ruling(choices or {}, turn.id)[0] != "on":
        raise HTTPException(409, "原答已变化，未保存复练。")
    sid = turn.data.get("session_id")
    corrected = any(
        r.kind == "counterfactual_turn" and r.data.get("session_id") == sid and r.data.get("correction_of") == turn.id
        for r in records
    )
    if corrected or (sid, turn.id) in retracted_turn_ids(records):
        raise HTTPException(409, "原答已变化，未保存复练。")


def _validate_retest_source(records, turn, body, all_labs, task, choices=None):
    """按当前记录核对原答有效性；旧版同域和分支原答仍可关联。"""
    _require_active_review_turn(records, turn, choices)
    if body.elective_retest:
        if not (
            body.lab_id in all_labs
            and turn.id in coach.eligible_turns(records)
            and elective_retest(turn.data, task)
        ):
            raise HTTPException(422, "请从已完成场次的有效原答选择独立编程题。")
    elif body.lab_id not in all_labs or not related_lab(turn.data, task):
        raise HTTPException(status_code=422, detail="实验题与本轮反馈的训练目标不匹配")


def _replayed_retest(prior, body):
    """无论重放在判题前还是提交时命中，都只允许同一个完整请求。"""
    data = prior.data
    if (
        prior.kind != "attempt"
        or data.get("review_turn_id") != body.review_turn_id
        or data.get("task_id") != body.lab_id
        or data.get("submitted_source") != body.source
        or data.get("hinted") != body.hinted
        or bool(data.get("elective_retest")) != body.elective_retest
    ):
        raise HTTPException(409, "同一次复测不能更换原题、代码、来源或提示状态。")
    fields = ("passed", "execution", "tests", "feedback", "output", "sql_observations")
    return {k: data[k] for k in fields if k in data} | {"skill_track_update": None}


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
        f"=== 砺知教学示范 (SHA256 {card['commit'][:10]}) ===\n{card['excerpt']}"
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
    await recover_expired(db, user.id, mission_id)
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    return await _compute_bora_for_mission(db, mission, records)


def _feedback_wait(sid, records, timelines):
    """这一场现在为什么还不能生成逐轮讲评；可以生成时返回 None。"""
    timeline = next((row for row in timelines if row.get("session_id") == sid), None)
    if timeline and not timeline.get("finished_at"):
        return "面试结束后生成逐轮讲评。"
    plan = next((r.data for r in records if r.kind == "interview_plan" and r.data.get("session_id") == sid), None)
    bound = (plan or {}).get("material", {}).get("dossier_id")
    latest = next((row.id for row in reversed(records) if row.kind == "dossier"), None)
    if bound and latest != bound:
        return "档案已更新，这一场没有生成逐轮讲评。"
    return None


@router.get("/report/{mission_id}")
async def generate_studio_report(mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """生成高可读《个人工程能力诊断与简历改写报告》（JSON + 一键导出 Markdown）。"""
    await recover_expired(db, user.id, mission_id)
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission.id)
    bora = await _compute_bora_for_mission(db, mission, records)
    latest_scan = _profile_scan(records)
    choices = await casefile.choices_for(db, mission_id)
    turns = _reviewed(records, choices)
    growth = growth_attempts(records)
    attempts = [
        {**growth.get(r.id, r.data), "record_id": r.id, "counts_for_growth": r.id in growth}
        for r in records if r.kind == "attempt"
    ]
    passed_count = sum(1 for a in attempts if a.get("passed"))
    growth_count = sum(1 for a in attempts if a["counts_for_growth"])
    # 逐轮讲评与重点反馈都按场次读取；可见建议先算一次，导出与接口共用。
    feedback = saved_feedback(records, turns)
    splits = [set(i.source_refs) for i in await coach.items(db, mission_id, records, "split")]
    visible_notes = []
    historical_notes = []
    for entry in reviewable_notes(records, turns, "session_notes", historical=historical_notes):
        group = {entry.data.get("priority_turn"), *entry.data.get("related_turns", [])}
        if not any(pair <= group for pair in splits):
            visible_notes.append(transfer_feedback(entry.data))
    sessions = list(dict.fromkeys(t.get("session_id") for t in turns))
    ref_evals = [{**review_view(r.data), "turn_id": r.id} for r in records if r.kind == "reference_eval"]
    labs = _all_studio_labs()
    exposed = await previously_issued_tasks(db, mission)
    interview_review = project_review(records, turns, labs, exposed_elsewhere=exposed)
    feedback = {sid: attach_drills(data, labs) for sid, data in feedback.items()}
    # 讲评认出了考察方向时，自选题只给同方向的；没有对得上的就不硬推。
    skills = {row["turn_id"]: row.get("skill") for data in feedback.values() for row in data["turns"]}
    for item in interview_review["turns"]:
        if skill := skills.get(item["turn_id"]):
            item["elective_retests"] = [c for c in item["elective_retests"] if labs[c["id"]].get("skill_id") == skill]

    # 讲评、整场建议和题面里引了他撤回的话，都要盖住。各场的经过先按本场的盖，再拼进整份导出。
    veil = casefile.hushed(_interview_turns(records), choices, records, mission.jd or "")
    timelines = veil(casefile.timelines(records, turns, choices))
    probes = await interview_probes.report(
        db, user.id, mission.id, turns, {s["session_id"] for s in timelines if s.get("finished_at")})
    checks = {}
    visible_checks = {}
    for session_probes in probes.values():
        for check in session_probes.get("checks", ()):
            visible_checks[check["id"]] = check
            checks.setdefault(check["turn_id"], []).append(check.get("basis_note", "") + live_check.review_line(check))
    # 当面告知的那一轮还存着一份核对，备份也按现在能看到的结论来。
    for turn in turns:
        if told := turn.get("live_check"):
            if current := visible_checks.get(told["id"]):
                turn["live_check"] = {**told, **current}
            elif turn.get("session_id") in probes or casefile.ruling(choices, told["turn_id"])[0] != "on":
                turn.pop("live_check")
    waiting = {sid: _feedback_wait(sid, records, timelines) for sid in sessions}
    readings = {}
    for session in timelines:
        sid = session["session_id"]
        note = next((n for n in reversed(visible_notes) if n.get("session_id") == sid), None)
        readings[sid] = reading_for(session, turns, feedback.get(sid), note)
    actions = learning_actions(records, turns, interview_review, readings, bora, labs, exposed)
    for sid, step in actions.items():
        readings[sid]["next_practice"] = step
        readings[sid]["markdown"] += "\n\n下一步 · " + step["reason"]
    readings = veil(readings)
    forecasts = interview_forecast.review(records, labs)
    # 为高危简历主张生成可落地的改写建议
    audits = casefile.standing((latest_scan or {}).get("audits") or [], records, choices)
    origin = (latest_scan or {}).get("evidence_origin", "legacy")
    review_rows = []
    for entry in audits:
        spans, found = [], entry.get("evidence") or []
        usable = await casefile.usable(db, mission.id, [
            {**span, "line": span.get("line_start"), "lines": (span.get("line_end") or 0) - (span.get("line_start") or 0) + 1, "source": span["excerpt"], "scan_id": latest_scan["scan_id"]}
            for span in found])
        for span in usable:
            excerpt = {"path": span["path"], "excerpt": span["excerpt"]}
            if origin in {"file", "repository"}:
                excerpt.update({key: span[key] for key in ("line_start", "line_end")})
                if origin == "repository":
                    excerpt["url"] = span["url"]
            spans.append(excerpt)
        review_rows.append({"claim": entry["claim"], "evidence": spans, "example_check": entry.get("example_check"), **({"held_back": held} if (held := len(found) - len(usable)) else {})})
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
        f"- **面试作答**　{len(answer_positions(turns))}轮",
        f"- **沙盒实操记录**：累计提交 {len(attempts)} 次，累计通过 {passed_count} 次，计入成长轨 {growth_count} 次",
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
                md_lines.extend(["扫描时的静态样例核对（不含后续实战）", "", indent(detail, "    "), ""])
            if held := entry.get("held_back"):
                md_lines.append(f"有{held}段摘录你停用或撤回了，不再列出。")
            elif not entry.get("evidence"):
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
        if tr["status"] == "unobserved":
            md_lines.append(f"| {tr['label']} | 未观察 | — | — | 无有效记录 |")
            continue
        md_lines.append(
            f"| {tr['label']} | {round(tr['coaching_score'] * 100)}% | [{round(tr['cert_ci'][0] * 100)}%, {round(tr['cert_ci'][1] * 100)}%] | {tr['clean_correct']}/{tr['clean_correct'] + tr['clean_incorrect']} | {tr['status']} |"
        )
    oral_counts: dict[str, int] = {}
    for data in feedback.values():
        for item in oral_observations(data):
            oral_counts[item["skill_id"]] = oral_counts.get(item["skill_id"], 0) + 1
    if oral_counts:
        listed = "、".join(f"{bora['skill_tracks'][sid]['label']} {count}轮" for sid, count in oral_counts.items())
        md_lines.extend(["", f"口述讲评已计入成长轨（权重较低，不进入认证轨）：{listed}。"])

    if timelines:
        md_lines.extend(["", "## 面试过程记录"])
        for session in timelines:
            md_lines.extend(["", f"### 场次 {session['session_id']}", readings[session["session_id"]]["markdown"]])
            if plan := session.get("plan"):
                md_lines.extend(["", indent(plan["profile"]["role"], "    ")])
                actual = {part["id"]: part for part in session.get("stage_history", [])}
                for part in plan["stages"]:
                    row = actual.get(part["id"])
                    status = f"{row['turns']}轮，{row['seconds']}秒" if row and row["turns"] else (
                        "已跳过" if row else "未完成"
                    )
                    md_lines.append(f"- {part['title']} · {part['host']} · {status}")
            for event in session["events"]:
                detail = event.get("reason") or event.get("result_summary") or event.get("question") or event.get("lab_title") or event.get("lab_id", "")
                title = event["title"]
                if event.get("corrected_by"):
                    title += "（旧答已更正，不计入有效作答）"
                elif event.get("correction_of"):
                    title += "（更正原答）"
                if switch := (event.get("decision") or {}).get("project_switch"):
                    title += " · " + (switch.get("responsibility") or interview_catalog.OWNERSHIP_LABEL.get(switch.get("ownership"), "已切换项目"))
                md_lines.append(f"- {event['recorded_at']} · {title}　{detail}")
                if offer := event.get("rule_offer"):
                    md_lines.extend(["", "面试官的复述（提出时未判分）", "",
                                     indent(offer["confirmation"] + "\n" + offer["expression"], "    "), ""])
                    if selection := offer.get("selection"):
                        md_lines.append(
                            f"- {selection['eligible_inputs']}个输入可检验分歧。按有限候选行为分组，"
                            f"最坏剩{selection['max_remaining']}/{selection['behaviors']}组。"
                        )
                if decision := event.get("case_decision"):
                    md_lines.extend(["", "选题依据", "", indent(
                        f"{decision['call']}　本人预测 {decision['predicted']}\n{decision['reason']}", "    "), ""])
                if choice := event.get("rule_response"):
                    md_lines.append({"confirm": "本人确认了复述", "correct": "本人已更正复述",
                                     "unconfirmed": "复述未获确认"}[choice])
                if check := event.get("new_input_check"):
                    actual = check.get("actual", "执行未完成")
                    label = "口答新输入" if check.get("source_turn") else "回场新输入"
                    md_lines.extend(["", f"{label}（单独核对）", "",
                                     indent(f"{check['call']}　预测 {check['predicted']}　实测 {actual}", "    "), ""])
    if forecasts:
        md_lines.extend(["", "## 面试后的首次复测", "", "实验基线核对面试官的判断，不计入能力认证。"])
        for item in forecasts:
            detail = "预测已封存，等待首次复测" if item["status"] == "pending" else f"未计入（{item['status']}）"
            if item["status"] == "observed":
                result = "通过" if item["passed"] else "未通过"
                detail = f"预测通过概率{item['probability']:.1%}，首次{result}，平方误差{item['brier']}"
            md_lines.append(f"- {item['title']} · {detail} · 封存摘要 {item['digest']}")
    md_lines.extend(["", "## 教练反馈与提升清单"])
    if not sessions:
        md_lines.append("本场还没有面试作答，暂无教练反馈。")
    # 提升清单用下面问答的轮次编号，方便对照原话。
    labels = {t["turn_id"]: f"第{t['answer_position']}轮" for t in turns if t.get("answer_position")}
    for sid in sessions:
        if len(sessions) > 1:
            md_lines.extend(["", f"### 场次 {sid}"])
        md_lines.extend(
            feedback_markdown(
                feedback.get(sid),
                [n for n in visible_notes if n.get("session_id") == sid],
                labels,
                waiting.get(sid),
            )
        )

    if turns:
        md_lines.extend(["", "## 三、面试问答复盘"])
        feedback_labels = {"ungraded": "自由回答已记录", "prediction_correct": "代码预测正确", "prediction_incorrect": "代码预测有误"}
        for i, t in enumerate(turns, 1):
            if t.get("control") or t.get("next_action") == "wait":
                continue
            if replaced_by := t.get("corrected_by"):
                reference = labels.get(replaced_by, "后续回答")
                md_lines.extend(["### 历史原话 · 已更正，不计入有效作答", f"- 替代记录 · {reference}（{replaced_by}）",
                                 "", indent("这一答已撤回。" if t.get("withdrawn") else t.get("answer") or "", "    "), ""])
                continue
            if t.get("stage_id") == "questions" and not t.get("retracted"):
                source = {"posting": "岗位原文", "company": "公司背景", "hypothetical": "模拟举例", "unknown": "待向招聘方确认"}
                title = source.get(t.get("reply_source"), "对话记录")
                md_lines.extend([
                    f"### 第{i}轮 · 候选人反问 · {title}",
                    f"- 你说的话 · {'这一问已撤回。' if t.get('withdrawn') else t.get('answer')}",
                    f"- 面试官回应 · {t.get('followup_question', '')}",
                    "",
                ])
                continue
            label = feedback_labels.get(t.get("verdict"), t.get("verdict"))
            if t.get("correction_of"):
                label = "更正原答 · " + label
            if t.get("retracted"):
                label = "原判已撤回，不计入能力观察"
            remark = "后续回执推翻了原判，不再沿用当时的反馈。" if t.get("retracted") else t.get("summary") or feedback_text(
                t, feedback.get(t.get("session_id")), online=get_settings().jiuwen_configured, waiting=waiting.get(t.get("session_id"))
            )
            md_lines.extend(
                [
                    (f"### 第 {t['answer_position']} 轮 · {label}" if t.get("answer_position") else f"### 对话记录 · {label}"),
                    f"- **问题**：{t['review']['question']}",
                    *(question_notes(t["review"]) if not t.get("withdrawn") else []),
                    f"- **你的回答**：{'这一答已撤回。' if t.get('withdrawn') else t.get('answer')}",
                    *([f"- **当时的说法**：{t['first_said']}"] if t.get("first_said") else []),
                    *checks.get(t["turn_id"], ()),
                    f"- **作答反馈**：{remark}",
                    "",
                ]
            )

    practice_lines = []
    phases = {"guided": "提示后练习", "practice": "实战练习", "independent": "独立复测", "retest_practice": "复测题练习"}
    for i, review in enumerate(interview_review["turns"], 1):
        if not review["answers"] and not review["attempts"]:
            continue
        practice_lines.extend(["", f"### 第 {i} 轮的复练", ""])
        for answer in review["answers"]:
            text = f"{answer['question']}\n\n本次自查回答：{answer['answer']}"
            practice_lines.extend([indent(text, "    "), ""])
        for attempt in review["attempts"]:
            title = attempt.get("title") or attempt.get("task_id") or "实战提交"
            result = attempt.get("feedback") or attempt.get("execution") or attempt.get("status", "")
            practice_lines.extend([indent(f"{phases[attempt['review_phase']]} · {title} · {result}", "    "), ""])
    if practice_lines:
        md_lines.extend(["", "## 二次训练记录", *practice_lines])

    if bora.get("selected") and any(t["status"] != "unobserved" for t in bora["skill_tracks"].values()):
        md_lines.extend(
            [
                "## 四、BORA 3.0 下一步行动建议",
                f"- **推荐行动**：{bora['selected']['title']}（预计 {bora['selected']['minutes']} 分钟）",
                f"- **决策依据**：{bora['selected']['reason']}",
            ]
        )

    elif bora.get("stop_reason"):
        md_lines.extend(["## 四、下一步行动建议", bora["stop_reason"]])

    retry_entries = [r.data for r in reviewable_notes(records, turns, "retry_notes")]
    notes_by_retry = {note["retry_id"]: note for note in retry_entries if note.get("retry_id")}
    online = get_settings().jiuwen_configured
    session_titles = interview_sessions.titles(records)
    exports = {
        session["session_id"]: session_markdown(
            profile=(session.get("plan") or {}).get("profile") or {},
            turns=[t for t in turns if t.get("session_id") == session["session_id"]],
            feedback=feedback.get(session["session_id"]),
            review=interview_review["turns"],
            checks=checks,
            corrections=readings[session["session_id"]]["corrections"],
            title=session_titles.get(session["session_id"], ""),
            retry_notes=notes_by_retry,
            online=online,
            waiting=waiting.get(session["session_id"]),
        )
        for session in timelines
    }

    return veil({
        "mission": {"id": mission.id, "title": mission.title, "role": mission.role},
        "probes": probes,
        "session_markdown": exports,
        "session_titles": session_titles,
        "transfer_forecasts": forecasts,
        "summary": {
            "certified_skills": certified_skills,
            "counterfactual_rounds": len(answer_positions(turns)),
            "false_gaps_intercepted": false_gaps_intercepted,
            "sandbox_attempts": len(attempts),
            "sandbox_passed": passed_count,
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
        "session_readings": readings,
        "attempts": attempts,
        "interview_review": interview_review,
        "session_notes": visible_notes,
        "session_feedback": list(feedback.values()),
        "historical_session_notes": [
            note for note in historical_notes
            if not any(pair.intersection(note.get("reviewed_turns", [])) for pair in splits)
        ],
        "retry_notes": retry_entries,
        "reference_evals": ref_evals,
        "markdown": "\n".join(md_lines),
    })


def _feedback_key(key: str) -> str:
    """讲评记录的缓存键：带上讲评格式版本，并压回 request_id 列的 64 位上限。"""
    return hashlib.sha256(f"{FEEDBACK_VERSION}:{key}".encode()).hexdigest()


async def _heard(db, mid, records):
    """复盘看到的对话。他在案卷里更正过的按新说法，停用和撤回的不评。"""
    return _reviewed(records, await casefile.choices_for(db, mid))


def _reviewed(records, choices):
    return review_turns(casefile.shown_turns(records, _interview_turns(records), choices))


async def _review_input(db, mid, records, sid, retry_id):
    """确定本次真正送审的原话和拆分约束；重取时复用同一规则。"""
    plan = next((r.data for r in records if r.kind == "interview_plan" and r.data.get("session_id") == sid), None)
    if not plan:
        raise HTTPException(404, "找不到本场面试。")
    plan, _ = await casefile.view(db, mid, plan, ())
    if not any(r.kind == "event" and r.data.get("action") == "studio_interview"
               and r.data.get("session_id") == sid and r.data.get("status") == "finished" for r in records):
        raise HTTPException(409, "结束面试后再生成反馈。")
    turns = await _heard(db, mid, records)
    interview_context.require_current_dossier(plan, records)
    selected = select_answers(turns, sid)
    catalog = interview_catalog.catalog_for(plan, turns, sid)
    corrections = [{"项目": p.name, "编号": p.project_id,
                    "有效分工": p.contribution or interview_catalog.OWNERSHIP_LABEL[p.ownership]}
                   for p in catalog.projects if p.corrected]
    if corrections:
        plan = {**plan, "corrected_roles": corrections}
    retry = None
    pairs = []
    if retry_id is not None:
        retry = next((r.data for r in records if r.id == retry_id and r.kind == "review_practice"), None) or next(
            (row for rows in rehearsal_answers(records, turns).values() for row in rows if row["id"] == retry_id), None)
        if not retry:
            raise HTTPException(404, "找不到这次重答。")
        selected = [t for t in selected if t["turn_id"] == retry["review_turn_id"]]
        if not selected:
            raise HTTPException(404, "这次重答与本场面试不匹配。")
    else:
        allowed = {t["turn_id"] for t in selected}
        pairs = sorted({tuple(sorted(x.source_refs)) for x in await coach.items(db, mid, records, "split")
                        if set(x.source_refs) <= allowed})
    if not selected:
        raise HTTPException(422, "还没有可评价的作答。反问会单独保存在复盘里。")
    positions = answer_positions(turns)
    veil = casefile.veiled(_interview_turns(records), await casefile.choices_for(db, mid), records, plan["profile"], plan["material"], sid=sid)
    selected = [veil(t) for t in selected]
    annotated = [{**t, "display_position": positions[t["turn_id"]]} for t in selected]
    if not retry and (plan.get("context_selection") or {}).get("mode") == "practice":
        interview_context.require_current_dossier(plan, records)
        lens = await interview_context.active_practice_lens(db, mid, plan["context_selection"], records)
        if lens is not None:
            plan = {**plan, "review_lens": lens}
    # 整场复盘调整了亮点和题间对照的取证规则。同题重答仍沿用原缓存。
    version = "episode-v27" if retry_id is None else "episode-v16"
    if retry_id is None and any(t.get("source_check") for t in annotated):
        # 混合场同时依赖整场建议契约和原函数回执规则，任一升级都须避免命中旧结果。
        version = f"{version}:{SOURCE_REVIEW_VERSION}"
    # 归到哪道原题是从同一批记录算出来的，不进缓存键，已生成的建议不必重做。
    payload = [version, plan, [{k: v for k, v in t.items() if k not in {"review", "reopened"}} for t in annotated], retry_id, retry, pairs]
    key = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return key, plan, annotated, retry, pairs


@router.post("/report/{mission_id}/sessions/{sid}/notes")
async def session_notes(mission_id: str, sid: str, retry_id: str | None = None,
                        user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """只在主动请求时生成，避免旧的关联或过期的长请求覆盖更正。"""
    owner = user.id
    await service.owned(db, mission_id, owner)
    with interview_slot(mission_id, "notes:" + (retry_id or sid)):
        records = await records_for(db, mission_id)
        key, plan, selected, retry, pairs = await _review_input(db, mission_id, records, sid, retry_id)
        kind = "retry_notes" if retry is not None else "session_notes"
        cached = next((r.data for r in records if r.kind == kind and r.request_id == key), None)
        if cached:
            return transfer_feedback(cached)
        interview_context.require_current_dossier(plan, records)
        await db.rollback()
        value = await interview_dialogue.coaching(mission_id, plan, selected, retry, excluded_pairs=pairs)
        value = transfer_feedback(value)
        if retry is not None:
            value["retry_id"] = retry_id
        mission = await lock_mission_write(db, mission_id, owner)
        refreshed = await records_for(db, mission_id)
        interview_context.require_current_dossier(plan, refreshed)
        current = await _review_input(db, mission_id, refreshed, sid, retry_id)
        if mission.status == "archived" or current[0] != key:
            raise HTTPException(409, "回答或关联已变化，未保存旧建议。")
        previous = next((r for r in refreshed if r.kind == kind and r.request_id == key), None)
        if previous:
            return transfer_feedback(previous.data)
        db.add(Record(mission_id=mission_id, kind=kind, request_id=key, data=value))
        await db.commit()
        return value


@router.post("/report/{mission_id}/sessions/{sid}/feedback")
async def session_feedback(mission_id: str, sid: str, retry: bool = False, renew: bool = False,
                           user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """逐轮讲评单独生成与缓存。全部失败时如实返回原因且不缓存；部分失败的原因随记录保存，
    重做只补上次没生成的原答，已有讲评不变。"""
    owner = user.id
    await service.owned(db, mission_id, owner)
    with interview_slot(mission_id, "feedback:" + sid):
        records = await records_for(db, mission_id)
        key, plan, selected, _retry, pairs = await _review_input(db, mission_id, records, sid, None)
        key = _feedback_key(key)
        cached_row = next((r for r in records if r.kind == "session_feedback" and r.request_id == key), None)
        cached = cached_row.data if cached_row else None
        spoken = await _heard(db, mission_id, records)
        shown = current_feedback(cached, spoken) if cached else None
        redo = retry and bool(shown and (shown["failures"] or any(not row["verdict"] for row in shown["owed"])))
        if shown and not redo:
            return shown
        # 旧版讲评已经花过一次钱，本人没点重评就原样给回去。
        if not cached and not renew:
            old = saved_feedback(records, spoken).get(sid)
            if old and old.get("outdated"):
                return old
        interview_context.require_current_dossier(plan, records)
        await db.rollback()
        await live_check.catch_up(sid, {row["turn_id"] for row in selected})
        ran = await grounds.heard(db, sid, spoken)
        await db.rollback()
        value = await interview_dialogue.feedback(mission_id, plan, selected, excluded_pairs=pairs, previous=cached if redo else None, ran=ran,
                                                  spoken=[t for t in spoken if t.get("session_id") == sid])
        if not value["turns"] and not value["points"]:
            first = value["failures"][0] if value["failures"] else {}
            raise HTTPException(first.get("status", 502), first.get("reason", "模型没有返回任何讲评。"))
        mission = await lock_mission_write(db, mission_id, owner)
        refreshed = await records_for(db, mission_id)
        interview_context.require_current_dossier(plan, refreshed)
        current = await _review_input(db, mission_id, refreshed, sid, None)
        if mission.status == "archived" or _feedback_key(current[0]) != key:
            raise HTTPException(409, "回答或关联已变化，未保存逐轮讲评。")
        previous = next((r for r in refreshed if r.kind == "session_feedback" and r.request_id == key), None)
        if previous and (cached_row is None or previous.id != cached_row.id):
            # 等待期间已有别的请求保存了同一份讲评。
            return current_feedback(previous.data, await _heard(db, mission_id, refreshed))
        if previous:
            previous.data = value
        else:
            db.add(Record(mission_id=mission_id, kind="session_feedback", request_id=key, data=value))
        await db.commit()
        return current_feedback(value, await _heard(db, mission_id, refreshed))


class SessionTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=400)


@router.patch("/report/{mission_id}/sessions/{sid}")
async def rename_session(mission_id: str, sid: str, body: SessionTitle,
                         user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """给某一场起个自己认得的名字，留空就恢复原来的叫法。"""
    mission = await lock_mission_write(db, mission_id, user.id)
    if mission.status == "archived":
        raise HTTPException(409, "已归档任务不可修改")
    return {"title": await interview_sessions.rename(db, mission, await records_for(db, mission_id), sid, body.title)}


@router.get("/report/{mission_id}/sessions/{sid}/removal")
async def session_removal(mission_id: str, sid: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """删除前先列出会一起删掉什么。"""
    mission = await service.owned(db, mission_id, user.id)
    records = await records_for(db, mission_id)
    found = interview_sessions.belongings(records, sid)
    choices = await casefile.choices_for(db, mission_id)
    kept = _open_corrections([r for r in records if r.id not in found], choices)
    return {
        **await interview_sessions.outlook(db, mission, records, sid),
        "answers": sum(t.get("session_id") == sid and bool(t["answer_position"]) and not t.get("muted") for t in await _heard(db, mission_id, records)),
        "corrections": [c["name"] for c in _open_corrections(records, choices) if c not in kept],
    }


@router.delete("/report/{mission_id}/sessions/{sid}", status_code=204)
async def remove_session(mission_id: str, sid: str, request: Request,
                         user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """只删这一场。投递、档案和其他场次都不动。"""
    owner = user.id
    await recover_expired(db, owner, mission_id)
    mission = await lock_mission_write(db, mission_id, owner)
    await interview_sessions.remove(db, mission, await records_for(db, mission_id), sid)
    request.app.state.prepared_answers.withdraw(owner, mission_id, [sid])
    return Response(status_code=204)


@router.post("/report/{mission_id}/turns/{turn_id}/practice", status_code=201)
async def save_review_answer(
    mission_id: str,
    turn_id: str,
    body: ReviewAnswerRequest,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    """保存自查复练，保留实际作答时看到的练习题。"""
    mission = await lock_mission_write(db, mission_id, user.id)
    answer = body.answer.strip()
    if len(answer) < 2:
        raise HTTPException(status_code=422, detail="请填写复练回答")
    key = "reply:" + body.request_id if body.request_id else None
    if key:
        old = await db.scalar(select(Record).filter_by(mission_id=mission_id, request_id=key))
        if old:
            if (
                old.kind != "review_practice"
                or old.data.get("review_turn_id") != turn_id
                or old.data["answer"] != answer
            ):
                raise HTTPException(409, "同一次保存不能更换问题或回答。")
            return {"saved": True, "id": old.id}
    if mission.status == "archived":
        raise HTTPException(409, "已归档任务不可修改")
    turn = await _review_turn(db, mission_id, turn_id)
    if turn.data.get("stage_id") == "questions":
        raise HTTPException(422, "向招聘方提出的问题已保存在复盘里，无需重答。")
    _require_active_review_turn(await records_for(db, mission_id), turn, await casefile.choices_for(db, mission_id))
    row = Record(
        mission_id=mission_id,
        kind="review_practice",
        request_id=key,
        data={
            "review_turn_id": turn.id,
            "question": practice_prompt(turn.data),
            "answer": answer,
            **({"interaction_mode": body.interaction_mode} if key else {}),
        },
    )
    db.add(row)
    await db.commit()
    return {"saved": True, **({"id": row.id} if key else {})}


async def _review_turn(db: AsyncSession, mission_id: str | None, turn_id: str) -> Record:
    """复练只能关联到已验证任务内的原始面试回答。"""
    turn = await db.get(Record, turn_id) if mission_id else None
    if (turn is None or turn.mission_id != mission_id or turn.kind != "counterfactual_turn"
            or turn.data.get("control") and not declined_answer(turn.data)):
        raise HTTPException(status_code=404, detail="未找到本任务的面试回答")
    return turn


@router.get("/memory/{mission_id}")
async def get_mission_memories(
    mission_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    await service.owned(db, mission_id, user.id)
    return {
        "memories": await memory_mod.list_memories(db, user.id, mission_id),
        "remote_cleanup": await memory_mirror.cleanup_status(db, user.id, mission_id),
    }


@router.post("/memory/{mission_id}", status_code=201)
async def create_mission_memory(
    mission_id: str,
    body: MemoryCreateRequest,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    await service.owned(db, mission_id, user.id, lock=True)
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
    await service.owned(db, mission_id, user.id, lock=True)
    result = await memory_mod.forget_memory(db, user_id=user.id, mission_id=mission_id, memory_id=memory_id)
    if result is None:
        raise HTTPException(status_code=404, detail="记忆条目不存在")
    return result


@router.get("/memory-cleanup")
async def get_memory_cleanup(user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """投递删除后，仍可查询本人在旧镜像上的清理回执。"""
    return {"remote_cleanup": await memory_mirror.cleanup_status(db, user.id)}


@router.post("/memory-cleanup/{memory_id}/retry")
async def retry_memory_cleanup(memory_id: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """只允许本人再次请求清理已遗忘的条目，目的地与投递从原回执确定。"""
    status = await memory_mirror.request_cleanup(db, user.id, memory_id)
    if status is None:
        raise HTTPException(status_code=404, detail="没有可核对的清理回执")
    return {"id": memory_id, "remote_sync": status}
