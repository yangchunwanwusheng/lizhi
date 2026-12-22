"""从带类别的材料中提取可核对的个人陈述。岗位和公司资料不能作为个人贡献。"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, Field, model_validator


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
_HEADING = re.compile(
    r"(?m)^[ \t]*(?:#{1,5}\s*)?(?:项目(?:名称|经历)?[一二三四五六七八\d]*|作品(?:名称)?)\s*[:：]\s*([^\n。；，|]{1,100})"
)
_SELF_LABEL = re.compile(r"^(?:[-*•]\s*)?(?:我的(?:工作|职责|贡献)|本人(?:职责|贡献)|个人(?:职责|贡献)|主要职责)\s*[:：]\s*")
_BULLET = r"^(?:[-*•]\s*)?"
_PEOPLE = r"(?:同学|同事|队友|同伴|伙伴|组员|别人|他人|其他人|其他成员|导师|学长|学姐)"
# 明确归别人或本人明确否认。
_OTHERS = re.compile(
    _BULLET + _PEOPLE
    + r"|(?:由|交给|是).{0,10}" + _PEOPLE
    + "|" + _PEOPLE + r".{0,8}(?:负责|实现|完成|做的|写的|维护)"
    r"|(?:由|交给).{0,10}(?:团队|部门|小组|项目组).{0,4}(?:负责|维护)"
    r"|(?:我|^)(?:并未|没有|没|未|不)(?:负责|参与|实现)|(?:不是|并非)(?:由)?我(?:负责|做|实现|完成|写)"
)
# 团队共同完成。本人做了哪部分要另行确认，不能算作别人的工作。
_SHARED = re.compile(
    _BULLET + r"(?:我们|咱们|团队|部门|小组|项目组|大家|全组|组内|课题组)"
    r"|我(?:和|与|跟|同).{0,10}(?:一起|共同|合作)|(?:共同|一起|合作|协作)(?:完成|实现|开发|设计|搭建|负责)"
    r"|(?:由|交给)(?:团队|部门|小组|项目组)"
)
# 这些行已经由对应字段单独保存，不是待认领的工作陈述。
_FIELD_LINE = re.compile(
    _BULLET + r"(?:(?:项目(?:名称|经历)?[一二三四五六七八\d]*|作品(?:名称)?|技术栈|项目技术栈|技术方向|专业技能|技能|目标岗位|求职意向|意向岗位|应聘职位|目标公司|意向公司|教育背景|教育经历|学历|结果|成效|项目成果|结果和依据)\s*[:：]"
    r"|#{1,6}\s|【[^】]*】$|(?:个人简历|简历|项目经历|个人项目|自我评价)$)"
)
_CLAIM = re.compile(
    r"^(?:[-*•]\s*)?(?:我(?:的工作是|主要|具体|在|曾|本人|独立|负责|实现|参与|用|设计|开发|做|完成|修复|(?:只|仅)(?:负责|做|参与|实现|维护|编写))|本人|个人(?:职责|贡献|负责)|主要职责|负责|独立(?:实现|完成|开发)|参与开发)"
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


def _normalized(text: str) -> str:
    """只规范提取视图。原文由上传记录和项目引文保留。"""
    text = _FIELD_TITLE.sub(r"\1：", text)
    return re.sub(r"(?m)^[ \t]*[-*•][ \t]+", "", text)


def _projects(source: str):
    """只取本项目的段落，不把另一项目的经历混进引文。"""
    text = _normalized(source)
    heads = list(_HEADING.finditer(text))
    if heads:
        for i, m in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            block = text[m.start() if i else 0:end].strip()
            yield m[1].strip(), text[m.end():end].strip(" 。\n"), source if len(heads) == 1 else block
    elif text:
        title = re.search(r"(?m)^#{1,3}\s+([^\n]{1,100})", text)
        name = title[1].strip() if title and title[1].strip() not in {"个人简历", "简历", "项目经历"} else "项目经历"
        yield name, text, source


def _attribute(text) -> dict[str, list[str]]:
    """按归属分四类。逗号中的续句可以沿用同一主语，拿不准就记为未说明并保留原话。"""
    found = {"mine": [], "others": [], "shared": [], "unstated": []}
    for sentence in re.split(r"[\n。；;]", text):
        owner = None
        prior = ""
        # 同一句里归属相同的相邻分句合在一起，数字不会和它所说的改动分开。
        run: list[str] = []
        for clause in re.split(r"[,，]", sentence):
            content, labelled = _SELF_LABEL.subn("", clause.strip(), count=1)
            if not content.strip(" -*•"):
                continue
            continuation = re.match(r"^(?:并且|并|且|同时|还)(?:负责|编写|开发|参与|实现|维护|完成|设计|验证|测试|优化|处理|修复|搭建|补充|支持|部署|做)", content)
            # "我和同事一起做"同时提到别人和自己，按共同完成处理。
            if _SHARED.search(content) and not re.search(r"其他|别的", content) and not re.search(r"(?:团队|部门|小组|项目组).{0,4}(?:负责|维护)$", content):
                current = "shared"
            elif _OTHERS.search(content):
                current = "others"
            elif (labelled or _CLAIM.search(content) or (owner == "mine" and continuation)
                  or (content.startswith(("只负责", "仅负责")) and re.match(r"^(?:我)?(?:并未|没有|没|未|不)(?:负责|参与|实现)", prior))):
                current = "mine"
            elif owner == "shared" or (owner == "others" and continuation):
                current = owner
            elif _FIELD_LINE.search(content) or (not run and owner is None and _FIELD_LINE.search(sentence.strip())):
                prior = content
                continue
            else:
                current = "unstated"
            if current != owner and run:
                found[owner].append("，".join(run))
                run = []
            run.append(content)
            owner = current
            prior = content
        if run:
            found[owner].append("，".join(run))
    return found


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
    for kind in ("resume", "project"):
        for source, source_id in zip(grouped[kind], references[kind], strict=True):
            for name, text, quote in _projects(source):
                owned = _attribute(text)
                contribution = _fit(owned["mine"], 800, "，")
                if not contribution and kind == "resume" and name == "项目经历":
                    # 没有明确项目时仅保存原文摘录待核对，不默认整份简历是个人工作。
                    if not re.search(r"项目|实践|开发|作品|实习", text):
                        unplaced.extend(owned["others"])
                        continue
                if not name or len(projects) >= 8:
                    unplaced.extend(owned["others"])
                    continue
                projects.append(
                    {
                        **({"material_ids": [source_id]} if source_id else {}),
                        "name": name[:100],
                        "contribution": contribution,
                        "exclusions": _fit(owned["others"], 500),
                        "shared": _fit(owned["shared"], 800),
                        "unstated": _fit(owned["unstated"], 1200),
                        "stack": _field(text, r"技术栈|项目技术栈|技术方向", 250),
                        "result": _field(text, r"结果|成效|项目成果|结果和依据", 350),
                        "quote": quote if len(quote) <= 300 else quote[:275] + f"…（其后{len(quote) - 275}字未展示）",
                    }
                )
    fields = {}
    conflicts = {}
    for key, labels, size in (
        ("role", r"意向岗位|求职意向|目标岗位|应聘职位", 80),
        ("company", r"目标公司|意向公司", 80),
        ("education", r"教育背景|教育经历|学历", 250),
        ("skills", r"专业技能|技术栈|技术方向|技能", 400),
    ):
        values = []
        for source in [*grouped["resume"], *grouped["project"]]:
            value = _field(_normalized(source), labels, size)
            if value and value not in values:
                values.append(value)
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
        if re.search(r"未参与|不负责|并非|不做|没做|不是我|其他人|同伴|队友|同事|小组|团队", clause):
            continue
        if "负责" in clause and not re.search(r"(?:我|本人|个人|^)(?:(?:只|仅|主要|实际|具体)负责|负责)", clause):
            continue
        parts.append(clause)
    return "，".join(parts)
