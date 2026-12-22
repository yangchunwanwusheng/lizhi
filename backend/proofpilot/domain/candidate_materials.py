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
_OTHERS = re.compile(
    r"^(?:同学|同事|队友|同伴|伙伴|组员|团队|部门|小组|项目组|我们)|(?:由|交给)(?:团队|部门|小组|项目组)|(?:由|交给).{0,10}(?:同学|同事|队友|同伴|伙伴)|(?:同学|同事|队友|同伴|伙伴).{0,8}(?:负责|实现|完成|做的)"
    r"|(?:我|^)(?:并未|没有|没|未|不)(?:负责|参与|实现)|(?:不是|并非)(?:由)?我(?:负责|做|实现|完成)"
)
_CLAIM = re.compile(
    r"^(?:[-*•]\s*)?(?:我(?:的工作是|主要|具体|在|曾|本人|独立|负责|实现|参与|用|设计|开发|做|完成|修复|(?:只|仅)(?:负责|做|参与|实现|维护|编写))|本人|个人(?:职责|贡献|负责)|主要职责|负责|独立(?:实现|完成|开发)|参与开发)"
)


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


def _contribution(text, exclusions):
    """逗号中的续句可以沿用同一主语，换句或转述他人立即切断归属。"""
    claims = []
    for sentence in re.split(r"[\n。；;]", text):
        mine = False
        prior = ""
        for clause in re.split(r"[,，]", sentence):
            content, labelled = _SELF_LABEL.subn("", clause.strip(), count=1)
            if not content:
                continue
            continuation = re.match(r"^(?:并且|并|且|同时|还)(?:负责|编写|开发|参与|实现|维护|完成|设计|验证|测试|优化|处理|修复|搭建|补充|支持|部署|做)", content)
            if _OTHERS.search(content):
                exclusions.append(content)
                mine = False
            elif (labelled or _CLAIM.search(content) or (mine and continuation)
                  or (content.startswith(("只负责", "仅负责")) and re.match(r"^(?:我)?(?:并未|没有|没|未|不)(?:负责|参与|实现)", prior))):
                claims.append(content)
                mine = True
            else:
                mine = False
            prior = content
    return "，".join(claims)[:800]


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
    exclusions = []
    for kind in ("resume", "project"):
        for source, source_id in zip(grouped[kind], references[kind], strict=True):
            for name, text, quote in _projects(source):
                excluded = []
                contribution = _contribution(text, excluded)
                exclusions.extend(excluded)
                if not contribution and kind == "resume" and name == "项目经历":
                    # 没有明确项目时仅保存原文摘录待核对，不默认整份简历是个人工作。
                    if not re.search(r"项目|实践|开发|作品|实习", text):
                        continue
                if not name or len(projects) >= 8:
                    continue
                projects.append(
                    {
                        **({"material_ids": [source_id]} if source_id else {}),
                        "name": name[:100],
                        "contribution": contribution,
                        "exclusions": "；".join(dict.fromkeys(excluded))[:500],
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
        "exclusions": "；".join(dict.fromkeys(exclusions))[:500],
        "redacted": changed,
    }, sections


def personal_scope(statement: str) -> str:
    """只在本人肯定陈述里选择教学主题。多方并列且无法拆清时不具体化。"""
    parts = []
    for clause in re.split(r"[\n。；，,;]", statement):
        clause = clause.strip()
        if not clause or _OTHERS.search(clause):
            continue
        if re.search(r"未参与|不负责|并非|不做|没做|不是我|其他人|同伴|队友|同事|小组|团队", clause):
            continue
        if "负责" in clause and not re.search(r"(?:我|本人|个人|^)(?:(?:只|仅|主要|实际|具体)负责|负责)", clause):
            continue
        parts.append(clause)
    return "，".join(parts)
