"""案卷：简历、岗位、公司、项目、现场、往期和本人画像放在一处，决定每个角色这一步看到什么。

每个条目都有出处、版本和状态。归属、更正和撤回沿用各处原有的规则，这里只把它们汇成一份清单，
再叠上本人在案卷页上的选择。已更正、已撤回和本场不用的不交给任何角色。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from uuid import uuid4

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, delete, select

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import coach, code_words, gaps, interview_catalog, live_context
from proofpilot.domain.models import Record
from proofpilot.domain.reporting.interview_notes import saved_feedback

KINDS = {"job": "岗位和公司", "resume": "简历", "project": "项目", "code": "项目代码", "live": "这一场", "past": "往期面试", "profile": "关于你"}
# 可用、已更正、已撤回、本场不用、不在范围、下一场开始用
STATES = ("on", "corrected", "withdrawn", "muted", "out", "next")
PAST = "past"  # 往期默认不带进新的一场，本人在这一条上打开
BUDGET = 900  # 面试官一问的材料和前文，按词元估算
PAST_LIMIT, NOTE_LIMIT = 60, 20
_FIELDS = {"job:jd": "jd", "job:company": "company", "job:context": "company_context", "job:priority": "priority", "job:goal": "goal", "job:role": "role"}
_SENTENCE = re.compile(r"[^。；！？\n]*[。；！？\n]|[^。；！？\n]+$")
JOB_LINES = 3
# 口头提到读书那段，和简历上的写法常常对不上字
_SCHOOL = re.compile("读书|读研|研究生|硕士|本科|大学|学校|毕业|毕设|论文|课程|导师|实验室|专业课|上学")
_BEFORE = re.compile("上次|上回|上一次|上一场|前一场|之前面|之前说|以前说")
_SHAKY = {"partial", "missing", "unsure"}


class CaseChoice(Base):
    """本人对一个条目的选择，或写给面试官的一句话。撤回后只留编号，正文清空。"""

    __tablename__ = "proofpilot_case_choices"
    __table_args__ = (UniqueConstraint("mission_id", "item_id", name="uq_pp_case_item"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id = Column(String(96), nullable=False)
    state = Column(String(16), nullable=False, default="on")
    text = Column(Text, nullable=False, default="")  # 更正后的说法，或写给面试官的话
    refs = Column(JSON, nullable=False, default=list)  # 依赖的原记录，原记录删除时一起清掉
    since = Column(JSON, nullable=False, default=dict)  # 写下时正在进行的场次和最后一轮
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


@dataclass(frozen=True)
class Item:
    id: str
    kind: str
    title: str
    text: str
    source: dict = field(default_factory=dict)
    version: str = ""
    state: str = "on"
    project_id: str | None = None
    at: str = ""
    say: str = ""  # 交给面试官的写法。讲评、标准说法和错位的正确答案不在里面
    note: str = ""  # 给本人看的一句状态说明
    actions: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Case:
    """一场面试当前可用的上下文。纯数据，可以交给后台任务。"""

    items: tuple[Item, ...] = ()
    plan: dict = field(default_factory=dict)
    turns: tuple[dict, ...] = ()
    stamp: str = ""

    def item(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    def stage(self, stage: dict) -> dict:
        """考察目标摘自岗位说明。那段说明停用或改过以后，这个目标不再作数。"""
        goal = stage.get("objective_ref")
        if not goal:
            return stage
        basis = {"jd": "job:jd", "priority": "job:priority", "role": "job:role"}.get(goal.get("source"))
        kept = self.item(basis) if basis else None
        if kept is None or (kept.state == "on" and goal.get("quote", "") in kept.text):
            return stage
        return {k: v for k, v in stage.items() if k != "objective_ref"}

    def picked(self, stage, query, target=None) -> list[Item]:
        """这一问该补哪几条：本人写给面试官的话都带，往期和简历其余部分按相关程度挑。"""
        notes = [i for i in self.items if i.id.startswith(("note:", "coach:")) and i.state == "on"]
        if stage["id"] == "intro":
            return notes
        here = target.project_id if target else None
        pool = {i.id: i for i in self.items if i.kind in {"past", "resume"} and i.say and i.state == "on"
                and (i.project_id is None or i.project_id == here)}
        if target is not None and target.corrected:
            # 分工刚更正过，旧场次里关于它的说法都建立在旧分工上。
            pool = {k: i for k, i in pool.items() if i.project_id != here}
        ranked = live_context.rank_texts({k: [i.say] for k, i in pool.items()}, query)
        top = ranked[0][1] if ranked else 0
        # 他自己提到上一次，往期对上一点就值得带。
        floor = 1.5 if _BEFORE.search(query[-1]) else 4.0
        near = [k for k, score in ranked[:2] if score >= max(floor, top * 0.6)]
        if "resume:education" in pool and _SCHOOL.search(query[-1]):
            near = ["resume:education", *(k for k in near if k != "resume:education")][:2]
        return [*notes, *(pool[k] for k in near)]

    def extra(self, stage, query, slots: int, target=None, *, evidence=(), locators=None) -> list[dict]:
        """交给面试官的补充材料，每条的形状和live_dialogue._facts里的一样。补充最多占两个位置，第二个只在拿不准该看哪段代码时用。"""
        said = self._said(stage, query, target) if slots >= 1 else []
        return [*said, *(self._more_code(query, target, evidence, locators) if slots >= len(said) + 1 else [])]

    @staticmethod
    def _more_code(query, target, evidence, locators) -> list[dict]:
        code = next((e for e in evidence if e["id"] == "code"), None)
        if target is None or code is None or len(target.code) < 2 or any(e["id"].startswith("code_alt") for e in evidence):
            return []
        place = json.loads(code["excerpt"]).get("位置")
        first = next((ref for ref in target.code if f"{ref.path}:{ref.line or '?'}" == place), None)
        second = code_words.runner_up(target.code, query, first) if first else None
        return interview_catalog.additional_references(replace(target, code=(second,)), query, place, 1, locators=locators) if second else []

    def _said(self, stage, query, target) -> list[dict]:
        if not (chosen := self.picked(stage, query, target)):
            return []
        data = {}
        for name, prefix in (("他写给面试官的话，尽量照顾", ("note:", "coach:")), ("往期说过的，和现在不一致时以现在为准", ("past:", "gap:")), ("简历其他内容", ("resume:",))):
            if rows := [i.say or i.text for i in chosen if i.id.startswith(prefix)]:
                data[name] = rows
        while len(value := json.dumps(data, ensure_ascii=False, separators=(",", ":"))) > 2800:
            data[max(data, key=lambda k: len(str(data[k])))].pop()
            data = {k: v for k, v in data.items() if v}
        return [{"id": "case", "path": "案卷里的补充，本人自述，未经核实。往期的话只能用来请他接着讲，不能当成这一场说过的",
                 "excerpt": value, "source_type": "self_declared"}]

    def wire(self, evidence, prepared, target, query, *, must=()) -> dict:
        """随本轮请求交给智能体服务的案卷清单：每条的状态、归属和优先级，以及可以找回原文的现场经过。"""
        query = [question for question in query if question]
        briefs = {"job": self._job_brief, "cv": self._cv_brief}
        optional = {e["id"] for e in evidence if e["id"][0] == "h" and e["id"][1:].isdigit() or e["id"].startswith("code_alt")} - set(must)
        here = target.project_id if target else None
        return {"casefile": {
            "budget": BUDGET, "project_id": here,
            "marks": [{"id": e["id"], "need": "may" if e["id"] in optional else "must", "ref": prepared.sources.get(e["id"], ""),
                       "project_id": here if e["id"] in {"code", "scope"} or e["id"].startswith("code_alt") else None,
                       "brief": briefs[e["id"]](e["excerpt"], query) if e["id"] in briefs else ""}
                      for e in evidence],
            "turns": [{**row, "text": row["text"][:1600]} for row in prepared.transcript],
            "blocked": self.blocked(),
        }}

    @staticmethod
    def _job_brief(excerpt: str, query) -> str:
        """岗位说明只留和这一问有关的几句，按原来的顺序。整句保留，不截半句。"""
        data = json.loads(excerpt)
        for name in ("JD", "企业背景材料，并非公司承诺"):
            lines = [s for s in _SENTENCE.findall(data.get(name) or "") if s.strip()]
            if len(lines) <= JOB_LINES:
                continue
            ranked = [i for i, _ in live_context.rank_texts({i: [line] for i, line in enumerate(lines)}, query)][:JOB_LINES]
            kept = sorted(ranked or range(1))
            data[name] = "".join(lines[i] for i in kept) + f"（另有{len(lines) - len(kept)}句没带上）"
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _cv_brief(excerpt: str, query) -> str:
        """本题项目整段保留。别的项目只列名称，这一问提到的才带上分工，分工不截断。"""
        try:
            data = json.loads(excerpt)
        except ValueError:
            return ""
        if not isinstance(data, dict) or not (others := data.get("其他项目")):
            return ""
        spoken = {i: [row["名称"], row["本人陈述的分工"]] for i, row in enumerate(others)}
        near = [i for i, score in live_context.rank_texts(spoken, query[-1:]) if score >= 4][:1 if data.get("本题项目") else 2]
        data["其他项目"] = [row if i in near else {"编号": row["编号"], "名称": row["名称"]} for i, row in enumerate(others)]
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    def blocked(self) -> list[str]:
        """不能再给的轮次。正文不下发，只给编号，服务那边再拦一次。"""
        return [t["turn_id"] for t in self.turns if t.get("muted") or t.get("retracted") or t.get("corrected_by")][-200:]

    def receipt(self, result, evidence, sources, locators, stage, query, target, cited) -> dict:
        """这一问给了什么、没给什么、为什么没给。只存编号和标题，正文按编号回读。"""
        used = result or {}
        given = set(used.get("given") or [e["id"] for e in evidence])
        chosen = self.picked(stage, query, target) if any(e["id"] == "case" for e in evidence) else []
        refs = {"cv": [f"project:{target.project_id}"] if target else [], "scope": [f"project:{target.project_id}"] if target else [],
                "job": ["job:jd" if stage["id"] not in {"intro", "resume", "project"} else "job:role"], "case": [i.id for i in chosen]}
        refs.update({key: [f"live:{turn}"] for key, turn in sources.items()})
        for key, ref in locators.items():
            refs[key] = [code_id(target.project_id if target else "", ref)]
        known = {i.id: i for i in self.items}

        def named(ids):
            return [{"id": i, "kind": known[i].kind, "title": known[i].title[:60]} for i in dict.fromkeys(ids) if i in known]

        shown = [i for key in given for i in refs.get(key, ())] + [f"live:{t}" for t in used.get("turns", ())]
        left = [{"id": f"live:{t['id']}", "why": t["why"]} for t in used.get("left", ()) if f"live:{t['id']}" in known]
        seen = {*shown, *(row["id"] for row in left)}
        here = target.project_id if target else None
        for i in self.items:
            if i.id in seen or i.kind == "live" and i.state == "on" or i.id == PAST:
                continue
            why = _WHY.get(i.state) or ("别的项目" if i.project_id and i.project_id != here else "和这一问关系不大")
            left.append({"id": i.id, "why": why})
        order = {"已撤回": 0, "已更正": 1, "本场不用": 2, "预算不够": 3, "只列了题目": 4}
        left.sort(key=lambda row: order.get(row["why"], 9))
        return {
            # 题目落在哪个项目上由后端定，那份分工每次都在材料里；其余只列模型引用到的。
            "case_refs": named([*([f"project:{target.project_id}"] if target else []), *(i for key in cited for i in refs.get(key, ()))]),
            "context": {"given": named(shown)[:24], "short": named([i for key in used.get("shortened", ()) for i in refs.get(key, ())]), "left": [{**named([r["id"]])[0], "why": r["why"]} for r in left[:16]], "left_count": len(left),
                        "tokens": used.get("tokens"), "limit": BUDGET, "gate": used.get("gate", "none")},
        }


_WHY = {"withdrawn": "已撤回", "corrected": "已更正", "muted": "本场不用", "next": "下一场开始用", "out": "不在这场范围内"}


def code_id(project_id: str, locator: str) -> str:
    """代码条目按项目、位置、版本和内容定号。换了版本就是另一条，旧的选择不会带过去。"""
    return "code:" + hashlib.sha256(f"{project_id}|{locator}".encode()).hexdigest()[:20]


def _locator(piece: dict, version: str) -> str:
    return interview_catalog.CodeRef(piece["path"], piece.get("line"), piece["excerpt"], version, "repository").locator


async def choices_for(db, mission_id: str) -> dict[str, CaseChoice]:
    rows = await db.scalars(select(CaseChoice).where(CaseChoice.mission_id == mission_id).order_by(CaseChoice.created_at, CaseChoice.id))
    return {row.item_id: row for row in rows}


def _stamp(choices) -> str:
    rows = [(key, row.state, row.text) for key, row in sorted(choices.items())]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()[:16]


async def changed(db, mission_id: str, case: Case) -> bool:
    """等模型的这段时间里，本人又改过案卷。按旧内容写出来的话不能落库。"""
    return _stamp(await choices_for(db, mission_id)) != case.stamp


def _overlay(plan: dict, turns, choices) -> tuple[dict, list[dict]]:
    """把本人的选择叠到开场时冻结的材料上。不改原记录，只影响往下的提问。"""
    if not choices:
        return plan, list(turns)
    profile, material = dict(plan["profile"]), dict(plan["material"])
    dossier = dict(material.get("dossier") or {})
    for item_id, name in _FIELDS.items():
        if not (row := choices.get(item_id)):
            continue
        value = row.text if row.state == "on" else ""
        if row.state == "on" and not row.text or name == "role" and not value:
            continue
        for holder in (profile, dossier):
            if name in holder:
                holder[name] = value
    roles, gone, dropped = {}, set(), set()
    for item_id, row in choices.items():
        kind, _, key = item_id.partition(":")
        if kind == "project":
            if row.state == "withdrawn":
                gone.add(key)
            elif row.state == "muted":
                roles[key] = {"ownership": "excluded", "responsibility": "", "after": None}
            elif row.text:
                roles[key] = {"ownership": "confirmed", "responsibility": row.text, "after": (row.since or {}).get("turn")}
        elif kind == "code" and row.state != "on":
            dropped.add(item_id)
    if gone:
        # 旧材料可能没有持久编号，编号要按原来的顺序算，不能先删再数。
        ids = _project_ids(material, plan["profile"])
        dossier["projects"] = [p for p, pid in zip(dossier.get("projects", ()), ids, strict=False) if pid not in gone]
    if gone or dropped:
        material["project_sources"] = {
            pid: {**src, "pieces": [p for p in src["pieces"] if code_id(pid, _locator(p, src["version"])) not in dropped]}
            for pid, src in (material.get("project_sources") or {}).items() if pid not in gone}
    if dossier:
        material["dossier"] = dossier
    out = []
    for turn in turns:
        row = choices.get("live:" + turn["turn_id"])
        if row and row.state != "on":
            turn = {**turn, "muted": True}
        elif row and row.text:
            turn = {**turn, "answer": row.text}
        out.append(turn)
    return {**plan, "profile": profile, "material": material, **({"case_roles": roles} if roles else {})}, out


def _project_ids(material: dict, profile: dict) -> list[str]:
    return [p.project_id for p in interview_catalog.build(material, profile).projects]


async def view(db, mission_id: str, plan: dict, turns) -> tuple[dict, list[dict]]:
    """题卡和现场按钮用的同一份材料，与下一问看到的一致。"""
    return _overlay(plan, turns, await choices_for(db, mission_id))


async def open_case(db, user_id: int, mission_id: str, plan: dict, records, turns) -> Case:
    """汇成这一场的案卷。只读本人这份投递，别的投递和别人的材料查询时就不进来。"""
    choices = await choices_for(db, mission_id)
    shown, heard = _overlay(plan, turns, choices)
    items = [*_job_items(plan, choices), *_resume_items(plan, choices), *_project_items(plan, shown, heard, choices),
             *_live_items(plan, turns, choices), *_past_items(plan, shown, heard, records, turns, choices),
             *await _gap_items(db, user_id, mission_id, plan, choices), *_note_items(plan, choices),
             *await _coach_items(db, mission_id, records, choices), *_approach_items(plan)]
    return Case(tuple(items), shown, tuple(heard), _stamp(choices))


def _decide(item: Item, choices, *, default: str = "on", actions=("mute", "correct")) -> Item:
    """条目自己的状态优先，其次是本人的选择。"""
    row = choices.get(item.id)
    item = replace(item, actions=tuple(actions))
    if item.state != "on":
        return replace(item, actions=())
    if row is None:
        return replace(item, state=default)
    if row.state == "withdrawn":
        return replace(item, state="withdrawn", text="", say="", note="已撤回，不会再给面试官。", actions=())
    if row.text:
        item = replace(item, text=row.text, say=row.text if item.say else "", note="按你的更正。旧的说法不再给面试官。", at=format_utc_datetime(row.updated_at))
    return replace(item, state=row.state)


def _origin(plan, name: str) -> dict:
    """出处写成本人看得懂的话。从网页读来的带上网址和读的日期。"""
    dossier = plan["material"].get("dossier") or {}
    if page := (dossier.get("web_sources") or {}).get(name):
        return {"label": "网页", "url": page["url"], "at": page.get("read_at", "")}
    return {"label": "你上传的材料" if (dossier.get("field_sources") or {}).get(name) else "你填的"}


def _job_items(plan, choices):
    profile, dossier = plan["profile"], plan["material"].get("dossier") or {}
    rows = (("job:role", "应聘岗位", profile.get("role")), ("job:jd", "招聘信息", profile.get("jd")), ("job:company", "意向公司", profile.get("company")),
            ("job:context", "公司背景", dossier.get("company_context")), ("job:priority", "想重点练的", dossier.get("priority")), ("job:goal", "这次的目标", profile.get("goal")))
    for key, title, text in rows:
        if text:
            source = _origin(plan, _FIELDS[key])
            yield _decide(Item(key, "job", title, text, source, at=source.get("at", "")), choices, actions=("correct",) if key == "job:role" else ("mute", "correct"))


def _resume_items(plan, choices):
    dossier = plan["material"].get("dossier") or {}
    for key, title in (("education", "教育经历"), ("skills", "技能")):
        if text := dossier.get(key):
            yield _decide(Item(f"resume:{key}", "resume", title, text, _origin(plan, key), say=f"{title}：{text}"), choices)


def _project_items(plan, shown, heard, choices):
    """项目和代码。分工以目录为准：本人口头更正、案卷页更正和队友负责的部分都已经算进去。"""
    dossier = plan["material"].get("dossier") or {}
    base = interview_catalog.build(plan["material"], plan["profile"])
    live = interview_catalog.catalog_for(shown, heard, plan.get("session_id"))
    saved = {p.project_id: raw for p, raw in zip(base.projects, dossier.get("projects", ()), strict=False)}
    for project in base.projects:
        now, raw = live.entry(project.project_id), saved.get(project.project_id, {})
        text = project.contribution or "还没确认你做的是哪部分。确认之前，不会当成你做过的事来问。"
        item = Item(f"project:{project.project_id}", "project", project.name, text, {"label": "你的档案", **({"url": raw["repository_url"]} if raw.get("repository_url") else {})},
                    version=project.version[:40], project_id=project.project_id, refs=tuple(filter(None, [plan["material"].get("dossier_id")])))
        item = _decide(item, choices, actions=("mute", "correct", "forget"))
        if now and now.ownership == "teammate":
            item = replace(item, note="你说过这部分由队友负责，不问实现。")
        elif now and now.corrected and now.ownership == "confirmed":
            item = replace(item, text=now.contribution or item.text, note="按你更正后的分工。")
        yield item
        if limits := "；".join(filter(None, [project.exclusions, project.shared and f"团队一起做的：{project.shared}"])):
            yield Item(f"limit:{project.project_id}", "project", f"{project.name}里不算你的部分", limits, item.source, state=item.state, project_id=project.project_id)
        usable = {code_id(project.project_id, c.locator) for c in now.code} if now else set()
        scope = (plan["material"].get("project_sources") or {}).get(project.project_id) or {}
        for ref in project.code:
            piece = Item(code_id(project.project_id, ref.locator), "code", f"{ref.path}:{ref.line or '?'}", ref.excerpt,
                         {"label": f"{project.name}的仓库", **({"url": raw["repository_url"]} if raw.get("repository_url") else {})},
                         version=ref.version[:40], project_id=project.project_id, refs=tuple(filter(None, [scope.get("scan_id")])))
            piece = _decide(piece, choices, actions=("mute", "forget"))
            if piece.state == "on" and piece.id not in usable:
                piece = replace(piece, state="corrected" if now and now.corrected else "out", note="你更正过分工，旧分工对应的代码不再拿来问。" if now and now.corrected else "")
            yield piece


def _live_items(plan, turns, choices):
    for turn in turns:
        if turn.get("session_id") != plan.get("session_id") or not (turn.get("answer") or "").strip() or turn.get("control"):
            continue
        state = "corrected" if turn.get("corrected_by") else "withdrawn" if turn.get("retracted") else "on"
        item = Item("live:" + turn["turn_id"], "live", (turn.get("question") or "")[:60], "" if state == "withdrawn" else turn["answer"],
                    {"label": turn.get("stage_title") or "这一场"}, state=state, project_id=(turn.get("decision") or {}).get("project_id"), refs=(turn["turn_id"],))
        yield _decide(item, choices, actions=("mute", "correct", "forget"))
        if receipt := turn.get("challenge_receipt"):
            yield Item("run:" + turn["turn_id"], "live", "动手题的运行结果", receipt.get("question", ""), {"label": "实际运行"}, state=state)


def _past_items(plan, shown, heard, records, turns, choices):
    """往期只用已经结束、仍然有效的原答。项目分工后来改过的，那时的说法不再给任何角色。"""
    answers = [(key, data) for key, data in coach.eligible_turns(records).items() if data["session_id"] != plan.get("session_id")]
    if not answers:
        return
    allowed = choices.get(PAST)
    default = "on" if (allowed.state == "on" if allowed else plan["profile"].get("use_history")) else "muted"
    yield Item(PAST, "past", "把往期面试带给面试官", "打开后，下一问起会按相关程度带上你以前讲过的内容。", state=default, actions=("mute", "use"))
    plans = {r.data["session_id"]: r.data for r in records if r.kind == "interview_plan"}
    dates = {r.data["session_id"]: format_utc_datetime(r.created_at) for r in records if r.kind == "interview_plan"}
    feedback = saved_feedback(records, turns)
    notes = {row["turn_id"]: row for one in feedback.values() for row in one.get("turns", ())}
    open_points = {p["turn_id"] for one in feedback.values() for p in one.get("points", ()) if p.get("kind") == "gap"}
    now = interview_catalog.catalog_for(shown, heard, plan.get("session_id"))
    then = {}
    for key, data in answers[-PAST_LIMIT:]:
        sid = data["session_id"]
        if data.get("premise_slip") or sid not in plans:
            continue
        if sid not in then:
            then[sid] = interview_catalog.catalog_for(plans[sid], turns, sid)
        pid = (data.get("decision") or {}).get("project_id")
        old, new = (then[sid].entry(pid), now.entry(pid)) if pid else (None, None)
        state, why = "on", ""
        if pid and (old is None or new is None):
            state, why = "out", "这个项目已经不在档案里。"
        elif pid and (new.ownership != "confirmed" or old.ownership != "confirmed" or old.contribution.strip() != new.contribution.strip()):
            state, why = "corrected", "你后来改过这个项目的分工，那时的说法不再给面试官。"
        shaky = key in open_points or (notes.get(key) or {}).get("grade") in _SHAKY
        question, answer = live_context.dialogue_excerpt(data["question"], 80), live_context.dialogue_excerpt(data["answer"], 260)
        item = Item(f"past:{key}", "past", data["question"][:60], data["answer"], {"label": "往期面试"}, state=state, project_id=pid, at=dates.get(sid, ""),
                    say=f"问：{question} 他答：{answer}" + ("（当时没讲清）" if shaky else ""), note=why or ("当时没讲清" if shaky else ""), refs=(key,))
        yield _decide(item, choices, default=default, actions=("mute" if default == "on" else "use", "correct", "forget"))


async def _gap_items(db, user_id, mission_id, plan, choices):
    allowed = choices.get(PAST)
    default = "on" if (allowed.state == "on" if allowed else plan["profile"].get("use_history")) else "muted"
    rows = [r for r in await gaps.listing(db, user_id, mission_id=mission_id) if r.state in {"open", "practising"}]
    return [_decide(Item(f"gap:{r.id}", "past", "以前想错的一处", f"你以为：{r.thought}\n实际上：{r.actual}", {"label": r.source.get("title") or "错位清单"},
                         at=format_utc_datetime(r.created_at), say=f"他以前以为：{r.thought}（核对过，不对）", refs=tuple(r.source.get("refs") or ())),
                    choices, default=default, actions=("mute", "use")) for r in rows[:20]]


def _note_items(plan, choices):
    for item_id, row in choices.items():
        if not item_id.startswith("note:"):
            continue
        state = "next" if row.state == "on" and plan.get("session_id") and (row.since or {}).get("session") == plan["session_id"] else row.state
        yield Item(item_id, "profile", "写给面试官的话", row.text, {"label": "你写的"}, state=state, at=format_utc_datetime(row.created_at), say=row.text,
                   note="这一场已经开始，从下一场起用。" if state == "next" else "已撤回，不会再给面试官。" if state == "withdrawn" else "",
                   actions=() if state == "withdrawn" else ("mute", "use", "correct", "forget"))


async def _coach_items(db, mission_id, records, choices):
    """教练那边的目标和经历默认只有教练知道。本人选了可用，面试官才看得到。"""
    out = []
    for row in await coach.items(db, mission_id, records):
        if row.kind not in {"story", "goal"} or row.status != "active" or not (text := row.payload.get("note")):
            continue
        title = row.payload.get("title") or "练习目标"
        out.append(_decide(Item(f"coach:{row.id}", "profile", title, text, {"label": "教练页"}, version=str(row.version), at=format_utc_datetime(row.updated_at),
                                say=text, note="只有教练知道。选“可用”以后面试官才看得到。", refs=tuple(row.source_refs)), choices, default="muted", actions=("mute", "use")))
    return out


def _approach_items(plan):
    for row in plan.get("approaches") or ():
        yield Item(f"approach:{row['id']}", "profile", "怎么面你更合适", row.get("line", ""), {"label": "从你面过的场次里学到的"})


def public(item: Item) -> dict:
    return {"id": item.id, "title": item.title, "text": item.text, "source": item.source, "state": item.state, "at": item.at,
            "editable": "correct" in item.actions, "actions": list(item.actions), **({"note": item.note} if item.note else {})}


def groups(items) -> list[dict]:
    return [{"kind": kind, "title": title, "items": rows} for kind, title in KINDS.items()
            if (rows := [public(i) for i in items if i.kind == kind])]


def used_tokens(turns, session_id) -> int:
    """最近一问实际给了多少，取自那一轮的记录。"""
    for turn in reversed(turns):
        summary = (turn.get("decision") or {}).get("context_summary") or {}
        if turn.get("session_id") == session_id and (summary.get("case") or {}).get("tokens"):
            return summary["case"]["tokens"]
    return 0


async def outline(db, user_id: int, mission_id: str, records, turns, plan: dict | None) -> Case:
    """案卷页看到的全部条目。没有正在看的场次时按最新档案列出，下一场就用这些。"""
    latest = next((r for r in reversed(records) if r.kind == "dossier"), None)
    fresh = _draft_plan(latest, records) if latest else None
    if plan is None:
        return await open_case(db, user_id, mission_id, fresh or {"profile": {}, "material": {}, "session_id": None}, records, turns)
    case = await open_case(db, user_id, mission_id, plan, records, turns)
    if fresh is None or plan["material"].get("dossier_id") in {None, latest.id}:
        return case
    known = {i.id: i.text for i in case.items}
    # 开场以后才补的材料从下一场用，写清楚，不混进正在进行的这一场。
    later = [replace(i, id=i.id + "@next", state="next", note="这一场已经开始，从下一场起用。", actions=())
             for i in (*_job_items(fresh, {}), *_resume_items(fresh, {}), *_project_items(fresh, fresh, (), {}))
             if i.state == "on" and known.get(i.id) not in {i.text, ""}]
    return replace(case, items=(*case.items, *later))


def _draft_plan(row: Record, records) -> dict:
    doc = row.data
    scans = {r.id: r for r in records if r.kind == "studio_scan"}
    sources = {interview_catalog.project_id_for(p): found for p in doc.get("projects", ())
               if (scan := scans.get(p.get("repository_scan"))) and (found := interview_catalog.pinned_source(scan))}
    main = scans.get(doc.get("scan_id"))
    return {"session_id": None, "profile": {"role": doc.get("role", ""), "company": doc.get("company", ""), "jd": doc.get("jd", ""), "goal": ""},
            "material": {"dossier_id": row.id, "dossier": doc, "project_sources": sources, "scan_id": doc.get("scan_id"),
                         "origin": main.data.get("evidence_origin") if main else "role"}}


async def choose(db, user_id: int, mission_id: str, case: Case, item_id: str, action: str, text: str = "", since: dict | None = None) -> CaseChoice:
    """记下本人的选择，调用方持有任务写锁并负责提交。撤回不能反悔，正文当场清掉。"""
    item = case.item(item_id)
    if item is None:
        raise ResourceNotFoundError("找不到这一条。")
    if item.state == "withdrawn" and action == "forget":
        return (await choices_for(db, mission_id)).get(item_id)
    text = text.strip()
    if action not in item.actions and not (action == "use" and "mute" in item.actions):
        raise StateConflictError({"withdrawn": "这一条已经撤回，不能再用。", "corrected": "这一条已经被更正过的说法替代。"}.get(item.state, "这一条在这里不能这样改。"))
    if action == "correct" and not text:
        raise InvalidInputError("请写下更正后的内容。")
    row = (await choices_for(db, mission_id)).get(item_id)
    if row is None:
        row = CaseChoice(user_id=user_id, mission_id=mission_id, item_id=item_id, text="")
        db.add(row)
    row.state = {"mute": "muted", "forget": "withdrawn"}.get(action, "on")
    row.text = "" if action == "forget" else text if action == "correct" else row.text or ""
    row.refs = list(item.refs)
    if action == "correct" or not row.since:
        # 写给面试官的话改过以后仍从原来那一场的下一场起用。
        row.since = {**(since or {}), **({"session": (row.since or {}).get("session")} if item_id.startswith("note:") else {})}
    row.updated_at = utc_now()
    await db.flush()
    return row


async def add_note(db, user_id: int, mission_id: str, text: str, session_id: str | None) -> str:
    """本人写给面试官的一句话。面试正在进行时从下一场起用。"""
    kept = [r for key, r in (await choices_for(db, mission_id)).items() if key.startswith("note:") and r.state != "withdrawn"]
    if any(r.text == text for r in kept):
        raise StateConflictError("这句话已经写过了。")
    if len(kept) >= NOTE_LIMIT:
        raise StateConflictError(f"最多写{NOTE_LIMIT}条，先撤回一条不用的。")
    row = CaseChoice(user_id=user_id, mission_id=mission_id, item_id="note:" + uuid4().hex, text=text, since={"session": session_id} if session_id else {})
    db.add(row)
    await db.flush()
    return row.item_id


async def replay(db, mission_id: str, user_id: int, item_id: str) -> None:
    """恢复旧备份以后重放撤回。旧库里没有这条选择时补一条空的，免得原条目重新出现。"""
    row = (await choices_for(db, mission_id)).get(item_id)
    if row is None:
        db.add(CaseChoice(user_id=user_id, mission_id=mission_id, item_id=item_id, state="withdrawn", text=""))
    else:
        row.state, row.text = "withdrawn", ""


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """原记录删除或材料撤回后，本人对这些条目的选择一并删去。

    停用和撤回项目的选择留着：材料换了版本，项目还在，不能因此又交给面试官。
    """
    gone = [row.id for key, row in (await choices_for(db, mission_id)).items()
            if set(row.refs or ()) & refs and (row.text or not key.startswith("project:"))]
    if gone:
        await db.execute(delete(CaseChoice).where(CaseChoice.id.in_(gone)))
    return len(gone)
