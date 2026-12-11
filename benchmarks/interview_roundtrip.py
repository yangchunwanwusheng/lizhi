"""Same-question live model comparison plus a real Studio → sandbox → Studio round trip.

Run with the backend environment, an active Studio service and configured model credentials.
Only the synthetic fixture below is transmitted. Write stdout to a UTF-8 JSONL file.
"""

import argparse
import asyncio
import json
import runpy
import time
from pathlib import Path

import httpx
from proofpilot.core.config import get_settings
from proofpilot.domain.counterfactual.prediction import build_order_prediction
from proofpilot.domain.llm_client import call_llm_json, evaluate_counterfactual_answer
from pydantic import ValidationError


def log(**row):
    print(json.dumps(row, ensure_ascii=False), flush=True)


async def compare_baselines(case, target, probe, answer):
    start = time.monotonic()
    # Both judges see the same AST-derived controlled observation used by the Studio adapter.
    prediction = build_order_prediction(probe)
    observation = (
        ("\n受控题设（独立队列，提交抛错后函数中止）：" + prediction["explanation"])
        if prediction
        else ""
    )
    baseline = await evaluate_counterfactual_answer(
        question=probe["question"],
        answer=answer,
        unified_diff=(probe["unified_diff"][:3000] + observation)[:3000],
        deterministic_oracle="",
        expected_points=[],
        evidence_id=probe["probe_id"],
    )
    log(
        case=case,
        arm="full-context-critic-verifier",
        expected=target,
        verdict=baseline["verdict"],
        summary=baseline["summary"],
        usage=baseline["usage"],
        ms=round(1000 * (time.monotonic() - start)),
    )
    start = time.monotonic()
    direct, usage = await call_llm_json(
        system_prompt="你是中文技术面试官。依据提供的源码和受控条件，先尝试推翻候选人最后保留的主张。"
        "回答与证据一致为supported，明确冲突为contradicted，证据不足为insufficient。"
        "充分回应原题即可，不因语气或停顿扣分。只输出含verdict、summary、evidence_id的JSON对象。",
        user_prompt=json.dumps(
            {
                "id": probe["probe_id"],
                "evidence": (probe["unified_diff"][:3000] + observation)[:3000],
                "question": probe["question"],
                "answer": answer,
            },
            ensure_ascii=False,
        ),
    )
    cited = direct and direct.get("evidence_id") == probe["probe_id"]
    log(
        case=case,
        arm="full-context-one-call",
        expected=target,
        verdict=direct.get("verdict") if cited else "ungraded",
        summary=(direct or {}).get("summary"),
        usage=usage,
        ms=round(1000 * (time.monotonic() - start)),
    )


async def matched_judge(case, target, probe, answer):
    """Same model, seven assessment fields, one pre-read evidence item and one generation."""
    config = get_settings()
    assessment = runpy.run_path(
        str(
            Path(__file__).resolve().parents[1]
            / "services/jiuwen/workflows/contracts.py"
        )
    )["Assessment"]
    schema = assessment.model_json_schema()
    schema.update(required=list(assessment.model_fields), additionalProperties=False)
    schema["properties"]["evidence_ids"]["items"]["enum"] = [probe["probe_id"]]
    pred = build_order_prediction(probe)
    observation = (
        ("\n受控题设（独立队列，提交抛错后函数中止）：" + pred["explanation"])
        if pred
        else ""
    )
    data = {
        "evidence_id": probe["probe_id"],
        "question": probe["question"],
        "answer": answer,
        "evidence": (probe["unified_diff"][:3000] + observation)[:3000],
    }
    payload = {
        "model": config.llm_model,
        "temperature": 0.2,
        "enable_thinking": False,
        "messages": [
            {
                "role": "system",
                "content": "你是中文技术面试官。用已读源码检查候选人最后确认的主张，尝试用具体反例推翻它。明确冲突用contradicted，证据不足用insufficient，充分支持用supported。只引用已给证据。"
                "summary至少五字，strengths与gaps为字符串数组。uncertainty说明一个具体局限。next_step可留空，否则至少五字。输出一个符合下列结构的JSON对象。"
                + json.dumps(schema, ensure_ascii=False, separators=(",", ":")),
            },
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "proofpilot_assessment",
                "strict": True,
                "schema": schema,
            },
        },
    }
    start = time.monotonic()
    row = {
        "case": case,
        "expected": target,
        "arm": "same-schema-one-call",
        "model": config.llm_model,
    }
    try:
        async with httpx.AsyncClient(timeout=45, trust_env=False) as client:
            reply = await client.post(
                config.llm_base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": "Bearer " + config.llm_api_key},
                json=payload,
            )
            reply.raise_for_status()
        raw = reply.json()
        row["usage"] = raw.get("usage")
        content = raw["choices"][0]["message"]["content"].strip()
        if content.startswith("```json") and content.endswith("```"):
            content = content[7:-3].strip()
        result = assessment.model_validate_json(content)
        row.update(
            verdict=result.verdict
            if set(result.evidence_ids) == {probe["probe_id"]}
            else "ungraded",
            summary=result.summary,
        )
    except ValidationError as exc:
        row.update(
            verdict="ungraded",
            failure=[(e["loc"], e["type"]) for e in exc.errors(include_input=False)],
        )
    except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
        row.update(verdict="ungraded", failure=type(exc).__name__)
    log(**row, ms=round(1000 * (time.monotonic() - start)))


async def run(base, suite, workflow_only=False, matched_only=False):
    async with httpx.AsyncClient(base_url=base, timeout=175, trust_env=False) as client:

        async def post(path, **payload):
            reply = await client.post(path, json=payload)
            reply.raise_for_status()
            return reply.json()

        auth = await post("/api/auth/demo")
        client.headers["Authorization"] = "Bearer " + auth["access_token"]
        mission = await post(
            "/api/proofpilot/missions",
            title="Synthetic round-trip",
            role_id="agent-app-dev",
            daily_minutes=30,
        )
        mid = mission["id"]
        scan = await post(
            "/api/studio/quickscan",
            mission_id=mid,
            demo_preset="demo-agent-platform",
            resume_text="检查提交订单与入队的先后顺序。",
        )
        idx, probe = next(
            (i, p)
            for i, p in enumerate(scan["counterfactual_probes"])
            if p["mutation_type"] == "order_swap"
        )
        session_path = "/api/studio/interview-session/" + mid
        before_first = probe["before_code"].index("await db.commit") < probe[
            "before_code"
        ].index("await queue.enqueue")
        good = "原版先提交再入队，入队失败时会有已提交记录但没有任务。改版先入队再提交，提交失败时队列里可能已经有任务；我会对照持久化记录和队列。"
        bad = "不论哪版，数据库事务都会把队列调用一并回滚，所以失败后都不可能留下记录或任务。"
        if not before_first:
            good = (
                good.replace("原版", "临时")
                .replace("改版", "原版")
                .replace("临时", "改版")
            )
        cases = [
            ("correct", good, "supported"),
            ("wrong", bad, "contradicted"),
            ("unknown", "题面我还没看懂，我需要先确认。", "insufficient"),
        ]
        if suite == "transfer":
            source = {
                "name": "dispatch.py",
                "text": "async def submit_job(db, queue, job):\n    await db.commit()\n    await queue.enqueue(job.id)\n",
            }
            scan = await post(
                "/api/studio/quickscan",
                mission_id=mid,
                source_file=source,
                resume_text="我负责提交任务与队列投递的一致性。",
            )
            idx, probe = next(
                (i, p)
                for i, p in enumerate(scan["counterfactual_probes"])
                if p["mutation_type"] == "order_swap"
            )
            cases = [
                (
                    "retract_wrong",
                    "数据库会撤销投递。我说错了，撤回上一句。若先投递再回滚，下游可能找不到行。先提交后投递也可能漏发。把待投递记录和业务写在同一事务，用稳定业务键去重，后台扫描补发。",
                    "supported",
                ),
                (
                    "confident_wrong",
                    "我很确定只要把这两个 await 写在一起，两次外部操作就具有原子性，不需要任何补偿。",
                    "contradicted",
                ),
                (
                    "ask_only",
                    "我想先看看队列到底有没有收到，请给我一点时间。",
                    "insufficient",
                ),
            ]
        if suite == "document":
            source = {
                "name": "catalog.py",
                "text": "def published(document):\n    status = document['status']\n    return status == 'active'\n",
            }
            scan = await post(
                "/api/studio/quickscan",
                mission_id=mid,
                source_file=source,
                resume_text="实现了published函数，检查document的status是否为active。",
            )
            idx, probe = next(
                (i, p)
                for i, p in enumerate(scan["counterfactual_probes"])
                if p["skill_domain"] == "rag"
            )
            cases = [
                (
                    "document_correction",
                    "草稿会被挡住。我说错了，原版只允许active；改版只排除revoked，draft满足不等于revoked，会出现在检索结果里并被作为资料引用。",
                    "supported",
                ),
                (
                    "document_wrong",
                    "对于draft两版都会返回假，因为判断不等于revoked就等价于判断等于active。",
                    "contradicted",
                ),
                (
                    "document_unknown",
                    "我还没想清楚这个条件，我想自己算一遍。",
                    "insufficient",
                ),
            ]

        async def state():
            response = await client.get("/api/studio/state/" + mid)
            response.raise_for_status()
            return response.json()

        rev = 0
        for case, answer, target in cases:
            if matched_only:
                await matched_judge(case, target, probe, answer)
                continue
            session = await post(
                session_path,
                operation="start",
                expected_revision=rev,
                duration_minutes=30,
            )
            body = dict(
                mission_id=mid,
                session_id=session["session_id"],
                scan_id=scan["scan_id"],
                probe_index=idx,
                probe_id=probe["probe_id"],
                unified_diff=probe["unified_diff"],
                question=probe["question"],
                answer=answer,
            )
            start = time.monotonic()
            result = None
            try:
                result = await post("/api/studio/counterfactual/evaluate", **body)
                log(
                    case=case,
                    arm="openJiuwen",
                    expected=target,
                    verdict=result["verdict"],
                    summary=result["summary"],
                    prompt_version=result.get("prompt_version"),
                    model=result.get("model"),
                    sdk=result.get("sdk_version"),
                    usage=result["usage"],
                    trace=result.get("trace_id"),
                    ms=round(1000 * (time.monotonic() - start)),
                )
            except httpx.HTTPError as e:
                log(
                    case=case,
                    arm="openJiuwen",
                    expected=target,
                    failure=str(e),
                    ms=round(1000 * (time.monotonic() - start)),
                )
            if not workflow_only:
                await compare_baselines(case, target, probe, answer)
            if result and case == "unknown":
                current = (await state())["interview_session"]
                pending = await post(
                    session_path + "/challenge",
                    turn_id=result["turn_id"],
                    expected_revision=current["revision"],
                )
                challenge = pending["challenge"]
                attempt = dict(
                    mission_id=mid,
                    lab_id=challenge["lab_id"],
                    challenge_id=challenge["id"],
                    source="def process_deliveries(records):\n    return [[], []]",
                    hinted=False,
                )
                actual = await post("/api/studio/labs/run", **attempt)
                await post("/api/studio/labs/run", **attempt)
                restored = await state()
                turn = restored["counterfactual_turns"][-1]
                assert (
                    restored["interview_session"]["session_id"] == current["session_id"]
                )
                assert (
                    restored["interview_session"]["status"] == "running"
                    and len(restored["lab_attempts"]) == 1
                )
                assert (
                    turn["challenge_receipt"]["attempt_id"]
                    and actual["execution"] == "completed"
                )
                log(
                    event="challenge_return",
                    task=challenge["lab_id"],
                    execution=actual["execution"],
                    checks=actual["tests"],
                    question=turn["followup_question"],
                    duplicate_attempts=0,
                )
                follow = await post(
                    "/api/studio/counterfactual/evaluate",
                    **{
                        **body,
                        "question": turn["followup_question"],
                        "answer": "我直接返回了空列表，所以非空输入会丢失任务。应当保存请求键对应的首次指纹。",
                        "history": [
                            {"question": body["question"], "answer": body["answer"]}
                        ],
                    },
                )
                review = follow["previous_assessment_review"]
                assert review["turn_id"] == turn["turn_id"] and review["receipt_id"] == turn["challenge_receipt"]["attempt_id"]
                saved = (await state())["counterfactual_turns"][-1]
                assert saved["previous_assessment_review"] == review and review["receipt_id"] in follow["evidence_ids"]
                report = (await client.get(f"/api/studio/report/{mission['id']}")).json()
                stages = next(s["events"] for s in report["interview_timelines"]
                              if s["session_id"] == session["session_id"])
                assert [s["stage"] for s in stages][-4:] == ["answer", "practice_opened", "practice_returned", "return_followup"]
                assert stages[-1]["receipt_id"] == stages[-2]["receipt_id"] == review["receipt_id"]
                log(event="review_timeline", session_id=session["session_id"], stages=stages)
                log(
                    event="after_return", review=review,
                    trace=follow.get("trace_id"),
                    verdict=follow["verdict"],
                    evidence=follow["evidence_ids"],
                )
            current = (await state())["interview_session"]
            rev = (
                await post(
                    session_path,
                    operation="finish",
                    expected_revision=current["revision"],
                )
            )["revision"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--studio", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--suite", choices=["pilot", "transfer", "document"], default="pilot"
    )
    parser.add_argument(
        "--workflow-only",
        action="store_true",
        help="复测工作流改动时复用已封存的同题基线",
    )
    parser.add_argument(
        "--matched-only",
        action="store_true",
        help="单独运行同模型、同七字段的一次调用对照",
    )
    args = parser.parse_args()
    asyncio.run(run(args.studio, args.suite, args.workflow_only, args.matched_only))
