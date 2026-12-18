"""从带类别的材料中提取可核对的个人陈述。岗位和公司资料不能作为个人贡献。"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Material(BaseModel):
    kind: Literal["resume", "project", "jd", "company", "page"]
    text: str = Field(min_length=1, max_length=24000)


class Inputs(BaseModel):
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
    r"^(?:同学|同事|队友|伙伴|组员)|(?:由|交给).{0,10}(?:同学|同事|队友|伙伴)|(?:同学|同事|队友|伙伴).{0,8}(?:负责|实现|完成|做的)"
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


def _projects(text: str, kind: str):
    heads = list(_HEADING.finditer(text))
    if heads:
        for i, m in enumerate(heads):
            content = text[m.end() : (heads[i + 1].start() if i + 1 < len(heads) else len(text))].strip(" 。\n")
            yield m[1].strip(), content
    elif text:
        label = _field(text, r"项目名称|作品名称", 100)
        title = re.search(r"^#{1,3}\s+([^\n]{1,100})", text)
        yield label or (title[1] if title and kind == "project" else "项目经历"), text


def organize_sources(body: Inputs) -> tuple[dict, dict[str, str]]:
    """保留材料身份，离线只取显式标签和个人职责，不替员工补写结果。"""
    grouped = defaultdict(list)
    sources = body.materials or [Material(text=body.text, kind="resume")]
    changed = False
    for item in sources:
        clean = redact(item.text)
        changed |= clean != item.text.strip()
        if clean:
            grouped[item.kind].append(clean)
    sections = {k: "\n".join(v) for k, v in grouped.items()}
    candidate = "\n".join(sections.get(k, "") for k in ("resume", "project"))
    projects = []
    exclusions = []
    for kind in ("resume", "project"):
        for source in grouped[kind]:
            for name, text in _projects(source, kind):
                clauses = [c.strip() for c in re.split(r"[\n。；，]", text) if c.strip()]
                claims = []
                # 显式标签提供归属，但不能覆盖正文中的否认或他人分工。后续省略主语的句子也使用净文本。
                scoped = [_SELF_LABEL.subn("", clause, count=1) for clause in clauses]
                for idx, (content, labelled) in enumerate(scoped):
                    if _OTHERS.search(content):
                        exclusions.append(content)
                    elif content and (labelled or _CLAIM.search(content)):
                        claims.append(content)
                    elif idx and content.startswith(("只负责", "仅负责")):
                        # 无主语续句只接本人明确划清的范围，不把上一句里同伴的职责接给本人。
                        if re.match(r"^(?:我)?(?:并未|没有|没|未|不)(?:负责|参与|实现)", scoped[idx - 1][0]):
                            claims.append(content)
                contribution = "，".join(claims)[:800]
                if not contribution and kind == "resume" and name == "项目经历":
                    # 没有明确项目时仅保存原文摘录待核对，不默认整份简历是个人工作。
                    if not re.search(r"项目|实践|开发|作品|实习", text):
                        continue
                if not name or len(projects) >= 8:
                    continue
                projects.append(
                    {
                        "name": name[:100],
                        "contribution": contribution,
                        "stack": _field(text, r"技术栈|项目技术栈|技术方向", 250),
                        "result": _field(text, r"结果|成效|项目成果|结果和依据", 350),
                        "quote": text[:300],
                    }
                )
    return {
        "role": _field(candidate, r"意向岗位|求职意向|目标岗位|应聘职位", 80),
        "company": _field(candidate, r"目标公司|意向公司", 80),
        "education": _field(candidate, r"教育背景|教育经历|学历", 250),
        "skills": _field(candidate, r"专业技能|技术栈|技术方向|技能", 400),
        "company_context": sections.get("company", "")[:600],
        "jd": sections.get("jd", "")[:1200],
        "projects": projects,
        "exclusions": "；".join(dict.fromkeys(exclusions))[:500],
        "redacted": changed,
    }, sections
