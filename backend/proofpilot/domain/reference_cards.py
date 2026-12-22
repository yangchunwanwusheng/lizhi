"""标杆对照练习。教学代码来自本地可逐行核对的文件，外部资料单独列出。"""
from __future__ import annotations

import hashlib
import inspect
from typing import Any

from proofpilot.domain import reference_examples as examples


def _card(key, fn, skill, title, question, advantage, cost, follow, *, related="", url=""):
    """按实际源码生成行号和内容摘要，历史卡片编号仅用于定位。"""
    lines, start = inspect.getsourcelines(fn)
    excerpt = "".join(lines)
    return {
        "id": key, "project": "砺知教学示范" + (" · 对照阅读 " + related if related else ""),
        "commit": hashlib.sha256(excerpt.encode()).hexdigest(), "license": "Apache-2.0",
        "origin": "local_example", "digest_type": "sha256", "reference_url": url,
        "skill_id": skill, "title": title, "design_question": question,
        "path": "backend/proofpilot/domain/reference_examples.py",
        "line_start": start, "line_end": start + len(lines) - 1, "excerpt": excerpt,
        "tradeoffs": [advantage, cost], "comparison_prompts": [question, follow],
    }


REFERENCE_CARDS: list[dict[str, Any]] = [
    _card("ref-jiuwenswarm-tool-rail", examples.available_tools, "tools-mcp", "按权限缩小工具范围",
          "工具越来越多时，如何限制本次任务能看到的操作？",
          "先按任务授权筛选，能减少无关工具暴露。", "调用前仍须复查权限。工具可见并不等于允许执行。",
          "如果授权在提出操作后被撤回，哪一步必须拒绝？", related="JiuwenSwarm",
          url="https://github.com/openJiuwen-ai/jiuwenswarm/tree/26acdaddae1fa0daf0f888f8012f0284a2548204"),
    _card("ref-openjiuwen-core-workflow", examples.review_citations, "permissions-recovery", "把引用核对放在生成之后",
          "模型给出的编号在目录里，为什么还要检查读取记录？",
          "检查集合能阻止未读取或未授权的引文进入反馈。", "编号无法证明原文支持结论，还要核对语义和版本。",
          "引用正确、但片段来自上一个版本时，应该如何展示？", related="Agent Core",
          url="https://github.com/openJiuwen-ai/agent-core"),
    _card("ref-openjiuwen-codesearch-opaque", examples.select_fragment, "rag", "按原始片段编号回读",
          "编号经过不同语言和模型后，怎样避免引用另一份片段？",
          "从生成到回读都按字符串传递，避免大整数被转换成近似值。", "需要更改上游接口，已经丢失的精度无法靠转字符串恢复。",
          "两个片段编号只差一位，收到了不存在的编号怎么办？", related="CodeSearch",
          url="https://github.com/openJiuwen-ai/deepsearch/blob/bd4edf738ad941437ad503cb5c996857acc9620b/codesearch/openjiuwen_codesearch/algorithm/search_tools/memory_tools.py"),
    _card("ref-deepseek-harness-plugin", examples.current_memory, "state-memory-context", "隔离项目记忆",
          "两个投递使用同名项目时，怎么保证历史回答不会串场？",
          "只在有效范围内检索，旧授权下保存的摘要不能直接读回。", "授权更新后可能需要重新计算，离线副本仍须独立清理。",
          "镜像清理还在排队，本地查询能否先停止返回旧内容？"),
    _card("ref-transactional-outbox", examples.pending_delivery, "permissions-recovery", "订单写入和消息投递之间的故障",
          "保存成功之后、消息发出之前退出，重启时怎么找到遗漏的订单？",
          "将待发事件与订单一起提交，可以在重启后扫描未完成记录。", "后台仍要补发，消费者仍需处理重复消息。",
          "如果消息先于事务提交，消费者为什么可能查不到订单？"),
]


def list_reference_cards(skill_id: str | None = None) -> list[dict[str, Any]]:
    """按技术方向返回本地教学卡。"""
    return [card for card in REFERENCE_CARDS if not skill_id or card["skill_id"] == skill_id]


def get_reference_card(card_id: str) -> dict[str, Any] | None:
    """按稳定标识回读。"""
    return next((card for card in REFERENCE_CARDS if card["id"] == card_id), None)
