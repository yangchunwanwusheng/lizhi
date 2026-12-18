"""每个面试环节可切入的不同角度。主持人负责覆盖面，模型在可用方向中选题并自由追问。"""

# 具体项目、指标和公司事实只能来自当前场次。这里不预设候选人有线上经验。
TOPICS = {
    "intro": (
        ("division", "这里面，哪一步是你自己做主的？"),
        ("users", "这个项目最早是想帮谁解决什么问题？"),
        ("result", "做完之后，你怎么知道它确实有用？"),
    ),
    "project": (
        ("counterexample", "能找一个最小的输入，让我们看出这两版代码的区别吗？"),
        ("evidence", "只看这段代码，刚才的判断里哪部分还不能确定？"),
        ("reproduce", "要在本地重现这个差异，你会在哪一步停下来观察？"),
        ("contract", "从调用方看，哪一种变化会让旧代码不能照常工作？"),
        ("test", "如果只补一条回归测试，你会断言什么？"),
        ("tradeoff", "假设这次改动必须保留，你会在什么地方加一道保护？"),
        ("review", "如果这是队友发来的代码评审，你会先请他说明什么？"),
        ("maintain", "再改一次的话，哪部分逻辑值得单独拆出来？"),
    ),
    "knowledge": (
        ("concurrency", "两台机器同时处理同一条请求，会出现什么不同？"),
        ("diagnosis", "假设接口突然变慢，只能加一处记录，你会放在哪儿？"),
        ("contract", "上游只收到一半结果，你会怎么约定接口的返回方式？"),
        ("scale", "请求量翻十倍，哪项资源会先不够用？"),
        ("testing", "不依赖外部服务，你会怎么验证这段逻辑？"),
        ("rollout", "新旧版本需要并行一周，哪些约定要先定下来？"),
        ("security", "请求里给的身份和登录身份不同，服务端应该信哪个？"),
        ("oncall", "错误率没变，用户却说失败了，你会先看什么？"),
    ),
    "resume": (
        ("decision", "回到当时做项目的过程。你否掉过什么方案？"),
        ("ownership", "把团队做的部分先放下，你独立交付的东西有哪些？"),
        ("outcome", "如果让我核对这项工作的结果，你能给我看什么？"),
        ("priorities", "假如交付时间少一周，哪项工作你会推迟？"),
        ("learning", "回头看，有没有一个决定你现在会改？"),
        ("handover", "如果明天把你的部分交给新人，最容易踩的坑是什么？"),
        ("feedback", "第一次给别人用的时候，有什么反馈让你印象很深？"),
        ("scope", "在这个项目里，你最想再多承担哪一块？"),
    ),
    "design": (
        ("limit", "如果算力和预算固定，你会优先保证哪一项体验？"),
        ("failure", "现在假设一个外部依赖整整一分钟都没响应，用户应该看到什么？"),
        ("capacity", "不买新机器，怎么估算现有服务能再承受多少流量？"),
        ("migration", "想把现在的方案逐步换掉，第一批流量怎么选？"),
        ("rollback", "新版本出现问题时，哪些改动最难回滚？"),
        ("cost", "现在维护它的只有两个人，你会简化哪一块？"),
        ("validate", "上线前只有一天时间做实验，哪条假设最值得先验证？"),
        ("reconcile", "两处存储里的结果不一致时，怎么决定以哪边为准？"),
        ("customer", "假设你亲自负责这项服务，哪个指标变坏了会让你立即停下来？"),
    ),
    "industry": (
        ("choice", "你用过的工具里，有哪个不适合这个场景？"),
        ("trial", "给你半天时间比较两个方案，你会怎么做小规模验证？"),
        ("migration", "换掉现在的工具，哪些数据或接口最难迁移？"),
        ("operations", "功能都能满足的时候，什么会影响你的选择？"),
        ("dependence", "如果这个工具停止维护，你们还有别的选择吗？"),
    ),
    "match": (
        ("conflict", "说一次和队友意见不同的经历吧，你当时最在意什么？"),
        ("choice", "如果同时拿到两个机会，你最看重哪一点？"),
        ("feedback", "最近一次别人给你提意见，你后来改了什么？"),
        ("learning", "刚接触一个陌生方向时，你通常怎么开始学？"),
        ("expectations", "刚加入团队的头一个月，你最希望得到什么支持？"),
        ("ownership", "遇到不属于自己分工的问题，你会怎么决定要不要接手？"),
        ("workstyle", "什么样的团队合作方式能让你发挥得更好？"),
        ("longterm", "下一份工作里，你最想把哪项能力练到能独当一面？"),
    ),
}


def topic_choices(stage, rows):
    """一次新问题和一次自由追问后再换方向，澄清与停顿不消耗提问机会。"""
    options = TOPICS.get(stage["id"])
    if not options:
        return {}
    if stage["id"] == "project" and (stage.get("probe") or {}).get("mutation_type") in {
        "project_example",
        "source_run",
    }:
        options = [t for t in options if t[0] not in {"counterexample", "tradeoff", "contract"}]
    same = [
        r
        for r in rows
        if r.get("stage_id") == stage["id"] and (r.get("decision") or {}).get("intent") not in {"rephrase", "wait"}
    ]
    if len(same) % 2 == 0:
        return {}
    used = {(r.get("decision") or {}).get("topic") for r in same}
    prior = {r.get("question") for r in same}
    candidates = [t for t in options if t[0] not in used and t[1] not in prior]
    return dict(zip(("topic_a", "topic_b"), candidates[:2], strict=False))
