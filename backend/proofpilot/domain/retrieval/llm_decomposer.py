"""LLM 动态双语查询分解器（打破静态词典上限，泛化至任意未知开源仓库与业务领域）。"""

from __future__ import annotations

import re
from typing import Any

from proofpilot.domain.llm_client import call_llm_json
from proofpilot.domain.studio_budget import reported_tokens
from proofpilot.domain.retrieval.bilingual_ast import expand_bilingual_terms

_LLM_EXPANSION_CACHE: dict[str, list[str]] = {}


async def expand_query_bilingual_llm(query: str, *, repo_hint: str = "") -> tuple[list[str], dict[str, Any]]:
    """用 LLM 将任意中文工程行为描述动态分解为英文符号/文件名/概念词，与词典结果融合去重。"""
    base_en, _base_zh = expand_bilingual_terms(query)
    cache_key = f"{repo_hint}::{query.strip()}"
    if cache_key in _LLM_EXPANSION_CACHE:
        merged = list(dict.fromkeys([*_LLM_EXPANSION_CACHE[cache_key], *base_en]))
        return merged[:32], {"mode": "llm_cached", "llm_terms": _LLM_EXPANSION_CACHE[cache_key], "query_tokens": 0}

    system_prompt = (
        "你是代码检索查询扩展专家。把用户的中文软件行为描述分解为最可能出现在英文源码里的标识符、文件名和概念词。"
        "只输出严格 JSON：{\"symbols\": [\"函数或方法名候选\"], \"file_hints\": [\"模块或文件名词根\"], \"concepts\": [\"核心英文技术词\"]}。"
        "每组 3-8 个小写英文词，禁止解释。"
    )
    user_prompt = f"仓库背景（可选）：{repo_hint or '未知通用代码仓'}\n中文行为描述：{query}"
    parsed, usage = await call_llm_json(system_prompt=system_prompt, user_prompt=user_prompt, timeout=20.0)

    llm_terms: list[str] = []
    if isinstance(parsed, dict):
        for field in ("symbols", "file_hints", "concepts"):
            vals = parsed.get(field)
            if isinstance(vals, list):
                for raw in vals:
                    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{1,}", str(raw).lower()):
                        llm_terms.append(tok)
                        for part in tok.split("_"):
                            if len(part) >= 2:
                                llm_terms.append(part)
    llm_unique = list(dict.fromkeys(llm_terms))[:20]
    if llm_unique:
        _LLM_EXPANSION_CACHE[cache_key] = llm_unique
    merged = list(dict.fromkeys([*llm_unique, *base_en]))[:32]
    return merged, {"mode": usage.get("mode", "lexicon_only"), "llm_terms": llm_unique, "query_tokens": reported_tokens(usage)}
