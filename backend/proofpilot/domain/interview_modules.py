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
    "intro": "先听他完整介绍自己，了解他做过哪些和岗位相关的事。介绍完顺着他讲的内容追问一处，再结束介绍。",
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


# 自我介绍要讲一两分钟，再答一个追问；再长就挤占后面的环节。
INTRO_MINUTES = {"min_minutes": 3, "max_minutes": 5}
_HAN = re.compile(r"[一-鿿]")


def english_name(text, fallback):
    """英文题面只念没有汉字的名字，含汉字时用泛称。"""
    return text if text and not _HAN.search(text) else fallback


def intro_opening(role, name="", *, projects=True, english=False):
    """先请人介绍自己。本人点了项目也只提示可以多讲，不在第一句就追问它。"""
    if english:
        role = english_name(role, "")
        line = f"Hi, thanks for joining. Today we'll talk about {f'the {role} role' if role else 'the role you applied for'}. " \
               "To start, could you introduce yourself"
        if name:
            return f"{line}? Feel free to say a bit more about {english_name(name, 'the project you picked')}."
        if not projects:
            return line + "? Work, internships and coursework all count, so pick what fits this role best."
        return line + ", focusing on the experience most relevant to this role?"
    line = f"你好，今天聊聊{role}这个岗位。先请你做个自我介绍，"
    if name:
        return f"{line}{name}可以多讲几句。"
    return line + ("重点讲讲和这个岗位相关的经历。" if projects else "工作、实习、课程里的事都可以讲，挑和这个岗位最相关的。")


def english_opening(key, name=""):
    """英文场各环节的口语题面。不引用中文材料里的原句。"""
    place = english_name(name, "your main project") if name else ""
    return {
        "resume": f"In {place}, what was the hardest trade-off you had to make yourself?" if name else
                  "Pick one project decision that was yours to make. What other options did you have?",
        "knowledge": "Take a mechanism you know well that matters in this role. Under what conditions does it stop working?",
        "design": f"Back to {place or 'the project you just mentioned'}. Which constraint shaped your design the most?",
        "industry": "Of the tools you've used recently, which one would you replace if you could choose again?",
        "code": "Let's look at a coding problem together. Which input would you try first to check your idea?",
        "vibe": "You can use a coding assistant for this one. When it hands you a change, what would you verify first?",
        "match": "What kind of work in this role attracts you most?",
        "questions": "That's all from my side. What would you like to know about the work or the team?",
    }[key]


# 换环节时先接住刚才那段，再说接下来聊什么。直接念下一题，听着像翻过一张题卡。
NEXT_UP = {
    "resume": ("接下来聊聊你做过的项目。", "Next, let's talk about a project you've worked on."),
    "knowledge": ("接下来聊几个跟这个岗位有关的技术问题。", "Next, a few technical questions related to this role."),
    "project": ("接下来看一段代码，边看边聊。", "Next, let's look at some code together."),
    "design": ("接下来聊聊方案设计。", "Next, let's talk about design."),
    "industry": ("接下来聊聊技术选型。", "Next, let's talk about how you choose tools."),
    "vibe": ("接下来动手做一道题。", "Next, something hands-on."),
    "match": ("接下来不聊技术了，想多了解一下你这个人。", "Let's set the technical side aside. I'd like to get to know you a bit."),
}
ENGLISH_HOSTS = {"技术面试官": "one of the engineers here", "技术负责人": "the tech lead", "招聘经理": "the hiring manager"}
# 关于人的话：和谁怎么共事、看重什么、为什么来。
_PERSONAL = re.compile(
    r"同学|队友|同事|老师|团队|搭档|组里|产品经理|分歧|意见|说服|沟通|配合|协作|合作|反馈|批评"
    r"|岗位|工作(?!流|进程|线程|区|量|机制|原理)|公司|行业|职业|看重|在意|喜欢|感兴趣|吸引|压力(?!测试)|挫折|收获|学到|遗憾|成就|习惯"
    r"|\b(?:team(?:mate)?s?|colleagues?|classmates?|disagree\w*|conflicts?|feedback|convinc\w+|persuad\w+|roles?|jobs?|career"
    r"|motivat\w+|enjoy\w*|interest\w*|excit\w+|attract\w*|proud|pressure|learn\w*|prefer|matters? most)\b", re.I)


def suits(stage_id, question):
    """刚说完“不聊技术了”，第一问还在问技术就前后矛盾。其他环节的引子不限定这么死。"""
    return stage_id != "match" or bool(_PERSONAL.search(question))


# 题面自己已经起了头，就不再替它起一遍。
_OWN_LEAD = re.compile(r"(?:好|那|嗯)?[，,]?(?:接下来|下面|我们|咱们)|(?:next|now|let's)\b", re.I)


def hand_over(stage, following, picked_up, question="", *, english=False):
    """返回引子和说出口的整段话。题面原文一字不改，只在前面加话。"""
    question = question or following["opening"]
    lead = "" if _OWN_LEAD.match(question) else NEXT_UP.get(following["id"], ("", ""))[english]
    host = following.get("host")
    # 反问由正在聊的人自然收口，自我介绍的题面本来就从问好开始，都不用再报一次身份。
    who = host if host != stage.get("host") and following["id"] not in {"questions", "intro"} else ""
    if english:
        said = [picked_up, f"I'm {ENGLISH_HOSTS[who]}." if who in ENGLISH_HOSTS else "", lead]
        lead_in = "".join(part + " " for part in said if part)
    else:
        lead_in = picked_up + (f"我是{who}{'，' if lead else '。'}" if who else "") + lead
    return lead_in, lead_in + question


def english_source_question(mutation):
    """源码题按改法换成英文问法。看的仍是同一段代码。"""
    return "Look at the code on the screen. " + {
        "order_swap": "Suppose the message has gone out but the database commit then fails. What would the receiver run into?",
        "dedup_drop": "The same request ID comes in again with different parameters. "
                      "Without the content check, what does the caller get back?",
        "guard_weaken": "Compare the two versions. Which input gets a different result, and who would notice?",
        "resilience_drop": "If that call had no timeout and the other side never answered, where would your service fail first?",
        "branch_invert": "If that condition were inverted, can you give one case where the result changes?",
    }.get(mutation, "Pick one input and walk me through what the function returns.")


def resume_opening(name, contribution, *, quoted=False):
    """快问只有一题，点到本人写下的那件事上问。分工太长时只问项目，避免把半句话念出来。"""
    if not name:
        return "挑一项你做主的项目决策，当时还有哪些方案？"
    duty = re.split(r"[。；;\n]", contribution or "")[0].strip()
    if quoted and 0 < len(duty) <= 60:
        return f"在{name}里，你提到「{duty}」。这里面哪个决定是你自己做的？"
    return f"在{name}里，你做过哪项重要取舍？"


def design_opening(name):
    """这个项目前面聊没聊过都说得通。"""
    return f"说到{name or '你刚才提到的项目'}，当时哪一条限制最影响你的方案？"


def live_catalog(request, source, choices, about=None):
    """从材料和可用题面生成可解释的候选模块。about是各环节聊第几个项目，没写的用第一个写了分工的。"""
    prefs = request.live
    if prefs is None:
        return choices
    projects = (source.get("dossier") or {}).get("projects", [])
    first = next((p for p in projects if (p.get("contribution") or "").strip()), next(iter(projects), {}))
    role = request.profile.role
    english = request.profile.language == "en"
    modules = []
    for item in choices:
        key = item["id"]
        stage = {**item, "title": TITLES[key], "weight": WEIGHTS[key], "reason": AIMS[key]}
        project = projects[about[key]] if about and key in about else first
        name = project.get("name", "")
        if about and key in about:
            stage["project_name"] = name
        if key == "intro":
            stage["opening"] = intro_opening(role, projects=bool(name), english=english)
            stage["reason"] = "先听你介绍自己，再顺着你讲的问一处。"
        elif key == "resume":
            stage["opening"] = resume_opening(name, project.get("contribution"), quoted=prefs.kind == "challenge")
            stage["reason"] = "结合已确认的经历，核实你做过的决定与结果。"
        elif key == "knowledge":
            stage["opening"] = "挑一个你亲手用过的工具或做法，说说它在什么情况下会不灵，你是怎么发现的。"
            stage["reason"] = "从岗位要求里选一个具体的技术问题。"
        elif key == "project":
            stage["reason"] = "使用本次保存的源码版本，现场解释具体代码的行为。"
        elif key == "design":
            stage["opening"] = design_opening(name)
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
        if english and key not in {"intro", "project"}:
            stage["opening"] = english_opening(key, name)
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
    # 反问放在最后，先给它留出位置，不和前面的环节抢名额。
    closing = ["questions"] if seq[-1] == "questions" and len(seq) > 1 else []
    limit = max(1, (request.minutes - 2 * len(closing)) // 4)
    top = {
        "project": "project" if "project" in keys else "resume",
        "communication": "match",
        "design": "design",
        "balanced": primary,
    }[prefs.focus]
    # 项目追问是练习的主体，时间再短也先留给它。
    priority = list(dict.fromkeys(["resume", top, practical, "intro", *seq]))
    chosen = [*[k for k in priority if k in seq and k not in closing][:limit], *closing]
    return [k for k in seq if k in chosen]
