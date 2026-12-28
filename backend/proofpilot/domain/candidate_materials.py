"""从带类别的材料中提取可核对的个人陈述。岗位和公司资料不能作为个人贡献。"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from proofpilot.domain import resume_layout


class Material(BaseModel):
    material_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    kind: Literal["resume", "project", "jd", "company", "page"]
    text: str = Field(min_length=1, max_length=24000)


class Inputs(BaseModel):
    mission_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    # 保留旧客户端的纯文本入口。新入口按来源类别传递，文件名不随正文传给模型。
    text: str = Field(default="", max_length=24000)
    materials: list[Material] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def validate_size(self):
        if bool(self.materials) == bool(self.text.strip()):
            raise ValueError("请选择材料或填写一段经历")
        n = len(self.text.strip()) + sum(len(m.text) for m in self.materials)
        if n < 2 or n > 24000:
            raise ValueError("本次整理支持2到24000字")
        return self


# 过滤常见的明确身份信息。不能替代本人对自由文本、专业经历及源码的检查。
_CONTACTS = (
    re.compile(
        r"(?mi)^\s*(?:姓名|真实姓名|身份证号?|手机(?:号码?)?|邮箱|微信(?:号)?|通讯地址|家庭住址|联系电话|联系方式|e-?mail|tel|phone)\s*[:：]\s*[^\n，；。|]+"
    ),
    re.compile(r"(?i)(?<![\w.])[-+\w.]{1,80}@[A-Z0-9.-]{1,100}\.[A-Z]{2,24}(?![a-z0-9])", re.ASCII),
    re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}(?!\d)"),
    re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}\d{7}[\dxX](?!\d)"),
    re.compile(r"(?i)(?:api[_ -]?key|access[_ -]?token|token|password|密钥|密码)\s*[:=：]\s*[^\s，；。&]+"),
)
_SELF_LABEL = re.compile(r"^(?:[-*•]\s*)?(?:我的(?:工作|职责|贡献)|本人(?:职责|贡献)|个人(?:职责|贡献)|主要职责)\s*[:：]\s*")
_BULLET = r"^(?:[-*•]\s*)?"
_PEOPLE = r"(?:同学|同事|队友|同伴|伙伴|组员|组长|别人|他人|其他人|其他成员|导师|学长|学姐|师兄|师姐|室友)"
# 明确归别人或本人明确否认。
_OTHERS = re.compile(
    _BULLET + _PEOPLE
    + r"|(?:由|交给|是).{0,10}" + _PEOPLE
    + "|" + _PEOPLE + r".{0,8}(?:负责|实现|完成|做的|写的|撰写|搭好|搭了|维护)"
    r"|另一(?:个|位|名)(?:队友|同学|同事|组员|成员)|(?:由|交给).{0,8}组(?:负责|维护)"
    r"|^(?:另外|其他|其余|剩下)的?[一二两三四五几\d]*(?:个|位|名)?" + _PEOPLE
    + r"|(?i:\b(?:built|written|designed|done|implemented|developed|handled|maintained|owned) by (?!me\b|myself\b))"
    r"|(?:由|交给).{0,10}(?:团队|部门|小组|项目组).{0,4}(?:负责|维护)"
    r"|(?:我|^)(?:并未|没有|没|未|不)(?:负责|参与|实现)|(?:不是|并非|不)(?:由|归)?我(?:负责|做|实现|完成|写)"
    r"|^(?:[-*•]\s*)?[他她]们?(?:负责|实现|完成|做|写)"
    r"|(?:另外|其他|其余)[一二两三四五\d]*(?:个|位|名)?(?:人|成员)|(?i:\bteammates?\b|\bcolleagues?\b|\bmentor\b)"
)
# 团队共同完成。本人做了哪部分要另行确认，不能算作别人的工作。
_SHARED = re.compile(
    _BULLET + r"(?:我们|咱们|团队|部门|小组|项目组|大家|全组|组内|课题组)"
    r"|我(?:和|与|跟|同).{0,10}(?:一起|共同|合作)|(?:共同|一起|合作|协作)(?:完成|实现|开发|设计|搭建|负责)"
    r"|(?:由|交给)(?:团队|部门|小组|项目组)|^(?:和|与|跟).{1,8}一起|^(?i:we)\b"
)
_CLAIM = re.compile(
    r"^(?:[-*•]\s*)?(?:(?:另外|此外)[，,]?\s*)?(?:我(?:自己业余|的工作是|主要|具体|在|曾|本人|独立|负责|实现|参与|用|设计|开发|做|完成|修复|改|写|还写|优化|重构|搭|定|(?:处理|解决|排查|接入|部署|测试|验证|封装|训练|调整)(?:了|过|好)|(?:只|仅)(?:负责|做|参与|实现|维护|编写))|本人|个人(?:职责|贡献|负责)|主要职责|负责|独立(?:实现|完成|开发|设计|搭建|负责)|参与开发)"
    r"|(?:由|是)我(?:本人)?(?:独立|单独)?(?:负责|完成|实现|编写|开发|设计|写|做)"
    r"|^(?i:I (?:was responsible|built|rebuilt|implemented|designed|led|wrote|developed))\b"
)
_VERB = re.compile(
    r"负责|设计|实现|开发|编写|搭建|优化|完成|修复|修|改|加|提交|抽取|计算(?!机)|定|接入|测试|部署|维护|做|写|用|通过|采用|引入|重构|封装|调研|整理|分析"
    r"|训练|评测|对接|支持|处理|解决|提升|降低|减少|增加|构建|配置|迁移|制定|推动|参与|协助|解析|生成|建立|调用|展示"
    r"|编排|微调|切|检查|记录|管理|清洗|标注|避免|保证|达到|降到|降至|升到|提高|缩短|支撑"
    r"|(?i:\b(?:built|rebuilt|implemented|designed|deployed|wrote|developed|created|added|optimi[sz]ed|led|passed|fixed|tested|ran)\b)"
)
# 同一句里接着前一个分句往下说，没有换主语。
_SAME_SUBJECT = re.compile(
    r"^(?:并且|并|且|同时|还|另外|通过|使用|用|采用|把|将|基于|以及|在|使|让|保证|避免|拦|重叠|从"
    r"|实现|编写|设计|开发|优化|处理|修复|搭建|补|测试|部署|验证|完成|支持|引入|接入|做|写|标)"
)
_OUTCOME = re.compile(r"^(?:上线后|上线以来|最终|荣获|获得)")
_DOING = r"(?:独立|主要|单独)?(?:负责|完成|实现|编写|开发|维护|做|写|搭)"
_NAMED = re.compile(
    r"^(?:另外|其中|而)?(?P<a>" + resume_layout.PERSON + ")" + _DOING
    + r"|(?:由|交给|是)(?P<b>" + resume_layout.PERSON + r").{0,3}?" + _DOING
)
_MEMBER = re.compile(
    r"^(?P<who>我|本人|" + resume_layout.PERSON + r")\s*(?:[（(](?P<note>[^（）()]{0,10})[）)])?\s*[:：]\s*(?P<rest>.+)$"
)


_DISOWN = re.compile(
    r"不是(?:由)?我(?:本人)?(?:写|做|负责|实现|设计|开发|维护)|不归我|(?:是|由)(?:队友|同事|同学|同伴|组员|别人|他人|其他人|AI|ai)[^，。！？,!?]{0,6}?(?:写|做|负责|实现|开发|设计|完成|生成)"
    r"|(?:队友|同事|同学|别人|他人)(?:写|做|负责|实现)的|我(?:并?没有|没|并未|未)(?:亲自)?(?:参与|负责|写过?|做过|实现)"
)
_OWN_STEP = re.compile(
    r"我(?:只|仅|主要|自己|本人|实际|另外)?(?:负责|做|写|会|先|用|实现|设计|查|验证|排查|改|加|测|维护)"
    r"|(?:我|本人)[^，。]{0,4}(?:复核|核对|测试)过"
)


def disclaimer(answer: str) -> str:
    """本人是否声明内容不是自己做的。"all"是整段如此，"part"是同时讲了自己做的部分。"""
    clauses = [c.strip() for c in re.split(r"[\n。！？；，,!?;]", answer or "") if c.strip()]
    if not any(_DISOWN.search(c) for c in clauses):
        return ""
    return "part" if any(_OWN_STEP.search(c) and not _DISOWN.search(c) for c in clauses) else "all"


def redact(value: str) -> str:
    for pattern in _CONTACTS:
        value = pattern.sub(" ", value)
    return value.strip()


def _field(text: str, labels: str, size: int) -> str:
    hit = re.search(r"(?:^|[\n。；|])\s*(?:" + labels + r")\s*[:：]\s*([^\n|。；]+)", text)
    return hit[1].strip()[:size] if hit else ""


_FIELD_TITLE = re.compile(
    r"(?m)^[ \t]*(?:#{1,6}[ \t]+|[-*•][ \t]+)?(?:\*\*)?"
    r"(目标岗位|求职意向|意向岗位|应聘职位|项目名称|作品名称|项目经历|个人职责|本人职责|个人贡献|主要职责|技术栈|技能|目标公司|教育背景|项目成果)"
    r"(?:\*\*)?[ \t]*(?:[：:][ \t]*(?:\*\*)?[ \t]*|[ \t]*\n+[ \t]*(?:[-*•][ \t]+)?)(?=\S)"
)


_PROJECT_NAME = re.compile(
    r"(?m)^[ \t]*(?:#{1,6}[ \t]+|[-*•][ \t]+)?(?:\*\*)?(项目名称|作品名称)(?:\*\*)?[ \t]*[：:]?[ \t]*\n+[ \t]*(?:[-*•][ \t]+)?(?=[^#|\s])"
)
_SCHOOL = re.compile(r"大学|学院|本科|硕士|博士|专科|研究生|在读|大[一二三四]")
_SKILL_LABEL = re.compile(r"^(?:专业技能|技能|技术栈)\s*[:：]")


def _normalized(text: str) -> str:
    """只规范提取视图。原文由上传记录和项目引文保留。"""
    text = _FIELD_TITLE.sub(r"\1：", text)
    return re.sub(r"(?m)^[ \t]*[-*•][ \t]+", "", text)


def _own_name(text: str) -> str:
    """只认材料里明说的本人姓名，用来区分分工表里的自己和队友。"""
    person = "(" + resume_layout.PERSON + ")"
    for pattern in (
        r"姓\s*名\s*[:：]\s*" + person,
        r"我\s*[（(]\s*" + person + r"\s*[）)]",
        person + r"\s*[（(]\s*(?:本人|我)\s*[）)]",
        r"\A\s*(?:#\s*)?" + person + r"\s*(?:的?个?人?简历)?[ \t]*(?:\n|\Z)",
        r"\A\s*(?:#\s*)?" + person + r"的?个?人?简历",
    ):
        if hit := re.search(pattern, text):
            return hit[1]
    return ""


def _member(clause: str, me: str, team: bool):
    """“某人：做了什么”。返回 (归属, 内容)；不是成员分工时返回 None。"""
    if not (hit := _MEMBER.match(clause)):
        return None
    who, note, rest = hit["who"], hit["note"] or "", hit["rest"]
    if who in {"我", "本人", me} or note in {"本人", "我"} or (me and note == me):
        return "mine", rest
    if not (team or re.match(_DOING, rest)):
        return None
    return "others", clause


def _names_other(clause: str, me: str) -> bool:
    hit = _NAMED.search(clause)
    return bool(hit) and (hit["a"] or hit["b"]) != me


def _attribute(items, me: str, solo: str, *, knows_me=None, trace=None) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """按归属分四类。逗号中的续句可以沿用同一主语，拿不准就记为未说明并保留原话。

    返回四类句子、记为本人的依据、应归到结果栏的句子。给了trace就按（第几句，第几个分句）记下每个分句的归属。
    """
    found = {"mine": [], "others": [], "shared": [], "unstated": []}
    basis: list[str] = []
    outcomes: list[str] = []
    # 不知道本人叫什么，也没有哪一行标了“我”时，带名字的分工无法判断是谁。
    if knows_me is None:
        knows_me = _knows_me((item.text for item in items), me)
    for item in items:
        for number, sentence in enumerate(re.split(r"[\n。；;]", item.text)):
            owner = None
            member = None
            prior = ""
            # 同一句里归属相同的相邻分句合在一起，数字不会和它所说的改动分开。
            run: list[str] = []
            for position, clause in enumerate(re.split(r"[,，]", sentence)):
                content, labelled = _SELF_LABEL.subn("", clause.strip(), count=1)
                if not content.strip(" -*•"):
                    continue
                why = ""
                if parsed := _member(content, me, item.label == "team"):
                    member, content = parsed
                    if member == "others" and not knows_me:
                        member = "unknown"
                    if member == "mine":
                        why = f"材料里写着“{clause.strip()[:40]}”"
                if _OUTCOME.search(content):
                    if trace is not None:
                        trace[number, position] = "result"
                    outcomes.append(content)
                    continue
                continuation = re.match(r"^(?:并且|并|且|同时|还)(?:负责|编写|开发|参与|实现|维护|完成|设计|验证|测试|优化|处理|修复|搭建|补充|支持|部署|做)", content)
                mine_again = "我" in content and _CLAIM.search(content)
                # "我和同事一起做"同时提到别人和自己，按共同完成处理。
                if _SHARED.search(content) and not re.search(r"其他|别的", content) and not re.search(r"(?:团队|部门|小组|项目组).{0,4}(?:负责|维护)$", content):
                    current = "shared"
                elif _OTHERS.search(content) or _names_other(content, me):
                    current = "others"
                elif member == "others" or item.label == "others":
                    current = "mine" if mine_again else "others"
                elif member == "unknown":
                    current = "unstated"
                elif owner == "others" and not mine_again and not content.startswith(("只负责", "仅负责")):
                    # 队友那句后面没写主语的半句多半还是说队友，拿不准就请本人认领。
                    current = "others" if continuation or (_SAME_SUBJECT.match(content) and _VERB.search(content)) else "unstated"
                elif (labelled or _CLAIM.search(content) or member == "mine" or (owner == "mine" and continuation)
                      or (content.startswith(("只负责", "仅负责")) and re.match(r"^(?:我)?(?:并未|没有|没|未|不)(?:负责|参与|实现)", prior))):
                    current = "mine"
                    why = why or ("原句写明是“我”做的" if re.search(r"^(?:[-*•]\s*)?(?:我|本人)", content) else "")
                elif item.label == "mine" or (labelled and item.label == "plain"):
                    current, why = "mine", f"写在“{item.heading}”下面"
                elif owner == "mine" and _SAME_SUBJECT.match(content):
                    current = "mine"
                elif owner == "shared":
                    current = owner
                elif not _VERB.search(content):
                    # 没有动作的半句跟着前后走；整句都没有动作就是说明文字，不让人认领。
                    current = owner or "none"
                elif solo:
                    current, why = "mine", f"材料标明“{solo}”"
                else:
                    current = "unstated"
                if current == "mine" and item.label == "mine":
                    why = why or f"写在“{item.heading}”下面"
                if current == "mine" and why:
                    basis.append(why)
                if current != owner and run:
                    if owner == "none":
                        owner = current
                    else:
                        found[owner].append("，".join(run))
                        run = []
                if trace is not None:
                    trace[number, position] = current
                run.append(content)
                owner = current
                prior = content
            if run and owner != "none":
                found[owner].append("，".join(run))
    return found, list(dict.fromkeys(basis)), outcomes


def _knows_me(texts, me: str) -> bool:
    """不知道本人叫什么，也没有哪一行标了“我”时，带名字的分工无法判断是谁。"""
    return bool(me) or any(
        (hit := _MEMBER.match(s.strip())) and (hit["who"] in {"我", "本人"} or hit["note"] in {"本人", "我"})
        for text in texts for s in re.split(r"[。；;，,]", text)
    )


def _project(name, owned, basis, outcomes, *, stack, result, body, quote, source_ids) -> dict:
    """一个项目的档案条目。写进去的每个字都来自材料原文。"""
    contribution = _fit(owned["mine"], 800)
    flat = _normalized(body)
    return {
        **({"material_ids": source_ids} if source_ids else {}),
        "name": name,
        "contribution": contribution,
        "exclusions": _fit(owned["others"], 500),
        "shared": _fit(owned["shared"], 800),
        "unstated": _fit(owned["unstated"], 1200),
        "stack": (stack or _field(flat, r"技术栈|项目技术栈|技术方向", 250)).strip("。；; ")[:250],
        "result": (result or "；".join(outcomes)
                   or _field(flat, r"结果|成效|项目成果|结果和依据", 350)).strip("。；; ")[:350],
        "quote": quote if len(quote) <= 300 else quote[:275] + f"…（其后{len(quote) - 275}字未展示）",
        "basis": "；".join(basis)[:200] if contribution else "",
    }


def _fit(items, limit, separator="；") -> str:
    """整句装入，装不下时注明还有几句，不把一句话截成相反的意思。"""
    items = list(dict.fromkeys(items))
    kept: list[str] = []
    for index, item in enumerate(items):
        rest = len(items) - index - 1
        room = limit - (20 if rest else 0)
        if len(separator.join([*kept, item])) > room:
            note = f"另有{len(items) - index}句见原文"
            return separator.join([*kept, note]) if kept else f"{item[:limit - 20]}…（原句见原文）"
        kept.append(item)
    return separator.join(kept)


def shared_exclusions(doc) -> str:
    """适用于所有项目的限制。已写在某个项目里的句子只跟随该项目，不再重复或外溢。"""
    assigned = {text.strip() for entry in doc.get("projects") or () for text in (entry.get("exclusions") or "").split("；")}
    return "；".join(text for text in (doc.get("exclusions") or "").split("；") if text.strip() and text.strip() not in assigned)


def organize_sources(body: Inputs) -> tuple[dict, dict[str, str]]:
    """保留材料身份，离线只取显式标签和个人职责，不替员工补写结果。"""
    grouped = defaultdict(list)
    references = defaultdict(list)
    sources = body.materials or [Material(text=body.text, kind="resume")]
    changed = False
    for item in sources:
        clean = redact(item.text)
        changed |= clean != item.text.strip()
        if clean:
            grouped[item.kind].append(clean)
            references[item.kind].append(item.material_id)
    sections = {k: "\n".join(v) for k, v in grouped.items()}
    projects = []
    unplaced = []
    education, skills = [], []
    me = next((name for item in sources if item.kind in {"resume", "project"} and (name := _own_name(item.text))), "")
    for kind in ("resume", "project"):
        for source, source_id in zip(grouped[kind], references[kind], strict=True):
            doc = resume_layout.layout(_PROJECT_NAME.sub(r"\1：", source))
            if line := "；".join(dict.fromkeys(t for t in doc.education if _SCHOOL.search(t))):
                education.append(line[:250])
            if line := "、".join(dict.fromkeys(_SKILL_LABEL.sub("", t).strip("。；;、 ") for t in doc.skills)):
                skills.append(line[:400])
            for block in doc.projects:
                owned, basis, outcomes = _attribute(block.items, me, block.solo)
                body = "\n".join(block.raw)
                if not owned["mine"] and kind == "resume" and block.name == "项目经历":
                    # 没有明确项目时仅保存原文摘录待核对，不默认整份简历是个人工作。
                    if not re.search(r"项目|实践|开发|作品|实习", body):
                        unplaced.extend(owned["others"])
                        continue
                if not block.name or len(projects) >= 8:
                    unplaced.extend(owned["others"])
                    continue
                projects.append(_project(
                    block.name, owned, basis, outcomes, stack=block.stack, result=block.result, body=body,
                    quote=source if len(doc.projects) == 1 else body, source_ids=[source_id] if source_id else []))
    fields = {}
    conflicts = {}
    for key, labels, size, parsed in (
        ("role", r"意向岗位|求职意向|目标岗位|应聘职位", 80, []),
        ("company", r"目标公司|意向公司", 80, []),
        ("education", r"教育背景|教育经历|学历", 250, education),
        ("skills", r"专业技能|技能", 400, skills),
    ):
        values = list(dict.fromkeys(parsed))
        texts = [_normalized(source) for source in [*grouped["resume"], *grouped["project"]]]
        if not values:
            values = list(dict.fromkeys(v for t in texts if (v := _field(t, labels, size))))
        if not values and key == "skills":
            # 没有单独的技能栏时，只有一份技术栈才能代表本人。
            stacks = list(dict.fromkeys(v for t in texts for v in [_field(t, r"技术栈|技术方向", size)] if v))
            values = stacks if len(projects) <= 1 else []
        if not values and key == "education":
            values = [hit[0] for t in texts if (hit := re.search(r"大[一二三四]在读|研[一二三]在读", t))][:1]
        fields[key] = values[0] if len(values) == 1 else ""
        if len(values) > 1:
            conflicts[key] = values
    return {
        **fields,
        "conflicts": conflicts,
        "company_context": sections.get("company", "")[:600],
        "jd": sections.get("jd", "")[:1200],
        "projects": projects,
        # 有项目归属的限制只写在项目里。没有任何项目可挂靠时才放到通用限制。
        "exclusions": "" if projects else _fit(unplaced, 500),
        "redacted": changed,
    }, sections


def personal_scope(statement: str) -> str:
    """只在本人肯定陈述里选择教学主题。多方并列且无法拆清时不具体化。"""
    parts = []
    for clause in re.split(r"[\n。；，,;]", statement):
        clause = clause.strip()
        if not clause or _OTHERS.search(clause) or _SHARED.search(clause):
            continue
        if re.search(r"未参与|不负责|并非|不做|没做|不是我|其他人|同伴|队友|同事|小组|团队"
                     r"|(?:刚才|刚刚|之前|前面|原来|简历|档案|材料)[^，。；]{0,10}(?:说|写|讲|记|填)(?:的|成|了)?(?:是)?(?:我|本人)", clause):
            continue  # “刚才说我负责前端”是在转述错话
        if "负责" in clause and not re.search(r"(?:我|本人|个人|^)(?:(?:只|仅|主要|实际|具体)负责|负责)", clause):
            continue
        parts.append(clause)
    return "，".join(parts)
