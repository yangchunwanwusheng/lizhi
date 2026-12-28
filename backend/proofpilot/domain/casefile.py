"""案卷：简历、岗位、公司、项目、现场、往期和本人画像放在一处，决定每个角色这一步看到什么。

每个条目都有出处、版本和状态。归属、更正和撤回沿用各处原有的规则，这里只把它们汇成一份清单，
再叠上本人在案卷页上的选择。已更正、已撤回和本场不用的不交给任何角色。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
    select,
    tuple_,
)

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import (
    coach,
    code_words,
    duel,
    gaps,
    interview_catalog,
    live_check,
    live_context,
    mind_sources,
    turn_rules,
    withheld,
)
from proofpilot.domain.models import Record

KINDS = {"job": "岗位和公司", "resume": "简历", "project": "项目", "code": "项目代码", "live": "这一场", "past": "往期面试", "profile": "关于你"}
# 可用、已更正、已撤回、本场不用、不在范围、下一场开始用
STATES = ("on", "corrected", "withdrawn", "muted", "out", "next")
PAST = "past"  # 往期默认不带进新的一场，本人在这一条上打开
BUDGET = 4000  # 面试官一问的材料和前文，按词元估算。装得下就全给，装不下才按这一问挑
PAST_LIMIT, NOTE_LIMIT = 400, 20
_FIELDS = {"job:jd": "jd", "job:company": "company", "job:context": "company_context", "job:priority": "priority", "job:goal": "goal", "job:role": "role"}
_TEXTS = {**_FIELDS, "resume:education": "education", "resume:skills": "skills"}
_DUTY = ("contribution", "result", "quote", "exclusions", "shared", "unstated")
_SENTENCE = re.compile(r"[^。；！？\n]*[。；！？\n]|[^。；！？\n]+$")
# 口头提到读书那段，和简历上的写法常常对不上字。这些词只用来排先后，不给模型看
_ALIAS = {"resume:education": "读书 上学 读研 研究生 硕士 本科 大学 学校 毕业 毕设 论文 课程 导师 实验室 专业课", "resume:skills": "技术栈 熟悉 会用 擅长 工具 语言"}
_POSTING = {"job:jd": "JD", "job:context": "企业背景材料，并非公司承诺", "job:goal": "本场目标"}
_LABELS = {"note": "他写给面试官的话，尽量照顾", "coach": "他愿意让面试官知道的", "past": "往期", "gap": "以前想错的", "resume": "简历", "check": "当场核对", "code": "代码"}
_REPLIED = " 他答："
_SHAKY = {"partial", "missing", "unsure"}
OLD_WORDS = "你改过那一答，这是按旧说法来的。"
CODE_GONE = "本题引用的源码已撤回，不再显示题面代码。"
# 一答收回以后，这一轮里跟着它走的字段：他说的、画的，和当时照着它写的评语
_HIS = {"first_said", "retained_quote", "control_text", "board", "summary", "reason", "unresolved", "strengths", "gaps", "quote_alignments", "rejected_false_gaps",
        "suggestion", "rule_offer", "evidence_decision", "case_decision", "static_summary"}
# 旧版页面会原样列出的、由面试问答得来的记录
_TALKED = {"event", "session_notes", "session_feedback", "review_practice", "interview_proposal", "reference_eval", "retry_notes"}
_HIS_DECISION = {"quote", "basis_quote", "comparison", "previous_gap", "reason", "recall", "held_back", "project_switch"}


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
    # 写下时正在进行的场次和最后一轮。was是换掉或清空的说法留下的片段摘要，of是更正时档案那一栏的摘要，follow是往期里只改了字、没单独点开
    since = Column(JSON, nullable=False, default=dict)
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
    alias: str = ""  # 只用来排先后的别的说法，不给任何角色看


@dataclass(frozen=True)
class Case:
    """一场面试当前可用的上下文。纯数据，可以交给后台任务。"""

    items: tuple[Item, ...] = ()
    plan: dict = field(default_factory=dict)
    turns: tuple[dict, ...] = ()
    stamp: str = ""
    veil: withheld.Veil = withheld.Veil()  # 别处又引了他收回的话，交给模型之前盖住

    def item(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    def stage(self, stage: dict) -> dict:
        """考察目标摘自岗位说明。那段说明停用或改过以后，这个目标不再作数。原定要聊的项目停用了，还没聊到就换成另一个。"""
        planned = next((s for s in self.plan.get("stages", ()) if s["id"] == stage["id"]), stage)
        if stage.get("probe") and not planned.get("probe"):
            stage = {**stage, "opening": planned["opening"]}
            stage.pop("probe")
        if planned.get("project_id") != stage.get("project_id") and any(i.id == f"project:{stage.get('project_id')}" and i.state in {"muted", "withdrawn"} for i in self.items) and not any(
                t.get("stage_id") == stage["id"] and t.get("session_id") == self.plan.get("session_id") and (t.get("decision") or {}).get("project_id") == stage["project_id"] for t in self.turns):
            stage = {**stage, "project_id": planned.get("project_id"), "project_name": planned.get("project_name", "")}
        goal = stage.get("objective_ref")
        if not goal:
            return stage
        basis = {"jd": "job:jd", "priority": "job:priority", "role": "job:role"}.get(goal.get("source"))
        kept = self.item(basis) if basis else None
        if kept is None or (kept.state == "on" and goal.get("quote", "") in kept.text):
            return stage
        return {k: v for k, v in stage.items() if k != "objective_ref"}

    def shelf(self, target, evidence, locators) -> Shelf:
        """这一问可以给的全部材料，一条一行。状态和归属在这里筛完，装不装得下由服务那边按同一个额度定。"""
        here = target.project_id if target else None
        read = set(_codes(target, locators).values())
        rows = []
        # 有位置就给代码单列一条，引用时分得清是代码还是他说过的话。至少给本场的旧话留一个位置。
        code = "code_more" if len(evidence) < 6 else "case"
        # 本人勾选了由模型申请补看代码的那几问，看哪几段由它申请，这里不再全给。
        asking = any(e["id"].startswith("code_alt") for e in evidence)
        for i in self.items:
            if i.state != "on" or i.project_id not in {None, here} or i.id in read or asking and i.kind == "code":
                continue
            if i.id in _POSTING:
                lines = [s for s in _SENTENCE.findall(i.text) if s.strip()]
                rows += [{"id": f"{i.id}#{n}", "group": "job", "label": i.title, "text": s.strip()[:3000], "tip": "", "order": n} for n, s in enumerate(lines)]
            elif i.kind == "past" and target is not None and target.corrected and i.project_id == here:
                continue  # 分工刚更正过，旧场次里关于它的说法都建立在旧分工上
            elif i.say:
                kind = i.id.split(":")[0]
                rows.append({"id": i.id, "group": code if kind == "code" else "case", "label": (("往期" if kind == "check" and i.kind == "past" else "") + _LABELS[kind] + (f" {i.at[:10]}" if i.kind == "past" and kind != "gap" else f" {i.title}" if kind == "code" else ""))[:200],
                             "text": i.say[:3000], "tip": i.title[:26], "alias": i.alias, "must": kind in {"note", "coach"}})
        return Shelf(self, target, tuple(rows[:2000]), locators)

    def guard(self, generate, said: str = ""):
        """交给模型的每一段字都从这里过，前文、材料、“已经问过的”都算。said是他这一轮刚说的，又说了一遍就不算收回。后端自己查重仍用原题。"""
        return guarded(generate, self.veil.without(said))

    def blocked(self) -> list[str]:
        """不能再给的轮次。正文不下发，只给编号，服务那边再拦一次。"""
        return [t["turn_id"] for t in self.turns if t.get("muted") or t.get("retracted") or t.get("corrected_by")][-200:]


@dataclass(frozen=True)
class Shelf:
    """一问的材料清单。先占好引用用的编号，过关以后再把真正给出去的内容填回来核对。"""

    case: Case
    target: object
    rows: tuple[dict, ...]
    locators: dict

    def evidence(self) -> list[dict]:
        """占位的材料，正文由服务那边按额度填。形状和live_dialogue._facts里的一样。"""
        out, groups = [], {row["group"] for row in self.rows}
        if "code_more" in groups:
            out.append({"id": "code_more", "path": f"{self.target.name} 仓库里的其他实现。只说明行为，不证明由本人编写", "excerpt": "（按这一问挑）",
                        "source_type": "repository", "repository_role": "user_project"})
        if "case" in groups:
            out.append({"id": "case", "path": "案卷里的补充，本人自述，未经核实。往期的话只能用来请他接着讲，不能当成这一场说过的。前后说法不同以日期晚的和这一场为准",
                        "excerpt": "（按这一问挑）", "source_type": "self_declared"})
        return out

    def wire(self, evidence, prepared, query, *, must=()) -> dict:
        """随本轮请求交给智能体服务的案卷清单：每条的状态、归属和优先级，以及现场经过的原话。"""
        query = [question for question in query if question]
        optional = {e["id"] for e in evidence if e["id"][0] == "h" and e["id"][1:].isdigit() or e["id"].startswith("code_alt")} - set(must)
        here = self.target.project_id if self.target else None
        briefs = {"cv": _cv_brief}
        posting = any(row["group"] == "job" for row in self.rows)
        return {"casefile": {
            "budget": BUDGET, "project_id": here,
            "marks": [{"id": e["id"], "need": "may" if e["id"] in optional else "must", "ref": prepared.sources.get(e["id"], ""),
                       "project_id": here if e["id"] in {"code", "scope", "code_more"} or e["id"].startswith("code_alt") else None,
                       **({"body": _without_posting(e["excerpt"])} if e["id"] == "job" and posting else {}),
                       "brief": briefs[e["id"]](e["excerpt"], query) if e["id"] in briefs else ""}
                      for e in evidence],
            "turns": [{**row, "text": row["text"][:1600]} for row in prepared.transcript],
            "shelf": list(self.rows), "blocked": self.case.blocked(),
        }}

    def unfold(self, evidence, result) -> None:
        """把真正给出去的几条填回占位，后面核对引文和前提时看到的和模型看到的一样。"""
        given = set((result or {}).get("rows") or ())
        for item in evidence:
            # 往期那一问是面试官说的，不算他讲过的事。
            if text := "\n".join(row["text"].split(_REPLIED, 1)[-1] for row in self.rows if row["group"] == item["id"] and row["id"] in given):
                item["excerpt"] = f"{_without_posting(item['excerpt'])}\n{text}" if item["id"] == "job" else text

    def cited(self, key: str, given, basis: str) -> list[str]:
        """引用了一整组时，按它抄的那句原话对到具体哪一条。对不上就算最相关的那条。"""
        rows = [row for row in self.rows if row["group"] == key and row["id"] in given]
        exact = [row["id"] for row in rows if basis and turn_rules.quoted(basis, [row["text"]])]
        return exact[:3] or [i for i in given if any(row["id"] == i for row in rows)][-1:]

    def posted(self, given, basis: str, line: str) -> list[str]:
        """岗位出处先比引文，再比问句。拿不准时优先记招聘信息。"""
        parts = [(row["id"].split("#")[0], row["text"]) for row in self.rows if row["group"] == "job" and row["id"] in given]
        parts += [(i.id, i.text) for i in self.case.items if i.id in {"job:role", "job:priority"} and i.state == "on"]
        if exact := next((i for i, text in parts if basis and turn_rules.quoted(basis, [text])), None):
            return [exact]
        size, near = max(((turn_rules.shared_run(line, text), i) for i, text in parts), key=lambda pair: pair[0], default=(0, ""))
        if size >= 4:
            return [near]
        listed = {i for i, _ in parts}
        return [next((i for i in ("job:jd", "job:context") if i in listed), "job:role")]

    def receipt(self, result, evidence, sources, cited, basis="", line="") -> dict:
        """这一问给了什么、没给什么、为什么没给。只存编号和标题，正文按编号回读。"""
        used, target = result or {}, self.target
        rows, given = used.get("rows") or [], set(used.get("given") or [e["id"] for e in evidence])
        project = [f"project:{target.project_id}"] if target else []
        refs = {"cv": project, "scope": [*project, *(f"limit:{target.project_id}" for _ in project)], "job": ["job:role", *dict.fromkeys(i.split("#")[0] for i in rows if i.startswith("job:"))]}
        refs.update({key: [f"live:{turn}"] for key, turn in sources.items()})
        codes = _codes(target, self.locators)
        refs.update({key: [i] for key, i in codes.items()})
        known = {i.id: i for i in self.case.items}

        def named(ids):
            return [{"id": i, "kind": known[i].kind, "title": known[i].title[:60]} for i in dict.fromkeys(ids) if i in known]

        shown = [*(i for key in given for i in refs.get(key, ())), *(f"live:{t}" for t in used.get("turns", ())), *(i.split("#")[0] for i in rows)]
        dropped = {(row["id"].split("#")[0] if ":" in row["id"] else f"live:{row['id']}"): row["why"] for row in used.get("left", ())}
        left = [{"id": i, "why": why} for i, why in dropped.items() if i in known and i not in shown]
        seen = {*shown, *(row["id"] for row in left)}
        here = target.project_id if target else None
        for i in self.case.items:
            if i.id in seen or i.kind == "live" and i.state == "on" or i.id == PAST:
                continue
            left.append({"id": i.id, "why": _WHY.get(i.state) or ("别的项目" if i.project_id and i.project_id != here else "和这一问关系不大")})
        order = {"已撤回": 0, "已更正": 1, "本场不用": 2, "预算不够": 3, "只列了题目": 4}
        left.sort(key=lambda row: order.get(row["why"], 9))
        exact = [i for key in cited for i in (self.cited(key, rows, basis) if key in {"case", "code_more"} else self.posted(rows, basis, line) if key == "job" else refs.get(key, ()))]
        short = [*(i for key in used.get("shortened", ()) for i in refs.get(key, ())), *(i for i in dropped if i.startswith("job:") and i in shown)]
        return {
            # 题目落在哪个项目上由后端定，那份分工每次都在材料里；其余只列模型引用到的。
            "case_refs": named([*project, *exact]),
            "codes": [ref.locator for ref in (target.code if target else ()) if code_id(target.project_id, ref) in exact],
            "context": {"given": named(shown)[:24], "given_count": len(named(shown)), "short": named(short), "left": [{**named([r["id"]])[0], "why": r["why"]} for r in left[:16]],
                        "left_count": len(left), "tokens": used.get("tokens"), "limit": BUDGET, "whole": bool(used.get("whole")), "gate": used.get("gate", "none")},
        }


def _without_posting(excerpt: str) -> str:
    """岗位说明另外按句交过去，这里只留岗位名称和本人选的重点。"""
    try:
        data = json.loads(excerpt)
    except ValueError:
        return excerpt
    return json.dumps({k: v for k, v in data.items() if k not in _POSTING.values()}, ensure_ascii=False, separators=(",", ":"))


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


_WHY = {"withdrawn": "已撤回", "corrected": "已更正", "muted": "本场不用", "next": "下一场开始用", "out": "不在这场范围内"}


def code_id(project_id: str, ref) -> str:
    """代码条目按项目、文件和内容定号。仓库重新读过、行号挪了，内容没变就还是这一条；内容改了是新的一条，要重新列出来。"""
    text = "\n".join(line.rstrip() for line in ref.excerpt.strip("\n").splitlines())
    return "code:" + hashlib.sha256(f"{project_id}|{ref.path}|{text}".encode()).hexdigest()[:20]


def _codes(target, locators) -> dict[str, str]:
    """本轮读到的几段代码各是哪一条。"""
    known = {ref.locator: code_id(target.project_id, ref) for ref in target.code} if target else {}
    return {key: known[locator] for key, locator in locators.items() if locator in known}


async def choices_for(db, mission_id: str) -> dict[str, CaseChoice]:
    rows = await db.scalars(select(CaseChoice).where(CaseChoice.mission_id == mission_id).order_by(CaseChoice.created_at, CaseChoice.id))
    return {row.item_id: row for row in rows}


def _stamp(choices) -> str:
    rows = [(key, row.state, row.text) for key, row in sorted(choices.items())]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()[:16]


async def changed(db, mission_id: str, case: Case) -> bool:
    """等模型的这段时间里，本人又改过案卷。按旧内容写出来的话不能落库。"""
    return _stamp(await choices_for(db, mission_id)) != case.stamp


def _retire(row) -> None:
    """更正过的说法要换掉或清空了。只留片段的摘要，别处引过它的还认得出，原文不留。"""
    if row.text:
        row.since = {**(row.since or {}), "was": withheld.marks(row.text, (row.since or {}).get("was"))}


def _text(row, value: str | None = None) -> str:
    """更正后的说法。value是档案里那一栏现在的写法：更正以后他又在档案里改过的，听最后改的，更正作废。"""
    known = (row.since or {}).get("of")
    return row.text if row.text and (value is None or not known or withheld.mark(value.strip()) in known) else ""


def _reread(row, source) -> bool:
    """更正分工以后，他又把这个项目的仓库读了一次。这样挑出来的代码可以接着问，更正之前读的不行。"""
    before = (row.since or {}).get("read")
    return bool(source) and before is not None and source.get("scan_id") not in before


def _projects(material: dict, profile: dict) -> list[tuple[str, dict]]:
    """旧材料可能没有持久编号，编号按原来的顺序算，不能先删再数。"""
    projects = (material.get("dossier") or {}).get("projects") or ()
    return list(zip(_project_ids(material, profile), projects, strict=False)) if projects else []


def _settled(profile: dict, material: dict, choices, view: str = "model") -> tuple[dict, dict]:
    """材料叠上本人的选择：撤回的拿掉，停用的不给，更正过的换成新说法。原记录不改。

    view是给谁看的。model是现场，停用的项目只留名字，好认出他说的是哪个；plan是安排题目，停用的项目整个不算；shown是给他自己看，只拿掉撤回的。"""
    old, profile, material = (profile, material), dict(profile), dict(material)
    dossier = dict(material.get("dossier") or {})
    for item_id, name in _TEXTS.items():
        if not (row := choices.get(item_id)):
            continue
        for holder in (profile, dossier):
            if name not in holder:
                continue
            value = _text(row, holder[name] or "") if row.state == "on" else ""
            if value or row.state != "on" and name != "role":
                holder[name] = value
    states = {key.partition(":")[2]: row for key, row in choices.items() if key.startswith("project:")}
    codes = {key for key, row in choices.items() if key.startswith("code:") and (row.state == "withdrawn" or view != "shown" and row.state != "on")}
    if states or codes:
        projects = _projects(old[1], old[0])
        gone = {pid for pid, _ in projects if pid in states and (states[pid].state == "withdrawn" or view == "plan" and states[pid].state == "muted")}
        muted = {pid for pid, _ in projects if pid in states and states[pid].state == "muted" and view == "model"}
        said = {pid: text for pid, p in projects if view != "shown" and pid in states and states[pid].state == "on" and (text := _text(states[pid], p.get("contribution") or ""))}
        stale, sources = gone | muted | said.keys(), material.get("project_sources") or {}
        fresh = {pid for pid in said if _reread(states[pid], sources.get(pid))}
        dossier["projects"] = [{**p, "id": pid.removeprefix("p-"), **dict.fromkeys(_DUTY, ""), "contribution": said.get(pid, "")} if pid in stale else p if p.get("id") else {**p, "id": pid.removeprefix("p-")}
                               for pid, p in projects if pid not in gone]
        claim = (material.get("claim") or "").strip()
        if claim and (owner := next((pid for pid, p in projects if (p.get("contribution") or "").strip()[:800] == claim), None)) in stale:
            material["claim"] = (said.get(owner) or next((p["contribution"] for p in dossier["projects"] if (p.get("contribution") or "").strip()), ""))[:800]
        rows, dropped = interview_catalog.build(old[1], old[0]).projects, set()
        # 单独绑定的仓库和主扫描可能各存了一份不同长度的摘录，主张也不一定写了项目名。
        main = [p for a in material.get("code_audits") or () for p in a.get("evidence") or ()]
        main.extend(material.get("code_evidence") or ())
        spans = [{**_span(material.get("scan_id"), p), "item": p} for p in main]
        blocked = {id(p) for p in main} - {id(s["item"]) for s in _left_on(codes, old[1], spans)} if codes else set()

        def left(owner, pieces, off, scan_id):
            kept = []
            for p in pieces:
                ref = SimpleNamespace(path=p["path"], excerpt=(p.get("excerpt") or "")[:1100])
                if owner not in off and id(p) not in blocked and code_id(owner or "", ref) not in codes:
                    kept.append(p)
                elif scan_id == material.get("scan_id"):
                    dropped.add((p["path"], p.get("line"), ref.excerpt))
            return kept
        if audits := material.get("code_audits"):
            off = stale - {pid for pid in fresh if sources[pid].get("scan_id") == material.get("scan_id")}
            material["code_audits"] = [{**a, "evidence": kept} for a in audits
                                       if (kept := left(interview_catalog.owner_for_claim(rows, a.get("claim")), a.get("evidence") or (), off, material.get("scan_id"))) or not a.get("evidence")]
        if sources:
            off = stale - fresh
            material["project_sources"] = {}
            for pid, src in sources.items():
                pieces = left(pid, src["pieces"], off, src.get("scan_id"))
                if pid not in off:
                    material["project_sources"][pid] = {**src, "pieces": pieces}
        if pooled := material.get("code_evidence"):
            material["code_evidence"] = [p for p in pooled if id(p) not in blocked and not any(
                p["path"] == path and p.get("line") == line and text.startswith(p.get("excerpt") or "") for path, line, text in dropped)]
    if dossier:
        material["dossier"] = dossier
    return profile, material


def planned(choices, request, source: dict, scan):
    """安排下一场的题目时看到的材料。停用、撤回的项目不点名，它的源码题也不出。冻结进计划的仍是原材料，再打开时能恢复。"""
    if not choices:
        return request, source, scan
    profile, seen = _settled(request.profile.model_dump(), source, choices, view="plan")
    if scan and (probes := scan.get("counterfactual_probes")) and _blocked_probe(source, probes[0], _off_code(choices)):
        scan = None
    reading = {pid for pid, p in _projects(source, request.profile.model_dump()) if source.get("scan_id") and p.get("repository_scan") == source["scan_id"]}
    if reading and reading <= {key.partition(":")[2] for key, row in choices.items() if key.startswith("project:") and row.state != "on"}:
        scan, seen = None, {**seen, "scan_id": None, "repository": "", "commit": "", "code_evidence": [], "code_audits": []}
    return request.model_copy(update={"profile": request.profile.model_copy(update=profile)}), seen, scan


def _restaged(plan: dict, off: set[str]) -> list[dict]:
    """原定要聊的项目停用或撤回了：有别的项目就聊别的，没有就问不点名的题。源码题绑着代码，不能换。"""
    from proofpilot.domain import interview_modules

    left = [(pid, p) for pid, p in _projects(plan["material"], plan["profile"]) if pid not in off and (p.get("contribution") or "").strip()]
    used, out = {s.get("project_id") for s in plan["stages"]}, []
    for stage in plan["stages"]:
        if stage.get("project_id") not in off or stage["id"] not in interview_catalog.PROJECT_STAGES:
            out.append(stage)
            continue
        pid, project = next((row for row in left if row[0] not in used), left[0] if left else (None, {}))
        used.add(pid)
        name, english, opening = project.get("name", ""), plan["profile"].get("language") == "en", stage["opening"]
        if stage["id"] != "intro":
            opening = interview_modules.english_opening(stage["id"], name) if english else interview_modules.resume_opening(name, "") if stage["id"] == "resume" else interview_modules.design_opening(name)
        elif stage.get("project_name") and stage["project_name"] in opening:
            opening = interview_modules.intro_opening(plan["profile"].get("role", ""), english=english)
        out.append({**{k: v for k, v in stage.items() if k != "project_label"}, "project_id": pid, "project_name": name, "opening": opening})
    return out


def _overlay(plan: dict, turns, choices, *, shown: bool = False) -> tuple[dict, list[dict]]:
    """把本人的选择叠到开场时冻结的材料上。不改原记录，只影响往下的提问。shown是给他自己看的那一份。"""
    if not choices:
        return plan, list(turns)
    profile, material = _settled(plan["profile"], plan["material"], choices, "shown" if shown else "model")
    roles, off = {}, set()
    wrote = {pid: p.get("contribution") or "" for pid, p in _projects(plan["material"], plan["profile"])}
    for item_id, row in choices.items():
        kind, _, key = item_id.partition(":")
        if kind != "project":
            continue
        if row.state != "on":
            off.add(key)
        if row.state == "muted":
            roles[key] = {"ownership": "excluded", "responsibility": "", "after": None}
        elif row.state == "on" and (text := _text(row, wrote.get(key))):
            read = _reread(row, (plan["material"].get("project_sources") or {}).get(key))
            roles[key] = {"ownership": "confirmed", "responsibility": text, "after": (row.since or {}).get("turn"), **({"reread": True} if read else {})}
    out = {**plan, "profile": profile, "material": material, **({"case_roles": roles} if roles else {})}
    blocked = _off_code(choices, "withdrawn" if shown else "")
    if blocked and plan.get("stages"):
        out["stages"] = [
            {**{k: v for k, v in stage.items() if k != "probe"}, "opening": CODE_GONE}
            if stage.get("probe") and _blocked_probe(plan["material"], stage["probe"], blocked) else stage
            for stage in plan["stages"]]
    if carried := plan.get("handoff_roles"):
        # 上一场口头改过的分工，跟着说它的那一答走。
        heard = plan.get("handoff_basis") or {}
        out["handoff_roles"] = {pid: duty for pid, duty in carried.items() if pid not in heard or ruling(choices, heard[pid], ahead=True) == ("on", "")}
    if off and not shown and plan.get("live") and plan.get("stages"):
        out["stages"] = _restaged(out, off)
    return out, [emptied(t) if t.get("muted") else t for t in spoken(turns, choices)]


def ruling(choices, turn_id: str, *, ahead: bool = False) -> tuple[str, str]:
    """他对自己说过的一答怎么定的：用不用（on、muted、withdrawn），更正成了什么说法。凡是要用他原话的地方都从这里问。

    撤回和更正不分当场还是散场以后，处处算数。往期里的停用只管带不带给后面的场次（ahead为真），那一场自己的复盘照评；
    在往期里再打开，当场的停用也跟着解除。"""
    past, live = (choices.get(f"{key}:{turn_id}") for key in ("past", "live"))
    rows = [row for row in (past, live) if row]
    if any(row.state == "withdrawn" for row in rows):
        return "withdrawn", ""
    row = past if past and (ahead or past.state == "on") else live
    return row.state if row else "on", next((r.text for r in rows if r.text), "")


def stamped(at) -> str:
    """记下时间用来比先后。库里读出来的没带时区，一律按UTC。"""
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="microseconds")


def revised(choices, turn_id: str) -> str:
    """这一答是什么时候改的口。没改过是空串。"""
    row = next((r for key in ("past:", "live:") if (r := choices.get(key + turn_id)) and r.text), None)
    return ((row.since or {}).get("at") or stamped(row.updated_at)) if row else ""


def basis(choices, refs, made=None) -> str:
    """从他的几答得来的东西还能不能用。停用、撤回跟着那一答走；那一答在它写下以后又改过口，就是corrected。"""
    states = {ruling(choices, ref, ahead=True)[0] for ref in refs or ()}
    if out := next((s for s in ("withdrawn", "muted") if s in states), ""):
        return out
    return "corrected" if made is not None and any(revised(choices, ref) > stamped(made) for ref in refs or ()) else "on"


FOLLOWS = {"withdrawn": "那一答已经撤回，这一条不再用。", "muted": "那一答停用了，这一条跟着停。", "corrected": OLD_WORDS}


def _follow(item: Item, state: str) -> Item:
    """由他的一答得来的条目，那一答不算数了就跟着停。"""
    if state == "on" or item.state == "withdrawn":
        return item
    text = {"text": "", "say": ""} if state == "withdrawn" else {}
    return replace(item, state=state, note=FOLLOWS[state], actions=(), **text)


def _reworded(data: dict, text: str) -> dict:
    """换成更正后的说法。当时从旧话里摘出来的那句，和照旧话改的分工，一起去掉。"""
    out = {**{k: v for k, v in data.items() if k != "retained_quote"}, "answer": text}
    if duty := ((data.get("decision") or {}).get("project_switch") or {}).get("responsibility"):
        if duty not in text:
            out["decision"] = {k: v for k, v in data["decision"].items() if k != "project_switch"}
    return out


def guarded(generate, veil: withheld.Veil):
    """同一个调用模型的函数，送出去的字先盖过。"""
    if not veil:
        return generate

    async def covered(purpose, mission_id, instruction, evidence, **extra):
        return await generate(purpose, mission_id, veil(instruction), veil(evidence), **veil(extra))
    return covered


def emptied(turn: dict) -> dict:
    """只留这一轮发生过：题目、环节和动作都在，他说的和照着它写的都清空。"""
    out = {k: type(v)() if k in _HIS and v is not None else v for k, v in turn.items()}
    if decision := turn.get("decision"):
        out["decision"] = {k: v for k, v in decision.items() if k not in _HIS_DECISION}
    out.pop("first_said", None)
    return {**out, "answer": ""}


def _echoes(turns, choices) -> dict[str, str]:
    """一答停用、撤回或改过以后，面试官接着应它的那句复述（“好，靠单号去重，我清楚了。”）也不算数，只留后面的题。"""
    from proofpilot.domain.reporting.questions import bare_question

    lines = {t.get("followup_question") for t in turns if ruling(choices, t["turn_id"]) != ("on", "")}
    return {line: bare for line in lines if line and (bare := bare_question(line)) != line}


def _unechoed(row: dict, echoes: dict[str, str]) -> dict:
    """同一句话在这一轮是下一问，在后一轮是题面，要一起换。"""
    if not echoes:
        return row
    out = {k: echoes.get(v, v) if isinstance(v, str) else v for k, v in row.items()}
    if (first := out.get("origin")) and first.get("text") in echoes:
        out["origin"] = {**first, "text": echoes[first["text"]]}
    return out


def spoken(turns, choices) -> list[dict]:
    """他说过的话。更正过的换成新说法，停用的标muted，撤回的再标withdrawn、正文清空。记录本身不改，叠两次和叠一次一样。"""
    out, echoes = [], _echoes(turns, choices)
    for turn in turns:
        state, text = ruling(choices, turn["turn_id"])
        if text and "first_said" not in turn:
            turn = {**_reworded(turn, text), "first_said": turn["answer"], "revised_at": revised(choices, turn["turn_id"])}
        if state == "muted":
            turn = {**turn, "muted": True}
        elif state == "withdrawn":
            turn = {**emptied(turn), "muted": True, "withdrawn": True}
        elif any(f"{key}:{turn['turn_id']}" in choices for key in ("past", "live")):
            turn = {**turn, "reopened": True}  # 停用过又打开的，停用期间没评过它
        out.append(_unechoed(turn, echoes))
    return out


def _wrote(records, keys: set[str]) -> dict[str, dict[str, bool]]:
    """这些条目在每一版材料里原来怎么写的：开场时冻结的和每一版档案都算。值为真的是代码。空键下是别的、没被问到的代码。"""
    out = {key: {} for key in keys} | {"": {}}
    if not keys:
        return out
    for row in records:
        if row.kind not in {"interview_plan", "dossier"}:
            continue
        plan = row.data if row.kind == "interview_plan" else _draft_plan(row, records)
        profile, material = plan["profile"], plan["material"]
        for key in keys & _TEXTS.keys():
            out[key].update(dict.fromkeys(filter(None, (h.get(_TEXTS[key]) for h in (profile, material.get("dossier") or {}))), False))
        if not keys - _TEXTS.keys():
            continue
        raw = (material.get("dossier") or {}).get("projects") or ()
        for i, project in enumerate(interview_catalog.build(material, profile).projects):
            if (found := out.get(f"project:{project.project_id}")) is not None:
                found.update(dict.fromkeys(filter(None, [*(getattr(project, name) for name in _DUTY), i < len(raw) and raw[i].get("contribution")]), False))
                found.update({ref.excerpt: True for ref in project.code})
            for ref in project.code:
                if (found := out.get(code_id(project.project_id, ref))) is not None:
                    found[ref.excerpt] = True
                elif f"project:{project.project_id}" not in out:
                    out[""][ref.excerpt] = True
    return out


def standing(audits: list[dict], records, choices) -> list[dict]:
    """源码核对里，撤回了的项目那几条主张不再列。"""
    keys = {key for key, row in choices.items() if key.startswith("project:") and row.state == "withdrawn"}
    gone = {part for wrote in _wrote(records, keys).values() for one, code in wrote.items() if not code for part in (one.strip(), one.strip()[:800])}
    return [a for a in audits if (a.get("claim") or "").strip() not in gone] if gone else audits


def _flat(value) -> str:
    """材料里的字，一条一行。"""
    if isinstance(value, dict):
        value = list(value.values())
    return "\n".join(map(_flat, value)) if isinstance(value, (list, tuple)) else value if isinstance(value, str) else ""


def _sourced(turns):
    """面试官每一问的来历：紧跟着哪一答，记录里又写明引了哪些。"""
    last = {}
    for turn in turns:
        sid, decision = turn.get("session_id"), turn.get("decision") or {}
        if sid in last:
            yield last[sid]._replace(text=turn.get("question") or "")
        refs = {*(decision.get("source_turn_ids") or ()), *(r["id"].removeprefix("live:").removeprefix("past:") for r in decision.get("case_refs") or ())}
        last[sid] = withheld.Asked(turn.get("followup_question") or "", frozenset(refs), turn["turn_id"])
        yield last[sid]


def _versions(choices, turn_id: str) -> tuple[list[str], dict]:
    """这一答在案卷里改过几种说法。正文还在的给正文，已经换掉或清空的只有摘要。"""
    rows = [r for key in ("past", "live") if (r := choices.get(f"{key}:{turn_id}"))]
    kept = [was for r in rows if (was := (r.since or {}).get("was"))]
    return [r.text for r in rows if r.text], {k: [x for was in kept for x in was.get(k, ())] for k in ("whole", "runs", "bits")} if kept else {}


def veiled(turns, choices, records, *texts, shown: bool = False, sid: str | None = None) -> withheld.Veil:
    """别处引了不算数的内容，要盖住哪些。turns是没叠过选择的原记录，texts是另外还在用的材料。

    他的回答、项目分工、简历、招聘信息和代码都算，更正过又再改掉的中间说法也算。给模型看的，停用、撤回和更正前的都盖；
    给他自己看的（shown），只盖撤回的。写了sid是看那一场自己的，别的场也说过的同一句不能拿来当作没撤。"""
    if not choices:
        return withheld.Veil()
    taken, valid, asked = [], [], ""
    for turn in turns:
        asked += f"\n{turn.get('question') or ''}"
        said, key = turn.get("answer") or turn.get("control_text") or "", turn["turn_id"]
        (state, text), (others, was) = ruling(choices, key), _versions(choices, key)
        if state == "withdrawn" or not shown and (state != "on" or others or was):
            taken += [(turn.get("session_id"), withheld.Taken(one, asked, key)) for one in {said, *others} if state != "on" or one != text]
            if was:
                taken.append((turn.get("session_id"), withheld.Taken("", asked, key, was)))
        if state != "withdrawn" and (state == "on" or shown) and not turn.get("retracted") and not turn.get("corrected_by"):
            valid.append((turn.get("session_id"), "\n".join([text or said, *([said] if shown else [])])))
    keys = {key for key, row in choices.items() if (key in _TEXTS or key.startswith(("project:", "code:")))
            and (row.state == "withdrawn" or not shown and (row.state != "on" or row.text or (row.since or {}).get("was")))}
    known = _wrote(records, keys)
    texts = (*texts, list(known.pop("")))
    for key, wrote in known.items():
        row = choices[key]
        taken += [(None, withheld.Taken(one, "", key, {}, code)) for one, code in {**({row.text: False} if row.text else {}), **wrote}.items()]
        if was := (row.since or {}).get("was"):
            taken.append((None, withheld.Taken("", "", key, was)))
    if not taken:
        return withheld.Veil()
    latest = next((r for r in reversed(records) if r.kind == "dossier"), None)
    if latest:
        draft = _draft_plan(latest, records)
        texts = (*texts, *_settled(draft["profile"], draft["material"], choices, "shown" if shown else "model"))
    uses, lines = [_flat(t) for t in texts], list(_sourced(turns))
    if sid is None:
        return withheld.veil([t for _, t in taken], [*(v for _, v in valid), *uses], lines)
    return (withheld.veil([t for at, t in taken if at == sid], [*(v for at, v in valid if at == sid), *uses], lines)
            | withheld.veil([t for at, t in taken if at != sid], [*(v for _, v in valid), *uses], lines))


def hushed(turns, choices, records, *texts):
    """给他自己看的整份内容，最后统一盖一遍。哪一场的内容按哪一场的盖：两场说过同一句，只撤一场，另一场照旧。"""
    everywhere, own = veiled(turns, choices, records, *texts, shown=True), {}
    sessions = {t.get("session_id") for t in turns if ruling(choices, t["turn_id"])[0] == "withdrawn"} - {None}

    def cover(value, sid=None):
        if isinstance(value, dict):
            at = value.get("session_id") if isinstance(value.get("session_id"), str) else sid
            return {key: cover(item, key if key in sessions else at) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return type(value)(cover(item, sid) for item in value)
        if sid in sessions and sid not in own:
            own[sid] = veiled(turns, choices, records, *texts, shown=True, sid=sid)
        return own.get(sid, everywhere)(value)
    return cover if everywhere or sessions else lambda value, sid=None: value


async def left_standing(db, mission_id: str, records) -> list:
    """旧版页面直接列出的面试记录：撤回的那一答清空，别处引了它的盖住，更正过的换成新说法。材料、源码和记录本身不动。"""
    choices = await choices_for(db, mission_id)
    if not any(row.state == "withdrawn" or row.text for row in choices.values()):
        return records
    turns, out = [{**r.data, "turn_id": r.id} for r in records if r.kind == "counterfactual_turn"], []
    cover = hushed(turns, choices, records)
    for r in records:
        data = r.data
        if r.kind == "counterfactual_turn":
            state, text = ruling(choices, r.id)
            data = emptied(data) if state == "withdrawn" else _reworded(data, text) if text else data
        elif r.kind == "interview_plan":
            data = _overlay(data, (), choices, shown=True)[0]
        elif r.kind not in _TALKED:
            out.append(r)
            continue
        out.append(SimpleNamespace(id=r.id, kind=r.kind, data=cover(data), created_at=r.created_at))
    return out


def own_projects(row, records, choices) -> list[dict]:
    """这一版档案里他还认的项目。停用、撤回的不列，更正过的用新说法。"""
    draft = _draft_plan(row, records)
    return _settled(draft["profile"], draft["material"], choices, view="plan")[1]["dossier"].get("projects") or []


async def withdrawn(db, mission_id: str, sid: str | None = None) -> tuple[set[str], withheld.Veil]:
    """这份投递里撤回的几答，每一种说法各留一个摘要，和别处引了它们的地方怎么盖。没有撤回过就都是空的。写了sid的，只认那一场的整段。"""
    from proofpilot.api.routers.studio import _interview_turns
    from proofpilot.domain.repository import records_for

    choices = await choices_for(db, mission_id)
    if not any(key.startswith(("live:", "past:", "project:", "code:")) and row.state == "withdrawn" for key, row in choices.items()):
        return set(), withheld.Veil()
    records = await records_for(db, mission_id)
    turns = _interview_turns(records)
    said = {one for t in turns if sid in {None, t.get("session_id")} and ruling(choices, t["turn_id"])[0] == "withdrawn" for one in spellings(choices, t)}
    return said, veiled(turns, choices, records, shown=True, sid=sid)


def spelled(text: str) -> str:
    return withheld.mark(text.strip()[:6000])


def spellings(choices, turn) -> set[str]:
    """这一答用过的每一种说法，各留一个摘要，用来认出别处存下的整段。"""
    texts, was = _versions(choices, turn["turn_id"])
    return {*map(spelled, filter(None, [turn.get("answer") or turn.get("control_text"), *texts])), *was.get("whole", ())}


def timelines(records, turns, choices) -> list[dict]:
    """每一场的经过。turns已经叠过他的选择，经过里引的他的话和分工都照它来。"""
    from proofpilot.domain.interview_timeline import interview_timelines

    out, by_id = interview_timelines(records), {t["turn_id"]: t for t in turns}
    echoes = _echoes([{**r.data, "turn_id": r.id} for r in records if r.kind == "counterfactual_turn"], choices)
    for session in out:
        if session.get("plan"):
            session["plan"] = _overlay(session["plan"], (), choices, shown=True)[0]
        if session.get("stage_history"):
            # 每个环节写的几轮和总数同一个口径，停用、撤回的不算。
            off = Counter(t.get("stage_id") for t in turns if t.get("muted") and t.get("session_id") == session["session_id"] and not t.get("control") and not t.get("corrected_by"))
            session["stage_history"] = [{**part, "turns": max(0, (part.get("turns") or 0) - off[part["id"]])} for part in session["stage_history"]]
        for i, event in enumerate(session["events"]):
            turn = by_id.get(event.get("turn_id"))
            if turn is None or event.get("stage") not in {"answer", "return_followup", "control"}:
                continue
            if turn.get("withdrawn"):
                event = emptied(event)
            elif "first_said" in turn:
                event = {**event, "answer": turn["answer"], "first_said": turn["first_said"], "retained_quote": None}
            if turn.get("source_withdrawn"):
                event = _without_code(event)
            session["events"][i] = {**_unechoed(event, echoes), **{k: True for k in ("muted", "withdrawn") if turn.get(k)}}
    return out


async def kept(db, mission_id: str, records) -> list:
    """带到下一场、拿来前后对比的记录。停用和撤回的回答去掉，更正过的换成新说法，照旧话写的缺口不带。"""
    choices, out, veils = await choices_for(db, mission_id), [], {}
    if not choices:
        return list(records)
    turns = [{**r.data, "turn_id": r.id} for r in records if r.kind == "counterfactual_turn"]
    for r in records:
        state, text = ruling(choices, r.id, ahead=True)
        if state != "on":
            continue
        data = {**_reworded(r.data, text), "gaps": []} if text else r.data
        if r.kind == "counterfactual_turn":
            # 题面引了不算数的话，拿去再问以前先去掉那一句。去掉以后不成一问的，题面是空的。
            sid = data.get("session_id")
            if sid not in veils:
                veils[sid] = veiled(turns, choices, records, sid=sid)
            data = {**data, **{k: veils[sid].clean(data[k]) for k in ("question", "followup_question") if data.get(k) and veils[sid].quotes(data[k])}}
        out.append(r if data is r.data or data == r.data else SimpleNamespace(id=r.id, kind=r.kind, data=data, created_at=r.created_at))
    return out


def _within(ref, function: dict) -> bool:
    """这个函数是不是在他停用的那一段里。"""
    if ref.path != function["path"]:
        return False
    if not (ref.line and function.get("line")):  # 没有行号可比，也没带源码，就当是同一段
        return "source" not in function or ref.excerpt.strip() in function["source"]
    last = max(function.get("last", 0), function.get("at", function["line"]) + function["lines"] - 1)
    return function["line"] <= ref.line + ref.excerpt.count("\n") and ref.line <= last


def _off_code(choices, only: str = "") -> set[str]:
    return {key for key, row in choices.items() if (row.state == only if only else row.state != "on") and key.startswith(("project:", "code:"))}


def _span(scan_id, piece):
    """按扫描、文件和行段定位源码。"""
    line, last = piece.get("line_start") or piece.get("line"), piece.get("line_end")
    source = piece.get("before_code") or piece.get("excerpt") or ""
    return {"scan_id": scan_id, "path": piece.get("path"), "line": line, "source": source,
            "lines": last - line + 1 if line and last else source.count("\n") + 1}


def _blocked_probe(material, probe, off):
    piece = _span(probe.get("scan_id") or material.get("scan_id"), probe)
    return bool(off and not _left_on(off, material, [piece]))


def shown_turns(records, turns, choices):
    """先按案卷还原回答，再去掉已撤回的源码引用。"""
    turns = spoken(turns, choices)
    off = _off_code(choices, "withdrawn")
    if not off:
        return turns
    pieces = [{**_span(r.id, p), "key": (r.id, i, p["probe_id"])} for r in records if r.kind == "studio_scan"
              for i, p in enumerate(r.data.get("counterfactual_probes") or ())]
    gone = {p["key"] for p in pieces} - {p["key"] for p in _available(records, off, pieces)}
    return [_without_code(t) if (t.get("scan_id"), t.get("probe_index"), t.get("probe_id")) in gone else t for t in turns]


def _without_code(turn):
    decision = {k: v for k, v in (turn.get("decision") or {}).items() if k not in {"cited_code", "basis_quote"}}
    return {**{k: v for k, v in turn.items() if k not in {"probe_index", "origin", "rule_offer", "source_diff", "sources", "unified_diff"}},
            "question": CODE_GONE, "decision": decision, "source_withdrawn": True}


def shown_session(view, choices):
    """场次回执和复盘用同一份题面。"""
    if view and (agenda := view.get("agenda")) and choices:
        agenda["plan"] = _overlay(agenda["plan"], (), choices, shown=True)[0]
    return view


def shown_scan(scan, records, choices):
    """刷新时也去掉已撤回的题面和摘录，保留原题序号。"""
    off = _off_code(choices, "withdrawn")
    if not off:
        return scan
    probes = scan.get("counterfactual_probes") or []
    evidence = [p for a in scan["audits"] for p in a.get("evidence") or ()]
    pieces = [{**_span(scan["scan_id"], p), "item": p} for p in [*probes, *evidence]]
    left = {id(part["item"]) for part in _available(records, off, pieces)}
    audits = [{**a, "evidence": [p for p in a.get("evidence") or () if id(p) in left]} for a in scan["audits"]]
    public = ("probe_id", "path", "symbol", "mutation_label", "mutation_type", "skill_domain")
    kept = [p if id(p) in left else {**{k: p[k] for k in public if k in p}, "question": CODE_GONE,
                                     "before_code": "", "after_code": "", "unified_diff": ""} for p in probes]
    return {**scan, "audits": audits, "counterfactual_probes": kept}


async def runnable(db, mission_id: str, material: dict, functions: list[dict]) -> list[dict]:
    """能拿去跑的函数。本人停用、撤回的项目和片段不算。material要开场时冻结的那一份，叠过选择的已经看不出去掉了哪几段。"""
    off = _off_code(await choices_for(db, mission_id))
    return _left_on(off, material, functions) if off else functions


async def usable(db, mission_id: str, functions: list[dict], *, only: str = "") -> list[dict]:
    """这份投递里还能用的函数，不论出自哪一次扫描。每一版档案都查一遍，旧扫描里的同一段也算停用。"""
    if not functions or not (off := _off_code(await choices_for(db, mission_id), only)):
        return functions
    records = list(await db.scalars(select(Record).where(Record.mission_id == mission_id, Record.kind.in_(("dossier", "studio_scan", "interview_plan")))
                                    .order_by(Record.created_at, Record.id)))
    return _available(records, off, functions)


def _available(records, off, functions):
    for row in records:
        if row.kind in {"interview_plan", "dossier"}:
            material = row.data["material"] if row.kind == "interview_plan" else _draft_plan(row, records)["material"]
            functions = _left_on(off, material, functions)
    return functions


async def require_code(db, mission_id: str | None, piece: dict) -> None:
    """接着拿以前的一段代码出题以前，先看他在案卷里还让不让用。以前的记录照样能看。"""
    if not mission_id or not piece.get("scan_id") or await usable(db, mission_id, [piece]):
        return
    choices = await choices_for(db, mission_id)
    took = _off_code(choices, "withdrawn") and not await usable(db, mission_id, [piece], only="withdrawn")
    raise StateConflictError("这段代码你已经撤回了，不能再拿来出题。以前的记录还能看。" if took else "这段代码你已经停用了。想接着用，先在案卷里打开它。以前的记录还能看。")


def _left_on(off, material: dict, functions: list[dict]) -> list[dict]:
    sources, kept, gone, parts = material.get("project_sources") or {}, set(), set(), []
    for project in interview_catalog.build(material, {}).projects:
        scan = (sources.get(project.project_id) or {}).get("scan_id") or (project.code and material.get("scan_id"))
        (gone if f"project:{project.project_id}" in off else kept).add(scan)
        parts += [(scan, ref) for ref in project.code if code_id(project.project_id, ref) in off]
    return [f for f in functions if f["scan_id"] not in gone - kept and not any(scan == f["scan_id"] and _within(ref, f) for scan, ref in parts)]


def _project_ids(material: dict, profile: dict) -> list[str]:
    return [p.project_id for p in interview_catalog.build(material, profile).projects]


async def view(db, mission_id: str, plan: dict, turns) -> tuple[dict, list[dict]]:
    """题卡和现场按钮用的同一份材料，与下一问看到的一致。"""
    return _overlay(plan, turns, await choices_for(db, mission_id))


async def plain_case(db, mission_id: str, plan: dict, records, turns) -> Case:
    """旧版面试不列条目，前文、要盖住的话和等模型时有没有改过，同样按他现在的选择来。"""
    choices = await choices_for(db, mission_id)
    shown, heard = _overlay(plan, turns, choices)
    return Case((), shown, tuple(heard), _stamp(choices), veiled(turns, choices, records, shown["profile"], shown["material"]))


def snapshot(choices) -> Case:
    """只用来在等完模型以后比对案卷改没改过。"""
    return Case(stamp=_stamp(choices))


async def open_case(db, user_id: int, mission_id: str, plan: dict, records, turns) -> Case:
    """汇成这一场的案卷。只读本人这份投递，别的投递和别人的材料查询时就不进来。"""
    from proofpilot.domain.reporting.interview_notes import review_turns

    choices = await choices_for(db, mission_id)
    shown, heard = _overlay(plan, turns, choices)
    reviewed = review_turns(shown_turns(records, turns, choices))
    checks = await _checks(db, mission_id, choices, records, reviewed)
    by_id = {t["turn_id"]: t for t in reviewed}
    original = [{**t, "review": by_id[t["turn_id"]]["review"]} for t in turns]
    items = [*_job_items(plan, choices), *_resume_items(plan, choices), *_project_items(plan, shown, heard, choices),
             *_live_items(plan, original, choices, checks), *_past_items(plan, shown, heard, records, original, choices, checks, by_id),
             *await _gap_items(db, user_id, mission_id, plan, choices), *note_items(plan, choices),
             *await _coach_items(db, mission_id, records, choices), *_approach_items(plan)]
    return Case(tuple(items), shown, tuple(heard), _stamp(choices),
                veiled(turns, choices, records, shown["profile"], shown["material"]))


def _decide(item: Item, choices, *, default: str = "on", actions=("mute", "correct"), wrote: str | None = None) -> Item:
    """条目自己的状态优先，其次是本人的选择。已经被新说法替代的，仍可以撤回。wrote是档案里这一栏现在的写法。"""
    row = choices.get(item.id)
    item = replace(item, actions=tuple(actions))
    if row and row.state == "withdrawn":
        return replace(item, state="withdrawn", text="", say="", note="已撤回，不会再给面试官。", actions=())
    if item.state != "on":
        return replace(item, actions=tuple(a for a in actions if a == "forget" and item.state in {"corrected", "out"}))
    if row is None:
        return replace(item, state=default)
    if row.text and not _text(row, wrote):
        item = replace(item, note="你后来在档案里改过，用的是档案里的。")
    elif row.text:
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
            yield _decide(Item(key, "job", title, text, source, at=source.get("at", "")), choices, actions=("correct",) if key == "job:role" else ("mute", "correct"), wrote=text)


def _resume_items(plan, choices):
    dossier = plan["material"].get("dossier") or {}
    for key, title in (("education", "教育经历"), ("skills", "技能")):
        if text := dossier.get(key):
            yield _decide(Item(f"resume:{key}", "resume", title, text, _origin(plan, key), say=f"{title}：{text}", alias=_ALIAS[f"resume:{key}"]), choices, wrote=text)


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
        item = _decide(item, choices, actions=("mute", "correct", "forget"), wrote=raw.get("contribution") or "")
        if now and now.ownership == "teammate":
            item = replace(item, note="你说过这部分由队友负责，不问实现。")
        elif now and now.corrected and now.ownership == "confirmed":
            item = replace(item, text=now.contribution or item.text, note="按你更正后的分工。")
        yield item
        if limits := "；".join(filter(None, [project.exclusions, project.shared and f"团队一起做的：{project.shared}"])):
            yield Item(f"limit:{project.project_id}", "project", f"{project.name}里不算你的部分", limits, item.source, state=item.state, project_id=project.project_id)
        usable, listed = {code_id(project.project_id, c) for c in now.code} if now else set(), set()
        scope = (plan["material"].get("project_sources") or {}).get(project.project_id) or {}
        for ref in project.code:
            if (key := code_id(project.project_id, ref)) in listed:
                continue  # 同一个文件里两段一模一样的，停用也是一起停，只列一次
            listed.add(key)
            piece = Item(key, "code", f"{ref.path}:{ref.line or '?'}", ref.excerpt,
                         {"label": f"{project.name}的仓库", **({"url": raw["repository_url"]} if raw.get("repository_url") else {})},
                         version=ref.version[:40], project_id=project.project_id, refs=tuple(filter(None, [scope.get("scan_id")])), say=ref.excerpt,
                         alias=code_words.read_aloud(f"{ref.path}\n{ref.excerpt}"))
            piece = _decide(piece, choices, actions=("mute", "forget"))
            if piece.state == "on" and piece.id not in usable:
                piece = replace(piece, state="corrected" if now and now.corrected else "out", note="你更正过分工，旧分工对应的代码不再拿来问。把仓库再读一次，就能照新的分工接着问。" if now and now.corrected else "")
            yield piece


def _as_asked(item: Item, turn: dict) -> Item:
    """标题仍是原题，换过的问法和给过的提示写在回答旁。"""
    from proofpilot.domain.reporting.questions import of

    root = of(turn)
    note = item.note
    if item.state != "withdrawn":
        if root["hint"]:
            note += "作答前给过提示。"
        if asked := root.get("asked"):
            note += "当时问的是“" + asked.replace("`", "") + "”"
    return replace(item, title=root["question"].replace("`", ""), note=note)


async def _checks(db, mission_id: str, choices, records, heard) -> dict[str, list[dict]]:
    """拿他的话真跑过、有结论的，按出自哪一答分好。正在面的这一场只收已经当面说过的，散场以后全都收。"""
    query = (select(live_check.LiveCheck, duel.Duel).join(duel.Duel, duel.Duel.id == live_check.LiveCheck.duel_id)
             .where(live_check.LiveCheck.mission_id == mission_id).order_by(live_check.LiveCheck.created_at))
    if off := _off_code(choices):
        functions = [{**f, "scan_id": r.id} for r in records if r.kind == "studio_scan" for f in mind_sources.from_scan(r.data)]
        left = _available(records, off, functions)
        blocked = {live_check._place(f) for f in functions} - {live_check._place(f) for f in left}
        if blocked:
            origin = duel.Board.origin
            where = tuple_(origin["refs"][0].as_string(), origin["path"].as_string(), live_check.LiveCheck.entry)
            query = query.join(duel.Board, duel.Board.id == duel.Duel.board_id).where(where.not_in(blocked))
    rows = await db.execute(query)
    over = {r.data["session_id"] for r in records if r.kind == "event" and r.data.get("action") == "studio_interview" and r.data.get("status") == "finished"}
    out, turns = {}, {t["turn_id"]: t for t in heard}
    for row, said in rows:
        if not row.told_turn and row.session_id not in over:
            continue
        found = live_check.brief(row, said, turn=turns.get(row.turn_id)) or live_check.agreement(row, said)
        if found:
            out.setdefault(row.turn_id, []).append({**found, **live_check.reason(row, turns)})
    return out


def _check_items(item: Item, key: str, answer: str, checks, *, kind: str, title: str):
    """由一答引出的核对结果，停用、撤回、更正都跟着那一答走。"""
    redone = item.state == "on" and item.text != answer
    for found in checks.get(key, ()):
        seen = live_check.review_line(found)
        yield Item(f"check:{found['id']}", kind, title, "" if item.state == "withdrawn" else seen, {"label": "当场跑过"}, state="corrected" if redone else item.state,
                   project_id=item.project_id, at=item.at if kind == "past" else "", say=seen, refs=(key,), note="你改过那一答，核对的是旧说法。" if redone else "")


def _live_items(plan, turns, choices, checks=None):
    """现场的每一答，和由它引出的核对结果。那一答不算数了，核对结果跟着停。"""
    from proofpilot.domain.reporting.interview_notes import declined_answer

    for turn in turns:
        # 当场被当成换话题、更正分工或请求解释的那段话，复盘照样写着，也是他的一答。
        if skipped := declined_answer(turn) or turn.get("control") and turn.get("control_text"):
            turn = {**turn, "answer": skipped}
        if turn.get("session_id") != plan.get("session_id") or not (turn.get("answer") or "").strip() or turn.get("control") and not skipped:
            continue
        state = "corrected" if turn.get("corrected_by") else "withdrawn" if turn.get("retracted") else "on"
        item = Item("live:" + turn["turn_id"], "live", "", "" if state == "withdrawn" else turn["answer"],
                    {"label": turn.get("stage_title") or "这一场"}, state=state, project_id=(turn.get("decision") or {}).get("project_id"), refs=(turn["turn_id"],))
        choice = choices.get(item.id)
        if past := choices.get("past:" + turn["turn_id"]):
            # 散场后的更正和撤回也管这一场，往期的开关只管下一场。
            current, text = ruling(choices, turn["turn_id"])
            choice = SimpleNamespace(state=current, text=text, updated_at=past.updated_at, since={})
        item = _decide(item, {item.id: choice}, actions=("mute", "forget") if skipped else ("mute", "correct", "forget"))
        yield _as_asked(item, turn)
        yield from _check_items(item, turn["turn_id"], turn["answer"], checks or {}, kind="live", title="当场核对过的一句")
        if receipt := turn.get("challenge_receipt"):
            yield Item("run:" + turn["turn_id"], "live", "动手题的运行结果", receipt.get("question", ""), {"label": "实际运行"}, state=state)


def _past_items(plan, shown, heard, records, turns, choices, checks, by_id):
    """往期只用已经结束、仍然有效的原答。项目分工后来改过的，那时的说法不再给任何角色。"""
    # 复盘要读这里的选择，两边互相引用
    from proofpilot.domain.reporting.interview_notes import saved_feedback

    answers = [(key, data) for key, data in coach.eligible_turns(records, skipped=True).items() if data["session_id"] != plan.get("session_id")]
    if not answers:
        return
    allowed = choices.get(PAST)
    default = "on" if (allowed.state == "on" if allowed else plan["profile"].get("use_history")) else "muted"
    yield Item(PAST, "past", "把往期面试带给面试官", "打开后，下一问起会按相关程度带上你以前讲过的内容。", state=default, actions=("mute", "use"))
    plans = {r.data["session_id"]: r.data for r in records if r.kind == "interview_plan"}
    dates = {r.data["session_id"]: format_utc_datetime(r.created_at) for r in records if r.kind == "interview_plan"}
    reviewed = list(by_id.values())
    feedback = saved_feedback(records, reviewed)
    notes = {row["turn_id"]: row for one in feedback.values() for row in one.get("turns", ())}
    open_points = {p["turn_id"] for one in feedback.values() for p in one.get("points", ()) if p.get("kind") == "gap"}
    now = interview_catalog.catalog_for(shown, heard, plan.get("session_id"))
    then = {}
    for key, data in answers[-PAST_LIMIT:]:
        sid = data["session_id"]
        if data.get("premise_slip") or sid not in plans:
            continue
        if sid not in then:
            then[sid] = interview_catalog.catalog_for(plans[sid], reviewed, sid)
        pid = (data.get("decision") or {}).get("project_id")
        old, new = (then[sid].entry(pid), now.entry(pid)) if pid else (None, None)
        state, why = "on", ""
        if pid and (old is None or new is None):
            state, why = "out", "这个项目已经不在档案里。"
        elif pid and (new.ownership != "confirmed" or old.ownership != "confirmed" or old.contribution.strip() != new.contribution.strip()):
            state, why = "corrected", "你后来改过这个项目的分工，那时的说法不再给面试官。"
        shaky = key in open_points or (notes.get(key) or {}).get("grade") in _SHAKY
        question, answer = live_context.dialogue_excerpt(data["question"], 80), live_context.dialogue_excerpt(data["answer"], 600)
        item = Item(f"past:{key}", "past", "", data["answer"], {"label": "往期面试"}, state=state, project_id=pid, at=dates.get(sid, ""),
                    say=f"问：{question}{_REPLIED}{answer}" + ("（当时没讲清）" if shaky else ""), note=why or ("当时没讲清" if shaky else ""), refs=(key,))
        # 面试时就停用、更正或撤回过的，到了往期还是那样，直到他在往期里另做选择。更正过不等于同意带上往期。
        row = choices.get(item.id) or choices.get("live:" + key)
        if row and row.state == "on" and (row.item_id != item.id or (row.since or {}).get("follow")):
            row = SimpleNamespace(state=default, text=row.text, updated_at=row.updated_at, since={})
        item = _decide(item, {item.id: row}, default=default, actions=("mute", "forget") if data.get("control") else ("mute", "correct", "forget"))
        if row and row.text and item.text == row.text:  # 换的是他的话。哪一场说的、当时问的是什么，还照原来
            item = replace(item, at=dates.get(sid, ""), say=f"问：{question}{_REPLIED}{live_context.dialogue_excerpt(row.text, 600)}")
        if item.state == "muted":  # 单独打开过的，还能再停用
            item = replace(item, actions=("use", *item.actions[1:]))
        yield _as_asked(item, by_id.get(key, data))
        yield from _check_items(item, key, data["answer"], checks, kind="past", title="以前当场核对过的一句")
    listed = {key for key, _ in answers}
    ended = {data["session_id"] for _, data in answers}
    for turn in turns[-2 * PAST_LIMIT:]:
        # 那几场里口头更正过的旧答，和当成现场操作的话，面试官用不到，但复盘还写着，他要能撤回。
        text = turn.get("answer") if turn.get("corrected_by") else turn.get("control_text") if turn.get("control") else ""
        if text and turn["turn_id"] not in listed and turn.get("session_id") in ended:
            key = turn["turn_id"]
            item = Item(f"past:{key}", "past", "", text, {"label": "往期面试"}, state="corrected" if turn.get("corrected_by") else "out", at=dates.get(turn["session_id"], ""),
                        note="你当场更正过，用的是更正后的那句。" if turn.get("corrected_by") else "当时按现场操作处理，不算一答。", refs=(key,))
            item = _decide(item, {item.id: choices.get(item.id) or choices.get("live:" + key)}, actions=("forget",))
            yield _as_asked(item, turn)


async def _gap_items(db, user_id, mission_id, plan, choices):
    allowed = choices.get(PAST)
    default = "on" if (allowed.state == "on" if allowed else plan["profile"].get("use_history")) else "muted"
    rows = [r for r in await gaps.listing(db, user_id, mission_id=mission_id) if r.state in {"open", "practising"}][:20]
    states = await sourced(db, mission_id, rows)
    return [_follow(_decide(Item(f"gap:{r.id}", "past", "以前想错的一处", f"你以为：{r.thought}\n实际上：{r.actual}", {"label": r.source.get("title") or "错位清单"},
                         at=format_utc_datetime(r.created_at), say=f"他以前以为：{r.thought}（核对过，不对）", refs=tuple(r.source.get("refs") or ())),
                            choices, default=default, actions=("mute", "use")), states[r.id]) for r in rows]


async def sourced(db, mission_id: str, rows) -> dict[str, str]:
    """每处错位的来历还算不算数：出自他哪一答、哪段代码。那一答或那段代码停用、撤回了，它也不再用；改过口的是按旧说法记的。"""
    from proofpilot.domain.interview_slip import _piece

    choices = await choices_for(db, mission_id) if rows and mission_id else {}
    if not choices:
        return {r.id: "on" for r in rows}
    duels = {r.id: (r.source or {}).get("id") for r in rows if (r.source or {}).get("type") == "duel"}
    heard = dict((await db.execute(select(live_check.LiveCheck.duel_id, live_check.LiveCheck.turn_id).where(live_check.LiveCheck.duel_id.in_(set(duels.values()))))).all())
    out = {r.id: basis(choices, [*((r.source or {}).get("refs") or ()), *filter(None, [heard.get(duels.get(r.id))])], r.created_at) for r in rows}
    boards = {b.id: _piece(b) for b in await db.scalars(select(duel.Board).where(duel.Board.id.in_({r.source["board"] for r in rows if (r.source or {}).get("board")})))}
    left = {id(p) for p in await usable(db, mission_id, list(boards.values()))}
    for r in rows:
        piece = boards.get((r.source or {}).get("board"))
        if out[r.id] == "on" and piece and piece["scan_id"] and id(piece) not in left:
            out[r.id] = "muted"
    return out


def note_items(plan, choices):
    for item_id, row in choices.items():
        if not item_id.startswith("note:"):
            continue
        state = "next" if row.state == "on" and plan.get("session_id") and (row.since or {}).get("session") == plan["session_id"] else row.state
        item = Item(item_id, "profile", "写给面试官的话", row.text, {"label": "你写的"}, state=state, at=format_utc_datetime(row.created_at), say=row.text,
                    note="这一场已经开始，从下一场起用。" if state == "next" else "已撤回，不会再给面试官。" if state == "withdrawn" else "",
                    actions=() if state == "withdrawn" else ("mute", "use", "correct", "forget"), refs=tuple(row.refs or ()))
        written = (row.since or {}).get("at")
        follows = _follow(item, basis(choices, row.refs, datetime.fromisoformat(written) if written else row.created_at))
        # 按旧说法记下的，他可以改成新的，也可以撤回。
        yield replace(follows, actions=("correct", "forget")) if follows.state == "corrected" else follows


async def _coach_items(db, mission_id, records, choices):
    """教练那边的目标和经历默认只有教练知道。本人选了可用，面试官才看得到。"""
    out = []
    for row in await coach.items(db, mission_id, records):
        if row.kind not in {"story", "goal"} or row.status != "active" or not (text := row.payload.get("note")):
            continue
        title = row.payload.get("title") or "练习目标"
        out.append(_follow(_decide(Item(f"coach:{row.id}", "profile", title, text, {"label": "教练页"}, version=str(row.version), at=format_utc_datetime(row.updated_at),
                                say=text, note="只有教练知道。选“可用”以后面试官才看得到。", refs=tuple(row.source_refs)), choices, default="muted", actions=("mute", "use")), row.basis))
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


async def _clear_copies(db, mission_id, choices, item_id: str) -> None:
    """撤回一答或备注时，把另一处保存的原话也清掉。恢复旧备份时同样处理。"""
    from proofpilot.domain import approach_rules
    from proofpilot.domain.approach import Study

    kind, _, key = item_id.partition(":")
    if twin := choices.get({"past": "live:", "live": "past:"}.get(kind, "-") + key):
        _retire(twin)
        twin.text = ""
    if kind == "note":
        row = choices.get(item_id)
        marks = ((row.since or {}).get("was") or {}).get("whole", ()) if row else ()

        def without_note(feedback):
            text = (feedback or {}).get("note") or ""
            for sentence in approach_rules.wishes(text, written=True):
                if spelled(sentence) in marks:
                    text = text.replace(sentence, "")
            return {**feedback, "note": text} if feedback and "note" in feedback else feedback

        for study in await db.scalars(select(Study).filter_by(mission_id=mission_id)):
            notes = (study.log or {}).get("noted", ())
            if any(n["id"] == item_id for n in notes):
                study.feedback = without_note(study.feedback)
                study.log = {**study.log, "noted": [n for n in notes if n["id"] != item_id],
                             "feedback": without_note(study.log.get("feedback") or {})}


async def carry(db, user_id: int, source: str, target: str, moved: dict[str, str]) -> list[str]:
    """换一家公司再投：项目、简历和代码的停用、撤回、更正一起带过去。招聘信息、公司、岗位和目标是上一家的，不带。

    moved是材料编号的对照。返回撤回的那几条，调用方要记进独立日志。"""
    gone = []
    for key, row in (await choices_for(db, source)).items():
        if not key.startswith(("project:", "resume:", "code:")):
            continue
        since = {k: [moved.get(r, r) for r in v] if k == "read" else v for k, v in (row.since or {}).items() if k in {"was", "of", "at", "read"}}
        db.add(CaseChoice(user_id=user_id, mission_id=target, item_id=key, state=row.state, text=row.text, refs=[moved[r] for r in row.refs or () if r in moved], since=since))
        if row.state == "withdrawn":
            gone.append(key)
    return gone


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
    from proofpilot.domain.repository import records_for

    choices = await choices_for(db, mission_id)
    row = choices.get(item_id)
    if row is None:
        # 面试里更正过的，到了往期另做选择时沿用那次的说法，不能因此变回旧话。
        same = choices.get("live:" + item_id.removeprefix(PAST + ":")) if item_id.startswith(PAST + ":") else None
        row = CaseChoice(user_id=user_id, mission_id=mission_id, item_id=item_id, state=same.state if same else "on", text=same.text if same else "", since=dict(same.since or {}) if same else {})
        if item_id.startswith(PAST + ":") and row.state == "on":
            row.since = {**row.since, "follow": True}  # 只改了字，带不带给后面的场次仍跟往期的总开关
        db.add(row)
    kept = {k: v for k, v in (row.since or {}).items() if k in {"was", "of", "follow"}}
    if action == "correct" and text != row.text or action == "forget":
        _retire(row)
        kept = {**kept, **{k: v for k, v in (row.since or {}).items() if k == "was"}}
    if action == "correct":
        # 更正只改说法，不改用不用。改过以后档案里又写了别的，就听档案的，所以记下此前写过的都是哪几种。
        if item_id in _TEXTS or item_id.startswith("project:"):
            records = await records_for(db, mission_id)
            wrote = [one for one, code in _wrote(records, {item_id})[item_id].items() if not code]
            kept["of"] = sorted({withheld.mark(one.strip()) for one in (*wrote, "", text)})
            if item_id.startswith("project:"):
                kept["read"] = sorted(r.id for r in records if r.kind == "studio_scan")
        # 写给面试官的话改过以后仍从原来那一场的下一场起用。
        row.since = {**(since or {}), **({"session": (row.since or {}).get("session")} if item_id.startswith("note:") else {}), **kept, "at": stamped(utc_now())}
    else:
        row.state = {"mute": "muted", "forget": "withdrawn"}.get(action, "on")
        kept.pop("follow", None)
        row.since = {**{k: v for k, v in (row.since or since or {}).items() if k != "follow"}, **kept}
    row.text = "" if action == "forget" else text if action == "correct" else row.text or ""
    if action == "forget":
        await _clear_copies(db, mission_id, choices, item_id)
    row.refs = list(item.refs)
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
    choices = await choices_for(db, mission_id)
    if (row := choices.get(item_id)) is None:
        db.add(CaseChoice(user_id=user_id, mission_id=mission_id, item_id=item_id, state="withdrawn", text=""))
    else:
        _retire(row)
        row.state, row.text = "withdrawn", ""
    await _clear_copies(db, mission_id, choices, item_id)


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """原记录删除或材料撤回后，本人对这些条目的选择一并删去。

    停用和撤回项目、代码的选择留着：材料换了版本，项目和那段代码还在，不能因此又交给面试官。更正过的说法不留。
    """
    gone = []
    for key, row in (await choices_for(db, mission_id)).items():
        if not set(row.refs or ()) & refs:
            continue
        if key.startswith(("project:", "code:")) and row.state != "on":
            _retire(row)
            row.text = ""
        elif row.text or not key.startswith("project:"):
            gone.append(row.id)
    if gone:
        await db.execute(delete(CaseChoice).where(CaseChoice.id.in_(gone)))
    return len(gone)
