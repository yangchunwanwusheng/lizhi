"""面试间的显式控制事件：按钮走确定性路径，不进模型候选，不制造假回答。

每个控制事件落一条轮次记录：澄清、重听、等待、更正分工、换方向都不计有效答，原题 ID 不变，
只有换题才生成新 ID。刷新、断线重发与双击按提交键回读同一回执。
"""

from __future__ import annotations

import json
import re

from fastapi import HTTPException

from proofpilot.domain import interview_catalog, interview_topics
from proofpilot.domain.candidate_materials import personal_scope
from proofpilot.domain.interview_modules import AIMS

ACTIONS = (
    "clarify_scope",
    "clarify_goal",
    "repeat",
    "rephrase",
    "correct_role",
    "switch_project",
    "use_repository",
    "wait",
    "change_topic",
    "hint",
    "easier",
    "harder",
)
# 用户在时间线里看到的自己做了什么，不是回答内容。
LABELS = {
    "clarify_scope": "指哪个项目？",
    "clarify_goal": "这题想问什么？",
    "repeat": "请再说一遍题目",
    "rephrase": "请换个说法",
    "correct_role": "这不是我负责的",
    "switch_project": "我指的是另一个项目",
    "use_repository": "后续追问使用这份源码",
    "wait": "让我想一下",
    "change_topic": "换个方向",
    "dispute": "你说得不对",
    "hint": "给点提示",
    "easier": "简单一点",
    "harder": "难一点",
}
# 点按钮等于说了这句话，后面走同一条路。
SPOKEN = {
    "hint": ("给点提示吧。", "Can you give me a hint?"),
    "easier": ("简单一点吧。", "Something easier, please."),
    "harder": ("难一点吧。", "Something harder, please."),
}
# 题意说明只讲考察目的，不泄露答案，也不增加题面前提。
GOALS = {
    "intro": "你怎么介绍自己，哪些经历和这个岗位最相关",
    "resume": "核实一个个人贡献：你在其中做的具体决定，以及结果依据",
    "project": "在实际代码范围内，核对叙述与执行顺序是否一致",
    "knowledge": "用一个具体故障、反例或约束，看你对岗位相关机制的理解",
    "design": "围绕一条方案约束，看你怎么做选择、失败代价多大、怎么监测",
    "industry": "结合岗位和你用过的工具，看你怎么取舍、评估和替换",
    "code": "给一次独立编程机会，把刚讨论的机制落实成可运行的场景",
    "vibe": "看你怎么拆解需求、核查助手的改动与补测",
    "match": "围绕真实经历聊动机、协作或一次分歧",
    "questions": "只回应你的反问",
}


def _dump(data: dict) -> str:
    """证据正文按紧凑 JSON 装入，受工作流契约单条 3000 字上限约束。"""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:3000]


def opening_question_id(stage):
    return "opening:" + stage["id"]


def current_question(turns, session_id, stage):
    """当前题面与其稳定 ID：控制轮次不改变题目，只有换题才换 ID。"""
    from proofpilot.domain import interview_dialogue

    last = interview_dialogue.last_live_turn(turns, session_id, stage)
    if not last:
        return stage["opening"], opening_question_id(stage), None
    return last["followup_question"], last.get("next_question_id") or last.get("question_id") or last["turn_id"], last


def switched_question(target, stage):
    """保留逻辑题号，去掉原项目独有的实现前提。"""
    if target.ownership != "confirmed":
        prompt = "除了已经排除的部分，你愿意谈谈哪项自己参与的工作？"
    else:
        prompt = {
            "intro": "你在其中具体负责什么？",
            "resume": "你参与过哪项决策，当时有哪些考虑？",
            "design": "其中最影响方案选择的限制是什么？",
            "knowledge": "其中哪一个机制最值得说明，为什么？",
            "industry": "如果重新选型，哪一项技术值得重新考虑？",
            "match": "你在这个项目里是怎样和团队协作的？",
        }.get(stage["id"], "你在这个项目里做过哪件能说明自己判断的事？")
    return f"以「{target.name}」为例，{prompt}"


def scope_line(catalog, target, stage, heard):
    """从题卡直接说明本题所指项目与范围；没播完也能答，不读回原题。"""
    if target is None:
        line = "这是一道岗位情境题，不针对具体项目，可以按你的理解来答。"
    else:
        duty = target.contribution.strip().rstrip("。")
        line = f"我指的是「{target.name}」。"
        if target.ownership == "teammate":
            line += "这部分由队友负责，我们只讨论你实际接触的工作。"
        elif target.ownership == "excluded":
            line += "这个方向已经排除，可以换到其他问题。"
        elif duty and catalog.scan_origin != "example":
            if len(duty) <= 90:
                line += "档案中你说明的分工是：" + duty + "。"
            else:
                line += "请只讲你在这个项目里实际参与的部分，团队其他工作可以略过。"
        elif catalog.scan_origin == "example":
            line += "来源包含示例，仅用于讨论题设，不认定为本人实现。"
    if catalog.same_names and target is not None:
        line += f"目录里有同名项目，我指的是编号 {target.project_id[-6:]} 的这个。"
    if heard:
        line += "题目还没念完，需要的话可以点重听。"
    return line


def goal_line(stage, catalog, last=None):
    line = "这题想看" + GOALS.get(stage["id"], AIMS.get(stage["id"], "你的判断")) + "。"
    prior = (last or {}).get("decision") or {}
    if prior.get("target_label") and (last or {}).get("stage_id") == stage["id"]:
        line += "这一步想核对" + prior["target_label"] + "。"
    if catalog.priority:
        line += f"本场你选的重点是「{catalog.priority.replace(chr(10), '、')[:40]}」。"
    line += "只说你负责的部分就行，不用猜别人的实现。"
    return line


def wait_line(language):
    return "Take your time." if language == "en" else "你慢慢想。"


def role_line(target, ownership, stage):
    if ownership == "excluded":
        return "明白，这个方向先不聊。" + ("我们回到你负责的部分。" if target else "换个话题。")
    if target is None:
        return "明白。后面只问你能决定的部分，不替队友的回答作数。"
    return f"明白，「{target.name}」里这部分由队友负责。接下来只问你本人负责的部分，不问该实现。"


def requests_topic_change(text):
    """模型判断为换题后核验原话，避免把面试官自己的转场意图当作用户操作。"""
    return bool(re.search(
        r"(?:换|跳|过|来|问|聊|谈|看|说|进入|转到|接着|继续|改)(?:到|成|下|一|个|另|别|点|些|道|种|方面|其他|其它|的|新|不同){0,7}"
        r"(?:题|问(?!法)|话题|方向|内容|角度|环节|部分|别的|其它|其他)|(?:下|另)一?(?:道|个)?(?:题|问|话题|环节)"
        r"|换(?:一个|个|一道|道|别的|别一个|一下)(?:吧|呢|可以吗|好吗|行吗)?[。？！!?\s]*$|跳过|先不聊|先过|不问这|"
        r"\b(?:skip|move on|(?:next|another|different|change (?:the )?) (?:topic|question))\b",
        text, re.I,
    ))


def user_change_only(text):
    """整句只要求换题才能直接切题，否定、引用和后续实答不触发。"""
    line = re.sub(r"[\s，,，。！!？?]", "", text.strip())
    return bool(re.fullmatch(
        r"(?:我想|我希望|我们|咱们|您|你|请|麻烦|能否|能不能|能|可以|要不|希望|先|直接|还是|现在|就)*"
        r"(?:(?:换|聊|问|说|改聊|再来|来|跳到|转到|进入|过到|继续)"
        r"(?:个|一|另|下|道|新|别|不同|其它|其他|的|项|种|两|点|些){0,7}"
        r"(?:题目|问题|一道题|题|话题|角度|方向|部分|别的|其他的)|"
        r"(?:这|本)(?:问题|道题|题|个话题|一题)(?:先|想|就)?(?:跳过|略过|过|不谈了|不聊了)|"
        r"(?:跳过|略过)(?:这一?道题|这个问题|这一题|这题)?|下一?(?:道题|题|个问题))"
        r"(?:好吗|可以吗|好么|行不行|行吗|吧|吗|呢|了|谢谢)*", line,
    ))


def answer_then_change(text):
    """分辨句末换题请求与前文已交付的处理步骤。避免把拒谈、否定与请求当成做法。"""
    parts = [item.strip() for item in re.split(r"[，,。！？!?；;\n]", text) if item.strip()]
    if len(parts) < 2 or not user_change_only(parts[-1].removeprefix("再")):
        return False
    response = "，".join(parts[:-1])
    return bool(re.search(
        r"(?:我|我们|本人|页面|客户端|服务端|系统)?(?:先|再|会|可以|当时|已经|一般|通常|实际|直接){1,3}"
        r"(?:把|将|用|查|核|读|写|提取|请求|检查|检索|保留|保存|展示|显示|标记|记录|比对|验证|确认|重试|回滚|停止|生成|计算|返回|测|发|判断)\S+",
        response,
    ))


def duty_only(text, quote):
    """分工引文外只剩归属或改口时，不能给出额外的技术回答记录。"""
    if not quote or quote not in text:
        return False
    clauses = [u.strip() for u in re.split(r"[，。！？；\n,;!?]", text) if u.strip()]
    if not clauses or not any(quote.strip() == u for u in clauses):
        return False
    for line in clauses:
        if re.search(r"如果|当时|因为|所以|例如|比如|导致|我会|我先|然后|接着|通过|具体是|这样|用来|(?:先|再)(?:查|问|看|取|做|验证|确认|保存)", line):
            return False
        if line == quote.strip():
            continue
        if not re.search(r"职责|分工|负责|队友|同事|别人|他人|说[反错]|改口|纠正|更正|不是(?:由|归)?我|没参与|归属|不对|口误|弄反|补充一下|(?:只|仅|也)?参[与加](?:了|过)?[^，。]{1,14}$", line):
            return False
    return True


def topic_line(stage, rows, language="zh"):
    """换方向走确定性提纲：取本环节一个尚未问过的方向；都用过则转场。"""
    if stage["id"] not in interview_topics.TOPICS:
        return None, None
    choices = interview_topics.topic_choices(stage, rows, offline=True)
    if not choices:
        return None, None
    _, (topic, prompt) = next(iter(choices.items()))
    return topic, prompt


async def rephrase_line(generate, mission_id, plan, stage, question, catalog, target):
    """换说法只开放 rephrase 一个动作；以完整原题为底稿，离线或失败时退回原题。返回新题面与落库字段。

    题面只认服务端持有的完整原题：部分播报的前缀不能当底稿，否则换出的新题会丢掉没播到的条件。
    """
    from proofpilot.core.config import get_settings

    if not get_settings().jiuwen_configured:
        return question, {"wording": "stage_prompt", "reason": "offline_outline"}
    card = {"题面": question, "环节": stage["title"], "考察目的": GOALS.get(stage["id"], "")}
    if target is not None and target.ownership == "confirmed" and catalog.scan_origin != "example":
        card["本题项目"] = {"名称": target.name, "本人陈述的分工": target.contribution[:200]}
    evidence = [
        {"id": "card", "path": "本题题卡（服务端持有的完整题面）", "excerpt": _dump(card)}
    ]
    if target is not None:
        evidence.append(
            {
                "id": "cv",
                "path": "本场项目目录中本题项目",
                "excerpt": _dump(interview_catalog.directory(catalog, target)),
            }
        )
    result = await generate(
        "live_turn",
        mission_id,
        "候选人请换个说法。保留原意，换一个更具体、更好入口的说法，不增加新前提，不泄露答案。只输出一句。",
        evidence,
        mode="interview",
        session_id=plan["session_id"],
        question=question,
        answer="",
        live_medium="text",
        history=[],
        candidates=[{"action": "rephrase", "eligible": True, "detail": "保留原意换句更具体的话，不增加新前提。"}],
        budget={"total_timeout_s": 10},
    )
    line = (result.get("line") or "").strip()
    if result.get("action") != "rephrase" or len(line) < 4 or line == question:
        raise HTTPException(502, "换说法没有完成，题目保持不变。")
    return line, {
        "wording": "generated",
        # 换说法确实调用了模型：引擎、用量与追踪如实落库，额度按实际调用统计。
        **{key: result[key] for key in (
            "engine", "sdk_version", "workflow_trace", "usage", "model", "prompt_version", "evidence_ids",
        ) if key in result},
    }


def validate_target(body, catalog, target):
    """切换项目与更正分工都必须落到目录里真实存在的项目。"""
    if body.action == "switch_project":
        index = body.project_index
        if index is None or not 0 <= index < len(catalog.projects):
            raise HTTPException(409, "这个项目不在本场档案里，请重新选择。")
        return catalog.projects[index]
    if body.action == "correct_role" and body.project_index is not None:
        if not 0 <= body.project_index < len(catalog.projects):
            raise HTTPException(409, "这个项目不在本场档案里，请重新选择。")
        return catalog.projects[body.project_index]
    return target


def revised_question(target, duty, *, scope=False):
    """只用本人刚确认的职责选择能直接回答的问题。"""
    duty = personal_scope(duty)
    prefix = f"我指的是「{target.name}」。" if scope else f"回到「{target.name}」。"
    if re.search(r"前端|页面|客户端|交互|界面", duty):
        prompt = "只看你负责的页面。提交后没收到响应，你会怎样确认结果并提示用户？"
    elif re.search(r"调度|队列|执行|任务", duty):
        prompt = "只看你负责的任务。执行中断后，怎么确认它实际完成到了哪一步？"
    elif re.search(r"检索|召回|排序", duty):
        prompt = "只看你负责的检索。找不到预期内容时，怎么判断问题出在哪一步？"
    else:
        prompt = "按你刚才确认的分工，你能直接核实的结果是什么？"
    return prefix + prompt


_ROLE = re.compile(r"(?:我|本人)(?:只|仅|实际|主要)?(?:负责(?:的)?(?:是)?|做(?:的)?(?:是)?|维护|参与)([^，。；？！,!?]{1,80})")
# 更正时常把那句错话先说一遍：“不是由我负责前端”“刚才说我负责前端”“我负责前端这句不对”。那是他要改掉的，不是现在的分工。
_NOT_THIS = re.compile(r"(?:不(?:是|由|归|该|算|用|让)|并非|没(?:有)?(?:让|说))(?:是|由|归|说|让|该)*$")
_CLAIMED = re.compile(
    r"(?:刚才|刚刚|之前|前面|先前|上面|原来|起初|一开始|早先|简历|档案|材料|介绍|系统|题目|你们?|您)[^，。；！？,;!?]{0,10}"
    r"(?:说|讲|写|记|填|列|以为|当成?|听成|理解|标)(?:的|成|了|着)?(?:是|为)?$")
_WRONG = re.compile(
    r"(?:[这那](?:一)?(?:句|个|条|点|种|段)?(?:话|说法|写法|描述)?|说法|写法)[^，。；]{0,4}(?:不对|错|有误|不准)|(?<!哪里)(?<!哪儿)(?<!对)不对$|(?:说|写|记|讲|搞|弄|填)[错反]了?$"
    r"|是(?:之前|以前|原来|原先|最早|最初|一开始)[^，。；]{0,4}(?:说法|计划|安排|打算|想法|分工)")
_CLAUSE_END = re.compile(r"[，。；！？\n,;!?]")
# 刚说完又改口。“刚才说错了”指的是更早的话，不算。
_REDO = re.compile(r"[，。；！,;!]\s*(?:哦|啊|呃|嗯)?[，,]?(?:不对|口误|错了|又?说错了)(?=[，。,；;！!]|$)")
_REDO_TO = re.compile(r"[，。,；;！!\s]*(?:应该|其实|准确说)?(?:是|我?(?:只|主要)?(?:负责|做)(?:的)?(?:是)?)([^，。；？！,!?]{2,40})")


def taken_back(text, start, end) -> bool:
    """这几个字说的是被他自己否掉的那一版。"""
    before = _CLAUSE_END.split(text[:start])[-1]
    return bool(_NOT_THIS.search(before) or _CLAIMED.search(before) or _WRONG.search(text[start:end] + _CLAUSE_END.split(text[end:])[0]))


def own_words(text, duty) -> str:
    """模型从原话里摘的分工。摘到他否掉的那半句时，改用他后面肯定说的；没有就连否定一起带上，不能掐头去尾变成反的。"""
    start = text.find(duty)
    end = start + len(duty)
    said = [m for m in _ROLE.finditer(text) if start <= m.start() < end]
    if start < 0 or not (all(taken_back(text, m.start(), m.end()) for m in said) if said else taken_back(text, start, end)):
        return duty
    if role := _final_role(text):
        return role[0]
    head = max((m.end() for m in re.finditer(r"[。！？!?\n]", text[:start])), default=0)
    tail = re.search(r"[。！？!?\n]", text[end:])
    return text[head:end + tail.start() if tail else len(text)].strip()[:240]


def _final_role(text):
    """连着改口时以最后一次为准。返回职责原话和它的位置；改了口却听不出改成什么，返回空，交给面试官。"""
    found = None
    for match in _ROLE.finditer(text):
        if taken_back(text, match.start(), match.end()):
            continue
        if found is None or _REDO.search(text[found.end() - 1:match.start() + 1]):
            found = match
    if found is None:
        return None
    if not (redo := _REDO.search(text, found.end())):
        return found[0].strip(), found[1], found.start(), found.end()
    if not (changed := _REDO_TO.match(text, redo.end())):
        return None
    if _REDO.search(text, changed.end()):
        return None
    return "我负责" + changed[1].strip(), changed[1], found.start(), changed.end()


def spoken_scope(text, catalog, target):
    """只处理可以直接定位的澄清和明确更正，包含实质作答的原句仍送给主持人。"""
    if not target or target.ownership != "confirmed":
        return None
    raw = text.strip().rstrip("。？！!? ")
    scope = re.match(r"^(?:请问|请问一下|你|您|您刚才|你刚才|这题|这里|说的|问的|你说的|你问的)*(?:是指|指的是|指|是|说的是|问的是)(?:哪一?个|哪项)项目[呢呀啊吗]*(?:[，,。？?！! ]+|$)", raw)
    tail = raw[scope.end():] if scope else raw
    if scope and not tail:
        return {"intent": "clarify_scope"}
    if len(tail) > 800 or re.search(r"假如|如果我|假设|比如|举例|换成|并不只是|我不只", tail):
        return None
    role = _final_role(tail)
    corrected = re.search(r"不是(?:由|归)?我|不(?:由|归)我|没参与|由(?:同事|队友|其他人)|我只|我仅|我负责的是|更正|说错", tail)
    if not role or not corrected:
        return None
    if not scope and not re.search(r"不是(?:由|归)?我|不(?:由|归)我|更正|说错|改口|纠正", tail):
        # 自我介绍中的分工本身可以是实质回答。
        return None
    duty, area, start, end = role
    if not scope and area in target.contribution and not re.search(r"更正|说错|不是(?:由|归)?我|不(?:由|归)我|没参与", tail):
        return None
    if not re.search(r"前端|页面|界面|后端|客户端|服务端|交互|检索|调度|测试|设计|运维|评估|数据|脚本|文档|验收|核对|发布|部署|报表", area):
        return None
    # 只抽取明确的本人分工，不把后面的操作或指标当成新职责。
    if target.corrected and not scope and not re.search(r"分工|职责|负责的不是|实际负责", tail):
        return None
    rest = tail[:start] + tail[end:]
    substantive = bool(re.search(r"我会|我先|我用|我们会|再查|先查|通过|因为|所以|保留|重试|提示用户|根据|避免|检查|查询|验证了|具体|当时", rest))
    return {"intent": "correct_role", "responsibility": duty, "scope": bool(scope), "answered": substantive}


def responsibility_change(target, duty):
    """归属只对指定项目生效，引用以更正后的目录为准。"""
    return {"project_id": target.project_id, "ownership": "confirmed", "responsibility": duty}
