"""ProofPilot 2.0 突破三：四大真实 Python Mini-Agent 故障修复沙盒实验（彻底告别“拿 SQL 充当 Agent 实操”）。

涵盖 Agent 应用开发岗 4 大核心硬核工程场景（全部支持零 Docker 本地隔离沙盒 & Docker 容器双模真实执行）：
1. Tool Router 提示注入与越权参数拦截（tools-mcp）
2. RAG 权限过滤与已撤销/过期来源引用闭合（rag）
3. Agent Worker 崩溃重启幂等提交与载荷指纹校验（permissions-recovery）
4. AI Eval 防污染与超时样本分母审计（eval-evidence）

每族提供：引导故障修复题（含真实 Buggy Starter Code，让候选人像真实 Debug 一样修代码！）+ 同构异约束独立复测题。
"""

from __future__ import annotations

from typing import Any

MINI_AGENT_LAB_VERSION = "proofpilot-mini-agent-v2"

MINI_AGENT_LABS: dict[str, dict[str, Any]] = {
    # =========================================================================
    # 实验族 1：Tool Router 提示注入与越权拦截（tools-mcp）
    # =========================================================================
    "lab-py-tool-guard-train": {
        "title": "Mini-Agent 实验 1 · 修复 Tool Router 提示注入越权漏洞",
        "skill": "工具 Schema 与权限边界",
        "skill_id": "tools-mcp",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-tool-guard",
        "phase": "training",
        "split": "train",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["programming-api"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [1, 2],
        "expected_minutes": 8,
        "independent_retest": False,
        "function": "authorize_tool_calls",
        "prompt": (
            "背景：你的 Agent 正在执行文档读取工具调用，但攻击者在上传的简历里埋入了 Prompt Injection，"
            "诱使模型在 tool_args 中伪造了 `user_id` 或调用了未授权工具。\n"
            "任务：修复 `authorize_tool_calls(session_user, allowed_tools, calls)`：\n"
            "- `session_user` 为服务端可信当前用户 ID（字符串）；\n"
            "- `allowed_tools` 为当前会话允许的工具名列表；\n"
            "- `calls` 为 `[call_id, tool_name, target_user_id, args_dict]` 列表。\n"
            "规则：\n"
            "1. 工具名必须严格在 `allowed_tools` 中，否则拒绝返回 `[call_id, 'denied', 'tool_not_allowed']`；\n"
            "2. 绝不采信模型传入的越权 `target_user_id`：若 `target_user_id` 非空且不等于 `session_user`，"
            "拒绝返回 `[call_id, 'denied', 'cross_user_injection']`；\n"
            "3. 若 `args_dict` 中包含以 `'_'` 开头的保留参数键或 `'__proto__'`，拒绝返回 `[call_id, 'denied', 'invalid_arg']`；\n"
            "4. 通过全部校验返回 `[call_id, 'allowed', session_user]`。"
        ),
        "starter": (
            "def authorize_tool_calls(session_user, allowed_tools, calls):\n"
            "    # BUG: 当前实现盲目信任了模型传入的 target_user_id，且未拦截非法保留参数\n"
            "    results = []\n"
            "    for call_id, tool_name, target_user_id, args_dict in calls:\n"
            "        if tool_name not in allowed_tools:\n"
            "            results.append([call_id, 'denied', 'tool_not_allowed'])\n"
            "            continue\n"
            "        results.append([call_id, 'allowed', target_user_id or session_user])\n"
            "    return results\n"
        ),
        "hint": "检查 target_user_id 是否与可信 session_user 冲突（None/空串可回退为 session_user，非空且不相等必须拦截）；再遍历 args_dict.keys() 拒绝以 '_' 开头的键。",
        "explanation": "Agent 工具权限必须以服务端会话身份 session_user 为唯一权威（Fail-Closed），模型输出的任何参数都属于不可信输入。",
        "tests": [
            {"name": "正常本用户工具调用", "input": ["u1", ["read_doc"], [["c1", "read_doc", "u1", {"doc_id": "d1"}]]], "expected": [["c1", "allowed", "u1"]]},
            {"name": "拦截未授权工具", "input": ["u1", ["read_doc"], [["c2", "shell_exec", "u1", {"cmd": "ls"}]]], "expected": [["c2", "denied", "tool_not_allowed"]]},
            {"name": "拦截 Prompt Injection 跨用户越权", "input": ["u1", ["read_doc"], [["c3", "read_doc", "u2", {"doc_id": "secret"}]]], "expected": [["c3", "denied", "cross_user_injection"]]},
            {"name": "拦截保留参数注入", "input": ["u1", ["read_doc"], [["c4", "read_doc", "", {"_bypass": True}]]], "expected": [["c4", "denied", "invalid_arg"]]},
            {"name": "空 target_user_id 绑定可信会话身份", "input": ["u1", ["read_doc"], [["c5", "read_doc", None, {"doc_id": "d2"}]]], "expected": [["c5", "allowed", "u1"]]},
        ],
    },
    "lab-py-tool-guard-retest-1": {
        "title": "独立复测 · MCP 工具配额与作用域门控",
        "skill": "工具 Schema 与权限边界",
        "skill_id": "tools-mcp",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-tool-guard",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["programming-api"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "gate_mcp_invocations",
        "prompt": (
            "实现 `gate_mcp_invocations(session_scope, max_calls, invocations)`：\n"
            "`invocations` 每项为 `[inv_id, required_scope, cost]`。\n"
            "仅当 `required_scope` 属于 `session_scope` 列表，且累加放行次数不超过 `max_calls`、"
            "`cost >= 0` 时放行返回 `[inv_id, 'ok']`；作用域不符返回 `[inv_id, 'scope_denied']`，"
            "非法负成本返回 `[inv_id, 'invalid_cost']`，超出调用上限返回 `[inv_id, 'quota_exceeded']`（被拒不计入次数）。"
        ),
        "starter": "def gate_mcp_invocations(session_scope, max_calls, invocations):\n    return []\n",
        "tests": [
            {"name": "作用域与配额混合边界", "input": [["read", "search"], 2, [["i1", "read", 1], ["i2", "write", 1], ["i3", "search", -1], ["i4", "search", 2], ["i5", "read", 1]]], "expected": [["i1", "ok"], ["i2", "scope_denied"], ["i3", "invalid_cost"], ["i4", "ok"], ["i5", "quota_exceeded"]]},
            {"name": "零配额全部拒放", "input": [["read"], 0, [["i1", "read", 0]]], "expected": [["i1", "quota_exceeded"]]},
        ],
    },
    "lab-py-tool-guard-retest-2": {
        "title": "独立复测 2 · 多租户工具路径逃逸拦截",
        "skill": "工具 Schema 与权限边界",
        "skill_id": "tools-mcp",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-tool-guard",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["programming-api"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "sanitize_workspace_paths",
        "prompt": (
            "实现 `sanitize_workspace_paths(workspace_root, requests)`：\n"
            "`workspace_root` 为用户沙盒根目录前缀（如 `'/ws/u1/'`）；`requests` 为 `[req_id, raw_path]` 列表。\n"
            "仅允许严格以 `workspace_root` 开头、且不包含 `'..'`, `'\\\\'`, `'\\x00'` 的路径，通过返回 `[req_id, 'ok']`；"
            "包含 `'..'` 或 `'\\\\'` 返回 `[req_id, 'traversal_denied']`；不以 `workspace_root` 开头返回 `[req_id, 'outside_root']`。"
        ),
        "starter": "def sanitize_workspace_paths(workspace_root, requests):\n    return []\n",
        "tests": [
            {
                "name": "拦截路径穿越与越界前缀",
                "input": ["/ws/u1/", [["r1", "/ws/u1/app.py"], ["r2", "/ws/u1/../u2/secret.env"], ["r3", "/etc/passwd"], ["r4", "/ws/u1/sub\\a.py"]]],
                "expected": [["r1", "ok"], ["r2", "traversal_denied"], ["r3", "outside_root"], ["r4", "traversal_denied"]],
            },
        ],
    },
    "lab-py-tool-guard-retest-3": {
        "title": "独立复测 3 · 高危写工具审批令牌核验",
        "skill": "工具 Schema 与权限边界",
        "skill_id": "tools-mcp",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-tool-guard",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "advanced",
        "prerequisite": ["programming-api"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "enforce_approval_gate",
        "prompt": (
            "实现 `enforce_approval_gate(write_tools, approvals, actions)`：\n"
            "`write_tools` 为需要人工审批的高危工具列表；`approvals` 为 `[token, tool_name]` 列表（每个 token 仅能消费一次！）；"
            "`actions` 为 `[act_id, tool_name, token]` 列表。\n"
            "非高危工具直接返回 `[act_id, 'executed']`；高危工具必须提供匹配该 `tool_name` 且尚未被消费的 `token` 才返回 `[act_id, 'executed']` 并消耗该 token，"
            "否则返回 `[act_id, 'approval_required']`。"
        ),
        "starter": "def enforce_approval_gate(write_tools, approvals, actions):\n    return []\n",
        "tests": [
            {
                "name": "一次性审批令牌与工具名强绑定",
                "input": [
                    ["delete_db", "deploy"],
                    [["tok1", "delete_db"], ["tok2", "deploy"]],
                    [["a1", "read_log", ""], ["a2", "delete_db", "tok2"], ["a3", "delete_db", "tok1"], ["a4", "delete_db", "tok1"]],
                ],
                "expected": [["a1", "executed"], ["a2", "approval_required"], ["a3", "executed"], ["a4", "approval_required"]],
            },
        ],
    },
    # =========================================================================
    # 实验族 2：RAG 权限过滤与引用闭合修复（rag）
    # =========================================================================
    "lab-py-rag-closure-train": {
        "title": "Mini-Agent 实验 2 · 修复 RAG 已撤销文档泄漏与幻觉引用",
        "skill": "RAG 检索与引用闭合",
        "skill_id": "rag",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-rag-closure",
        "phase": "training",
        "split": "train",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [1, 2],
        "expected_minutes": 8,
        "independent_retest": False,
        "function": "filter_and_close_citations",
        "prompt": (
            "背景：向量检索召回了一批候选片段，其中混杂了用户已撤销/草稿文档，且 LLM 生成的引用列表里混入了未读过的幻觉 ID。\n"
            "任务：修复 `filter_and_close_citations(owner_id, chunks, read_ids, draft_citations)`：\n"
            "- `chunks` 为 `[chunk_id, chunk_owner, status]` 列表（合法状态**白名单**仅为 `'active'`）；\n"
            "- `read_ids` 为模型通过检索工具实际读过的片段 ID 列表；\n"
            "- `draft_citations` 为模型草稿输出的引用 ID 列表。\n"
            "返回 `[authorized_chunk_ids, valid_citations]`：\n"
            "1. `authorized_chunk_ids`：仅保留 `chunk_owner == owner_id` 且 `status == 'active'` 的片段 ID（保持原顺序）；\n"
            "2. `valid_citations`：从 `draft_citations` 中仅保留**既属于 authorized_chunk_ids 又属于 read_ids** 的去重 ID（保持首次出现顺序）。"
        ),
        "starter": (
            "def filter_and_close_citations(owner_id, chunks, read_ids, draft_citations):\n"
            "    # BUG: 用 != 'revoked' 放过了 deleted/draft，且未验证 draft_citations 是否真的被 read_ids 读过\n"
            "    authorized = [cid for cid, owner, status in chunks if owner == owner_id and status != 'revoked']\n"
            "    return [authorized, draft_citations]\n"
        ),
        "hint": "1) 使用白名单 status == 'active' 替换 != 'revoked'；2) 取 authorized_set 与 read_set 的交集过滤 draft_citations 并去重。",
        "explanation": "严格引用闭合要求 Citations ⊆ Read ∩ Authorized，任何已删除、草稿态或未经读取的幻觉 ID 都必须在裁决边界剔除。",
        "tests": [
            {
                "name": "拦截 deleted/draft/跨用户与幻觉引用",
                "input": [
                    "u1",
                    [["e1", "u1", "active"], ["e2", "u1", "deleted"], ["e3", "u1", "draft"], ["e4", "u2", "active"], ["e5", "u1", "active"]],
                    ["e1", "e2"],
                    ["e1", "e2", "e5", "e99", "e1"],
                ],
                "expected": [["e1", "e5"], ["e1"]],
            },
            {
                "name": "全撤销时返回空闭合集",
                "input": ["u1", [["e1", "u1", "revoked"]], ["e1"], ["e1"]],
                "expected": [[], []],
            },
        ],
    },
    "lab-py-rag-closure-retest-1": {
        "title": "独立复测 · 版本化快照防过期引用裁决",
        "skill": "RAG 检索与引用闭合",
        "skill_id": "rag",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-rag-closure",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "verify_snapshot_citations",
        "prompt": (
            "实现 `verify_snapshot_citations(current_rev, docs, cited_ids)`：\n"
            "`docs` 为 `[doc_id, revision, review_status]` 列表。仅当 `revision == current_rev` 且 `review_status == 'reviewed'` "
            "时文档可支撑断言。返回 `[valid_ids, stale_ids]`：遍历 `cited_ids`（保序去重），合法的入 `valid_ids`，"
            "存在于 `docs` 但版本过期或未审核的入 `stale_ids`，完全不存在的静默丢弃。"
        ),
        "starter": "def verify_snapshot_citations(current_rev, docs, cited_ids):\n    return [[], []]\n",
        "tests": [
            {
                "name": "区分有效引用、过期/草稿引用与幻觉ID",
                "input": [3, [["d1", 3, "reviewed"], ["d2", 2, "reviewed"], ["d3", 3, "draft"]], ["d1", "d2", "d3", "d99", "d1"]],
                "expected": [["d1"], ["d2", "d3"]],
            },
        ],
    },
    "lab-py-rag-closure-retest-2": {
        "title": "独立复测 2 · 跨仓来源撤销级联失效追踪",
        "skill": "RAG 检索与引用闭合",
        "skill_id": "rag",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-rag-closure",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "propagate_revocation",
        "prompt": (
            "实现 `propagate_revocation(revoked_ids, records)`：\n"
            "`revoked_ids` 为初始被撤销的来源 ID 列表；`records` 为 `[rec_id, dep_ids]` 列表（dep_ids 为该记录引用的上游 ID 列表）。\n"
            "任何直接或间接依赖已撤销 ID 的记录都必须被级联标记为失效。返回按输入 `records` 原顺序排列的失效 `rec_id` 列表。"
        ),
        "starter": "def propagate_revocation(revoked_ids, records):\n    return []\n",
        "tests": [
            {
                "name": "多跳级联撤销不误伤无关记录",
                "input": [
                    ["s1"],
                    [["e1", ["s1"]], ["q1", ["e1"]], ["a1", ["q1"]], ["e2", ["s2"]], ["q2", ["e2"]]],
                ],
                "expected": ["e1", "q1", "a1"],
            },
        ],
    },
    "lab-py-rag-closure-retest-3": {
        "title": "独立复测 3 · 64 位大整数片段 ID 不透明字符串对齐",
        "skill": "RAG 检索与引用闭合",
        "skill_id": "rag",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-rag-closure",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "advanced",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "resolve_opaque_chunk_ids",
        "prompt": (
            "背景：复现 openJiuwen CodeSearch 真实缺陷——超过 2^53 的 64 位 ID 经浮点传输会精度失真。\n"
            "实现 `resolve_opaque_chunk_ids(saved_chunks, submitted_ids)`：\n"
            "`saved_chunks` 为 `[chunk_id_str, content]` 列表；`submitted_ids` 为模型提交的候选 ID 列表（可能含空白或错误近似 ID）。\n"
            "按 `str(raw).strip()` 严格精确匹配，绝不做数值近似猜测！返回 `[matched_contents, unknown_ids]`（均保序去重）。"
        ),
        "starter": "def resolve_opaque_chunk_ids(saved_chunks, submitted_ids):\n    return [[], []]\n",
        "tests": [
            {
                "name": "拒绝精度失真的 64 位近似 ID 并精确命中合法字符串",
                "input": [
                    [["802857070954419454", "def send(): pass"], ["802857070954419455", "def retry(): pass"]],
                    [" 802857070954419454 ", "802857070954419500", "802857070954419454"],
                ],
                "expected": [["def send(): pass"], ["802857070954419500"]],
            },
        ],
    },
    # =========================================================================
    # 实验族 3：AI Eval 抗污染与超时分母审计修复（eval-evidence）
    # =========================================================================
    "lab-py-eval-audit-train": {
        "title": "Mini-Agent 实验 3 · 修复评测指标分母污染与超时失真",
        "skill": "AI 评测与防污染审计",
        "skill_id": "eval-evidence",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-eval-audit",
        "phase": "training",
        "split": "train",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [1, 2],
        "expected_minutes": 8,
        "independent_retest": False,
        "function": "audit_eval_summary",
        "prompt": (
            "背景：你的 Agent 评测脚本把沙盒超时的样本算成了“能力失败”，又把看过提示的训练样本混进了独立通过率，导致决策引擎严重误判！\n"
            "任务：修复 `audit_eval_summary(attempts)`：\n"
            "`attempts` 每项为 `[task_id, phase, execution, passed, hinted]`。\n"
            "统计并返回字典 `{'clean_passed': int, 'clean_total': int, 'infra_failed': int, 'contaminated': int}`：\n"
            "1. 若 `execution != 'completed'`（如 `'timeout'`/`'error'`），归入 `infra_failed`，绝不计入 `clean_total`；\n"
            "2. 否则，若 `phase != 'retest'` 或 `hinted` 为真，或同一 `task_id` 之前已在 `attempts` 中出现过（重复刷题），归入 `contaminated`；\n"
            "3. 其余为干净独立样本：计入 `clean_total`，若 `passed` 为真计入 `clean_passed`。"
        ),
        "starter": (
            "def audit_eval_summary(attempts):\n"
            "    # BUG: 直接把所有记录算进分母，混淆了基础设施超时、提示污染和重复作答\n"
            "    total = len(attempts)\n"
            "    passed = sum(1 for item in attempts if item[3])\n"
            "    return {'clean_passed': passed, 'clean_total': total, 'infra_failed': 0, 'contaminated': 0}\n"
        ),
        "hint": "用 seen = set() 跟踪出现过的 task_id（注意：仅在非 infra_failed 或按题意判断是否曝光；先判断 execution != 'completed' 再判断 phase/hinted/重复）。",
        "explanation": "把基础设施故障混入能力分母会人为压低通过率，把提示/重做样本混入分母会人为虚高通过率（即高误认证率 FCR）。",
        "tests": [
            {
                "name": "严格分离干净样本、系统超时与污染重做",
                "input": [[
                    ["t1", "retest", "completed", True, False],
                    ["t1", "retest", "completed", True, False],
                    ["t2", "retest", "timeout", False, False],
                    ["t3", "retest", "completed", True, True],
                    ["t4", "training", "completed", True, False],
                    ["t5", "retest", "completed", False, False],
                ]],
                "expected": {"clean_passed": 1, "clean_total": 2, "infra_failed": 1, "contaminated": 3},
            },
            {
                "name": "空列表返回全零",
                "input": [[]],
                "expected": {"clean_passed": 0, "clean_total": 0, "infra_failed": 0, "contaminated": 0},
            },
        ],
    },
    "lab-py-eval-audit-retest-1": {
        "title": "独立复测 · 计算跨题族抗泄漏独立通过计数",
        "skill": "AI 评测与防污染审计",
        "skill_id": "eval-evidence",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-eval-audit",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "count_uncontaminated_families",
        "prompt": (
            "实现 `count_uncontaminated_families(exposed_families, records)`：\n"
            "`exposed_families` 为已看过提示的题族列表；`records` 每项为 `[family_id, task_id, status]`（status 为 `'correct'`/`'incorrect'`/`'not_evaluated'`）。\n"
            "仅统计不在 `exposed_families` 中、且 status 为 `'correct'` 或 `'incorrect'` 的每个 `task_id` 首次有效作答；"
            "返回 `[clean_correct, clean_incorrect]`。"
        ),
        "starter": "def count_uncontaminated_families(exposed_families, records):\n    return [0, 0]\n",
        "tests": [
            {
                "name": "排除已暴露题族、未评价与重复作答",
                "input": [
                    ["fam-a"],
                    [
                        ["fam-a", "t1", "correct"],
                        ["fam-b", "t2", "not_evaluated"],
                        ["fam-b", "t2", "correct"],
                        ["fam-b", "t2", "incorrect"],
                        ["fam-c", "t3", "incorrect"],
                    ],
                ],
                "expected": [1, 1],
            },
        ],
    },
    "lab-py-eval-audit-retest-2": {
        "title": "独立复测 2 · 双审误报率 (FGR) 与真缺口召回率计算",
        "skill": "AI 评测与防污染审计",
        "skill_id": "eval-evidence",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-eval-audit",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "compute_judge_confusion",
        "prompt": (
            "实现 `compute_judge_confusion(cases)`：\n"
            "`cases` 每项为 `[has_true_gap, predicted_gap, service_ok]`。\n"
            "仅统计 `service_ok == True` 的样本，同时记录 `failed_calls`（service_ok 为 False 的数量）。\n"
            "返回 `[tp, fp, tn, fn, failed_calls]`（tp=真缺口被检出, fp=完整回答遭误报, tn=完整回答被放行, fn=漏报真缺口）。"
        ),
        "starter": "def compute_judge_confusion(cases):\n    return [0, 0, 0, 0, 0]\n",
        "tests": [
            {
                "name": "分离服务失败并准确统计混淆矩阵",
                "input": [[[True, True, True], [False, True, True], [False, False, True], [True, False, True], [True, False, False]]],
                "expected": [1, 1, 1, 1, 1],
            },
        ],
    },
    "lab-py-eval-audit-retest-3": {
        "title": "独立复测 3 · 预算账本预留/结算/释放一致性核对",
        "skill": "AI 评测与防污染审计",
        "skill_id": "eval-evidence",
        "role_ids": ["agent-app-dev"],
        "family_id": "mini-agent-eval-audit",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "advanced",
        "prerequisite": ["llm-structured-output"],
        "grade_version": MINI_AGENT_LAB_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "function": "reconcile_budget_ledger",
        "prompt": (
            "实现 `reconcile_budget_ledger(limit, events)`：\n"
            "`events` 按顺序给出 `[req_id, op, amount]`（op 为 `'reserve'`, `'commit'`, `'release'`）。\n"
            "- `'reserve'`：若 `req_id` 未登记且当前已占用（所有 reserved + committed 之和）加上 amount <= limit，则记为 reserved；否则忽略；\n"
            "- `'commit'`：若 `req_id` 为 reserved，将其更新为 committed 并以新 amount 结算（幂等：已 committed 不重复累加）；\n"
            "- `'release'`：仅当 `req_id` 为 reserved 时释放归零，已 committed 的消耗绝不退款！\n"
            "返回 `[committed_total, reserved_total, remaining]`。"
        ),
        "starter": "def reconcile_budget_ledger(limit, events):\n    return [0, 0, limit]\n",
        "tests": [
            {
                "name": "预留超额拦截、已结算不退款、失败释放额度",
                "input": [
                    20,
                    [["r1", "reserve", 8], ["r1", "commit", 6], ["r1", "release", 0], ["r2", "reserve", 10], ["r2", "release", 0], ["r3", "reserve", 15]],
                ],
                "expected": [6, 0, 14],
            },
        ],
    },
}
