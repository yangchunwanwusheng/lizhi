"""从岗位原句和用户指定重点选择考察方向。只影响议程，不作为个人能力或项目事实。"""
from __future__ import annotations

import re

from proofpilot.domain import turn_rules
from proofpilot.domain.interview_modules import english_name

# 能力、检索用词、可观察信号、假设题。没有匹配时保持通用岗位情境。
OBJECTIVES = (
    ("rag", "检索评测", ("检索评测", "召回", "RAG", "向量检索", "重排", "索引"),
     "把召回、排序和引用错误分开", "正确依据没有出现在最终回答里，你先查哪一步？"),
    ("tools-mcp", "工具可靠性", ("工具可靠性", "工具调用", "工具编排", "MCP", "外部工具"),
     "区分请求已发出和结果已确认", "工具调用超时后，怎样确认任务有没有实际执行？"),
    ("permissions-recovery", "故障恢复", ("故障恢复", "幂等", "租约", "对账", "重试", "断点恢复"),
     "能说明中断后如何找回未完成的步骤", "重启后只剩一条待确认记录，你怎样判断能不能继续执行？"),
    ("permissions-recovery", "权限隔离", ("权限", "访问控制", "用户隔离", "多租户", "撤权"),
     "能核实操作者与资源的实际授权", "权限刚撤回，仍在执行的请求该怎样处理？"),
    ("state-memory-context", "上下文与记忆", ("记忆", "上下文", "会话状态", "状态同步"),
     "能说明旧信息什么时候应该失效", "历史记录和用户刚才的更正冲突时，下一步该使用哪些内容？"),
    ("eval-evidence", "结果核验", ("验收", "评测", "结果校验", "执行结果验证", "质量评估"),
     "给出能独立核对的结果和反例", "一个任务显示成功，怎样判断产物真的符合要求？"),
    ("llm-structured-output", "模型输出约束", ("结构化输出", "JSON Schema", "函数调用", "参数校验"),
     "能分别验证格式与业务约束", "模型输出格式正确但参数无效，你会在哪个环节拦下？"),
    ("cost-observability", "时延与可观测性", ("时延", "成本", "可观测性", "监控", "性能优化"),
     "用可回读的分段耗时定位瓶颈", "平均响应很快，少数用户却一直在等，你先看什么记录？"),
    ("programming-api", "接口与并发", ("接口设计", "并发", "分布式", "一致性", "队列"),
     "说明相同输入的并发结果与保证边界", "同一条消息同时到达两个实例，哪些结果可能不同？"),
)
ENGLISH = {
    "检索评测": "The right source never made it into the final answer. Which step would you check first?",
    "工具可靠性": "A tool call timed out. How would you tell whether the task actually ran?",
    "故障恢复": "After a restart, all you have is one record still waiting for confirmation. How do you decide whether to continue?",
    "权限隔离": "A permission was just revoked while a request is still running. What should happen to that request?",
    "上下文与记忆": "The history says one thing and the user has just corrected it. Which one should the next step use?",
    "结果核验": "A task reports success. How do you check that the output really meets the requirement?",
    "模型输出约束": "The model's output has the right format but an invalid parameter. Where would you catch it?",
    "时延与可观测性": "Average latency looks fine, but a few users keep waiting. Which record would you look at first?",
    "接口与并发": "The same message reaches two instances at the same time. What could turn out differently?",
}


def plan_objectives(profile, material, minutes):
    """按用户选择、岗位名称、硬性要求和原文相关度排序，保留准确来源。"""
    role, jd = profile.get("role", ""), profile.get("jd", "")
    priority = ((material.get("dossier") or {}).get("priority") or material.get("preview_priority") or "").strip()
    clauses = list(dict.fromkeys(t.strip() for t in re.split(r"[。；！？\n]", jd) if t.strip()))
    picks = [line.strip() for line in priority.split("\n") if line.strip()]
    used_picks: set[str] = set()
    ranked = []
    for skill, label, terms, signal, prompt in OBJECTIVES:
        def weight(text, terms=terms):
            return sum(len(word) for word in terms if word.casefold() in text.casefold())

        matches = [text for text in clauses if weight(text)]
        clause = max(matches, key=lambda t: (bool(re.search(r"必须|重点|核心|要求|熟悉|需要", t)), weight(t)), default="")
        pick = max((line for line in picks if line not in used_picks and weight(line)), key=weight, default="")
        if pick:
            used_picks.add(pick)
            origin, quote, score = "priority", pick, 1000 - 30 * picks.index(pick)
        elif weight(role):
            origin, quote, score = "role", role, 500
        elif clause:
            mandatory = bool(re.search(r"必须|重点|核心|要求|熟悉|需要", clause))
            origin, quote, score = "jd", clause, 100 if mandatory else 10
        else:
            continue
        if len(quote) > 180:
            hit = min(quote.casefold().index(w.casefold()) for w in terms if w.casefold() in quote.casefold())
            quote = quote[max(0, hit-60):hit+100]
        ranked.append((score + (0 if origin == "priority" else weight(quote)), {
            "skill": skill, "label": label, "signal": signal, "prompt": prompt, "source": origin,
            "quote": quote, "start": jd.find(quote) if origin == "jd" else None,
        }))
    limit = 1 if minutes <= 3 else 2 if minutes <= 15 else 5
    return [item for _, item in sorted(ranked, key=lambda pair: -pair[0])[:limit]]


def _skills(text):
    folded = text.casefold()
    return {label for _, label, terms, _, _ in OBJECTIVES if any(term.casefold() in folded for term in terms)}


# 写了这些，就是动手做出来的东西，能聊方案。
_BUILT = re.compile(r"接口|数据库|后端|前端|代码|算法|模型|缓存|并发|部署|架构|脚本|框架|检索|训练|[A-Za-z]{3,}")


def spread(projects, profile, reading=None):
    """没点名时，项目经历和系统设计各聊哪个项目。返回环节对应的项目位置。

    和岗位最对口的先聊。源码推演正在读的那个（reading）让出项目经历；还没聊到的技术项目放进系统设计，尽量每个都聊到。
    """
    told = [i for i, p in enumerate(projects) if (p.get("contribution") or "").strip()]
    if not told:
        return {}
    brief = f"{profile.get('role') or ''}\n{profile.get('jd') or ''}"
    wanted, words = _skills(brief), turn_rules.names(brief)

    def own(index):
        return "\n".join(projects[index].get(key) or "" for key in ("name", "contribution", "stack", "result"))

    def fit(index):
        return 3 * len(wanted & _skills(own(index))) + min(6, len(words & turn_rules.names(own(index))))

    ranked = sorted(told, key=lambda i: -fit(i))  # 一样对口时保持本人写的顺序
    fresh = [i for i in ranked if i != reading]
    resume = (fresh or ranked)[0]
    left = [i for i in fresh if i != resume and _BUILT.search(own(i))]
    return {"resume": resume, "design": left[0] if left else ranked[0]}


def bind(stages, objectives, *, preserve_opening=False, english=False):
    """把优先方向分配到合适的环节，保留手选题面和原题加练。"""
    if not objectives:
        return
    # 本人点了多项时逐个环节分开安排；否则沿用固定位置。
    spread = sum(item["source"] == "priority" for item in objectives) > 1
    placed = 0
    for stage in stages:
        key = stage["id"]
        if key not in {"resume", "knowledge", "design", "industry"}:
            continue
        index = placed if spread else {"knowledge": 0, "resume": 0, "design": 1, "industry": 2}[key]
        placed += 1
        goal = objectives[min(index, len(objectives)-1)]
        stage["objective_ref"] = goal
        if preserve_opening:
            continue
        stage["reason"] = "结合" + goal["label"] + "，" + goal["signal"] + "。"
        if key == "knowledge" and english:
            stage["opening"] = "Imagine this situation. " + ENGLISH[goal["label"]]
        elif key == "knowledge":
            stage["opening"] = "假设有这样的情况。" + goal["prompt"]
        elif key == "resume" and goal["source"] != "priority" and (
            goal["source"] == "role" or re.search(r"重点|必须|核心", goal["quote"])
        ):
            if english:
                name = english_name(stage.get("project_name"), "your main project")
                stage["opening"] = f"Take {name} as an example, just the part you worked on. " + ENGLISH[goal["label"]]
                continue
            name = stage.get("project_label") or "「" + (stage.get("project_name") or "你选的项目") + "」"
            stage["opening"] = f"以{name}为例，岗位关注{goal['label']}。在你能接触的范围里，{goal['prompt']}"
