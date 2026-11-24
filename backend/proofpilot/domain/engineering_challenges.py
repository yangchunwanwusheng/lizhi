"""作业处理器的独立复测：顺序模拟不同恢复决策，不模拟数据库并发。"""

from copy import deepcopy

FAMILY = "agent-python-job-processing"

_RETESTS = {
    "refund": {
        "title": "Python · 退款请求去重与余额约束",
        "function": "apply_refunds",
        "prompt": (
            "实现 apply_refunds(balance, requests)：按顺序处理[请求ID, 金额]，金额均"
            "为正整数。余额足够且该请求ID此前未成功时扣减余额，返回'accepted'；余额不足返回'rejected'"
            "且不记录成功；已成功的请求ID返回'replay'且不扣减，即使金额不同。返回[最终余额, 逐条结果]。这是内"
            "存顺序模拟，不证明真实支付或事务。"
        ),
        "tests": [
            {"name": "空请求", "input": [10, []], "expected": [10, []]},
            {
                "name": "重放不能重复退款",
                "input": [10, [["a", 4], ["a", 9], ["b", 6]]],
                "expected": [0, ["accepted", "replay", "accepted"]],
            },
            {"name": "拒绝不登记成功", "input": [5, [["a", 7], ["a", 3], ["a", 2]]], "expected": [2, ["rejected", "accepted", "replay"]]},
            {"name": "余额不足不透支", "input": [5, [["a", 5], ["b", 1]]], "expected": [0, ["accepted", "rejected"]]},
        ],
    },
    "version": {
        "title": "Python · 版本顺序应用作业事件",
        "function": "apply_versions",
        "prompt": (
            "实现 apply_versions(version, events)：按顺序处理[事件ID, 版本]。未成功应"
            "用过的事件恰好是当前版本加1时应用并记录ID，否则返回'gap'且不记录ID；已应用ID返回'duplicat"
            "e'且不改变版本。返回[最终版本, 逐条结果]。这是内存顺序模拟，不保证并发写入。"
        ),
        "tests": [
            {"name": "空事件", "input": [2, []], "expected": [2, []]},
            {"name": "跳号后可补投", "input": [0, [["b", 2], ["a", 1], ["b", 2]]], "expected": [2, ["gap", "applied", "applied"]]},
            {
                "name": "已应用事件不能再次推进",
                "input": [4, [["a", 5], ["a", 6], ["b", 6]]],
                "expected": [6, ["applied", "duplicate", "applied"]],
            },
            {"name": "旧版本不能回退", "input": [3, [["a", 2], ["b", 4]]], "expected": [4, ["gap", "applied"]]},
        ],
    },
    "lease": {
        "title": "Python · 区分超时作业恢复动作",
        "function": "recovery_actions",
        "prompt": (
            "实现 recovery_actions(now, jobs)：jobs按顺序给出[id, 状态, 租约到期时间"
            "]，到期时间为整数或None。仅running和cancel_requested且到期时间非None且小于等于"
            "now需要处理；前者返回[id, 'retry']，后者返回[id, 'finish_cancel']。其他记"
            "录不输出，保留输入顺序。该题只模拟决策，不执行租约领取。"
        ),
        "tests": [
            {"name": "空作业", "input": [10, []], "expected": []},
            {
                "name": "过期边界和取消态",
                "input": [10, [["a", "running", 10], ["b", "cancel_requested", 9], ["c", "running", 11]]],
                "expected": [["a", "retry"], ["b", "finish_cancel"]],
            },
            {
                "name": "缺租约和终态不处理",
                "input": [10, [["a", "running", None], ["b", "done", 1], ["c", "cancel_requested", 10]]],
                "expected": [["c", "finish_cancel"]],
            },
            {"name": "保留原顺序", "input": [10, [["z", "running", 1], ["a", "running", 2]]], "expected": [["z", "retry"], ["a", "retry"]]},
        ],
    },
    "outbox": {
        "title": "Python · 对账待投递事件",
        "function": "pending_events",
        "prompt": (
            "实现 pending_events(events, receipts)：events是按创建顺序排列的[任务I"
            "D, 事件ID]，receipts是已确认的同结构记录。返回尚未确认的事件列表；同一组合键在events中出现"
            "多次只输出首次，跨任务相同事件ID互不影响。该题只做内存对账，不投递消息。"
        ),
        "tests": [
            {"name": "空事件", "input": [[], [[1, "x"]]], "expected": []},
            {"name": "去重和跨任务", "input": [[[1, "x"], [2, "x"], [1, "x"], [2, "y"]], [[1, "x"]]], "expected": [[2, "x"], [2, "y"]]},
            {"name": "确认顺序无关", "input": [[[1, "a"], [1, "b"], [1, "c"]], [[1, "c"], [1, "a"]]], "expected": [[1, "b"]]},
            {"name": "无回执保留首次顺序", "input": [[[2, "z"], [1, "a"], [2, "z"]], []], "expected": [[2, "z"], [1, "a"]]},
        ],
    },
    "retry": {
        "title": "Python · 按预算与到期时间安排重试",
        "function": "retry_candidates",
        "prompt": (
            "实现 retry_candidates(now, jobs)：jobs按顺序给出[id, 状态, 已尝试次数,"
            " 最大次数, 下次允许时间]。仅failed、已尝试次数严格小于最大次数、下次允许时间小于等于now的作业可重"
            "试。返回符合条件的ID列表，保持输入顺序。只模拟筛选，不启动作业。"
        ),
        "tests": [
            {"name": "空作业", "input": [10, []], "expected": []},
            {
                "name": "次数和时间边界",
                "input": [10, [["a", "failed", 2, 3, 10], ["b", "failed", 3, 3, 1], ["c", "failed", 1, 3, 11]]],
                "expected": ["a"],
            },
            {
                "name": "只重试失败作业",
                "input": [10, [["a", "done", 0, 3, 1], ["b", "running", 0, 3, 1], ["c", "failed", 0, 1, 1]]],
                "expected": ["c"],
            },
            {"name": "保留原顺序", "input": [10, [["z", "failed", 1, 2, 3], ["a", "failed", 0, 2, 9]]], "expected": ["z", "a"]},
        ],
    },
}

ENGINEERING_RETESTS = {}
for suffix, spec in _RETESTS.items():
    function = spec["function"]
    parameters = {
        "refund": "balance, requests",
        "version": "version, events",
        "lease": "now, jobs",
        "outbox": "events, receipts",
        "retry": "now, jobs",
    }[suffix]
    ENGINEERING_RETESTS[f"agent-python-job-retest-{suffix}"] = {
        **deepcopy(spec),
        "skill": "Python 作业处理与恢复",
        "skill_id": "permissions-recovery",
        "role_ids": ["agent-app-dev"],
        "family_id": FAMILY,
        "introduced_revision": "2026-11-24.1",
        "phase": "retest",
        "split": "retest",
        "kind": "python",
        "difficulty": "intermediate",
        "prerequisite": [],
        "grade_version": "proofpilot-agent-python-job-retest-v1",
        "hint_level": 0,
        "hint_levels": [],
        "expected_minutes": 10,
        "independent_retest": True,
        "starter": f"def {function}({parameters}):\n    pass\n",
        "explanation": "以服务端用例检查题面描述的顺序处理结果；不代表真实并发或持久化保证。",
        "external_prior_exposure_policy": "self_reported_or_unknown",
    }
