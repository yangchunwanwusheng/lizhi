"""统一模型与 openJiuwen Workflow 桥接层（支持 openJiuwen 微服务 / 零 Docker 直连 LLM / 离线反事实兜底）。"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from proofpilot.core.config import get_settings
from proofpilot.domain.counterfactual import verify_assessment_with_evidence


def _extract_json_block(text: str) -> dict[str, Any]:
    raw = text.strip()
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw)
    if m:
        raw = m.group(1)
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)


async def call_llm_json(*, system_prompt: str, user_prompt: str, timeout: float = 45.0) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """向配置的 OpenAI 兼容大模型发起结构化 JSON 调用并返回 (parsed, usage)。"""
    settings = get_settings()
    if not settings.llm_configured:
        return None, {"mode": "offline_deterministic"}

    url = settings.llm_base_url
    if not url.endswith("/chat/completions"):
        url = url.rstrip("/") + "/chat/completions"

    payload: dict[str, Any] = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }
    if "siliconflow" in url.lower():
        payload["enable_thinking"] = False

    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            return _extract_json_block(content), {
                "mode": "llm_direct",
                "model": settings.llm_model,
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
            }
    except Exception as exc:
        return None, {"mode": "llm_fallback", "error": type(exc).__name__}


async def evaluate_counterfactual_answer(
    *,
    question: str,
    answer: str,
    unified_diff: str,
    deterministic_oracle: str,
    expected_points: list[str],
    evidence_id: str = "cf-code-1",
) -> dict[str, Any]:
    """对反事实代码变异追问执行「模型初审 + 证据锚定 Critic-Verifier 双审」。"""
    system_prompt = (
        "你是 ProofPilot 资深工程面试官。只输出严格 JSON，包含字段："
        "verdict ('supported'|'partial'|'contradicted'|'insufficient'), "
        "summary (一句话结论), strengths (字符串数组, 最多2条), "
        "gaps (字符串数组, 仅列出原话确实遗漏且前提成立的关键点, 最多2条; 若回答完整必须填 []), "
        "next_step (若有实质遗漏给具体下一步, 完整回答填空字符串 ''), "
        "evidence_ids (数组, 包含提供的 evidence_id)。"
        "重要：若答者准确指出题干前提不成立，绝不把该错误前提记为缺口！"
    )
    user_prompt = (
        f"证据ID: {evidence_id}\n"
        f"反事实代码 Diff:\n{unified_diff}\n\n"
        f"确定性因果参考锚点:\n{deterministic_oracle}\n\n"
        f"预期推理要点: {json.dumps(expected_points, ensure_ascii=False)}\n\n"
        f"面试问题: {question}\n"
        f"候选人回答: {answer}\n"
    )
    draft, usage = await call_llm_json(system_prompt=system_prompt, user_prompt=user_prompt)

    if draft is None:
        # 离线/无密钥模式下，基于确定性因果锚点做透明要点核对
        ans_low = answer.lower()
        hits = []
        misses = []
        for pt in expected_points:
            tokens = [t for t in re.findall(r"[A-Za-z_]{3,}|[\u4e00-\u9fff]{2,3}", pt.lower()) if t not in {"说明", "指出", "如何", "区分", "结合"}]
            matched = sum(1 for t in tokens if t in ans_low)
            if tokens and matched / len(tokens) >= 0.35:
                hits.append(pt)
            else:
                misses.append(pt)
        draft = {
            "verdict": "supported" if not misses else ("partial" if hits else "insufficient"),
            "summary": "已准确推导该反事实代码变异引发的核心因果链。" if not misses else f"覆盖了 {len(hits)}/{len(expected_points)} 项关键因果推演要点。",
            "strengths": [f"准确把握：{h}" for h in hits[:2]],
            "gaps": [f"可补充说明：{m}" for m in misses[:2]],
            "evidence_ids": [evidence_id],
            "next_step": "" if not misses else "结合左侧红绿 Diff 追踪故障边界并进入对应 Mini-Agent 实验台动手修复。",
        }

    verified = verify_assessment_with_evidence(
        question=question,
        answer=answer,
        draft=draft,
        authorized_evidence_ids={evidence_id},
        has_independent_code_evidence=True,
        counterfactual_oracle=deterministic_oracle,
    )
    return {**verified.to_dict(), "usage": usage}
