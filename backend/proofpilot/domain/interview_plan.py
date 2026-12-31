"""用候选人确认的材料和时间组成面试，在同一场次上记录阶段变更。"""

from __future__ import annotations

import os
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from proofpilot.core.errors import StateConflictError
from proofpilot.domain import (
    approach,
    coach,
    interview_agenda,
    interview_catalog,
    interview_modules,
    interview_objectives,
    interview_topics,
    tempo,
)
from proofpilot.domain.counterfactual.feedback import review_view
from proofpilot.domain.interview_timeline import answer_positions, retracted_turn_ids


class InterviewProfile(BaseModel):
    """岗位设置只影响本场。默认不取用往期记录。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: str = Field(min_length=1, max_length=80)
    company: str = Field(default="", max_length=80)
    jd: str = Field(default="", max_length=1200)
    contribution: str = Field(default="", max_length=800)
    goal: str = Field(default="", max_length=300)
    experience: Literal["campus", "junior", "senior"] = "campus"
    difficulty: Literal["basic", "adaptive", "advanced"] = "adaptive"
    track: Literal["full", "technical", "defense", "hr", "rounds"] = "full"
    interviewer: Literal["technical", "lead", "hr", "panel"] = "technical"
    style: Literal["formal", "coaching", "pressure"] = "formal"
    language: Literal["zh", "mixed", "en"] = "zh"
    use_history: bool = Field(default=False, strict=True)


class PlanningInput(BaseModel):
    """预览与开场使用同一材料版本和画像。"""

    model_config = ConfigDict(extra="forbid")
    profile: InterviewProfile
    live: interview_modules.Format | None = None
    review_from: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    dossier_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    scan_id: str | None = Field(default=None, min_length=1, max_length=64)
    minutes: int = Field(ge=1, le=300, strict=True)
    context: coach.Selection | None = None
    evidence_mode: Literal["direct", "bounded"] | None = None
    priority_preview: str = Field(default="", max_length=1200)

    @model_validator(mode="after")
    def check_context(self):
        """新入口的上下文互斥，不能混入旧的任务历史。"""
        if self.context is None:
            return self
        if self.live is None or self.profile.use_history:
            raise ValueError("上下文选择只适用于新面试，不能同时导入旧历史。")
        if isinstance(self.context, coach.Branch) != bool(self.review_from):
            raise ValueError("继续原现场需指定唯一原题，不能同时导入其他上下文。")
        if self.review_from and getattr(self, "proposal_id", None):
            raise ValueError("原题不能使用重新生成的题面。")
        return self


class StageChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=32)
    minutes: int = Field(ge=1, le=300, strict=True)
    # 本人在开场时为本环节点选的目标项目（档案中的位置）；不填沿用默认绑定。
    project_index: int | None = Field(default=None, ge=0, le=7, strict=True)


class ConfirmedPlan(PlanningInput):
    stages: list[StageChoice] = Field(min_length=1, max_length=12)
    proposal_id: str | None = Field(default=None, min_length=32, max_length=32)
    # 开场页上本人看到并保留的几项。没发过来就是没告知过，本场不做。
    revisit: list[str] = Field(default_factory=list, max_length=3)
    slip: bool = Field(default=False, strict=True)
    check: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def check_schedule(self):
        """只接受可逐项复演的顺序和时长。"""
        if len({item.id for item in self.stages}) != len(self.stages):
            raise ValueError("每个环节只能选择一次")
        if sum(item.minutes for item in self.stages) != self.minutes:
            raise ValueError("各环节分钟数之和必须等于本场时长")
        return self


# 各组按教学目标安排优先级。仅展示有对应资料和执行入口的环节。
TRACKS = {
    "full": ("intro", "resume", "project", "knowledge", "code", "industry", "match", "questions"),
    "technical": ("project", "knowledge", "design", "code", "vibe"),
    "defense": ("intro", "resume", "design", "project", "vibe", "questions"),
    "hr": ("intro", "resume", "match", "questions"),
    "rounds": ("intro", "knowledge", "project", "code", "design", "industry", "match", "questions"),
}

HOSTS = {"technical": "技术面试官", "lead": "技术负责人", "hr": "招聘经理"}
LEVEL = {
    "basic": "从一个具体例子讲起",
    "adaptive": "先厘清实现，再根据回答追问边界",
    "advanced": "重点讨论规模、故障条件和取舍",
}
EXPERIENCE = {"campus": "在校或应届", "junior": "初入职场", "senior": "有项目主导经验"}
STYLE = {
    "formal": "正式面试，不提供解法",
    "coaching": "辅导练习，可解释思路和具体改进",
    "pressure": "压力面试，用简短质疑检验论据，不贬低候选人",
}
LANGUAGE = {"zh": "中文", "mixed": "中英交替提问，允许混合回答", "en": "用英文提问和回应，保留原文证据"}
PRACTICAL = {"code", "vibe"}
NO_TASK = ("这个环节没有题面，可以换到下一环节或结束面试。",
           "There is no task here. You can move on or finish the interview.")


def available_practice(plan):
    """只有本场选过的实战模式才可邀请。"""
    return [s["id"] for s in plan["stages"] if s["id"] in PRACTICAL]


def prior_context(records):
    """只调取上次完成场次的待核实事项及其原轮次标识。"""
    last = next(
        (
            r.data
            for r in reversed(records)
            if r.kind == "event" and r.data.get("action") == "studio_interview" and r.data["status"] == "finished"
        ),
        None,
    )
    if not last:
        return None
    withdrawn = retracted_turn_ids(records)
    corrected = {
        r.data.get("correction_of")
        for r in records
        if r.kind == "counterfactual_turn"
        and r.data.get("session_id") == last["session_id"]
        and r.data.get("correction_of")
    }
    corrected.update(
        r.data["decision"]["reference"]
        for r in records
        if r.kind == "counterfactual_turn" and r.data.get("session_id") == last["session_id"]
        and (r.data.get("decision") or {}).get("link") == "addressed"
        and r.data["decision"].get("reference")
    )
    seen = set()
    for row in reversed(records):
        turn = row.data
        if row.kind != "counterfactual_turn" or turn.get("session_id") != last["session_id"]:
            continue
        if row.id in corrected or (last["session_id"], row.id) in withdrawn or turn.get("next_action") == "wait":
            continue
        topic = (turn.get("stage_id"), turn.get("probe_id"), turn.get("probe_index"))
        if topic in seen:
            continue
        seen.add(topic)
        if gaps := review_view(turn).get("gaps"):
            return {"session_id": last["session_id"], "turn_id": row.id, "gap": gaps[0][:240]}
    return None


def material(profile, scan, records, dossier_id=None):
    """把本场自述、示例与原始扫描分开，保留可回读标识。"""
    claims = [a["claim"] for a in (scan or {}).get("audits", []) if a.get("claim")]
    claim = profile.contribution or "\n".join(claims)
    extra = {}
    if dossier_id:
        saved = next((r for r in reversed(records) if r.kind == "dossier"), None)
        if not saved or saved.id != dossier_id or saved.data.get("scan_id") != (scan or {}).get("scan_id"):
            raise StateConflictError("材料已更新，请回到档案确认本场内容。")
        dossier = saved.data
        if (scan or {}).get("evidence_origin") == "example" and not dossier.get("example"):
            raise StateConflictError("该档案仍引用旧示例，请返回移除示例源码后再开始。")
        if any(dossier[k] != getattr(profile, k) for k in ("role", "company", "jd")):
            raise StateConflictError("本场岗位与档案不一致，请确认投递目标。")
        project = next((p for p in dossier["projects"] if (p.get("contribution") or "").strip()), {})
        matches = [p for p in dossier["projects"] if p.get("repository_scan") and
                   p["repository_scan"] == (scan or {}).get("scan_id")]
        if matches:
            project = next((p for p in matches if p.get("contribution") == profile.contribution), matches[0])
        claim = project.get("contribution", "")
        extra = {"dossier_id": dossier_id, "dossier": dossier}
        sources = {}
        for item in dossier["projects"]:
            if not (ref := item.get("repository_scan")):
                continue
            record = next((r for r in records if r.id == ref and r.kind == "studio_scan"), None)
            if not record or not (projection := interview_catalog.pinned_source(record)):
                raise StateConflictError("绑定的项目版本已不可用，请重新选择。")
            sources[interview_catalog.project_id_for(item)] = projection
        if sources:
            extra["project_sources"] = sources
        if scope := (scan or {}).get("read_scope", {}).get("scope"):
            extra["read_scope"] = scope
        version = (scan or {}).get("source_file_sha256") or (scan or {}).get("commit")
        excerpts = []
        for audit in (scan or {}).get("audits", []):
            for piece in audit.get("evidence", [])[:2]:
                if piece.get("excerpt") and (not piece.get("commit") or piece["commit"] == version):
                    excerpts.append({"path": piece["path"], "line": piece.get("line_start"),
                                     "excerpt": piece["excerpt"][:420]})
        extra["code_evidence"] = excerpts[:4]
        # 每条主张各有一份审计与证据；证据跟着找到它的主张归属到项目，不把所有证据汇成一池。
        extra["code_audits"] = [
            {"claim": audit["claim"], "evidence": [
                {"path": piece["path"], "line": piece.get("line_start"), "excerpt": piece["excerpt"][:420]}
                for piece in audit.get("evidence", [])[:2] if piece.get("excerpt")
                and (not piece.get("commit") or piece["commit"] == version)]}
            for audit in (scan or {}).get("audits", []) if audit.get("claim")
        ][:12]
    return {
        **extra,
        "scan_id": scan["scan_id"] if scan else None,
        "origin": scan["evidence_origin"] if scan else "role",
        "repository": scan["repository"] if scan else "",
        "commit": (scan or {}).get("source_file_sha256") or (scan or {}).get("commit") or "",
        "claim": claim[:800],
        "previous": prior_context(records) if profile.use_history else None,
    }


_ITEM = re.compile(r"^\s*(?:[-•·*●■]+|[（(]?[\d一二三四五六七八九十]{1,3}[.、．)）])\s*")
_SECTION = re.compile(r"^[^：:，。]{0,12}(?:职责|内容|描述|要求|资格|条件|加分项?)\s*(?:[：:]\s*|$)")
_POSITION = re.compile(r"(?:工程师|研究员|架构师|科学家|实习生|专家|经理|岗位?)(?:\s*[（(][^（）()]*[）)])?$")
_ASKS = re.compile(r"负责|参与|开发|搭建|设计|维护|优化|落地|熟悉|掌握|了解|理解|具备|精通|经验|能力|能讲")


def one_need(jd: str) -> str:
    """题面里引用的那一条要求。招聘信息开头常是公司名和岗位名，整段塞进一句话没法听。"""
    if len(jd) <= 100 and "\n" not in jd:
        return jd
    for line in re.split(r"[\n。；;]", jd):
        text = _ITEM.sub("", _SECTION.sub("", _ITEM.sub("", line)).strip()).strip()
        if len(text) >= 6 and _ASKS.search(text) and not _POSITION.search(text):
            return text[:100]
    return ""


def catalog(profile, source, scan, labs, *, live=False, practice="auto", explicit_modes=()):
    """题面从已确认材料生成。无仓库时保留岗位、口述和独立训练。"""
    role = profile.role
    jd = one_need(profile.jd) or role
    claim = next(iter(source["claim"].splitlines()), "")[:120]
    demo = source["origin"] == "example"
    company = profile.company or "目标团队"
    previous = source["previous"]
    probes = (scan or {}).get("counterfactual_probes", [])
    choices = []

    def add(key, title, weight, reason, opening, english, *, lab=None):
        if key in {"intro", "knowledge", "project", "code"}:
            panel, round_name = "technical", "技术一面"
        elif key in {"resume", "design", "vibe", "industry"}:
            panel, round_name = "lead", "技术二面"
        else:
            panel, round_name = "hr", "综合面"
        multi = profile.track == "rounds" or profile.interviewer == "panel"
        host = HOSTS[panel if multi else profile.interviewer]
        use_en = profile.language == "en" or (profile.language == "mixed" and key in {"intro", "industry", "match"})
        item = dict(
            id=key,
            title=title,
            weight=weight,
            reason=reason,
            host=host,
            opening=english if use_en and key != "project" else opening,
        )
        if profile.track == "rounds":
            item["round"] = round_name
        if key == "intro":
            item.update(interview_modules.INTRO_MINUTES)
        if lab:
            item.update(lab_id=lab, lab_title=labs[lab]["title"])
        if dossier := source.get("dossier"):
            project = next(iter(dossier["projects"]), {})
            name = project.get("name", "")
            if not use_en:
                if key == "knowledge" and source.get("code_evidence"):
                    location = source["code_evidence"][0]["path"].rsplit("/", 1)[-1]
                    item["opening"] = f"我在项目里看到了{location}。结合这个文件，讲讲一个容易出错的边界条件。"
                elif key == "design" and name:
                    item["opening"] = f"假设{name}的请求量提高十倍，你最先检查哪里？为什么？"
                elif key == "match":
                    item["opening"] = f"你为什么考虑{profile.company or '这家公司的'}{profile.role}岗位？举一个你和团队协作的例子。"
        choices.append(item)

    add(
        "intro",
        "自我介绍",
        3,
        f"先听你介绍自己，重点是和{role}相关的经历。",
        interview_modules.intro_opening(role),
        interview_modules.intro_opening(role, english=True),
    )
    if claim:
        opening = (
            f"样例里写了「{claim}」。如果让你核实这件事，你会先看什么？"
            if demo and not profile.contribution
            else f"你提到「{claim}」。这里面有哪个决定是你自己做的？"
        )
        add(
            "resume",
            "经历追问",
            5,
            "把项目描述和个人贡献分开，核对可以举证的部分。",
            opening,
            f"How would you verify this statement, distinguishing personal work from team results? “{claim}”",
        )
    if probes:
        add(
            "project",
            "项目深挖",
            15,
            f"结合{source['repository'][:62]}的{len(probes)}道源码题核对推理。",
            probes[0]["question"],
            "",
        )
    gap = previous and previous["gap"]
    subject = profile.goal[:100] or (claim if not demo or profile.contribution else "") or jd
    add(
        "knowledge",
        "专业知识",
        9,
        "复查上次未讲清的条件。" if gap else f"围绕「{subject[:52]}」讨论失效条件。",
        f"上次咱们聊到「{gap}」。这次你会拿什么例子来验证？"
        if gap
        else f"聊聊「{subject}」吧。挑一个你熟悉的机制，什么情况下它会失效？",
        f"Describe a failure mode and how you would detect it for this topic: {gap or subject}.",
    )
    if not gap:
        choices[-1]["objective"] = "failure_mode"
    add(
        "design",
        "系统设计",
        12,
        "用白板讲清组件边界、失败路径和取舍。",
        f"假设咱们要把「{jd}」做出第一版。能带我走一遍请求从进来到返回的过程吗？",
        f"Sketch a minimal system for {jd}. Trace a request across the components.",
    )
    train = [key for key, task in labs.items() if task.get("split") == "train" and task.get("kind") == "python"]
    # 一份源码可能有多个已核实的题域。按扫描顺序取首个有训练题的域，不改变原题顺序。
    available = {labs[key].get("skill_id") for key in train}
    skill = next((p["skill_domain"] for p in probes if p.get("skill_domain") and p["skill_domain"] in available), None)
    matched = [key for key in train if labs[key].get("skill_id") == skill] if skill else []
    # 只有本人显式选择实战才可用通用训练题，优先选前置要求最少的题并在预览中显示题名。
    explicit = set(explicit_modes) | ({practice} if practice in PRACTICAL else set())
    if matched or (train and explicit):
        first = matched[0] if matched else min(train, key=lambda key: len(labs[key].get("prerequisite", ())))
        second = first if live or source.get("dossier_id") else next((key for key in matched if key != first), first)
        for key, lab, title, reason in (
            ("code", first, "代码实战", "先独立预测，再用一次运行验证。"),
            ("vibe", second, "Vibe Coding", "考察任务拆分、审核AI建议和补测的能力。"),
        ):
            if not matched and key not in explicit:
                continue
            topic = labs[lab]["title"]
            add(
                key,
                title,
                12,
                reason,
                f"接下来看这道题，「{topic}」。先不急着写代码，你最想验证哪种情况？"
                if key == "code"
                else f"这次要做的是「{topic}」。如果和编码助手一起做，你会怎么分工和验收？",
                f"Before opening “{topic}”, what would you test first and why?",
                lab=lab,
            )
    add(
        "industry",
        "技术生态",
        6,
        "结合本项目锁定的openJiuwen 0.1.19.post3讨论编排选型。",
        "用openJiuwen做工具调用时，你怎么判断哪一步该写进固定流程，哪一步让智能体自己决定？",
        "Where would you draw the line between a fixed Workflow and a ReActAgent in openJiuwen?",
    )
    add(
        "match",
        "岗位匹配",
        5,
        f"用具体经历回应{company}的岗位需求。",
        f"这个岗位看重「{jd}」。你做过的哪件事最能说明你适合这个岗位？",
        f"What evidence would you show {company} for this requirement: {jd}?",
    )
    add(
        "questions",
        "候选人反问",
        4,
        "了解协作方式与岗位预期，练习双向沟通。",
        f"我这边的问题差不多了。关于{company}或这个岗位，你还有什么想问我的？",
        f"What would you like to ask about the {role} position at {company}?",
    )
    return choices


def allocate(stages, minutes):
    """按权重分配。自我介绍有上下限，先定下它，其余环节再分剩下的时间。"""
    parts = _share(stages, minutes)
    for i, item in enumerate(stages):
        rest = [s for s in stages if s is not item]
        wanted = min(max(parts[i]["minutes"], item.get("min_minutes", 1)), item.get("max_minutes", minutes),
                     minutes - len(rest))
        if rest and wanted != parts[i]["minutes"]:
            others = _share(rest, minutes - wanted)
            return [*others[:i], {"id": item["id"], "minutes": wanted}, *others[i:]]
    return parts


def _share(stages, minutes):
    """每个环节至少一分钟，余量按权重和最大余数分配。"""
    extra = minutes - len(stages)
    total = sum(s["weight"] for s in stages)
    parts = [divmod(s["weight"] * extra, total) for s in stages]
    ranking = sorted(range(len(parts)), key=lambda i: -parts[i][1])
    winners = set(ranking[: extra - sum(x for x, _ in parts)])
    return [{"id": item["id"], "minutes": 1 + parts[i][0] + int(i in winners)} for i, item in enumerate(stages)]


def recommend(request, source, choices, suggestion=None):
    """在已知时长里先保留目标环节，短场次不强加实战。"""
    profile = request.profile
    options = {item["id"]: item for item in choices}
    if request.live:
        selected = interview_modules.recommended_ids(request, source, choices)
        return allocate([options[key] for key in selected], request.minutes)
    keys = [key for key in TRACKS[profile.track] if key in options]
    focus = suggestion and suggestion["focus"]
    if focus and focus not in keys:
        keys.append(focus)
        keys.sort(key=list(options).index)
    if not keys:
        keys = ["knowledge"]
    if request.minutes < 20:
        keys = [key for key in keys if key not in PRACTICAL] or ["knowledge"]
    if profile.track == "rounds":
        order = ["技术一面", "技术二面", "综合面"]
        keys.sort(key=lambda key: order.index(options[key]["round"]))
    if profile.experience == "senior" and profile.track == "full" and "design" not in keys:
        keys.insert(keys.index("knowledge"), "design")
    limit = min(len(keys), max(1, request.minutes // 5 + (request.minutes >= 10)))
    priorities = [
        focus,
        "knowledge" if source["previous"] else None,
        "match" if profile.track == "hr" else "project",
        "design" if profile.experience == "senior" else None,
        "resume" if source["claim"] else "knowledge",
        "intro",
        "knowledge",
        "design",
        "questions",
    ]
    keep = list(dict.fromkeys(key for key in priorities + keys if key in keys))[:limit]
    selected = [options[key] for key in keys if key in keep]
    return allocate(selected, request.minutes)


def planning_material(request,scan,records):
    """明确选择原题后，只恢复同一投递已结束场次的问题，不把旧回答当成本次发言。"""
    source=material(request.profile,scan,records,request.dossier_id)
    if request.live and not request.dossier_id and getattr(request, "priority_preview", ""):
        # 预览仅用于安排目标，开场必须以本人确认的档案为准。
        source["preview_priority"] = request.priority_preview.strip()
    if request.live and not request.dossier_id and not request.profile.contribution.strip():
        # 扫描主张可能只有 assert 或文件名，不能靠它给用户安排“本人经历”。
        source["claim"] = ""
    if not request.review_from:
        return source
    if not request.live or request.live.kind!="challenge" or request.minutes!=3:
        raise StateConflictError("原题加练使用3分钟单题模式。")
    row=next((r for r in records if r.id==request.review_from and r.kind=="counterfactual_turn"),None)
    if not row:
        raise StateConflictError("原题不在当前投递中。")
    from proofpilot.domain.reporting.interview_notes import declined_answer

    t=row.data
    sid=t.get("session_id")
    valid=sid and any(r.kind=="event" and r.data.get("action")=="studio_interview" and
                      r.data.get("session_id")==sid and r.data.get("status")=="finished" for r in records)
    invalidated=any(r.kind=="counterfactual_turn" and r.data.get("correction_of")==row.id for r in records)
    if (not valid or invalidated or (sid,row.id) in retracted_turn_ids(records)
        or t.get("stage_id") not in {"intro","knowledge","project","resume","design","industry","match"}
        or t.get("next_action")=="wait" or t.get("control") and not declined_answer(t)
        or (t.get("decision") or {}).get("intent")=="rephrase"):
        raise StateConflictError("请选择已完成面试中有效的口头问题。")
    if t["stage_id"]=="project" and t.get("scan_id")!=source["scan_id"]:
        raise StateConflictError("项目源码版本已变化。可回到复盘直接重答原题。")
    source["rehearsal"]={"turn_id":row.id,"session_id":sid,"stage_id":t["stage_id"],
                         "question":_bare_question(t["question"],sid,records)}
    return source


def _bare_question(question,sid,records):
    """环节第一问前面的接话是回应上一段的，单独拿这题重练时不带。"""
    said=next((h["lead_in"] for r in records if r.kind=="event" and r.data.get("session_id")==sid
               and (h:=r.data.get("handoff") or {}).get("lead_in") and question.startswith(h["lead_in"])),"")
    return question.removeprefix(said)


def _allocated(request, source, choices):
    """本人没点名时，各环节聊哪个项目。接着上一场答、按方案出题的沿用原来的项目。"""
    if not request.live or request.review_from or getattr(request, "proposal_id", None) or source.get("rehearsal"):
        return {}
    projects = (source.get("dossier") or {}).get("projects", [])
    reading = next((i for i, p in enumerate(projects) if source.get("scan_id") and p.get("repository_scan") == source["scan_id"]), None)
    return interview_objectives.spread(projects, request.profile.model_dump(),
                                       reading if any(c["id"] == "project" for c in choices) else None)


def plan_catalog(request, source, scan, labs):
    """预览和开场从同一份可选环节派生。"""
    # 确认过的环节也是显式选择，含没有单独提交practice字段的旧版计划。口述优先。
    explicit_modes = (
        {stage.id for stage in request.stages if stage.id in PRACTICAL}
        if isinstance(request, ConfirmedPlan) and (not request.live or request.live.practice == "auto")
        else set()
    )
    choices = catalog(
        request.profile,
        source,
        scan,
        labs,
        live=bool(request.live),
        practice=request.live.practice if request.live else "auto",
        explicit_modes=explicit_modes,
    )
    options = interview_modules.live_catalog(request, source, choices, _allocated(request, source, choices))
    if old := source.get("rehearsal"):
        entry=next((s for s in options if s["id"]==old["stage_id"]),None)
        if not entry:
            raise StateConflictError("当前档案缺少原题所需材料。请检查项目或取消加练。")
        # 原题引了他收回的话，去掉以后不成一问，就用这个环节平常的开场。
        return [{**entry,"opening":old["question"] or entry["opening"],"reason":"按上一场的原问题重新作答。" if old["question"] else entry["reason"]}]
    return options


def settled_catalog(request, source, scan, labs, choices):
    """叠过本人的选择再定题面：停用、撤回的项目不点名，有别的项目聊别的，没有就问不点名的题。返回环节、叠过的请求和材料。"""
    from proofpilot.domain import casefile

    full = plan_catalog(request, source, scan, labs)
    request, seen, scan = casefile.planned(choices, request, source, scan)
    if seen is source:
        return full, request, seen
    usual = {**seen, "rehearsal": None} if seen.get("rehearsal") else seen
    named = {s["id"]: s for s in plan_catalog(request, usual, scan, labs)}
    if seen.get("rehearsal"):
        return [{**s, "opening": s["opening"] if source["rehearsal"]["question"] else named.get(s["id"], _unnamed(s, request))["opening"]} for s in full], request, seen
    return [named.get(s["id"]) or _unnamed(s, request) for s in full if s["id"] in named or s["id"] in interview_catalog.PROJECT_STAGES], request, seen


def _unnamed(stage, request):
    english = request.profile.language == "en"
    opening = {"resume": interview_modules.resume_opening("", ""), "design": interview_modules.design_opening("")}.get(stage["id"], stage["opening"])
    return {**stage, "project_name": "", "opening": interview_modules.english_opening(stage["id"]) if english and stage["id"] in {"resume", "design"} else opening}


def build_plan(request: ConfirmedPlan, scan, labs, records, rulings=None):
    """服务端复原可选项，客户端只选择环节和时长，不提交题面和权限。

    rulings是本人在案卷里的选择。题面和要聊的项目照它定，冻结进计划的仍是原材料。"""
    source = planning_material(request,scan,records)
    candidates, view, seen = settled_catalog(request, source, scan, labs, rulings or {})
    choices = {s["id"]: s for s in candidates}
    missing = next((s.id for s in request.stages if s.id not in choices), None)
    if missing:
        title = interview_modules.TITLES.get(missing, missing)
        reason = "请补充本人分工，或移除这个环节。" if missing == "resume" else "请重新选择。"
        raise StateConflictError(f"有环节不适用于当前材料（{title}），{reason}")
    proposal = None
    if request.proposal_id:
        proposal = next(
            (r.data for r in records if r.id == request.proposal_id and r.kind == "interview_proposal"), None
        )
        if not proposal or proposal["profile"] != request.profile.model_dump() or proposal["material"] != source or proposal.get("settled", seen) != seen:
            raise StateConflictError("方案使用的材料或偏好已变化，请重新生成")
        apply_suggestion(choices[proposal["focus"]], proposal)
    selected = [{**choices[s.id], "minutes": s.minutes} for s in request.stages]
    english = request.profile.language == "en"
    if request.live:
        for index, item in enumerate(selected):
            if item["id"]=="resume" and index==0 and not request.review_from:
                if not english and not seen.get("dossier", {}).get("projects"):
                    item["opening"] = coach.PROJECT_CHOICE
            if item["id"] == "project":
                probe = scan["counterfactual_probes"][0]
                item["probe"] = {key:probe.get(key) for key in ("probe_id", "path", "symbol", "line_start", "line_end",
                    "question", "unified_diff", "before_code", "after_code", "skill_domain",
                    "mutation_type","lab_prompt","assessment_snapshot")}
                if english:
                    # 核对原函数时按冻结题面比对，两处一起换。
                    item["opening"] = item["probe"]["question"] = interview_modules.english_source_question(probe.get("mutation_type"))
            if item["id"] in PRACTICAL:
                task = labs[item["lab_id"]]
                item["task_summary"] = task.get("prompt", "").strip()
                if not item["task_summary"]:
                    item["opening"] = NO_TASK[english]
    # 开场时把目标项目写进环节；客户端只选环节，绑定由服务端决定。
    choices_by_stage = {s.id: s.project_index for s in request.stages if s.project_index is not None}
    # 他点的是档案里的位置，停用的项目拿掉以后位置要重算。点到停用的就当没点。
    everything, catalog_view = (interview_catalog.build(m, request.profile.model_dump()) for m in (source, seen))
    place = {p.project_id: i for i, p in enumerate(catalog_view.projects)}
    moved = {i: place.get(p.project_id) for i, p in enumerate(everything.projects)}
    choices_by_stage = {key: moved.get(i, i) for key, i in choices_by_stage.items() if moved.get(i, i) is not None}
    if seen.get("project_sources") and seen.get("scan_id"):
        matched = [i for i, p in enumerate(seen["dossier"]["projects"])
                   if p.get("repository_scan") == seen["scan_id"]]
        if matched:
            choices_by_stage["project"] = next((i for i in choices_by_stage.values() if i in matched), matched[0])
    selected = interview_catalog.bind_stages(
        selected, catalog_view, chosen={**_allocated(view, seen, candidates), **choices_by_stage})
    for item in selected:
        name = item.get("project_name")
        if not name or not catalog_view.same_names:
            continue
        peers = [p for p in catalog_view.projects if p.name == name]
        if len(peers) > 1 and (project := catalog_view.entry(item["project_id"])):
            number = next(i for i, p in enumerate(everything.projects, 1) if p.project_id == project.project_id)
            item["project_label"] = f"档案第{number}项「{name}」"
    if request.live and not (request.review_from or request.proposal_id):
        for option, item in zip(request.stages, selected, strict=True):
            if option.project_index is None:
                continue
            if option.id not in interview_catalog.PROJECT_STAGES or option.project_index >= len(source.get("dossier", {}).get("projects", [])):
                raise StateConflictError("项目已变化，请重新选择本场项目。")
            if moved.get(option.project_index) is None:
                continue
            name = item.get("project_label") or item["project_name"]
            if option.id == "intro":
                item["opening"] = interview_modules.intro_opening(request.profile.role, name, english=english)
            elif english:
                item["opening"] = interview_modules.english_opening(option.id, name)
            else:
                item["opening"] = {
                    "resume": f"在{name}里，你做过哪项重要取舍？",
                    "design": interview_modules.design_opening(name),
                }[option.id]
    objectives = []
    if request.live:
        objectives = interview_objectives.plan_objectives(view.profile.model_dump(), seen, request.minutes)
        interview_objectives.bind(selected, objectives, english=english,
                                  preserve_opening=bool(request.review_from or request.proposal_id))
    if request.evidence_mode == "bounded" and (
        not request.live or request.review_from or os.getenv("STUDIO_EVIDENCE_SELECTION") != "1"
        or not request.dossier_id or source["origin"] == "example"
    ):
        raise StateConflictError("本场不满足补充取证条件，请改用直接阅读。")
    policy = os.getenv("STUDIO_INTERACTION_POLICY", "host-v2")
    if policy not in {"host-v1", "host-v2", "host-v3", "host-v4"}:
        raise StateConflictError("未识别的面试互动版本，请核对服务配置。")
    return {
        **({"live": request.live.model_dump(), "objectives": objectives,
            "interaction_policy": policy,
            "evidence_mode": request.evidence_mode or "direct",
            "counterexample_policy": os.getenv("STUDIO_COUNTEREXAMPLE_POLICY", "baseline"),
            "agenda_policy": (
            "outline" if os.getenv("STUDIO_ADAPTIVE_AGENDA") == "0" else interview_agenda.POLICY_VERSION
        )} if request.live else {}),
        "profile": request.profile.model_dump(),
        "material": source,
        "proposal_id": request.proposal_id,
        "stages": selected,
    }


def apply_suggestion(item, proposal):
    """保留建议依据。源码与实战题面由原任务控制。"""
    item.pop("objective", None)
    item.update(reason=proposal["reason"], weight=max(12, item["weight"] * 2), opening=proposal["opening"])


def plan_for(records, clock):
    """场次计划在启动事务中只保存一次。"""
    if not clock or "stage_index" not in clock:
        return None
    plan = next(
        (row.data for row in records if row.kind == "interview_plan" and row.data["session_id"] == clock["session_id"]),
        None,
    )
    if not plan:
        raise StateConflictError("未找到本场已确认的计划")
    # 旧场没有按场授权，不因管理员后来开放取证而自动开启。
    if "evidence_mode" not in plan and os.getenv("STUDIO_EVIDENCE_SELECTION") == "1":
        plan = {**plan, "evidence_mode": "direct"}
    sources = dict(plan["material"].get("project_sources") or {})
    for row in records:
        if row.kind != "counterfactual_turn" or row.data.get("session_id") != clock["session_id"]:
            continue
        confirmed = (row.data.get("decision") or {}).get("confirmed_source")
        if not confirmed:
            continue
        scan = next((r for r in records if r.id == confirmed["scan_id"] and r.kind == "studio_scan"), None)
        if scan and (projection := interview_catalog.pinned_source(scan)):
            sources[confirmed["project_id"]] = projection
    if sources:
        plan = {**plan, "material": {**plan["material"], "project_sources": sources}}
    amendments = clock.get("exercise_choices") or {}
    opening = clock.get("handoff") or {}
    minutes = clock.get("minutes") or {}  # 面试途中重新分过的时间
    if amendments or opening or minutes:
        stages = [{**s, **amendments.get(s["id"], {}), **({"minutes": minutes[s["id"]]} if s["id"] in minutes else {})}
                  for s in plan["stages"]]
        stage = stages[clock["stage_index"]]
        if opening.get("stage_id") == stage["id"]:
            stage["opening"] = opening["line"]
            if opening.get("lead_in"):
                stage["lead_in"] = opening["lead_in"]
            if opening.get("invitation"):
                stage["entry_turn_id"] = opening["turn_id"]
            # 备好的第一问可能落在另一个项目上，进环节时已经一起定下。
            held = (clock.get("prep") or {}).get(stage["id"]) or {}
            if "project_id" in held:
                stage.update(project_id=held["project_id"], project_name=held["project_name"])
                stage.pop("objective_ref", None)  # 原先按关键词配的考察点对的是换掉的那句
        plan = {**plan, "stages": [s for s in stages if s["minutes"]]}  # 分到0分钟的，是时间不够让出来的
    return _keep_closing(plan, clock, records)


_ROUND = 60  # 不够这么多秒，就开不了一个新环节
_TYPICAL = (45, 150)  # 估他下一答要多久时的上下限
_WINDOW = 75  # 转场时本来就会给下一答留出的秒数


def _keep_closing(plan, clock, records):
    """答完这一问就只够反问时，中间没开始的环节让出来，下一段直接是反问。

    只看已保存的轮次，不看当前钟点：提前准备、正式提交和刷新页面算出来的是同一份安排。
    """
    stages, index = plan["stages"], clock["stage_index"]
    between = stages[index + 1:-1]
    if (not plan.get("live") or clock["status"] == "finished" or clock.get("challenge") or stages[-1]["id"] != "questions"
            or index >= len(stages) - 1 or not between):
        return plan
    turns = [r.data for r in records if r.kind == "counterfactual_turn" and r.data.get("session_id") == clock["session_id"] and r.data.get("end_elapsed")]
    if not turns:
        return plan
    # 动手题占的时间记在场次快照里，不在回答里。
    left = clock["duration_minutes"] * 60 - max(clock.get("elapsed_seconds") or 0, *(t["end_elapsed"] for t in turns))
    spent = [t["answer_seconds"] for t in turns[-4:] if t.get("answer_seconds")]
    answer = max(_TYPICAL[0], min(_TYPICAL[1], sum(spent) / len(spent))) if spent else _ROUND
    if left - answer - 60 * stages[-1]["minutes"] >= min(_ROUND, 30 * between[0]["minutes"]):
        return plan
    return {**plan, "stages": [*stages[:index + 1], stages[-1]], "given_up": [{k: s[k] for k in ("id", "title", "minutes")} for s in between]}


def upcoming_exercises(plan, index, labs):
    """候选题只包括训练集，排除本场已有的题和复测题。"""
    stages = plan["stages"]
    if index+1 >= len(stages) or stages[index+1]["id"] not in PRACTICAL:
        return {}
    if stages[index]["id"] in PRACTICAL | {"questions","project"}:
        return {}
    used = {s.get("lab_id") for s in stages}
    return {k:v for k,v in labs.items() if k not in used and v.get("split")=="train"
            and v.get("kind")=="python" and not v.get("independent_retest")}


def choose_exercise(plan, clock, turns, turn_id, labs):
    """由原场最近回答和服务端题库生成新题面。候选人单独确认，不打开工作台。"""
    index=clock["stage_index"]
    allowed=upcoming_exercises(plan,index,labs)
    turn = next((t for t in reversed(turns) if t.get("session_id")==clock["session_id"]),None)
    if not turn or turn["turn_id"]!=turn_id or turn.get("stage_id")!=plan["stages"][index]["id"]:
        raise StateConflictError("换题建议已过期，请核对本场最新回答。")
    selection=turn.get("suggestion") or {}
    lab=selection.get("lab_id")
    if lab not in allowed or turn.get("retracted") or turn.get("oral_only"):
        raise StateConflictError("本轮没有可接受的换题建议。")
    stage=plan["stages"][index+1]
    item=allowed[lab]
    if item["title"] != selection.get("title") or selection.get("stage_id")!=stage["id"]:
        raise StateConflictError("可选题目已经更新，请按原方案继续。")
    title=item["title"]
    if plan["profile"]["language"]=="en":
        question=f"Let's test your last explanation with “{title}”. Which outcome would you check first?"
    elif stage["id"]=="vibe":
        question=f"你选择用「{title}」继续验证。你会怎样检查助手的修改？"
    else:
        question=f"你选择用「{title}」继续验证。请先预测一个能检验刚才说法的结果。"
    return {
        **clock.get("exercise_choices",{}),
        stage["id"]:{"lab_id":lab,"lab_title":title,"opening":question,"task_summary":item.get("prompt", "").strip(),
                     "reason":f"沿用你刚才的说法「{turn['retained_quote'][:90]}」，通过这道训练题继续核对。",
                     "origin_turn_id":turn_id},
    }


def current_stage(plan, clock):
    return plan["stages"][clock["stage_index"]]


def stage_progress(clock, plan, elapsed, turns):
    """以服务端活动时钟计算各阶段进度，实战暂停时间独立记录。"""
    index = clock["stage_index"]
    history = clock["stage_history"]
    stage = current_stage(plan, clock)
    related = [t for t in turns if t.get("stage_id") == stage["id"] and t.get("session_id") == clock["session_id"]]
    spent = max(0, int(elapsed - clock["stage_start"]))
    remaining = max(0, clock["duration_minutes"] * 60 - elapsed)
    planned = sum(s["minutes"] for s in plan["stages"][index:])
    budget = int(max(0, clock["duration_minutes"] * 60 - clock["stage_start"]) * stage["minutes"] / planned)
    if plan.get("live") and plan["stages"][-1]["id"] == "questions":
        # 提前转场节约的时间只分给实质讨论。反问按配置的时长建议收尾，仍可超时补充。
        reserved_minutes = plan["stages"][-1]["minutes"]
        reserve = reserved_minutes * 60
        available = max(0, clock["duration_minutes"] * 60 - clock["stage_start"] - reserve)
        substantive = planned - reserved_minutes
        if index + 2 == len(plan["stages"]):
            # 反问前的最后一段。他一答常说得很长的，早一点收住，免得最后一答把反问的时间说完。
            spoken = [t["answer_seconds"] for t in turns[-4:] if t.get("session_id") == clock["session_id"] and t.get("answer_seconds")]
            if spoken:
                available = max(0, available - max(0, min(_TYPICAL[1], sum(spoken) / len(spoken)) - _WINDOW))
        if stage["id"] == "questions":
            budget = min(budget, reserve)
        elif substantive:
            budget = int(available * stage["minutes"] / substantive)
    last = related[-1] if related else {}
    if spent >= budget:
        message = (
            "本场预计时间已到，可以收尾或延长。"
            if not remaining
            else "已到本环节建议时间，可以收尾或继续补充。"
            if index + 1 == len(plan["stages"])
            else "这个环节已到预计时间，可以转场或继续补充。"
        )
    elif last.get("next_action") == "advance":
        message = (
            "这一点已经讲清，可以进入下一环节。"
            if index + 1 < len(plan["stages"])
            else "这一点已经讲清，可以结束面试。"
        )
    else:
        message = ""
    return {
        "plan": plan,
        "index": index,
        "history": history,
        "spent_seconds": spent,
        "remaining_seconds": remaining,
        "budget_seconds": budget,
        "advice": message,
    }


def move_stage(clock, plan, elapsed, turns, *, finishing=False, skip_to=None):
    """记录真实发生的阶段；未作答的环节明确记为跳过。"""
    if not finishing and (clock["status"] != "running" or clock.get("challenge")):
        raise StateConflictError("恢复面试后才能切换环节")
    index = clock["stage_index"]
    if not finishing and index + 1 >= len(plan["stages"]):
        raise StateConflictError("已在最后一个环节，请选择结束面试")
    stage = current_stage(plan, clock)
    positions = answer_positions(turns)
    related = [
        t for t in turns if t.get("session_id") == clock["session_id"] and t.get("stage_id") == stage["id"]
        and not t.get("control") and t.get("next_action") != "wait" and not t.get("retracted")
        and (stage["id"] == "questions" or t.get("turn_id") in positions or not t.get("turn_id"))
    ]
    summary = {
        "id": stage["id"],
        "seconds": max(0, int(elapsed) - int(clock["stage_start"])),
        "turns": len(related),
        "status": "completed" if related else "skipped",
    }
    if plan.get("live") and stage["id"] in PRACTICAL:
        # 邀请从上一环节发出，执行回执回挂邀请原答。执行归属本环节，口述次数只算一次。
        execution = next((t["turn_id"] for t in reversed(turns)
                          if t.get("session_id")==clock["session_id"]
                          and (t.get("challenge_receipt") or {}).get("mode")==stage["id"]
                          and t["challenge_receipt"].get("attempt_id")),None)
        if execution:
            summary.update(status="completed",execution_turn_id=execution)
    state = {**clock, "stage_history": [*clock["stage_history"], summary]}
    if not finishing:
        destination = index + 1
        if skip_to:
            destination = next((i for i, s in enumerate(plan["stages"]) if s["id"] == skip_to), -1)
            if destination <= index + 1:
                raise StateConflictError("环节已变化，请核对计划。")
            # 一次确认只转场一次。中间几段不占时间，也不参与剩余时间的分配。
            state["stage_history"].extend({"id": s["id"], "seconds": 0, "turns": 0, "status": "skipped"}
                                          for s in plan["stages"][index + 1:destination])
            plan = {**plan, "stages": [*plan["stages"][:index + 1], *plan["stages"][destination:]]}
        state.update(stage_index=destination, stage_start=elapsed, revision=clock["revision"] + 1)
        state.pop("return_anchor", None)
        state.pop("handoff", None)
        if plan.get("live"):
            known = approach.bound(plan)
            planned = [s["id"] for s in plan["stages"]]
            less = interview_topics.stages_about(known.value("avoid"), planned)
            less |= {key for key, value in (known.value("minutes") or {}).items() if isinstance(value, int) and value < 0}
            state = tempo.rearranged(
                plan, clock, state, elapsed, tempo.left_because(turns, clock["session_id"], stage["id"]),
                favour=interview_topics.stages_about(known.value("focus"), planned), less=less)
            if gone := plan.get("given_up"):
                state = tempo.gave_up(state, elapsed, stage["id"], gone)
    return state


def stage_context(plan, stage):
    """组织可解释的岗位与交流约束。音视频信号不作为能力证据。"""
    p = plan["profile"]
    lens = {
        "技术面试官": "只追问本题还缺少的一个关键条件，能验证时就收住。",
        "技术负责人": "关注方案取舍、失败成本与上线边界。",
        "招聘经理": "关注个人职责、协作和岗位预期，避免重复技术细节。",
    }
    return (
        f"{EXPERIENCE[p['experience']]}。本环节为{stage['title']}，由{stage['host']}主持。"
        f"{lens[stage['host']]}参考前面已谈清的内容，不要求对方重复说明，后续更正优先于较早说法。"
        f"{LEVEL[p['difficulty']]}。{STYLE[p['style']]}。语言：{LANGUAGE[p['language']]}。"
    )


def recent_history(turns, session_id, stage_id):
    """保留跨阶段上下文，标出已明确更正的原话和执行记录。"""
    related = [t for t in turns if t.get("session_id") == session_id and not t.get("retracted")]
    prior, current = {}, []
    corrected = {t["correction_of"] for t in related if t.get("correction_of")}
    for turn in related:
        if turn.get("turn_id") in corrected or turn.get("muted") or turn.get("next_action") == "wait":
            continue
        stage = turn.get("stage_id")
        note = f"{turn.get('host', '')} · {turn.get('stage_title', '')} 问：{turn['question'][:300]} 答：{turn['answer'][:500]}"
        if turn.get("correction_of"):
            note += "（本人更正后的说法）"
        if board := turn.get("board"):
            note += f" 白板：{board[:200]}"
        if receipt := turn.get("challenge_receipt"):
            note += f" 执行后：{receipt['question'][:220]}"
        if stage != stage_id:
            prior[stage] = note
        else:
            current.append(note)
    # 跨环节交接保留早期关键原话、澄清、实战与待核实点。原始回答始终留在任务内。
    handoff = []
    for turn in related:
        if turn.get("turn_id") in corrected or turn.get("muted") or turn.get("next_action") == "wait":
            continue
        if turn.get("stage_id") == stage_id and not turn.get("correction_of"):
            continue
        note = turn.get("retained_quote") or turn.get("answer", "")[:160]
        if not note:
            continue
        if turn.get("correction_of"):
            handoff.append("已更正，以此为准：" + note[:240])
        elif turn.get("challenge_receipt"):
            handoff.append("实战回场：" + turn["challenge_receipt"]["question"][:180])
        elif turn.get("retained_quote") and note not in handoff:
            handoff.append(note[:160])
    summary = ["跨轮交接（候选人原话或实战记录）：" + "；".join(handoff[:2] + handoff[max(2,len(handoff)-6):])] if handoff else []
    return [*summary, *list(prior.values())[-5:], *current[-6:]]
