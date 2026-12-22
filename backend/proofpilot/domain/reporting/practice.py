"""复盘里推荐的练习。题库标题是给出题人看的，这里换成学生一眼能懂的说法。"""

PLAIN_NAMES = {
    "lab-py-tool-guard-train": "别让AI被一段文字骗去越权调用工具",
    "lab-py-tool-guard-retest-1": "给工具调用限次数、限权限",
    "lab-py-tool-guard-retest-2": "别让一个用户读到别人的文件",
    "lab-py-tool-guard-retest-3": "危险操作要先有人批准",
    "lab-py-rag-closure-train": "撤回的资料和编出来的引用不能进回答",
    "lab-py-rag-closure-retest-1": "资料改版后，旧引用要作废",
    "lab-py-rag-closure-retest-2": "来源撤回后，用过它的内容一起失效",
    "lab-py-rag-closure-retest-3": "超长编号别在传输时变错",
    "lab-py-eval-audit-train": "算通过率时别把超时和看过答案的算进去",
    "lab-py-eval-audit-retest-1": "数清没看过提示时到底过了几类题",
    "lab-py-eval-audit-retest-2": "判断打分器漏了多少、错报了多少",
    "lab-py-eval-audit-retest-3": "核对模型费用有没有记错账",
    "agent-python-idempotent-deliveries": "同一个请求来两次，只处理一次",
    "agent-python-job-retest-refund": "重复退款和余额不够怎么挡",
    "agent-python-job-retest-version": "消息乱序到达时按版本处理",
    "agent-python-job-retest-lease": "任务超时后该怎么恢复",
}


def plain_name(task_id: str, title: str) -> str:
    return PLAIN_NAMES.get(task_id, title)


def drill_for(skill: str, labs: dict) -> dict | None:
    """与这一问考察方向相同、可以直接上手的练习题。复测题留给独立复测，不当练习发。"""
    for task_id, lab in labs.items():
        if lab.get("skill_id") == skill and lab.get("kind") == "python" and not lab.get("independent_retest"):
            return {"id": task_id, "title": plain_name(task_id, lab["title"])}
    return None


def attach_drills(feedback: dict, labs: dict) -> dict:
    """练习只挂在缺口上：没有对得上的题就不推荐，同一道题只推荐一次。"""
    skills = {row["turn_id"]: row.get("skill") for row in feedback.get("turns", ())}
    points, offered = [], set()
    for point in feedback.get("points", ()):
        if point.get("kind") == "gap":
            drill = drill_for(skills.get(point["turn_id"]), labs)
            if drill and drill["id"] in offered:
                drill = None
            elif drill:
                offered.add(drill["id"])
            point = {**point, "drill": drill}
        points.append(point)
    return {**feedback, "points": points}
