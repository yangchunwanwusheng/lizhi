"""实战工作台题库及面向候选人的题面。"""

from proofpilot.domain.challenges import TASKS
from proofpilot.domain.mini_agent_labs import MINI_AGENT_LABS

TICKET_TASK = "wb-ticket-retry-idempotency"
TICKET_REPRACTICE = "wb-ticket-retry-timeout-retest"

_TICKET_METADATA = {
    "kind": "python",
    "family_id": "workbench-ticket-retry",
    "skill": "故障恢复与幂等交付",
    "skill_id": "permissions-recovery",
    "split": "train",
    "difficulty": "intermediate",
    "expected_minutes": 8,
    "independent_retest": False,
}

TICKET_TASKS = {
    TICKET_TASK: {
        **_TICKET_METADATA,
        "title": "工单已创建，响应却超时",
        "function": "submit_ticket_with_retry",
        "starter": """def submit_ticket_with_retry(requests, gateway_outcomes):
    return []
""",
        "prompt": (
            "逐条处理 requests，每项是 [幂等键, 内容]，按顺序返回状态列表。"
            "gateway_outcomes 按幂等键提供调用结果列表。created 表示创建成功，"
            "committed_timeout 表示已落库但未收到响应。两者都返回 created，并记住该键与内容。"
            "not_received 表示未到达服务，最多尝试两次，结果用完或都未到达时返回 failed。"
            "已创建的键再次出现时，相同内容返回 reused，内容不同返回 conflict，两种情况都不应再调用。"
        ),
        "tests": [
            {
                "name": "落库后超时，重复请求与异载荷",
                "public": True,
                "input": [[["ops", "慢查询"], ["ops", "慢查询"], ["ops", "重启"]], {"ops": ["committed_timeout"]}],
                "expected": ["created", "reused", "conflict"],
            },
            {
                "name": "请求未到达后重试成功",
                "public": True,
                "input": [[["a", "磁盘告警"]], {"a": ["not_received", "created"]}],
                "expected": ["created"],
            },
            {
                "name": "达到重试上限",
                "input": [[["a", "A"], ["b", "B"]], {"a": ["not_received", "not_received", "created"], "b": []}],
                "expected": ["failed", "failed"],
            },
            {
                "name": "不同键与交错请求",
                "input": [[["a", "A"], ["b", "A"], ["a", "A"]], {"a": ["created"], "b": ["created"]}],
                "expected": ["created", "created", "reused"],
            },
        ],
        "demo_source": """def submit_ticket_with_retry(requests, gateway_outcomes):
    created = {}
    offsets = {}
    statuses = []
    for key, content in requests:
        if key in created:
            statuses.append("reused" if created[key] == content else "conflict")
            continue
        outcomes = gateway_outcomes.get(key, [])
        status = "failed"
        for _ in range(2):
            index = offsets.get(key, 0)
            if index >= len(outcomes):
                break
            offsets[key] = index + 1
            if outcomes[index] in ("created", "committed_timeout"):
                created[key] = content
                status = "created"
                break
        statuses.append(status)
    return statuses
""",
    },
    TICKET_REPRACTICE: {
        **_TICKET_METADATA,
        "title": "工单超时后的对账与补偿",
        "function": "reconcile_timeout_tickets",
        "starter": """def reconcile_timeout_tickets(pending_calls, ledger_records):
    return []
""",
        "prompt": (
            "超时后先按幂等键查账。pending_calls 每项是 [幂等键, 内容, 已尝试次数]，"
            "ledger_records 将已落库的幂等键映射到内容。按输入顺序返回结果。"
            "账中同键同内容返回 confirmed，异内容返回 conflict。"
            "查不到记录时，已尝试少于两次返回 retry，否则返回 manual。"
            "同一批里同键同内容最多发出一条 retry，重复项返回 deferred；同键异内容返回 conflict。"
        ),
        "tests": [
            {
                "name": "先查账，再决定补偿",
                "public": True,
                "input": [[["a", "告警", 2], ["b", "慢查询", 1], ["c", "超额", 2]], {"a": "告警"}],
                "expected": ["confirmed", "retry", "manual"],
            },
            {
                "name": "同批合并重试并拦截异载荷",
                "input": [[["a", "A", 1], ["a", "A", 1], ["a", "B", 0], ["b", "C", 0]], {"b": "B"}],
                "expected": ["retry", "deferred", "conflict", "conflict"],
            },
            {
                "name": "空批次",
                "input": [[], {"a": "A"}],
                "expected": [],
            },
        ],
        "demo_source": """def reconcile_timeout_tickets(pending_calls, ledger_records):
    seen = {}
    retried = set()
    statuses = []
    for key, content, attempts in pending_calls:
        if key in ledger_records:
            statuses.append("confirmed" if ledger_records[key] == content else "conflict")
        elif key in seen and seen[key] != content:
            statuses.append("conflict")
        else:
            seen[key] = content
            if key in retried:
                statuses.append("deferred")
            elif attempts < 2:
                retried.add(key)
                statuses.append("retry")
            else:
                statuses.append("manual")
    return statuses
""",
    },
}

# 开工前已登记的题仍用原题面及判分。当前题要求返回模拟网关的调用序列。
TICKET_TRACE_REVISION = "gateway-trace"
LEGACY_TICKET_TASK = TICKET_TASKS[TICKET_TASK]
TICKET_TASKS[TICKET_TASK] = {
    **LEGACY_TICKET_TASK,
    "revision": TICKET_TRACE_REVISION,
    "starter": LEGACY_TICKET_TASK["starter"].replace("return []", "return [[], []]"),
    "prompt": LEGACY_TICKET_TASK["prompt"].replace("按顺序返回状态列表。", "按顺序生成状态列表。")
    + (
        "返回 [状态列表, 模拟调用键列表]。每消费一项网关结果，按发生顺序在调用键列表追加这次调用的键。"
        "序列已用完时无需发起调用。"
    ),
    "tests": [
        {**case, "expected": [case["expected"], calls]}
        for case, calls in zip(LEGACY_TICKET_TASK["tests"], [["ops"], ["a", "a"], ["a", "a"], ["a", "b"]], strict=True)
    ]
    + [
        {
            "name": "同键重复出现时网关仍有剩余结果",
            "input": [[["a", "A"], ["a", "A"], ["a", "B"]], {"a": ["committed_timeout", "created", "created"]}],
            "expected": [["created", "reused", "conflict"], ["a"]],
        },
    ],
    "demo_source": LEGACY_TICKET_TASK["demo_source"]
    .replace("    statuses = []", "    statuses = []\n    gateway_calls = []")
    .replace(
        "            offsets[key] = index + 1",
        "            offsets[key] = index + 1\n            gateway_calls.append(key)",
    )
    .replace("    return statuses", "    return [statuses, gateway_calls]"),
}

CATALOG = {**TICKET_TASKS, **TASKS, **MINI_AGENT_LABS}


def public_case_indices(task: dict) -> set[int]:
    """采用明确公开的样例，普通 Python 练习至少公开第一例。"""
    tests = task["tests"]
    public = {i for i, case in enumerate(tests) if case.get("public")}
    if not public and tests and task["kind"] == "python" and not task["independent_retest"]:
        return {0}
    return public


# 新增的教学样例只用于调试。正式隐藏用例和历史提交的总数不变。
PRACTICE_EXAMPLES = {
    "agent-python-idempotent-deliveries": [
        {"name":"同一任务重放", "input":[[[8,"r7","item-a"],[8,"r7","item-a"]]],
         "expected":[["accept","replay"],[[8,"r7","item-a"]]]},
        {"name":"跨任务复用请求号", "input":[[[3,"r2","a"],[4,"r2","b"]]],
         "expected":[["accept","accept"],[[3,"r2","a"],[4,"r2","b"]]]},
        {"name":"新内容不能覆盖首次写入", "input":[[[3,"x","a"],[3,"x","b"],[3,"x","a"]]],
         "expected":[["accept","conflict","replay"],[[3,"x","a"]]]},
    ],
    "python-boundary":[{"name":"没有正数时的最大值","input":[[-11,-3,-7]],"expected":-3}],
    "lab-py-tool-guard-train":[{"name":"工具必须在当前会话获准",
       "input":["candidate",["read_project"],[["c8","submit","candidate",{}]]],
       "expected":[["c8","denied","tool_not_allowed"]]}],
    "lab-py-rag-closure-train":[{"name":"没有实际读取的文档", "input":["u2",[["x","u2","active"]],[],["x"]],
                                "expected":[["x"],[]]}],
    "lab-py-eval-audit-train":[{"name":"执行超时不纳入复测成绩", "input":[[["case7","retest","timeout",False,False]]],
                                 "expected":{"clean_passed":0,"clean_total":0,"infra_failed":1,"contaminated":0}}],
}


def public_task(task_id: str, task: dict) -> dict:
    """只发布题面、起始代码及公开样例。"""
    public = public_case_indices(task)
    return {
        "id": task_id,
        **{
            key: task[key]
            for key in ("title", "prompt", "starter", "function", "expected_minutes", "independent_retest")
        },
        "offline_demo_available": "demo_source" in task,
        "practice_examples": PRACTICE_EXAMPLES.get(task_id, []),
        "examples": [
            {"name": case["name"], "input": case["input"], "expected": case["expected"]}
            for i, case in enumerate(task["tests"])
            if i in public
        ],
    }
