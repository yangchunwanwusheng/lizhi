"""每个面试环节可切入的不同角度。主持人负责覆盖面，模型在可用方向中选题并自由追问。"""

from dataclasses import dataclass

# 岗位说明里提到这些词，对应的方向往前放。只排先后，不能由岗位词推断本人能力、职责或发言意图。
HINTS = {
    "sample": ("评测", "评估", "标注", "样本", "指标", "实验", "统计", "数据分析"),
    "attribution": ("模型", "微调", "训练", "算法", "评测", "智能体", "检索"),
    "grounding": ("检索", "知识库", "问答", "幻觉", "RAG"),
    "concurrency": ("并发", "互斥", "事务"),
    "contract": ("超时", "幂等", "工具调用", "接口"),
    "diagnosis": ("监控", "排障", "定位"),
    "testing": ("验证", "评测", "测试", "检索"),
    "scale": ("高并发", "扩容", "吞吐", "性能"),
    "security": ("权限", "安全", "认证"),
    "failure": ("恢复", "可靠", "降级", "容错"),
    "capacity": ("容量", "并发", "性能"),
    "validate": ("评估", "验证", "评测"),
    "rollback": ("回滚", "灰度"),
    "cost": ("成本", "预算"),
    "ownership": ("协作", "分工"),
    "outcome": ("落地", "效果", "验收"),
}

# 具体项目、指标和公司事实只能来自当前场次。这里不预设候选人有线上经验。
TOPICS = {
    "intro": (
        ("division", "本人能独立决定的范围", "刚才讲的这些里，哪一件是你自己做主的？"),
        ("users", "服务对象和原始需求", "挑一个你投入最多的项目，它是帮谁解决什么问题的？"),
        ("result", "结果如何得到验证", "这些事里，有没有哪一件做完后真的有人用起来？是哪一件？"),
    ),
    "project": (
        ("counterexample", "区分两个版本的最小输入", "能找一个最小的输入，让我们看出这两版代码的区别吗？"),
        ("evidence", "代码不能证明的结论", "只看这段代码，刚才的判断里哪部分还不能确定？"),
        ("reproduce", "本地复现与观察位置", "要在本地重现这个差异，你会在哪一步停下来观察？"),
        ("contract", "变更对调用契约的影响", "从调用方看，哪一种变化会让旧代码不能照常工作？"),
        ("test", "回归测试及断言", "如果只补一条回归测试，你会断言什么？"),
        ("tradeoff", "保留变更所需的保护措施", "假设这次改动必须保留，你会在什么地方加一道保护？"),
        ("review", "代码评审需要澄清的前提", "如果这是队友发来的代码评审，你会先请他说明什么？"),
        ("maintain", "影响维护的逻辑边界", "再改一次的话，哪部分逻辑值得单独拆出来？"),
    ),
    "knowledge": (
        ("diagnosis", "定位异常的观察点", "假设接口突然变慢，只能加一处记录，你会放在哪儿？"),
        ("contract", "部分成功时的接口契约", "假如结果只出来一半就断了，接口该怎么告诉调用方？"),
        ("concurrency", "并发下的行为差异", "假如同一条请求被两台机器各处理了一遍，会出什么乱子？"),
        ("scale", "规模增长时的瓶颈", "请求量翻十倍，哪项资源会先不够用？"),
        ("testing", "隔离依赖的验证方法", "假如外部服务都连不上，你怎么测自己写的那部分？"),
        ("rollout", "多版本共存约束", "假如新旧版本要并行一周，哪些约定要先定下来？"),
        ("security", "身份校验的信任边界", "请求里给的身份和登录身份不同，服务端应该信哪个？"),
        ("oncall", "用户体验与监控信号的偏差", "假如错误率没变，用户却说失败了，你会先看什么？"),
        ("sample", "样本不多时结论靠不靠得住", "假设两版结果只差两个点，样本也就几十条，你敢说哪版更好吗？"),
        ("attribution", "模型答错时怎么找到是哪一环的问题", "假如模型答错了一批题，你怎么分清是数据的问题，还是模型的问题？"),
        ("grounding", "怎么发现回答没有依据", "假如模型答得很顺，材料里却没有这句话，你怎么发现它？"),
    ),
    "resume": (
        ("decision", "当时的备选方案与取舍依据", "回到当时做项目的过程，有没有想过别的做法？"),
        ("ownership", "个人交付与协作边界", "把团队做的部分先放下，你独立交付的东西有哪些？"),
        ("outcome", "能核对结果的实际依据", "如果让我核对这项工作的结果，你能给我看什么？"),
        ("priorities", "交付约束变化时的优先级", "假如交付时间少一周，哪项工作你会推迟？"),
        ("learning", "回看当时的选择", "回头看，有没有一个决定你现在会改？"),
        ("handover", "交接中需要说明的风险", "如果明天把你的部分交给新人，最容易踩的坑是什么？"),
        ("feedback", "用户反馈如何影响工作", "做完以后有别人用过吗？如果有，对方说了什么？"),
        ("scope", "希望承担的职责", "在这个项目里，你最想再多承担哪一块？"),
    ),
    "design": (
        ("limit", "本人方案受限时优先保留的能力", "假设机器和预算都不能再加。回答质量、速度、能同时服务多少人，只能先保一样，你保哪个？"),
        ("failure", "本人负责的环节失败时的影响", "现在假设一个外部依赖整整一分钟都没响应，用户应该看到什么？"),
        ("capacity", "如何判断自己这一步能处理多大规模", "不买新机器，怎么估算现有服务能再承受多少流量？"),
        ("migration", "如何小范围试用替代方案", "假如要把现在的方案逐步换掉，第一批流量怎么选？"),
        ("rollback", "变更可逆性", "假如新版本出了问题，哪些改动最难回滚？"),
        ("cost", "维护成本与可简化范围", "假如维护它的只有两个人，你会简化哪一块？"),
        ("validate", "优先验证的不确定性", "假如上线前只有一天时间做实验，哪条假设最值得先验证？"),
        ("reconcile", "数据不一致时的可信来源", "假如两处存储里的结果不一致，怎么决定以哪边为准？"),
        ("customer", "决定暂停发布的信号", "假设你亲自负责这项服务，哪个指标变坏了会让你立即停下来？"),
    ),
    "industry": (
        ("choice", "工具与场景的适配性", "你用过的工具里，有哪个不适合这个场景？"),
        ("trial", "小规模对照的验证办法", "给你半天时间比较两个方案，你会怎么做小规模验证？"),
        ("migration", "迁移代价与兼容性", "假如要换掉现在的工具，哪些数据或接口最难迁移？"),
        ("operations", "功能以外的取舍因素", "功能都能满足的时候，什么会影响你的选择？"),
        ("dependence", "长期依赖与退出方案", "如果这个工具停止维护，你们还有别的选择吗？"),
    ),
    "match": (
        ("conflict", "团队分歧中的个人考虑", "和队友有没有过意见不同的时候？有的话，你当时最在意什么？"),
        ("choice", "职业选择的优先级", "如果同时拿到两个机会，你最看重哪一点？"),
        ("feedback", "如何回应他人的反馈", "有没有人对你的做法提过意见？有的话，你后来改了什么？"),
        ("learning", "学习陌生领域的习惯", "刚接触一个陌生方向时，你通常怎么开始学？"),
        ("expectations", "加入团队时的支持需求", "刚加入团队的头一个月，你最希望得到什么支持？"),
        ("ownership", "分工之外的协作边界", "遇到不属于自己分工的问题，你会怎么决定要不要接手？"),
        ("workstyle", "合适的合作方式", "什么样的团队合作方式能让你发挥得更好？"),
        ("longterm", "希望长期发展的能力", "下一份工作里，你最想把哪项能力练到能独当一面？"),
    ),
}

# 英文场换方向时的题面，键与上面的方向一致。
ENGLISH = {
    "intro": {
        "division": "Of everything you just mentioned, which piece was yours to decide?",
        "users": "Pick the project you spent the most time on. Whose problem was it solving?",
        "result": "Did people actually end up using any of those? Which one?",
    },
    "knowledge": {
        "concurrency": "If two machines each handle the same request once, what could go wrong?",
        "diagnosis": "An API suddenly gets slow and you can add only one log line. Where would you put it?",
        "scale": "If traffic grew ten times, which resource would run out first?",
        "testing": "Suppose every external service is down. How would you test the part you wrote?",
        "sample": "Two versions differ by two points on a few dozen samples. Would you say one is better?",
        "attribution": "Suppose the model got a batch of questions wrong. How do you tell a data problem from a model problem?",
    },
    "resume": {
        "decision": "Think back to when you were building it. Did you consider any other way to do it?",
        "ownership": "Leaving the team's work aside, what did you deliver on your own?",
        "outcome": "If I wanted to check the result of that work, what could you show me?",
        "learning": "Looking back, is there a decision you would change now?",
    },
    "design": {
        "limit": "Say you can't add machines or budget. Quality, speed, or how many people you can serve: which one would you protect first?",
        "failure": "Say an external dependency doesn't respond for a full minute. What should the user see?",
        "rollback": "If the new version goes wrong, which change is the hardest to roll back?",
        "validate": "With one day to experiment before launch, which assumption would you test first?",
    },
    "industry": {
        "choice": "Of the tools you've used, which one would be a poor fit here?",
        "trial": "With half a day to compare two options, how would you run a small check?",
        "dependence": "If that tool stopped being maintained, what else could you use?",
    },
    "match": {
        "conflict": "Have you ever disagreed with a teammate? If so, what mattered most to you?",
        "choice": "If you had two offers at once, what would matter most to you?",
        "feedback": "Has anyone given you feedback on how you work? If so, what did you change afterwards?",
        "learning": "When you start on something unfamiliar, how do you usually learn it?",
    },
}


@dataclass(frozen=True)
class Inquiry:
    """本条线索上已经发出的追问。每条决定对应下一句，转向本身不属于新线索的原答。"""

    anchor: str | None
    probes: tuple[str, ...]
    after_pivot: bool
    refocused: bool = False

    def routes(self, stage, lens=None):
        """已连问两次事实就换验证方式，已试过的反例不连续追加。始终允许收住当前线索。"""
        routes = {}
        last = self.probes[-1] if self.probes else None
        if self.probes[-2:] != ("observe", "observe"):
            routes["observe"] = "有实际观察，沿结果追查尚不确定的那一处；没有具体事实，才请他举一个本人做过的例子。"
        if (
            stage["id"] in {"resume", "design", "industry"}
            and lens not in {"verification", "failure", "transfer"}
            and (not last or self.probes[-2:] == ("observe", "observe"))
        ):
            routes["tradeoff"] = "本人明确做了一个选择却没说为什么。问他当时的考虑，不要替他编新代价或选项。"
        if last == "counterexample":
            routes["restore"] = "原条件被调换、避开或仍能触发同一缺口。固定原条件，追问缺的那一步。"
            routes["repair"] = "他刚发现原办法处理不了这个情形。请他现场补上这处缺口，不假装已经解决过。"
        elif last not in {"repair", "restore"} and not self.after_pivot:
            routes["counterexample"] = (
                "用代码允许的一个具体输入检验刚才的推断，只问一个可观察结果。"
                if stage["id"] == "project"
                else "有明确的规则或承诺，试一下它没覆盖的边界。只改变一个关键条件，明说是假设。"
            )
        # 原版、改版和本人本地实验不是同一个执行条件。题面没有给口述绑定版本，
        # 因而不开放两句互斥的判断，先请本人指出实际操作顺序。
        if stage["id"] == "project" and "observe" in routes:
            routes["observe"] = "回到题面里的那一版，选一处操作确认实际顺序，或问某步失败时能观察到什么。"
        if stage["id"] != "project" and self.anchor and last != "reconcile":
            routes["reconcile"] = "仅限同一事项的前后说法仍有冲突。请他澄清一个条件，引用起点h1和reply。"
        routes["pivot"] = "已说清或不宜再问，转到另一项工作或独立的岗位情境。拒谈时离开整个相关话题。"
        return routes


def active_inquiry(stage, rows):
    """从实际已发出的动作追溯本段，重述和等待不占追问次数。"""
    probes = []
    anchor = None
    after_pivot = False
    refocused = False
    for row in reversed(rows):
        if row.get("stage_id") != stage["id"]:
            break
        decision = row.get("decision") or {}
        if decision.get("intent") == "rephrase" or row.get("control") and decision.get("intent") != "pivot":
            continue  # 中间答过疑、给过提示，仍在同一条线索上
        if decision.get("intent") != "ask" or decision.get("wording") != "generated":
            break
        probe = decision.get("probe")
        if probe == "new_evidence":
            # 新证据本身成为新起点，早先的问题不再充当核对新线索的默认前提。
            anchor = row["turn_id"]
            probes.append(probe)
            break
        if probe not in {"observe", "tradeoff", "counterexample", "repair", "restore", "reconcile"}:
            # 刚请对方换到另一件事时，先听他实际怎么做，避免用相似的假设绕回旧问题。
            after_pivot = not probes and probe == "pivot"
            break
        if not probes:
            refocused = decision.get("refocused") is True
        probes.append(probe)
        anchor = row["turn_id"]
    return Inquiry(anchor, tuple(reversed(probes)), after_pivot, refocused)


def ranked(stage_id, profile, known=None):
    """岗位说明里提到的方向排前面，没提到的保持原来的先后，最后按本人的喜好调。"""
    focus, jd = profile.get("goal") or "", profile.get("jd") or ""

    def priority(entry):
        return sum(3 * (word in focus) + (word in jd) for word in HINTS.get(entry[0], ()))

    return preferred(sorted(TOPICS.get(stage_id, ()), key=priority, reverse=True), known)


def preferred(options, known):
    """本人想多聊的方向排到前面，想少聊的放到最后。只调先后，不增减方向。"""
    if known is None:
        return list(options)
    wanted, less = (_directions(known.value(name)) for name in ("focus", "avoid"))
    return sorted(options, key=lambda item: (item[0] in less, item[0] not in wanted))


def _directions(value):
    return {value} if isinstance(value, str) else set(value or ())


def stages_about(directions, planned):
    """这些方向落在哪些环节里。环节编号本身也认。"""
    wanted = _directions(directions)
    return {key for key in planned if key in wanted or any(topic in wanted for topic, *_ in TOPICS.get(key, ()))}


def topic_choices(stage, rows, *, offline=False, known=None):
    """普通问答始终可换方向。线上只给范围，明确离线时才取本地题面。"""
    options = ranked(stage["id"], stage.get("profile") or {}, known)
    original_only = stage["id"] == "project" and (stage.get("probe") or {}).get("mutation_type") in {
        "project_example",
        "source_run",
    }
    used = _used_topics(stage, rows)
    choices = []
    for topic, scope, prompt in options:
        if topic in used:
            continue
        if original_only and topic in {"counterexample", "tradeoff", "contract"}:
            continue
        if offline and (stage.get("opening") == prompt or any(row.get("question") == prompt for row in rows)):
            continue
        choices.append((topic, prompt if offline else scope))
        if len(choices) == 2:
            break
    return dict(zip(("topic_a", "topic_b"), choices, strict=False))


def covered_topics(stage, rows):
    """只报告已实际选择的方向，不从自然语言猜测覆盖情况。"""
    used = _used_topics(stage, rows)
    return [scope for topic, scope, _ in TOPICS.get(stage["id"], ()) if topic in used]


def _used_topics(stage, rows):
    """按同一环节实际问出的方向去重：等待与澄清不占用，显式换方向已问出新题，同样占用。"""
    return {
        (row.get("decision") or {}).get("topic")
        for row in rows
        if row.get("stage_id") == stage["id"] and (row.get("decision") or {}).get("intent") in {"ask", "pivot"}
    }
