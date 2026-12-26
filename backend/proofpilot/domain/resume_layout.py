"""把简历版面还原成段落和项目块。这里只认结构，谁做的由 candidate_materials 判断。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SURNAMES = (
    "王李张刘陈杨黄赵周吴徐孙朱马胡郭林何高梁郑罗宋谢唐韩曹许邓萧冯曾程蔡彭潘袁于董余苏叶吕魏蒋田杜丁沈姜范江傅钟"
    "卢汪戴崔任陆廖姚方金邱夏谭韦贾邹石熊孟秦阎薛侯雷白龙段郝孔邵史毛常万顾赖武康贺严尹钱施牛洪龚欧"
)
# 这些词以常见姓氏开头，但不是人名。
NOT_NAMES = r"(?!方案|方法|方式|高效|高并|高可|任务|任意|安全|常见|常用|常规|白盒|黄金|马上|于是|周期|万级|金额|段落|程序|许多)"
PERSON = NOT_NAMES + "(?:[" + SURNAMES + "][一-龥]{1,2}|同学[A-Za-z甲乙丙丁]|成员[A-Za-z甲乙丙丁]|[小老阿][一-龥])"

_DATE = r"(?:19|20)\d{2}\s*[./年-]\s*\d{1,2}(?!\d)\s*月?"
_MONTH = r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?|Spring|Summer|Fall|Autumn|Winter)\s+(?:19|20)\d{2}"
_DATE = r"(?:" + _DATE + "|" + _MONTH + ")"
DATES = re.compile(_DATE + r"(?:\s*(?:[-–—~～]+|至|到)\s*(?:" + _DATE + r"|至今|现在|今|[Pp]resent))?")
SOLO = re.compile(
    r"个人项目|个人作业|独立项目|个人开发|个人作品|独立开发(?!了)|(?:这是)?我[^，。；\n]{0,8}自己做的[^，。；\n]{0,4}项目|(?<=[（(])(?i:solo)(?=[）)])|独立完成(?=\s*(?:[。.；;，,）)]|$))"
    r"|(?:我)?一(?:个)?人(?:开发|完成)|(?i:personal project|solo project)"
)
TEAM = re.compile(r"(?:[2-9]|两|三|四|五|六|多)\s*人|小组|团队|队友|组员|合作|队伍|(?i:\bteam\b)")
_META = re.compile(SOLO.pattern + "|" + TEAM.pattern + r"|课程(?:项目|设计|作业)|实验室项目|毕业设计|比赛|竞赛|实习")

SECTIONS = {
    "solo": r"个人项目|个人作品",
    "education": r"教育(?:经历|背景)?|学历|(?i:education)",
    "skills": r"专业技能|个人技能|技能(?:清单|特长)?|技术方向|(?i:(?:technical )?skills)",
    "projects": r"项目(?:经历|经验)?|项目与实习|实习经历|实习经验|工作经历|科研经历|竞赛经历|(?i:projects?|(?:work )?experience)",
    "other": r"自我评价|个人简介|获奖(?:经历|情况)?|荣誉(?:奖项)?|证书|基本信息|个人信息|联系方式|校园经历|个人简历|简历",
}
LABELS = {
    "mine": r"个人职责|本人职责|我的职责|我的工作|个人贡献|个人工作|主要职责|本人负责(?:部分|内容)?|我负责(?:的部分)?|本人工作",
    "others": r"他人职责|其他(?:成员|人|同学)(?:职责|分工|工作)?",
    "team": r"团队分工|小组分工|项目分工|分工|团队职责|小组成员|团队成员|项目成员|成员",
    "stack": r"技术栈|项目技术栈|使用技术|技术方向|(?i:tech stack)",
    "result": r"结果和依据|项目成果|成果|结果|成效|亮点",
    "desc": r"项目描述|项目简介|项目背景|项目介绍|背景|简介|描述",
    "field": r"目标岗位|求职意向|意向岗位|应聘职位|目标公司|意向公司|教育背景|教育经历|学历|专业技能|技能|姓名",
    "plain": r"职责|工作内容|主要工作",
    "role": r"我的角色|角色|担任角色",
    "meta": r"时间|起止时间|项目时间|项目周期|团队规模|团队",
}
_LABEL = re.compile(
    "^(?:" + "|".join(f"(?P<{key}>{value})" for key, value in LABELS.items()) + r")\s*(?:[:：]\s*(?P<value>.*)|$)"
)
_EXPLICIT = re.compile(r"^(?:项目(?:名称|经历)?\s*[一二三四五六七八九\d]*|作品(?:名称)?)\s*[:：]\s*(?P<name>.+)$")
_PREFIX = r"(?:团队|个人|课程|实习)项目\s*[:：]"
_NOUN = re.compile(r"(?:系统|平台|助手|工具|引擎|框架|网站|小程序|应用|服务|机器人|项目|模型|博客|社区|商城|脚本|看板|App|APP|Bot|Agent)$")
_ACTION_START = re.compile(
    r"^(?:我|本人|负责|主要|独立|参与|设计|实现|开发|编写|搭建|使用|用(?!户)|通过|把|将|优化|接入|调用|解析|部署|在(?!线)|从|并|还|团队|我们)"
)
_OWNER_START = re.compile(r"^(?:我|本人|负责)")
_BULLET = re.compile(r"^(?:[-*•]\s+|[•·●▪◆]\s*|\d{1,2}(?:[.、]\s+|、|[)）]\s*))")
# 学历行，不写学校也算。“本科毕业设计：……”是项目名。
_STUDY = re.compile(r"(?:本科|硕士|博士|研究生|专科|大专|学士)(?!(?:生)?(?:毕业(?:设计|论文|课题)|课题|创新))")
# 一行里接着写了下一个小标题：“个人职责：……。结果：……”。
_INLINE = re.compile(r"(?<=[。；;])\s*(?=(?:" + "|".join(LABELS.values()) + r")\s*[:：])")
# 项目里面自己起的小标题，不是另一个项目。
_SUBHEAD = re.compile(r"(?:难点|亮点|收获|总结|反思|内容|功能|过程|思路|方案|说明|细节|贡献|成绩|不足)$")
_SCHOOLING = re.compile(r"大学|学院|(?i:\b(?:university|college|institute of)\b)")
_DEGREE = re.compile(
    r"本科|硕士|博士|研究生|专科|大专|学士|专业|在读|大[一二三四]|研[一二三]"
    r"|(?i:\b(?:b\.?\s?sc?|m\.?\s?sc?|b\.?\s?eng|m\.?\s?eng|ph\.?\s?d|bachelor|master|undergraduate)\b)"
)


@dataclass
class Line:
    text: str
    bullet: bool = False
    level: int = 0  # Markdown标题级别
    blank_before: bool = False
    block: int | None = None  # 所在项目块
    content: bool = False  # 是项目里等着判断归属的句子
    kind: str = ""  # 所在小标题
    heading: str = ""


@dataclass
class Item:
    text: str
    label: str = ""  # 所在小标题：mine、others、team、plain
    heading: str = ""  # 小标题原文


@dataclass
class Block:
    name: str
    items: list[Item] = field(default_factory=list)
    raw: list[str] = field(default_factory=list)
    stack: str = ""
    result: str = ""
    solo: str = ""  # 标明独自完成的原词
    in_solo_section: bool = False


@dataclass
class Layout:
    projects: list[Block] = field(default_factory=list)
    education: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)


def label_of(text: str) -> tuple[str, str, str]:
    """识别“小标题：内容”。返回类别、小标题原文、内容。"""
    if not (match := _LABEL.match(text)):
        return "", "", text
    kind = next(key for key in LABELS if match[key])
    return kind, match[kind], (match["value"] or "").strip()


def section_of(text: str) -> str:
    bare = re.sub(r"^[一二三四五六七八九十]+[、.]\s*|[【】\[\]]", "", text).strip().rstrip("：:").strip()
    return next((key for key, pattern in SECTIONS.items() if re.fullmatch(pattern, bare)), "")


def clean_name(title: str) -> str:
    """项目名去掉编号、日期和说明性括号，不留半个括号。"""
    name = hit["name"] if (hit := _EXPLICIT.match(title)) else title
    name = re.sub(r"^(?:" + _PREFIX + r"|项目[一二三四五六七八九\d]+\s*[:：、.]?|[一二三四五六七八九]、)\s*", "", name)
    name = DATES.sub("", re.split(r"[。；;]", name)[0])

    def drop(match):
        inner = match[0][1:-1]
        return "" if _META.search(inner) or not re.search(r"\w", inner) else match[0]

    name = re.sub(r"（[^（）]*）|\([^()]*\)|【[^【】]*】|\[[^\[\]]*\]", drop, name)
    parts = re.split(r"[|｜\t]|\s{2,}|——|\s[-–—]\s|[，,]\s*(?=\d|[两三四五六]人|个人|独立|(?i:team of|solo))", name)
    name = next((p for p in (part.strip(" 　，,、:：-–—") for part in parts) if p), "")
    # 括号被切开时，连同残留的半个一起去掉。
    for left, right in (("（", "）"), ("(", ")"), ("【", "】")):
        if name.count(left) != name.count(right):
            name = re.split("[" + re.escape(left + right) + "]", name)[0].strip(" ，,、:：-")
    return name[:100]


def _about_him(line: Line, first: bool) -> str:
    """没有小标题时写在项目前面、说他本人的行：学历归教育经历，姓名不归任何项目。"""
    text = line.text
    if line.bullet or len(text) > 90 or _ACTION_START.match(text) and not text.startswith("在读"):
        return ""
    bare = DATES.sub("", text).strip(" ,，|｜").strip()
    if (_SCHOOLING.search(text) and (_DEGREE.search(text) or DATES.search(text))
            or _STUDY.search(text) and (DATES.search(text) or "在读" in text)) and not _NOUN.search(bare):
        return "education"
    alone = re.sub(r"[\s|｜,，/·]+", " ", text).strip()
    named = re.fullmatch("(?:" + PERSON + r")(?:的?个?人?简历)?", alone)
    return "name" if named or first and re.fullmatch(r"[A-Z][a-z]+(?: [A-Z][a-z]+){1,2}", alone) else ""


def split_title(text: str) -> tuple[str, str]:
    """标题和正文写在一行时拆开。括号里的标点属于标题。"""
    depth = 0
    for index, char in enumerate(text):
        depth += (char in "（(【") - (char in "）)】")
        if depth <= 0 and char in "。；;，" and not re.match(r"[，]\s*(?:\d|[两三四五六]人|个人|独立)", text[index:]):
            return text[:index], text[index + 1:].strip()
    return text, ""


def _cells(line: str) -> list[str]:
    return [cell.strip().replace("**", "") for cell in line.strip().strip("|").split("|")]


def _table(rows: list[list[str]]) -> list[str]:
    """表格改写成“标签：内容”的行，列名就是归属依据。"""
    head, body = rows[0], rows[1:]
    if re.fullmatch(r"项目(?:名称)?", head[0]) and body and len(head) > 2:
        out = []
        for row in body:
            pairs = list(zip(head[1:], row[1:], strict=False))
            dates = " ".join(v for k, v in pairs if re.fullmatch(r"时间|日期|起止时间", k))
            out.append(f"项目名称：{row[0]} {dates}".strip())
            out.extend(f"{k}：{v}" for k, v in pairs if v and not re.fullmatch(r"时间|日期|起止时间", k))
        return out
    if re.fullmatch(r"成员|姓名|人员", head[0]):
        return ["分工：", *(f"{row[0]}：{'，'.join(c for c in row[1:] if c)}" for row in body)]
    if all(len(row) == 2 for row in rows) and label_of(head[0])[0]:
        return [f"{a}：{b}" for a, b in rows]
    # 首行是列名时去掉，其余各行按空格拼成一行。
    if body and all(re.fullmatch(r"时间|日期|学校|专业|学历|阶段|院校", c) for c in head if c):
        rows = body
    return ["  ".join(c for c in row if c) for row in rows]


def _lines(text: str) -> list[Line]:
    flat: list[str] = []
    table: list[list[str]] = []
    for line in [*text.replace("\r\n", "\n").split("\n"), "#"]:
        if table and not line.strip():
            continue  # Word表格的每一行单独成段
        if line.strip().startswith("|") and line.count("|") >= 3:
            row = _cells(line)
            if not all(re.fullmatch(r":?-{2,}:?|", c) for c in row):
                table.append(row)
            continue
        if table:
            flat.extend(_table(table))
            table = []
        flat.append(line)
    flat.pop()  # 末尾的占位行只用来收尾最后一个表格
    out: list[Line] = []
    blank = False
    for raw in flat:
        line = raw.strip()
        if not line or re.fullmatch(r"[-=_*]{3,}", line):
            blank = True
            continue
        level = 0
        if hit := re.match(r"^(#{1,6})\s*", line):
            level, line = len(hit[1]), line[hit.end():]
        line = line.replace("**", "").strip()
        bullet = bool(_BULLET.match(line))
        for part in filter(None, map(str.strip, _INLINE.split(_BULLET.sub("", line)))):
            out.append(Line(part, bullet, level, blank))
            bullet, level, blank = False, 0, False
    # Word和部分PDF导出时每段之间都空一行，这种空行不表示换了话题。
    if len(out) > 3 and sum(line.blank_before for line in out) > 0.8 * len(out):
        for line in out:
            line.blank_before = False
    return _unwrap(out)


def _unwrap(lines: list[Line]) -> list[Line]:
    """从PDF复制的文字按版面宽度硬换行，把断开的句子接回去。"""
    out: list[Line] = []
    for line in lines:
        prev = out[-1] if out else None
        if prev and not line.blank_before and not prev.level and not line.level and not section_of(prev.text):
            head, tail = prev.text, line.text
            punct = tail[0] in "，,、。；;）)"
            new = bool(line.bullet or section_of(tail) or label_of(tail)[0] or _EXPLICIT.match(tail)
                       or DATES.search(tail) or tail.startswith(("【", "上线", "最终")))
            unfinished = head[-1] not in "。；;！!？?：:.）)" and not DATES.search(head) and not SOLO.fullmatch(head)
            wrapped = unfinished and not new and (
                head[-1] in "，,、（(和与及" or head.count("（") > head.count("）") or len(head) >= 30
                or (len(head) >= 20 and len(tail) <= 14 and tail.endswith("。"))
            )
            # 短一些的硬换行：前半是带逗号的叙述，后半开头只剩几个字就断句。提到人或“负责”的行另起。
            broken = bool(
                unfinished and not new and len(head) >= 18 and ("，" in head or "。" in head)
                and re.match(r"[^，。；：:]{1,6}[，。；]", tail)
                and not re.match(r"我|本人|他|她|负责|队友|同[学事]|组[员长]|" + PERSON, tail)
            )
            if punct or wrapped or broken:
                joiner = " " if head[-1].isascii() and head[-1].isalnum() and tail[0].isascii() else ""
                out[-1] = Line(head + joiner + tail, prev.bullet, prev.level, prev.blank_before)
                continue
        out.append(line)
    return out


def _is_title(line: Line, section: str) -> bool:
    text = line.text
    if _EXPLICIT.match(text):
        return True
    prefixed = re.match(_PREFIX, text)
    if label_of(text)[0] or not clean_name(text):
        return False
    if line.level >= 2 or re.fullmatch(r"开源(?:贡献|经历)", text):
        return True
    if line.level or line.bullet or len(text) > 90 or text.endswith(("。", "；")):
        return False
    if prefixed:
        return True
    start = _ACTION_START.match(text)
    if DATES.search(text):
        # 带日期的短行是项目名，哪怕以“设计”“部署”开头。
        named = not _OWNER_START.match(text) and len(DATES.sub("", text)) <= 40 and not re.search(r"[，。]", DATES.sub("", text))
        return (named or not start) and not re.search(r"大学|学院", text) and not (_STUDY.search(text) and not _NOUN.search(clean_name(text)))
    brackets = re.findall(r"（([^（）]*)）|\(([^()]*)\)", text)
    if len(text) <= 60 and not start and any(_META.search(a or b) for a, b in brackets):
        return True
    if section not in {"projects", "solo"} or start or len(text) > 30:
        return False
    if re.search(r"(?:大赛|竞赛|挑战赛)(?:[（(][^（）()]*[）)])?$|(?:大赛|竞赛|挑战赛)[：:]", text):
        return True
    if re.search(r"[，,：:]", text):
        return False
    return bool(_NOUN.search(text)) or line.blank_before and bool(re.search(r"[|｜]", text))


def _heads(lines: list[Line], index: int, block: Block | None, bare: bool) -> bool:
    """项目栏里单独一行的短语，下面紧跟小标题或列表，就是项目名，哪怕没写日期，也不叫什么系统、平台。"""
    line, after = lines[index], lines[index + 1] if index + 1 < len(lines) else None
    text = line.text
    if not after or line.bullet or line.level or len(text) > 30 or re.search(r"[，。；：,;:]", text):
        return False
    if _ACTION_START.match(text) or _SUBHEAD.search(text) or label_of(text)[0] or not clean_name(text) or _about_him(line, False):
        return False
    if block and not (line.blank_before and (block.items or block.stack or block.result)):
        return False
    # 已经在一个项目里时，只跟着列表的多半是它自己的小标题，除非前面的项目名也是这样写的。
    return label_of(after.text)[0] not in {"", "field"} or after.bullet and (not block or bare)


def _read(block: Block, line: Line, state: list[str], listed: bool) -> None:
    """把项目里的一行归到技术栈、结果或待判断归属的句子。state是当前小标题的类别和原文。"""
    kind, heading, value = label_of(line.text)
    if line.blank_before and not line.bullet and not kind:
        state[:] = "", ""
    block.raw.append(line.text)
    if kind == "meta" and "负责" in value:
        kind = "team"
    elif kind == "role" and re.match(r"(?:主要)?负责", value):
        kind = "mine"
    elif kind in {"meta", "role"}:
        if solo := SOLO.search(value):
            block.solo = solo[0]
        return
    if line.level and not kind:
        state[:] = "", ""
        return
    if kind:
        # 写在同一行的技术栈、描述只管这一行；写在同一行的分工小标题还管紧跟的列表。
        sticky = not value or (kind in {"mine", "others", "team"} and listed)
        state[:] = (kind, heading) if sticky else ("", "")
    else:
        kind, heading = state
    line.kind, line.heading = kind, heading
    if not value:
        return
    if kind in {"stack", "result"}:
        current = getattr(block, kind)
        setattr(block, kind, f"{current}；{value}" if current else value)
    elif kind not in {"desc", "field"}:
        # “个人作业。实现了……”这种开头先认下独立完成，后面照常读。
        if lead := re.match("(?:" + SOLO.pattern + r")\s*[。.；;，,]\s*(?=\S)", value):
            block.solo = SOLO.search(lead[0])[0]
            value = value[lead.end():]
        solo = SOLO.search(value)
        if solo and re.fullmatch(
            r"(?:本项目|该项目)?(?:为|是|由我)?[\s（(]*" + re.escape(solo[0]) + r"(?:项目)?[\s）)。.]*", value
        ):
            block.solo = solo[0]
        else:
            line.content = True
            block.items.append(Item(value, kind, heading))


def layout(text: str) -> Layout:
    lines = _lines(text)
    result = Layout(lines=lines)
    has_sections = any(section_of(line.text) for line in lines)
    section, block, state, bare = "", None, ["", ""], False
    preamble: list[Line] = []
    loose: list[int] = []  # 写在项目栏里、又在第一个项目名之前的行

    for index, line in enumerate(lines):
        if (kind := section_of(line.text)) and not (line.level >= 3 and kind == "projects"):
            section, block, state = kind, None, ["", ""]
            continue
        if section in {"education", "skills"}:
            if not (_EXPLICIT.match(line.text) or re.match(_PREFIX, line.text) or line.level):
                getattr(result, section).append(line.text)
                continue
            section = ""
        found = _is_title(line, section)
        if not found and section in {"projects", "solo"} and _heads(lines, index, block, bare):
            found = bare = True
        if found:
            title, rest = split_title(line.text) if _EXPLICIT.match(line.text) else (line.text, "")
            solo = SOLO.search(title)
            block = Block(clean_name(title), raw=[title], solo=solo[0] if solo else "",
                          in_solo_section=section == "solo")
            result.projects.append(block)
            line.block = len(result.projects) - 1
            state = ["", ""]
            if rest:
                _read(block, Line(rest), state, False)
                line.content = True
        elif section == "other":
            continue
        elif block:
            line.block = len(result.projects) - 1
            _read(block, line, state, index + 1 < len(lines) and lines[index + 1].bullet)
        else:
            preamble.append(line)
            if section:
                loose.append(index)

    # 项目前面那几行里的学历和姓名不是哪个项目的事。
    him = {id(line): about for index, line in enumerate(preamble) if (about := _about_him(line, index == 0))}
    if not result.education:
        result.education = [line.text for line in preamble if him.get(id(line)) == "education"]
    preamble = [line for line in preamble if id(line) not in him]

    for block in result.projects:
        if block.in_solo_section and not block.solo and not TEAM.search("\n".join(block.raw)):
            block.solo = "个人项目"
    if not result.projects:
        result.projects = _untitled([line for line in lines if id(line) not in him])
    elif not has_sections:
        # 没有分节的文档里，第一个项目名之前的话也属于它。
        first, extra = result.projects[0], Block("")
        state = ["", ""]
        for index, line in enumerate(preamble):
            _read(extra, line, state, index + 1 < len(preamble) and preamble[index + 1].bullet)
        first.items[:0] = extra.items
        first.raw[:0] = extra.raw
        first.stack = first.stack or extra.stack
    elif loose := [i for i in loose if id(lines[i]) not in him]:
        # 项目栏开头认不出名字的一段，单独留着等本人核对，不能因为后面有别的项目就丢掉。
        if any(lines[i].bullet or label_of(lines[i].text)[0] or _ACTION_START.match(lines[i].text) or re.search("[，。；]", lines[i].text) for i in loose):
            block, state = Block("项目经历"), ["", ""]
            for i in loose:
                lines[i].block = len(result.projects)
                _read(block, lines[i], state, i + 1 < len(lines) and lines[i + 1].bullet)
            result.projects.append(block)
    return result


# 叙述体里另起一个自己做的东西：“另外我自己业余写了一个记账小程序”。
_ANOTHER = re.compile(
    r"^(?:另外|此外|除此之外)[，,]?\s*我(?:自己)?(?:业余|课余)?(?:时间)?(?:还)?(?:写|做|开发|搭)(?:了)?(?:一?个|一套)"
    r"(?P<name>[^，。；,;]{2,20})"
)


def _untitled(lines: list[Line]) -> list[Block]:
    """整份材料没有项目标题时，按叙述顺序读取，归属仍逐句判断。"""
    top = next((line for line in lines if line.level == 1), None)
    name = clean_name(top.text) if top and not section_of(top.text) else ""
    if re.fullmatch("(?:" + PERSON + r")?\s*(?:的?个?人?简历)?", name):
        name = ""
    block = Block(name or "项目经历")
    blocks = [block]
    section, state = "", ["", ""]
    for index, line in enumerate(lines):
        if kind := section_of(line.text):
            section, state = kind, ["", ""]
            continue
        if section in {"education", "skills", "other"}:
            continue
        if line is top:
            block.raw.append(line.text)
            continue
        if hit := _ANOTHER.match(line.text):
            blocks.append(Block(hit["name"].strip()))
            block, state = blocks[-1], ["", ""]
        line.block = len(blocks) - 1
        _read(block, line, state, index + 1 < len(lines) and lines[index + 1].bullet)
    return [b for b in blocks if b.items or b.stack or b.result]
