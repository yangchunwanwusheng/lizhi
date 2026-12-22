"""可选环节的产品规则。预览、开场和回场复用同一套模块语义。"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Format(BaseModel):
    """只描述目标与偏好。已确认的实际顺序和时长保存在 stages。"""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["challenge", "sprint", "full"] = "full"
    round: Literal["technical", "lead", "hr"] = "technical"
    focus: Literal["balanced", "project", "design", "communication"] = "balanced"
    practice: Literal["auto", "code", "vibe", "oral"] = "auto"


# 每个环节都明确面试官需要弄清的事。不会从标签产生能力评分。
AIMS = {
    "intro": "了解近期项目和本人职责，弄清一次真实的工程决策。核心经历已清楚时结束介绍。",
    "resume": "核实一个个人贡献。讨论他做的具体决定和结果依据，区分本人、队友和团队成果。",
    "knowledge": "选一个与岗位直接有关的机制，用具体故障、反例或约束考察理解。不要出整串背诵题。",
    "project": "在实际代码和题设范围内，追问叙述与执行顺序是否一致。不要凭猜测讲执行结果。",
    "design": "作为负责人，围绕一条方案约束追问选择、失败代价和监测方法，答清后换一个维度。",
    "industry": "结合岗位和候选人用过的工具，追问如何取舍、评估和替换。不要考版本号或新闻。",
    "code": "给候选人一次独立编程机会。将刚讨论的机制落实为可运行的一个场景。",
    "vibe": "请候选人使用编码助手解决具体任务，关注如何拆解需求、核查改动与补测。",
    "match": "作为招聘经理，围绕真实经历聊动机、协作或一次分歧。不要再考代码细节。",
    "questions": "只回应候选人反问。只使用招聘材料明确提到的事实，不承诺待遇、人数或制度。",
}
TITLES = {
    "intro": "自我介绍",
    "resume": "项目经历",
    "knowledge": "岗位基础",
    "project": "源码推演",
    "design": "系统设计",
    "industry": "技术选型",
    "code": "独立编程",
    "vibe": "Vibe Coding",
    "match": "动机与协作",
    "questions": "候选人反问",
}
WEIGHTS = {
    "intro": 3,
    "project": 8,
    "resume": 6,
    "knowledge": 6,
    "code": 9,
    "vibe": 10,
    "design": 8,
    "industry": 5,
    "match": 5,
    "questions": 3,
}


def resume_opening(name, contribution, *, quoted=False):
    """快问只有一题，点到本人写下的那件事上问。分工太长时只问项目，避免把半句话念出来。"""
    if not name:
        return "挑一项你做主的项目决策，当时还有哪些方案？"
    duty = re.split(r"[。；;\n]", contribution or "")[0].strip()
    if quoted and 0 < len(duty) <= 60:
        return f"在{name}里，你提到「{duty}」。这里面哪个决定是你自己做的？"
    return f"在{name}里，你做过哪项重要取舍？"


def live_catalog(request, source, choices):
    """从材料和可用题面生成可解释的候选模块。"""
    prefs = request.live
    if prefs is None:
        return choices
    projects = (source.get("dossier") or {}).get("projects", [])
    first = next((p for p in projects if (p.get("contribution") or "").strip()), next(iter(projects), {}))
    name = first.get("name", "")
    role = request.profile.role
    modules = []
    for item in choices:
        key = item["id"]
        stage = {**item, "title": TITLES[key], "weight": WEIGHTS[key], "reason": AIMS[key]}
        if key == "intro":
            stage["opening"] = f"你好，今天我们聊聊{role}这个岗位。" + (
                f"先从{name}开始吧，你具体负责什么？" if name else "从一段最能代表你能力的经历开始吧。"
            )
            stage["reason"] = "让面试官快速了解你亲自负责的部分。"
        elif key == "resume":
            stage["opening"] = resume_opening(name, first.get("contribution"), quoted=prefs.kind == "challenge")
            stage["reason"] = "结合已确认的经历，核实你做过的决定与结果。"
        elif key == "knowledge":
            stage["opening"] = f"结合{role}的工作，讲讲你熟悉的一个机制在什么条件下会失效。"
            stage["reason"] = "从岗位要求里选一个具体的技术问题。"
        elif key == "project":
            stage["reason"] = "使用本次保存的源码版本，现场解释具体代码的行为。"
        elif key == "design":
            stage["opening"] = f"回到{name or '你刚才提到的项目'}。当时哪一条限制最影响你的方案？"
            stage["reason"] = "从本人工作的实际约束讨论方案取舍与替代办法。"
        elif key == "match":
            stage["opening"] = f"{role}这个岗位里，哪类工作最吸引你？"
            stage["reason"] = "聊求职动机、协作和沟通方式。"
        elif key == "questions":
            stage["opening"] = "我这边先问到这里。关于工作内容或者团队，你还有什么想了解的？"
            stage["reason"] = "练习如何向面试官了解岗位。"
        elif key == "industry":
            stage["opening"] = "在你最近用过的技术里，哪一个如果重新选，你会换掉？"
            stage["reason"] = "以实际使用经历说明工具选择。"
        elif key in {"code", "vibe"}:
            if prefs.kind == "sprint" and prefs.round != "hr":
                stage.update(
                    round="技术二面" if prefs.round == "lead" else "技术一面",
                    host="技术负责人" if prefs.round == "lead" else "技术面试官",
                )
            stage["reason"] = f"用《{item['lab_title']}》验证判断。你也可以选口述。"
            stage["opening"] = (
                "我们一起看道编程题吧。你会先选什么输入来验证思路？"
                if key == "code"
                else "这次允许用编码助手。拿到它的改动，你会先验证什么？"
            )
        if (
            prefs.focus == "project"
            and key in {"resume", "project"}
            or prefs.focus == "design"
            and key == "design"
            or prefs.focus == "communication"
            and key in {"match", "intro"}
        ):
            stage["weight"] *= 2
        modules.append(stage)
    return modules


def recommended_ids(request, source, choices):
    """优先用户指定的目标；岗位、材料和时长决定其他默认项。"""
    prefs = request.live
    keys = {item["id"] for item in choices}
    if source.get("rehearsal"):
        return [source["rehearsal"]["stage_id"]]
    if prefs.kind == "challenge":
        order = ("project", "resume", "knowledge")
        if request.context and request.context.mode in ("practice","continuation"):
            order = ("resume","knowledge")
        return [next(k for k in order if k in keys)]
    practical = prefs.practice
    if practical == "auto":
        # 题域是否可用已由计划目录根据本场材料判定，岗位名称不能再次赋予实战资格。
        practical = "code" if "code" in keys and prefs.focus != "communication" else "oral"
    primary = "project" if "project" in keys else "knowledge"
    if prefs.kind == "sprint":
        options = {
            "technical": ["intro", "resume", primary, practical],
            "lead": ["resume", "design", practical],
            "hr": ["match", "questions"],
        }
        seq = options[prefs.round]
    elif prefs.focus == "communication":
        seq = ["intro", "knowledge", practical, "resume", "match", "questions"]
    else:
        seq = ["intro", primary]
        if request.minutes >= 40 and primary != "knowledge" and prefs.focus != "project":
            seq.append("knowledge")
        if practical == "code":
            seq.append("code")
        seq += ["resume", "design"]
        if request.minutes >= 55 or prefs.focus == "design":
            seq.append("industry")
        if practical == "vibe":
            seq.append("vibe")
        seq += ["match", "questions"]
    seq = [key for key in seq if key in keys]
    if not seq:
        return ["knowledge"]
    limit = max(1, request.minutes // 4)
    top = {
        "project": "project" if "project" in keys else "resume",
        "communication": "match",
        "design": "design",
        "balanced": primary,
    }[prefs.focus]
    # 项目追问是练习的主体，时间再短也先留给它。
    priority = list(dict.fromkeys(["resume", top, practical, "intro", *seq]))
    chosen = [k for k in priority if k in seq][:limit]
    return [k for k in seq if k in chosen]
