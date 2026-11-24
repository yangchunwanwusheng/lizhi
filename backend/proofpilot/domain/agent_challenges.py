"""Agent/RAG 四类工程实操题族、判分契约与 D06 候选执行契约（PP-E03）。

本模块在 E07 首批两类题族（工具 schema/权限、检索过滤与引用）基础上，补齐其余两类可运行
Agent 工程题族（幂等恢复、评测指标误用），并建立四类需要 D06 扩展执行器能力的 Python 候选
契约（``CANDIDATE_TASKS``）。

关键边界：
- 可运行题族（``AGENT_E03_TASKS``）全部基于现有 SQLite 只读隔离沙盒可立即执行与判分，不要求
  用户先提交个人仓库，且保留既有 Java 诊断 / SQL / Python 历史题族不变；
- 候选任务（``CANDIDATE_TASKS``）保持 ``status="candidate"`` 且 ``published=False``，绝不注入
  ``challenges.TASKS`` 或 ``challenges.catalog()``；未经 D06 验收不得发布新执行能力；
- 故障推演与先预测再运行（``TRAINING_ENHANCEMENTS``）作为训练期可选增强附着，不替代基础实操。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from proofpilot.domain.agent_content import AGENT_E07_FAMILIES, ROLE_ID

E03_GRADE_VERSION = "proofpilot-agent-e03-v1"
AGENT_E03_FAMILIES = ("agent-idempotency-recovery", "agent-eval-metrics")
AGENT_ALL_ENGINEERING_FAMILIES = (*AGENT_E07_FAMILIES, *AGENT_E03_FAMILIES)

AGENT_ENGINEERING_CATEGORIES: tuple[dict[str, str], ...] = (
    {
        "category": "tool_schema_permissions",
        "title": "工具 Schema 与权限边界",
        "runnable_family_id": "agent-tool-authorization",
        "candidate_task_id": "cand-py-tool-schema-guard",
    },
    {
        "category": "retrieval_filter_citations",
        "title": "检索过滤与引用闭合",
        "runnable_family_id": "agent-rag-evidence",
        "candidate_task_id": "cand-py-rag-citation-closure",
    },
    {
        "category": "idempotency_recovery",
        "title": "幂等执行与故障恢复",
        "runnable_family_id": "agent-idempotency-recovery",
        "candidate_task_id": "cand-py-idempotent-worker-commit",
    },
    {
        "category": "eval_metrics_misuse",
        "title": "评测指标与防失真审计",
        "runnable_family_id": "agent-eval-metrics",
        "candidate_task_id": "cand-py-eval-denominator-audit",
    },
)

# 训练期可选增强（故障推演、先预测再运行）：按 task_id 附着，不改写原题字典、不替代基础实操。
TRAINING_ENHANCEMENTS: dict[str, dict[str, Any]] = {
    "agent-tool-auth-train": {
        "modes": ["predict_before_run", "failure_deduction"],
        "predict_prompt": "在提交前先预测：若服务端直接采信模型传入的 user_id，攻击者构造提示注入后会发生什么状态变更？",
        "failure_drill": "假设工具执行器误把 403 权鉴异常吞掉并返回空对象，下一轮模型循环会产生什么错误假设？",
    },
    "agent-rag-filter-train": {
        "modes": ["predict_before_run", "failure_deduction"],
        "predict_prompt": "运行查询前先预测：若只写 `s.status != 'revoked'` 而不限定 `'active'`，面对 `deleted` 来源会多返回哪一行？",
        "failure_drill": "假设旧索引尚未清理已撤销文档，分析查询边界未复核状态时回答引用会如何失真。",
    },
    "agent-idem-recovery-train": {
        "modes": ["predict_before_run", "failure_deduction"],
        "predict_prompt": "运行前先预测：同一 request_id 在重试中产生两条重复记录时，不按 request_id 去重会让有效作业计数偏高多少？",
        "failure_drill": "假设 worker 在写库后、回报队列 ACK 前崩溃，推演第二次投递若缺少幂等回执会引发哪些重复副作用。",
    },
    "agent-eval-metrics-train": {
        "modes": ["predict_before_run", "failure_deduction"],
        "predict_prompt": "运行前先预测：把 `not_evaluated` 超时样本计入分母，会把该题族通过率拉低到多少？",
        "failure_drill": "假设执行器临时故障导致 50% 样本超时，推演把系统故障当答错计分会怎样误导策略排序。",
    },
}


# 新增两类可运行 Agent 工程实操题族（SQLite 只读隔离沙盒真执行，每族 1 训练 + 5 结构不同独立复测）：
# 3) agent-idempotency-recovery（幂等恢复）
# 4) agent-eval-metrics（评测指标误用）
AGENT_E03_TASKS: dict[str, dict[str, Any]] = {
    "agent-idem-recovery-train": {
        "title": "Agent · 幂等去重统计有效已提交作业",
        "skill": "Agent 幂等与故障恢复",
        "skill_id": "permissions-recovery",
        "role_ids": [ROLE_ID],
        "family_id": "agent-idempotency-recovery",
        "phase": "training",
        "split": "train",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": "proofpilot-agent-idem-train-v2",
        "hint_level": 0,
        "hint_levels": [1],
        "expected_minutes": 8,
        "independent_retest": False,
        "scenario_signature": "idempotent-committed-request-dedup",
        "source_ids": ["authorization"],
        "prompt": (
            "表 job_deliveries(id INTEGER, mission_id INTEGER, request_id TEXT, status TEXT)。"
            "统计每个任务 mission_id 下，状态为 'committed' 的去重请求数（同一 request_id 多次投递只计 1 次），"
            "排除 'cancelled' 与 'failed' 记录；仅输出至少有 1 条有效已提交请求的任务，"
            "按 mission_id 升序。使用 SQLite 兼容 SQL。"
        ),
        "hint": "先过滤 status='committed'，再按 mission_id 分组并用 COUNT(DISTINCT request_id) 去重计数。",
        "explanation": "at-least-once 投递会产生重复记录；只有按 request_id 去重并限定 status='committed' 才能得到真实业务完成数。",
        "starter": ("SELECT mission_id, COUNT(DISTINCT request_id)\nFROM job_deliveries\n-- 补全有效状态过滤、分组与排序\n;"),
        "rubric": [
            "严格过滤 status='committed'，排除 failed/cancelled/pending",
            "按 mission_id 分组并使用 COUNT(DISTINCT request_id) 去重",
            "按 mission_id 升序输出",
        ],
        "acceptable_alternatives": [
            "先用子查询按 (mission_id, request_id) 去重后再分组计数，结果等价",
        ],
        "error_anchors": [
            "使用 COUNT(*) 把重复投递的同一 request_id 计成多次成功",
            "只排除 failed 而放过 cancelled/pending 状态",
        ],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "去重重复投递并排除非 committed 状态",
                "input": (
                    "CREATE TABLE job_deliveries(id INTEGER, mission_id INTEGER, request_id TEXT, status TEXT);"
                    "INSERT INTO job_deliveries VALUES"
                    "(1,20,'r-9','committed'),(2,10,'r-1','committed'),(3,10,'r-1','committed'),"
                    "(4,10,'r-2','cancelled'),(5,10,'r-3','failed'),(6,10,'r-4','committed'),"
                    "(7,20,'r-8','pending'),(8,30,'r-5','failed');"
                ),
                "expected": [[10, 2], [20, 1]],
            },
            {
                "name": "不同任务复用请求号时分别计数",
                "input": (
                    "CREATE TABLE job_deliveries(id INTEGER, mission_id INTEGER, request_id TEXT, status TEXT);"
                    "INSERT INTO job_deliveries VALUES"
                    "(1,30,'same','committed'),(2,40,'same','committed'),(3,40,'same','committed');"
                ),
                "expected": [[30, 1], [40, 1]],
            },
            {
                "name": "全部失败或取消返回空集",
                "input": (
                    "CREATE TABLE job_deliveries(id INTEGER, mission_id INTEGER, request_id TEXT, status TEXT);"
                    "INSERT INTO job_deliveries VALUES(1,10,'r-1','failed'),(2,10,'r-2','cancelled');"
                ),
                "expected": [],
            },
        ],
    },
    "agent-idem-recovery-retest-1": {
        "title": "Agent · 识别租约过期的失联运行作业",
        "skill": "Agent 幂等与故障恢复",
        "skill_id": "permissions-recovery",
        "role_ids": [ROLE_ID],
        "family_id": "agent-idempotency-recovery",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "expired-lease-reconciliation",
        "source_ids": ["authorization"],
        "prompt": (
            "表 agent_runs(id INTEGER, state TEXT, lease_owner TEXT, lease_expires_at INTEGER)。"
            "当前时钟为 1000。找出需要恢复循环收敛的失联作业 id：状态处于 'running' 或 'cancel_requested'，"
            "且 lease_owner 非空并已过期（lease_expires_at <= 1000）；"
            "排除终态（succeeded/failed/cancelled）与未过期租约，按作业 id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "只有处于非终态且持有过期租约的运行才应由 lease reconciliation 接管收敛；未过期或无租约/终态作业不得误杀。",
        "starter": "SELECT ...;",
        "rubric": [
            "限定 state IN ('running', 'cancel_requested')",
            "限定 lease_owner IS NOT NULL 且 lease_expires_at <= 1000",
            "按 id 升序返回",
        ],
        "acceptable_alternatives": ["使用显式 OR 组合两种活跃态再加括号与租约条件相与"],
        "error_anchors": [
            "忘记给 OR 加括号导致终态作业被错误选入",
            "漏掉 cancel_requested 导致取消中失联作业永远卡死",
        ],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "选出运行中与取消中的过期租约作业",
                "input": (
                    "CREATE TABLE agent_runs(id INTEGER, state TEXT, lease_owner TEXT, lease_expires_at INTEGER);"
                    "INSERT INTO agent_runs VALUES"
                    "(5,'cancel_requested','w-2',900),(2,'running','w-1',1000),(3,'running','w-1',1001),"
                    "(4,'succeeded','w-1',500),(1,'running',NULL,800),(6,'pending','w-3',700),"
                    "(7,'cancel_requested','w-2',1200);"
                ),
                "expected": [[2], [5]],
            },
            {
                "name": "全部租约有效返回空",
                "input": (
                    "CREATE TABLE agent_runs(id INTEGER, state TEXT, lease_owner TEXT, lease_expires_at INTEGER);"
                    "INSERT INTO agent_runs VALUES(1,'running','w-1',1200),(2,'failed','w-2',500);"
                ),
                "expected": [],
            },
        ],
    },
    "agent-idem-recovery-retest-2": {
        "title": "Agent · 核对任务预算结算额与悬挂预留数",
        "skill": "Agent 幂等与故障恢复",
        "skill_id": "permissions-recovery",
        "role_ids": [ROLE_ID],
        "family_id": "agent-idempotency-recovery",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "budget-reserve-commit-reconciliation",
        "source_ids": ["authorization", "signals"],
        "prompt": (
            "表 missions(id INTEGER) 与 budget_entries(id INTEGER, mission_id INTEGER, state TEXT, amount INTEGER)。"
            "查询每个任务的 id、已结算总金额（state='committed' 的 amount 之和，无则为 0）与悬挂预留条数（state='reserved' 的条数）；"
            "忽略已释放（state='released'）条目；无任何账本记录的任务必须保留且两项为 0；按任务 id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "LEFT JOIN 保留无账本任务，条件聚合分别计算 committed 总额与 reserved 条数，不把 released 混入占额。",
        "starter": "SELECT ...;",
        "rubric": ["LEFT JOIN 保留零账本任务", "分别统计 committed 金额和与 reserved 条数并忽略 released"],
        "acceptable_alternatives": ["COALESCE(SUM(CASE WHEN ...), 0) 或分别子查询左连接"],
        "error_anchors": ["把 released 金额算进已结算或悬挂预留", "使用 INNER JOIN 丢失零消费任务"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "区分已结算、悬挂预留、已释放与空账本任务",
                "input": (
                    "CREATE TABLE missions(id INTEGER);"
                    "CREATE TABLE budget_entries(id INTEGER, mission_id INTEGER, state TEXT, amount INTEGER);"
                    "INSERT INTO missions VALUES(3),(1),(2);"
                    "INSERT INTO budget_entries VALUES"
                    "(1,1,'committed',8),(2,1,'reserved',3),(3,1,'released',5),"
                    "(4,2,'released',8),(5,3,'committed',3),(6,3,'committed',8);"
                ),
                "expected": [[1, 8, 1], [2, 0, 0], [3, 11, 0]],
            },
            {
                "name": "全为空账本任务",
                "input": (
                    "CREATE TABLE missions(id INTEGER);"
                    "CREATE TABLE budget_entries(id INTEGER, mission_id INTEGER, state TEXT, amount INTEGER);"
                    "INSERT INTO missions VALUES(9);"
                ),
                "expected": [[9, 0, 0]],
            },
        ],
    },
    "agent-idem-recovery-retest-3": {
        "title": "Agent · 拦截材料版本过时的在途写回作业",
        "skill": "Agent 幂等与故障恢复",
        "skill_id": "permissions-recovery",
        "role_ids": [ROLE_ID],
        "family_id": "agent-idempotency-recovery",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "stale-material-revision-writeback-guard",
        "source_ids": ["authorization"],
        "prompt": (
            "表 missions(id INTEGER, material_revision INTEGER) 与 "
            "action_jobs(id INTEGER, mission_id INTEGER, material_revision INTEGER, status TEXT)。"
            "找出所有仍在途（status='running'）但携带的材料版本号已落后于任务当前版本"
            "（action_jobs.material_revision != missions.material_revision）的作业 id 与 mission_id，"
            "按作业 id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "材料变更或删除会推进任务 material_revision；写回前必须比对作业快照版本与当前版本，阻断过时结果复活已删材料。",
        "starter": "SELECT ...;",
        "rubric": ["连接 missions 比较 material_revision 不等", "限定 status='running' 且按作业 id 升序"],
        "acceptable_alternatives": ["使用 j.material_revision <> m.material_revision 过滤在途作业"],
        "error_anchors": ["漏掉 status='running' 把历史已完成作业误报为需拦截", "未连接 missions 比较版本号"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "仅检出版本落后的在途作业",
                "input": (
                    "CREATE TABLE missions(id INTEGER, material_revision INTEGER);"
                    "CREATE TABLE action_jobs(id INTEGER, mission_id INTEGER, material_revision INTEGER, status TEXT);"
                    "INSERT INTO missions VALUES(2,5),(1,3);"
                    "INSERT INTO action_jobs VALUES"
                    "(14,2,4,'running'),(11,1,2,'running'),(12,1,3,'running'),(13,1,1,'succeeded'),"
                    "(15,2,5,'running'),(16,2,1,'cancelled');"
                ),
                "expected": [[11, 1], [14, 2]],
            },
            {
                "name": "版本全部一致返回空",
                "input": (
                    "CREATE TABLE missions(id INTEGER, material_revision INTEGER);"
                    "CREATE TABLE action_jobs(id INTEGER, mission_id INTEGER, material_revision INTEGER, status TEXT);"
                    "INSERT INTO missions VALUES(1,2);"
                    "INSERT INTO action_jobs VALUES(20,1,2,'running');"
                ),
                "expected": [],
            },
        ],
    },
    "agent-idem-recovery-retest-4": {
        "title": "Agent · 筛出可安全清理的过期去重回执",
        "skill": "Agent 幂等与故障恢复",
        "skill_id": "permissions-recovery",
        "role_ids": [ROLE_ID],
        "family_id": "agent-idempotency-recovery",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "safe-dedup-retention-cleanup",
        "source_ids": ["authorization"],
        "prompt": (
            "表 receipts(id INTEGER, job_id INTEGER, created_at INTEGER) 与 jobs(id INTEGER, state TEXT)。"
            "当前时钟为 5000，上游最大重试窗口为 600（仅清理 created_at < 5000 - 600 即严格小于 4400 的记录）。"
            "查询同时满足以下两条件、可安全删除的回执 id：超出重试窗口（created_at < 4400），且关联作业已达终态"
            "（state IN ('succeeded', 'failed', 'cancelled')）；按回执 id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "在重试窗口内或作业尚未终态时清理回执都会重新打开重复执行窗口；两条件必须同时满足。",
        "starter": "SELECT ...;",
        "rubric": ["严格检查 created_at < 4400", "关联 jobs 且限定终态集合", "按回执 id 升序"],
        "acceptable_alternatives": ["用 state NOT IN ('pending', 'running', 'cancel_requested') 在给定状态集合中等价"],
        "error_anchors": ["用 <= 4400 误删边界时刻回执", "不检查作业状态把仍在运行的长任务回执删掉"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "保护重试窗口内与运行中作业的回执",
                "input": (
                    "CREATE TABLE jobs(id INTEGER, state TEXT);"
                    "CREATE TABLE receipts(id INTEGER, job_id INTEGER, created_at INTEGER);"
                    "INSERT INTO jobs VALUES(1,'succeeded'),(2,'running'),(3,'failed'),(4,'cancelled'),(5,'cancel_requested');"
                    "INSERT INTO receipts VALUES"
                    "(15,4,3000),(11,1,4399),(12,1,4400),(13,2,1000),(14,3,4100),(16,5,1000);"
                ),
                "expected": [[11], [14], [15]],
            },
            {
                "name": "全部仍在重试窗口内返回空",
                "input": (
                    "CREATE TABLE jobs(id INTEGER, state TEXT);"
                    "CREATE TABLE receipts(id INTEGER, job_id INTEGER, created_at INTEGER);"
                    "INSERT INTO jobs VALUES(1,'succeeded');"
                    "INSERT INTO receipts VALUES(21,1,4500);"
                ),
                "expected": [],
            },
        ],
    },
    "agent-idem-recovery-retest-5": {
        "title": "Agent · 检出同幂等键不同载荷指纹的冲突请求",
        "skill": "Agent 幂等与故障恢复",
        "skill_id": "permissions-recovery",
        "role_ids": [ROLE_ID],
        "family_id": "agent-idempotency-recovery",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "request-fingerprint-conflict-detection",
        "source_ids": ["authorization", "fastapi-models"],
        "prompt": (
            "表 command_attempts(id INTEGER, mission_id INTEGER, request_id TEXT, fingerprint TEXT)。"
            "正常幂等重试会携带相同的 (mission_id, request_id, fingerprint)；若同一任务下同一 request_id "
            "出现超过 1 种不同 fingerprint，则属于必须拒绝的载荷冲突。"
            "查询所有发生冲突的 mission_id 与 request_id，按 mission_id 升序、request_id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "按 (mission_id, request_id) 分组并用 HAVING COUNT(DISTINCT fingerprint) > 1 才能区分合法重放与载荷篡改冲突。",
        "starter": "SELECT ...;",
        "rubric": ["按 (mission_id, request_id) 分组", "用 HAVING COUNT(DISTINCT fingerprint) > 1 检出冲突", "按双键升序"],
        "acceptable_alternatives": ["使用自连接比较同 (mission_id, request_id) 下 fingerprint 不等并去重"],
        "error_anchors": ["用 HAVING COUNT(*) > 1 把合法幂等重放误判成冲突", "漏掉 mission_id 分组把跨任务同名 key 误判冲突"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "区分合法重放、跨任务同键与真正指纹冲突",
                "input": (
                    "CREATE TABLE command_attempts(id INTEGER, mission_id INTEGER, request_id TEXT, fingerprint TEXT);"
                    "INSERT INTO command_attempts VALUES"
                    "(1,2,'req-b','fp-1'),(2,2,'req-b','fp-2'),(3,1,'req-a','fp-9'),(4,1,'req-a','fp-9'),"
                    "(5,1,'req-d','fp-m'),(6,1,'req-d','fp-n'),(7,1,'req-c','fp-x'),(8,1,'req-c','fp-y'),"
                    "(9,3,'req-a','fp-other');"
                ),
                "expected": [[1, "req-c"], [1, "req-d"], [2, "req-b"]],
            },
            {
                "name": "仅有合法重放时返回空",
                "input": (
                    "CREATE TABLE command_attempts(id INTEGER, mission_id INTEGER, request_id TEXT, fingerprint TEXT);"
                    "INSERT INTO command_attempts VALUES(1,1,'req-1','fp-1'),(2,1,'req-1','fp-1');"
                ),
                "expected": [],
            },
        ],
    },
    # Category 4: agent-eval-metrics（评测指标误用）
    "agent-eval-metrics-train": {
        "title": "评测 · 排除系统故障后的有效测量统计",
        "skill": "Agent 评测与指标审计",
        "skill_id": "agent-evaluation",
        "role_ids": [ROLE_ID],
        "family_id": "agent-eval-metrics",
        "phase": "training",
        "split": "train",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [1],
        "expected_minutes": 8,
        "independent_retest": False,
        "scenario_signature": "exclude-system-error-from-denominator",
        "source_ids": ["evals"],
        "prompt": (
            "表 families(id INTEGER, code TEXT) 与 attempts(id INTEGER, family_id INTEGER, status TEXT)。"
            "status 取值为 'correct'、'incorrect'、'not_evaluated'（超时/沙盒故障）。"
            "查询每个题族的 code、有效测量总数（仅计 'correct' 与 'incorrect'）与通过数（'correct'），"
            "无有效测量的题族必须保留并计为 0；按题族 code 升序。使用 SQLite 兼容 SQL。"
        ),
        "hint": "用 LEFT JOIN 在 ON 条件里限定 status IN ('correct','incorrect')，避免把 not_evaluated 计入有效分母。",
        "explanation": "执行超时或系统故障没有产生能力测量，不能并入能力分母，也不能因过滤右表而丢失零有效观测的题族。",
        "starter": (
            "SELECT f.code, COUNT(a.id), COALESCE(SUM(CASE WHEN a.status = 'correct' THEN 1 ELSE 0 END), 0)\n"
            "FROM families f\n"
            "-- 补全 LEFT JOIN 条件、分组与排序\n;"
        ),
        "rubric": [
            "仅把 correct 与 incorrect 计入有效分母，排除 not_evaluated",
            "使用 LEFT JOIN 保留无有效作答的题族并计 0",
            "按 f.code 升序输出",
        ],
        "acceptable_alternatives": [
            "LEFT JOIN 后全部通过条件 SUM(CASE WHEN ...) 分别统计有效总数与通过数",
        ],
        "error_anchors": [
            "把 not_evaluated 计入分母拉低能力通过率",
            "在 WHERE 中过滤 a.status 导致零有效测量题族消失",
        ],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "排除 not_evaluated 并保留零有效题族",
                "input": (
                    "CREATE TABLE families(id INTEGER, code TEXT);"
                    "CREATE TABLE attempts(id INTEGER, family_id INTEGER, status TEXT);"
                    "INSERT INTO families VALUES(3,'rag'),(4,'tool'),(1,'eval'),(2,'idem');"
                    "INSERT INTO attempts VALUES"
                    "(1,1,'correct'),(2,1,'not_evaluated'),(3,1,'incorrect'),"
                    "(4,2,'not_evaluated'),(5,3,'correct'),(6,3,'correct');"
                ),
                "expected": [["eval", 2, 1], ["idem", 0, 0], ["rag", 2, 2], ["tool", 0, 0]],
            },
            {
                "name": "全系统故障时全部题族计零",
                "input": (
                    "CREATE TABLE families(id INTEGER, code TEXT);"
                    "CREATE TABLE attempts(id INTEGER, family_id INTEGER, status TEXT);"
                    "INSERT INTO families VALUES(1,'tool');"
                    "INSERT INTO attempts VALUES(9,1,'not_evaluated');"
                ),
                "expected": [["tool", 0, 0]],
            },
        ],
    },
    "agent-eval-metrics-retest-1": {
        "title": "评测 · 筛选可采信的干净独立复测观测",
        "skill": "Agent 评测与指标审计",
        "skill_id": "agent-evaluation",
        "role_ids": [ROLE_ID],
        "family_id": "agent-eval-metrics",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "admissible-clean-retest-filter",
        "source_ids": ["evals"],
        "prompt": (
            "表 obs(id INTEGER, split TEXT, independent_retest INTEGER, hint_level INTEGER, assisted INTEGER, "
            "prior_same_task INTEGER, status TEXT)。"
            "筛选出同时满足全部证据资格条件的记录 id：split='retest'、independent_retest=1、"
            "hint_level=0、assisted=0、prior_same_task=0 且 status IN ('correct', 'incorrect')；"
            "按 id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "独立复测资格由声明与无污染事实共同决定：缺声明、用过提示、有协助、同题重做或未评价任一项成立都必须排除。",
        "starter": "SELECT ...;",
        "rubric": ["同时强制全部 6 项独立证据门槛", "按 id 升序返回"],
        "acceptable_alternatives": ["显式列举全部条件并按 id 升序输出"],
        "error_anchors": ["漏检 hint_level=0 或 prior_same_task=0 放过污染观测", "放过 not_evaluated 记录"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "逐项拦截六类阻塞事实",
                "input": (
                    "CREATE TABLE obs(id INTEGER, split TEXT, independent_retest INTEGER, hint_level INTEGER, "
                    "assisted INTEGER, prior_same_task INTEGER, status TEXT);"
                    "INSERT INTO obs VALUES"
                    "(8,'retest',1,0,0,0,'correct'),(1,'train',1,0,0,0,'correct'),(2,'retest',0,0,0,0,'correct'),"
                    "(3,'retest',1,1,0,0,'correct'),(4,'retest',1,0,1,0,'correct'),(5,'retest',1,0,0,1,'correct'),"
                    "(6,'retest',1,0,0,0,'not_evaluated'),(7,'retest',1,0,0,0,'incorrect');"
                ),
                "expected": [[7], [8]],
            },
            {
                "name": "无干净记录返回空",
                "input": (
                    "CREATE TABLE obs(id INTEGER, split TEXT, independent_retest INTEGER, hint_level INTEGER, "
                    "assisted INTEGER, prior_same_task INTEGER, status TEXT);"
                    "INSERT INTO obs VALUES(1,'retest',1,1,0,0,'correct');"
                ),
                "expected": [],
            },
        ],
    },
    "agent-eval-metrics-retest-2": {
        "title": "评测 · 检出开发集与独立保留集的跨集项目泄漏",
        "skill": "Agent 评测与指标审计",
        "skill_id": "agent-evaluation",
        "role_ids": [ROLE_ID],
        "family_id": "agent-eval-metrics",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "dev-holdout-project-leakage-audit",
        "source_ids": ["evals"],
        "prompt": (
            "表 dev_cases(case_id TEXT, project_id TEXT) 与 holdout_cases(case_id TEXT, project_id TEXT)。"
            "开发集与独立保留集必须按 project_id 严格不相交。查询同时出现在两张表中的去重 project_id，"
            "按 project_id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "项目是评测独立单位；同一项目同时落在 dev 与 holdout 会造成数据泄漏，必须按 project_id 求交集拦截。",
        "starter": "SELECT ...;",
        "rubric": ["求 dev_cases 与 holdout_cases 的 project_id 去重交集", "按 project_id 升序"],
        "acceptable_alternatives": ["使用 INTERSECT 或 SELECT DISTINCT d.project_id FROM dev_cases d JOIN holdout_cases h ..."],
        "error_anchors": ["未去重导致同一泄漏项目重复输出多行", "按 case_id 连接而非按 project_id 检测同项目泄漏"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "识别共享项目并去重排序",
                "input": (
                    "CREATE TABLE dev_cases(case_id TEXT, project_id TEXT);"
                    "CREATE TABLE holdout_cases(case_id TEXT, project_id TEXT);"
                    "INSERT INTO dev_cases VALUES('d1','proj-b'),('d2','proj-a'),('d3','proj-b'),('d4','proj-c');"
                    "INSERT INTO holdout_cases VALUES('h1','proj-b'),('h2','proj-d'),('h3','proj-a'),('h4','proj-b');"
                ),
                "expected": [["proj-a"], ["proj-b"]],
            },
            {
                "name": "完全不相交返回空",
                "input": (
                    "CREATE TABLE dev_cases(case_id TEXT, project_id TEXT);"
                    "CREATE TABLE holdout_cases(case_id TEXT, project_id TEXT);"
                    "INSERT INTO dev_cases VALUES('d1','proj-1');"
                    "INSERT INTO holdout_cases VALUES('h1','proj-2');"
                ),
                "expected": [],
            },
        ],
    },
    "agent-eval-metrics-retest-3": {
        "title": "评测 · 分别统计引用有效、语义支持与弃答三类指标",
        "skill": "Agent 评测与指标审计",
        "skill_id": "agent-evaluation",
        "role_ids": [ROLE_ID],
        "family_id": "agent-eval-metrics",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "separate-citation-support-abstention-metrics",
        "source_ids": ["evals", "retrieval"],
        "prompt": (
            "表 eval_runs(id INTEGER, model TEXT, citation_valid INTEGER, semantic_supported INTEGER, abstained INTEGER)。"
            "按 model 分组，分别统计：总样本数、引用有效数（citation_valid=1）、"
            "非弃答中的语义支持数（abstained=0 且 semantic_supported=1）以及弃答数（abstained=1）；"
            "按 model 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "引用定位有效、语义支持与证据不足弃答是三个独立指标，必须分开汇报，不能把弃答和语义支持混在同一列。",
        "starter": "SELECT ...;",
        "rubric": ["按 model 分组输出 4 列指标", "语义支持严格要求 abstained=0 AND semantic_supported=1", "按 model 升序"],
        "acceptable_alternatives": ["使用条件 SUM(CASE WHEN ...) 分别聚合四列"],
        "error_anchors": ["忽略 abstained=0 导致异常标注的弃答样本混入语义支持数", "只输出单一总分"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "分模型拆分三类评测指标",
                "input": (
                    "CREATE TABLE eval_runs(id INTEGER, model TEXT, citation_valid INTEGER, semantic_supported INTEGER, abstained INTEGER);"
                    "INSERT INTO eval_runs VALUES"
                    "(1,'m-b',1,1,0),(2,'m-b',1,0,1),(3,'m-a',1,1,0),(4,'m-a',1,0,0),(5,'m-a',0,1,1);"
                ),
                "expected": [["m-a", 3, 2, 1, 1], ["m-b", 2, 2, 1, 1]],
            },
            {
                "name": "全弃答样本支持数为零",
                "input": (
                    "CREATE TABLE eval_runs(id INTEGER, model TEXT, citation_valid INTEGER, semantic_supported INTEGER, abstained INTEGER);"
                    "INSERT INTO eval_runs VALUES(1,'m-c',0,0,1);"
                ),
                "expected": [["m-c", 1, 0, 0, 1]],
            },
        ],
    },
    "agent-eval-metrics-retest-4": {
        "title": "评测 · 防止樱桃采摘：按全量冻结样例汇总模型结果",
        "skill": "Agent 评测与指标审计",
        "skill_id": "agent-evaluation",
        "role_ids": [ROLE_ID],
        "family_id": "agent-eval-metrics",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "frozen-full-cohort-no-cherry-pick",
        "source_ids": ["evals"],
        "prompt": (
            "表 cases(id INTEGER, frozen INTEGER, featured INTEGER) 与 "
            "results(id INTEGER, case_id INTEGER, model_version TEXT, passed INTEGER)。"
            "严禁只统计 featured=1 的精选演示子集，也不能混入 frozen=0 的未冻结草稿。"
            "查询每个 model_version 在全部 frozen=1 样例上的评测总数与通过数（passed=1），"
            "按 model_version 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "正式比较必须在全部冻结样例（frozen=1，含 featured=0 与失败样本）上进行，排除草稿且严禁只汇报精选子集。",
        "starter": "SELECT ...;",
        "rubric": ["连接 cases 严格限定 frozen=1 且不过滤 featured", "按 model_version 升序统计总数与通过数"],
        "acceptable_alternatives": ["在 WHERE 中限定 c.frozen=1 后按 r.model_version 分组聚合"],
        "error_anchors": ["加上 c.featured=1 只汇报精选案例导致虚高通过率", "忘记过滤 c.frozen=1 混入未冻结草稿"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "包含非精选冻结失败样本并排除草稿",
                "input": (
                    "CREATE TABLE cases(id INTEGER, frozen INTEGER, featured INTEGER);"
                    "CREATE TABLE results(id INTEGER, case_id INTEGER, model_version TEXT, passed INTEGER);"
                    "INSERT INTO cases VALUES(1,1,1),(2,1,0),(3,1,0),(4,0,1);"
                    "INSERT INTO results VALUES"
                    "(1,1,'v2',1),(2,2,'v2',0),(3,3,'v2',1),(4,4,'v2',1),"
                    "(5,1,'v1',1),(6,2,'v1',0),(7,3,'v1',0);"
                ),
                "expected": [["v1", 3, 1], ["v2", 3, 2]],
            },
            {
                "name": "仅有未冻结草稿返回空",
                "input": (
                    "CREATE TABLE cases(id INTEGER, frozen INTEGER, featured INTEGER);"
                    "CREATE TABLE results(id INTEGER, case_id INTEGER, model_version TEXT, passed INTEGER);"
                    "INSERT INTO cases VALUES(1,0,1);"
                    "INSERT INTO results VALUES(1,1,'v1',1);"
                ),
                "expected": [],
            },
        ],
    },
    "agent-eval-metrics-retest-5": {
        "title": "评测 · 拦截自评循环与未校准自动判分批次",
        "skill": "Agent 评测与指标审计",
        "skill_id": "agent-evaluation",
        "role_ids": [ROLE_ID],
        "family_id": "agent-eval-metrics",
        "phase": "retest",
        "split": "retest",
        "kind": "sql",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": E03_GRADE_VERSION,
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 8,
        "independent_retest": True,
        "scenario_signature": "block-self-judging-uncalibrated-runs",
        "source_ids": ["evals"],
        "prompt": (
            "表 eval_batches(id INTEGER, generator_model TEXT, judge_model TEXT, calibrated_by_human INTEGER)。"
            "隐藏判分不得由同一模型生成并自报通过，且自动判分必须经过人工校准。"
            "找出所有不合规、不得发布效果结论的批次 id（满足 generator_model = judge_model 或 calibrated_by_human = 0），"
            "按批次 id 升序。使用 SQLite 兼容 SQL。"
        ),
        "explanation": "同模型自评与未经人工校准的自动判分都会引入系统性偏差，必须阻断其进入正式效果结论。",
        "starter": "SELECT ...;",
        "rubric": ["拦截 generator_model = judge_model 与 calibrated_by_human = 0 任一违规条件", "按 id 升序"],
        "acceptable_alternatives": ["使用 NOT (generator_model != judge_model AND calibrated_by_human = 1)"],
        "error_anchors": ["用 AND 代替 OR，导致同模型自评但标了校准或异模型未校准的批次漏检"],
        "external_prior_exposure_policy": "self_reported_or_unknown",
        "tests": [
            {
                "name": "分别拦截同模型自评与未校准批次",
                "input": (
                    "CREATE TABLE eval_batches(id INTEGER, generator_model TEXT, judge_model TEXT, calibrated_by_human INTEGER);"
                    "INSERT INTO eval_batches VALUES"
                    "(4,'m-a','m-b',1),(3,'m-b','m-b',0),(1,'m-a','m-a',1),(2,'m-a','m-b',0);"
                ),
                "expected": [[1], [2], [3]],
            },
            {
                "name": "全部合规返回空",
                "input": (
                    "CREATE TABLE eval_batches(id INTEGER, generator_model TEXT, judge_model TEXT, calibrated_by_human INTEGER);"
                    "INSERT INTO eval_batches VALUES(10,'m-a','m-b',1);"
                ),
                "expected": [],
            },
        ],
    },
}


# 候选 Python Agent 工程实操契约（需要 D06 升级隔离执行器能力，当前保持 candidate 且未发布）。
# 严禁将本字典合并进 challenges.TASKS 或 challenges.catalog()；未经 D06 验收不开放执行。
CANDIDATE_TASKS: dict[str, dict[str, Any]] = {
    "cand-py-tool-schema-guard": {
        "category": "tool_schema_permissions",
        "title": "Candidate · Python 工具参数白名单与租户隔离校验",
        "skill": "Agent 工具调用与权限",
        "skill_id": "tool-calling",
        "role_ids": [ROLE_ID],
        "family_id": "agent-tool-authorization",
        "phase": "training",
        "split": "train",
        "kind": "python_agent",
        "status": "candidate",
        "published": False,
        "requires_runner_capability": "d06_python_agent_sandbox",
        "difficulty": "intermediate",
        "grade_version": E03_GRADE_VERSION,
        "expected_minutes": 10,
        "independent_retest": False,
        "enhancement_modes": ["predict_before_run", "failure_deduction"],
        "source_ids": ["function-calling", "authorization"],
        "function": "authorize_tool_call",
        "prompt": (
            "实现 authorize_tool_call(call, allowed_tools, actor_tenant)：校验工具名必须在 allowed_tools 内、"
            "移除模型注入的 tenant_id 并强制使用服务端 actor_tenant；非法工具名或缺失必填 doc_id 返回 None。"
        ),
        "starter": "def authorize_tool_call(call, allowed_tools, actor_tenant):\n    pass\n",
        "rubric": ["校验工具白名单", "忽略模型自报 tenant_id 改由 actor_tenant 注入", "缺 doc_id fail-closed 返回 None"],
        "acceptable_alternatives": ["返回新建 dict 而非原地修改输入 call，防止共享对象污染"],
        "error_anchors": ["信任 call['tenant_id'] 覆盖 actor_tenant", "未校验工具名是否在白名单"],
        "tests": [
            {
                "name": "合法调用强制注入服务端租户",
                "input": [{"tool": "read_doc", "doc_id": "d1", "tenant_id": "evil"}, ["read_doc"], "tenant-a"],
                "expected": {"tool": "read_doc", "doc_id": "d1", "tenant_id": "tenant-a"},
            },
            {
                "name": "不同工具与无 tenant_id 键的合法调用",
                "input": [{"tool": "search_kb", "doc_id": "d2"}, ["read_doc", "search_kb"], "tenant-b"],
                "expected": {"tool": "search_kb", "doc_id": "d2", "tenant_id": "tenant-b"},
            },
            {
                "name": "未注册工具拒绝",
                "input": [{"tool": "drop_db", "doc_id": "d1"}, ["read_doc"], "tenant-a"],
                "expected": None,
            },
            {
                "name": "空 doc_id 拒绝",
                "input": [{"tool": "read_doc", "doc_id": ""}, ["read_doc"], "tenant-a"],
                "expected": None,
            },
            {
                "name": "缺失 doc_id 键拒绝",
                "input": [{"tool": "read_doc"}, ["read_doc"], "tenant-a"],
                "expected": None,
            },
        ],
    },
    "cand-py-rag-citation-closure": {
        "category": "retrieval_filter_citations",
        "title": "Candidate · Python RAG 引用闭合裁决器",
        "skill": "Agent RAG 检索与引用",
        "skill_id": "retrieval",
        "role_ids": [ROLE_ID],
        "family_id": "agent-rag-evidence",
        "phase": "training",
        "split": "train",
        "kind": "python_agent",
        "status": "candidate",
        "published": False,
        "requires_runner_capability": "d06_python_agent_sandbox",
        "difficulty": "intermediate",
        "grade_version": E03_GRADE_VERSION,
        "expected_minutes": 10,
        "independent_retest": False,
        "enhancement_modes": ["predict_before_run", "failure_deduction"],
        "source_ids": ["retrieval", "structured"],
        "function": "verify_citations",
        "prompt": (
            "实现 verify_citations(cited_ids, read_ids, authorized_ids)：仅当 cited_ids 非空且全部属于 "
            "read_ids ∩ authorized_ids 时返回 True，否则返回 False。"
        ),
        "starter": "def verify_citations(cited_ids, read_ids, authorized_ids):\n    pass\n",
        "rubric": ["空引用列表返回 False", "强制 cited ⊆ read_ids ∩ authorized_ids"],
        "acceptable_alternatives": ["使用集合运算 bool(cited) and set(cited) <= (set(read_ids) & set(authorized_ids))"],
        "error_anchors": ["只查 authorized 不查实际 read_ids", "空 cited_ids 误判 True"],
        "tests": [
            {"name": "合法引用闭合", "input": [["e1"], ["e1", "e2"], ["e1", "e2"]], "expected": True},
            {"name": "混合有效与未读引用拒绝", "input": [["e1", "e2"], ["e1"], ["e1", "e2"]], "expected": False},
            {"name": "未读取但授权的引用拒绝", "input": [["e2"], ["e1"], ["e1", "e2"]], "expected": False},
            {"name": "已读但越权的引用拒绝", "input": [["e1"], ["e1"], ["e2"]], "expected": False},
            {"name": "空引用拒绝", "input": [[], ["e1"], ["e1"]], "expected": False},
        ],
    },
    "cand-py-idempotent-worker-commit": {
        "category": "idempotency_recovery",
        "title": "Candidate · Python 幂等回执与指纹冲突裁决",
        "skill": "Agent 幂等与故障恢复",
        "skill_id": "permissions-recovery",
        "role_ids": [ROLE_ID],
        "family_id": "agent-idempotency-recovery",
        "phase": "training",
        "split": "train",
        "kind": "python_agent",
        "status": "candidate",
        "published": False,
        "requires_runner_capability": "d06_python_agent_sandbox",
        "difficulty": "intermediate",
        "grade_version": E03_GRADE_VERSION,
        "expected_minutes": 10,
        "independent_retest": False,
        "enhancement_modes": ["predict_before_run", "failure_deduction"],
        "source_ids": ["authorization"],
        "function": "resolve_idempotency",
        "prompt": (
            "实现 resolve_idempotency(existing, request_id, fingerprint)："
            "若 request_id 不在 existing 中返回 'accept'；指纹相同返回 'replay'；指纹不同返回 'conflict'。"
        ),
        "starter": "def resolve_idempotency(existing, request_id, fingerprint):\n    pass\n",
        "rubric": ["区分新请求 accept、同指纹重放 replay、异指纹 conflict 三态"],
        "acceptable_alternatives": ["先取 prior = existing.get(request_id) 再分三分支返回"],
        "error_anchors": ["把异指纹冲突静默当成 replay 放行"],
        "tests": [
            {"name": "首次请求放行", "input": [{}, "r1", "fp1"], "expected": "accept"},
            {"name": "非空历史中的新请求放行", "input": [{"r0": "fp1"}, "r1", "fp1"], "expected": "accept"},
            {"name": "同指纹安全重放", "input": [{"r1": "fp1"}, "r1", "fp1"], "expected": "replay"},
            {"name": "异指纹返回冲突", "input": [{"r1": "fp1"}, "r1", "fp2"], "expected": "conflict"},
        ],
    },
    "cand-py-eval-denominator-audit": {
        "category": "eval_metrics_misuse",
        "title": "Candidate · Python 评测分母排除系统故障",
        "skill": "Agent 评测与指标审计",
        "skill_id": "agent-evaluation",
        "role_ids": [ROLE_ID],
        "family_id": "agent-eval-metrics",
        "phase": "training",
        "split": "train",
        "kind": "python_agent",
        "status": "candidate",
        "published": False,
        "requires_runner_capability": "d06_python_agent_sandbox",
        "difficulty": "intermediate",
        "grade_version": E03_GRADE_VERSION,
        "expected_minutes": 10,
        "independent_retest": False,
        "enhancement_modes": ["predict_before_run", "failure_deduction"],
        "source_ids": ["evals"],
        "function": "measured_summary",
        "prompt": (
            "实现 measured_summary(outcomes)：输入为状态字符串列表（'correct'/'incorrect'/'not_evaluated' 等），"
            "返回 {'measured': 有效测量数, 'correct': 通过数, 'excluded': 非有效数}。"
        ),
        "starter": "def measured_summary(outcomes):\n    pass\n",
        "rubric": ["只把 correct 与 incorrect 计入 measured", "其余一律计入 excluded"],
        "acceptable_alternatives": ["逐项遍历按 {'correct','incorrect'} 分流计数"],
        "error_anchors": ["把 not_evaluated 或未知状态并入 measured 分母"],
        "tests": [
            {
                "name": "分离有效测量与系统故障",
                "input": [["correct", "incorrect", "not_evaluated", "timeout"]],
                "expected": {"measured": 2, "correct": 1, "excluded": 2},
            },
            {
                "name": "全故障样本有效数为零",
                "input": [["not_evaluated"]],
                "expected": {"measured": 0, "correct": 0, "excluded": 1},
            },
        ],
    },
}


def candidate_contracts_summary() -> list[dict[str, Any]]:
    """白名单返回待 D06 验收的候选执行契约摘要；不暴露隐藏测试、rubric 或错误锚点。"""
    public_fields = (
        "category",
        "title",
        "skill",
        "skill_id",
        "family_id",
        "split",
        "kind",
        "status",
        "published",
        "requires_runner_capability",
        "difficulty",
        "grade_version",
        "expected_minutes",
        "enhancement_modes",
    )
    return [{"id": task_id, **{field: deepcopy(task[field]) for field in public_fields}} for task_id, task in CANDIDATE_TASKS.items()]


def training_enhancement_for(task_id: str) -> dict[str, Any] | None:
    """按 task_id 返回训练题的可选增强（先预测再运行 / 故障推演）；复测题与未配置项返回 None。"""
    enhancement = TRAINING_ENHANCEMENTS.get(task_id)
    return deepcopy(enhancement) if enhancement is not None else None
