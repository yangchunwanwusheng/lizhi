"""openJiuwen 生态标杆架构对照卡（固定提交切片：JiuwenSwarm / Agent Core / CodeSearch / DeepSeek Harness）。

用于双栏“你的项目实现 vs 标杆开源实现”工程权衡面试，所有代码片段均标注固定来源与适用边界。
"""

from __future__ import annotations

from typing import Any

REFERENCE_CARDS: list[dict[str, Any]] = [
    {
        "id": "ref-jiuwenswarm-tool-rail",
        "project": "openJiuwen / JiuwenSwarm",
        "commit": "26acdaddae1fa0daf0f888f8012f0284a2548204",
        "license": "Apache-2.0",
        "skill_id": "tools-mcp",
        "title": "按需工具暴露与安全门控 Rail（Dynamic Tool Gating）",
        "design_question": "当 Agent 注册了数十个工具/Skill 时，如何防止上下文膨胀与提示注入越权调用？",
        "path": "agents/harness/rails/tool_retrieval_rail.py",
        "excerpt": (
            "# JiuwenSwarm Harness Rail 设计模式（抽象核心契约）\n"
            "class ToolGatingRail:\n"
            "    def filter_tools(self, session_scope: set[str], activated_skills: set[str], catalog: list[ToolSpec]):\n"
            "        # 1. 基础只读工具常驻，高危写/执行工具必须由已激活 Skill 显式门控\n"
            "        # 2. 运行身份 uid 由服务端注入，不接受模型入参覆盖\n"
            "        return [\n"
            "            tool for tool in catalog\n"
            "            if tool.required_scope <= session_scope\n"
            "            and (not tool.skill_gate or tool.skill_gate in activated_skills)\n"
            "        ]\n"
        ),
        "tradeoffs": [
            "优点：显著压低 Tool Schema Token 消耗，把攻击面收缩到当前已激活技能子集。",
            "代价：引入一次技能激活/工具检索路由延迟，若门控召回遗漏会导致模型误判无可用工具。",
            "适用条件：工具数 > 15 或存在读写权限分层的多 Agent 系统；小型单用途 Agent 直接静态白名单更简洁。",
        ],
        "comparison_prompts": [
            "对比你的工具注册方式与 JiuwenSwarm 的 Skill 门控 Rail：当工具规模从 5 个涨到 50 个时，你的方案瓶颈在哪里？",
            "如果恶意文档触发 Prompt Injection 试图激活写文件工具，你的权限边界在哪一层阻断？",
        ],
    },
    {
        "id": "ref-openjiuwen-core-workflow",
        "project": "openJiuwen / agent-core",
        "commit": "v0.1.19.post3",
        "license": "Apache-2.0",
        "skill_id": "permissions-recovery",
        "title": "确定性 Workflow 编排 + 严格裁决终态（Deterministic Check Node）",
        "design_question": "为什么不直接用一个自由 ReAct Loop 贯穿全流程，而要把取证、生成与引用裁决拆成确定性 Workflow 节点？",
        "path": "services/jiuwen/workflows/graphs.py",
        "excerpt": (
            "# openJiuwen Agent Core 确定性工作流编排\n"
            "wf = Workflow(WorkflowCard(id='pp-interview', name='proofpilot', version='2.0'))\n"
            "wf.set_start_comp('start', Start())\n"
            "wf.add_workflow_comp('validate', ToolComponent(...))\n"
            "wf.add_workflow_comp('retrieve', EvidenceRetrievalComponent())  # 检索失败直接中断图\n"
            "wf.add_workflow_comp('generate', LLMComponent(...))\n"
            "wf.add_workflow_comp('critic_verify', OutputCheckComponent())   # 引用闭合 + 防误判双审\n"
            "wf.set_end_comp('end', End())\n"
        ),
        "tradeoffs": [
            "优点：检索失败 fail-closed 中止后续生成，引用 ID 闭合由确定性代码节点强制裁决，杜绝模型自由发挥越过预算与权限。",
            "代价：图拓扑相对固定，不如全开放 ReAct 灵活处理未知多跳探索任务。",
            "适用条件：对可审计性、预算上限与零幻觉引用有硬要求的生产级 Agent（如金融/评测/教育）。",
        ],
        "comparison_prompts": [
            "如果你的项目全部使用自由 ReAct 循环，当检索工具返回 503 或空结果时，模型会怎么表现？",
            "如何在保留确定性安全裁决的同时，给检索子任务留出有界多跳探索空间？",
        ],
    },
    {
        "id": "ref-openjiuwen-codesearch-opaque",
        "project": "openJiuwen / deepsearch (CodeSearch + HEUwings 社区补丁)",
        "commit": "bd4edf738ad941437ad503cb5c996857acc9620b",
        "license": "Apache-2.0",
        "skill_id": "rag",
        "title": "跨精度大整数片段 ID 保护与精确原文回读（Opaque String IDs）",
        "design_question": "当向量库（如 Milvus）生成超过 2^53 的 64 位整数片段 ID 经由 JSON/LLM 工具调用传递时，如何防止精度失真导致引用失效？",
        "path": "services/jiuwen/patches/codesearch-opaque-ids.patch",
        "excerpt": (
            "# HEUwings 团队实测发现并向 openJiuwen CodeSearch 贡献的定向补丁\n"
            "# 问题：Milvus 64-bit ID 802857070954419454 经 JSON/LLM 往返后失真为 802857070954419500\n"
            "def resolve_saved_chunk(saved_map: dict[str, Chunk], raw_id: str) -> Chunk:\n"
            "    key = str(raw_id).strip()  # 强制按不透明字符串精确匹配，绝不做近似数值猜测\n"
            "    if key not in saved_map:\n"
            "        raise StructuredRetryableError(f'Unknown chunk_id={key}; valid={list(saved_map)[:8]}')\n"
            "    return saved_map[key]\n"
        ),
        "tradeoffs": [
            "优点：彻底消除 IEEE 754 双精度浮点截断（>2^53）导致的幽灵空命中，且以结构化错误引导模型自纠。",
            "代价：工具 Schema 必须把所有外部主键声明为 string，并在服务入口统一做字符串归一化。",
            "适用条件：所有结合 Milvus/Snowflake 64 位 ID 与 LLM Tool Calling / 前端 JS 的 RAG 系统。",
        ],
        "comparison_prompts": [
            "你的 RAG 系统里 chunk_id 或 doc_id 经过 JSON 序列化与大模型输出后，有没有校验过精度丢失或幻觉篡改？",
            "当模型提交了不存在的证据 ID 时，应该静默降级、猜最相近的 ID，还是返回结构化错误让模型纠正？",
        ],
    },
    {
        "id": "ref-deepseek-harness-plugin",
        "project": "DeepSeek / deepseek-harness",
        "commit": "developer-preview-2026",
        "license": "MIT",
        "skill_id": "state-memory-context",
        "title": "Cordis 插件化上下文隔离与可恢复会话状态",
        "design_question": "面对长程多轮编码/面试任务，如何区分持久化业务状态与易失上下文窗口，避免 Lost-in-the-Middle？",
        "path": "harness/cordis/context_plugin.py",
        "excerpt": (
            "# 插件化上下文组装边界（摘要与事实分离）\n"
            "def assemble_turn_context(facts_db, memory_store, current_goal, token_budget: int):\n"
            "    # 1. 客观事实（代码快照/测试结果）从事务库按当前目标精确切片，不依赖历史聊天压缩\n"
            "    # 2. 用户纠偏与偏好从 Memory 按作用域召回，标记为可撤销软上下文\n"
            "    # 3. 严格按 token_budget 裁剪，保留首尾高注意力区给当前问题与核心代码 Diff\n"
            "    return pack_within_budget(facts_db.slice(current_goal), memory_store.recall(current_goal), token_budget)\n"
        ),
        "tradeoffs": [
            "优点：把“不可篡改的业务事实”与“可遗忘的语义记忆”分层，既防止上下文超长失忆，又杜绝记忆摘要污染客观成绩。",
            "代价：需要维护明确的来源 revision 与失效传播链，工程设计门槛更高。",
            "适用条件：任何多轮专业辅导、代码评审、长任务 Agent 系统。",
        ],
        "comparison_prompts": [
            "如果用户纠正说“缓存模块不是我写的，我主要负责幂等队列”，你的记忆系统如何在记住纠偏的同时不改写既有客观测试记录？",
        ],
    },
]


def list_reference_cards(skill_id: str | None = None) -> list[dict[str, Any]]:
    if not skill_id:
        return list(REFERENCE_CARDS)
    return [c for c in REFERENCE_CARDS if c["skill_id"] == skill_id]


def get_reference_card(card_id: str) -> dict[str, Any] | None:
    return next((c for c in REFERENCE_CARDS if c["id"] == card_id), None)
