"""从冻结材料生成本场项目目录：稳定编号、来源与归属分开。

目录是开场时冻结材料的纯函数，开场后只随本人当场的更正变化，不反写档案。
目的是让每道题都能回答"问的是哪个项目、依据什么"，并让第 6 个项目和 JD 后段要求
与前项同样可达，而不是靠扩大截断长度。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, replace

from proofpilot.domain import code_words
from proofpilot.domain.candidate_materials import shared_exclusions

ITEM_LIMIT = 3000
# 需要落到具体项目的环节；其余环节默认是岗位情境，允许不绑项目。
PROJECT_STAGES = frozenset({"intro", "resume", "design"})
OWNERSHIP_LABEL = {
    "confirmed": "本人确认",
    "teammate": "队友负责，不问本人实现",
    "excluded": "本人已排除，不再提问",
}
CODE_ORIGIN_LABEL = {"repository": "本人仓库", "file": "本人文件", "example": "示例，非本人项目"}
_IDENTITY_FIELDS = ("name", "contribution", "stack", "result", "quote")


def project_id_for(project, *, persistent=None, ordinal=0) -> str:
    """项目身份来自持久 ID 或项目全部自述字段，不含代码版本，也不用排序下标。

    完全相同的两条记录用序号区分而不是丢掉一条：同名同职责可能是两个仓库。
    """
    persistent = persistent or (project.get("id") if isinstance(project, dict) else None)
    if persistent:
        value = str(persistent)
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,24}", value):
            value = hashlib.sha256(value.encode()).hexdigest()[:24]
        return "p-" + value + (f"-{ordinal}" if ordinal else "")
    fields = [(project.get(key) or "").strip() for key in _IDENTITY_FIELDS]
    digest = hashlib.sha1("\x1f".join(fields).encode()).hexdigest()[:12]
    return "p-" + digest + (f"-{ordinal}" if ordinal else "")


def _terms(*parts) -> Counter:
    """中英文统一按相邻字符对比较，不依赖词表。"""
    terms = Counter()
    for part in parts:
        for token in re.findall(r"\w+", (part or "").casefold()):
            terms.update(token[i : i + 2] for i in range(len(token) - 1))
    return terms


@dataclass(frozen=True)
class CodeRef:
    path: str
    line: int | None
    excerpt: str
    version: str
    origin: str

    @property
    def locator(self) -> str:
        # 只在当前项目冻结片段集合内回读，路径、版本或内容改变都会使指针失效。
        key = json.dumps([self.version, self.path, self.line, self.origin, self.excerpt], ensure_ascii=False)
        return hashlib.sha256(key.encode()).hexdigest()


@dataclass(frozen=True)
class ProjectEntry:
    project_id: str
    name: str
    contribution: str
    stack: str
    result: str
    quote: str
    code: tuple[CodeRef, ...]
    ownership: str = "confirmed"
    exclusions: str = ""
    corrected: bool = False
    shared: str = ""  # 团队共同完成，本人部分待确认
    unstated: str = ""  # 材料里没说是谁做的原句

    @property
    def version(self) -> str:
        return self.code[0].version if self.code else ""


@dataclass(frozen=True)
class Catalog:
    projects: tuple[ProjectEntry, ...]
    role: str
    company: str
    goal: str
    priority: str
    exclusions: str
    company_context: str
    claim: str
    scan_origin: str
    source_version: str
    unbound_code: tuple[CodeRef, ...]  # 对不上任何项目分工的证据，只作"归属未确认"
    focus: str | None = None  # 本人当场切换后的目标项目
    focus_stage: str | None = None
    handoff_roles: tuple[tuple[str, str], ...] = ()
    case_roles: tuple[tuple[str, dict], ...] = ()  # 本人在案卷页改过的分工，或整个项目停用

    def entry(self, project_id):
        return next((p for p in self.projects if p.project_id == project_id), None)

    @property
    def code(self) -> tuple[CodeRef, ...]:
        """已绑定到某个项目的全部代码引用。"""
        return tuple(ref for p in self.projects for ref in p.code)

    @property
    def has_code(self) -> bool:
        return bool(self.code or self.unbound_code)

    @property
    def first_with_code(self) -> ProjectEntry | None:
        return next((p for p in self.projects if p.code), None)

    @property
    def same_names(self) -> bool:
        names = [p.name for p in self.projects]
        return len(names) != len(set(names))


def build(material: dict, profile: dict) -> Catalog:
    """开场冻结：项目、代码归属与岗位说明一次算清。示例源码永远不绑定到个人项目。

    真实扫描对每条主张各出一份审计与证据。证据跟着找到它的主张走：主张唯一对应某个项目的分工，
    这份证据就归该项目；对应不上或对应多个项目，就留作"归属未确认"，不猜。
    """
    doc = material.get("dossier") or {}
    origin = material.get("origin", "role")
    version = (material.get("commit") or "")[:40]
    rows, seen = [], Counter()
    for item in doc.get("projects") or ():
        base = project_id_for(item, persistent=item.get("id"))
        seen[base] += 1
        rows.append(
            ProjectEntry(
                project_id_for(item, persistent=item.get("id"), ordinal=seen[base] - 1),
                item.get("name", ""),
                item.get("contribution", ""),
                item.get("stack", ""),
                item.get("result", ""),
                item.get("quote", ""),
                (),
                item.get("ownership", "confirmed"),
                item.get("exclusions", ""),
                shared=item.get("shared", ""),
                unstated=item.get("unstated", ""),
            )
        )
    attached: dict[str, list[CodeRef]] = {}
    unbound: list[CodeRef] = []
    for audit in material.get("code_audits") or ():
        refs = [
            CodeRef(
                str(piece.get("path", "")),
                piece.get("line", piece.get("line_start")),
                (piece.get("excerpt") or "")[:1100],
                version,
                origin,
            )
            for piece in audit.get("evidence") or ()
            if piece.get("excerpt")
        ]
        if not refs:
            continue
        if origin == "example":
            unbound.extend(refs)
            continue
        owner = owner_for_claim(rows, audit.get("claim"))
        (attached.setdefault(owner, []) if owner else unbound).extend(refs)
    # 兼容只带汇总摘录的旧快照：有代码却没有审计时按汇总主张投票，唯一命中才绑。
    if not attached and not unbound:
        pooled = [
            CodeRef(
                str(piece.get("path", "")),
                piece.get("line", piece.get("line_start")),
                (piece.get("excerpt") or "")[:1100],
                version,
                origin,
            )
            for piece in material.get("code_evidence") or ()
            if piece.get("excerpt")
        ]
        if pooled and origin != "example" and rows:
            owner = _bind_code(rows, material.get("code_claims") or ())
            (attached.setdefault(owner, []) if owner else unbound).extend(pooled)
        elif pooled:
            unbound.extend(pooled)
    explicit = material.get("project_sources") or {}
    # 已明确绑定的项目优先。禁止在同名项目间按相似的职责重分配同一份源码。
    if any(ref.get("scan_id") == material.get("scan_id") for ref in explicit.values()):
        attached.clear()
        unbound.clear()
    for key, source in explicit.items():
        attached[key] = [CodeRef(piece["path"], piece.get("line"), piece["excerpt"], source["version"], "repository")
                         for piece in source["pieces"]]
    rows = [replace(p, code=tuple(attached.get(p.project_id, ()))) for p in rows]
    return Catalog(
        tuple(rows),
        profile.get("role", ""),
        profile.get("company", ""),
        profile.get("goal", ""),
        doc.get("priority", "") or "",
        shared_exclusions(doc),
        doc.get("company_context", "") or "",
        material.get("claim", "") or "",
        origin,
        version,
        tuple(unbound),
    )


def owner_for_claim(rows, claim) -> str | None:
    """一条主张唯一对应某个项目的分工时返回该项目编号；否则 None。空分工不能作证。"""
    text = (claim or "").strip()
    if len(text) < 8:
        return None
    hits = [
        p.project_id
        for p in rows
        if len(p.contribution.strip()) >= 8
        and (text == p.contribution.strip() or text in p.contribution or p.contribution in text)
    ]
    return hits[0] if len(hits) == 1 else None


def _bind_code(rows, claims) -> str | None:
    """扫描主张来自各项目分工的整行。只有唯一命中的主张才计票；并列或无命中则不绑定。

    空分工不能作证：它匹配任何文字，也会把代码错归到一个没有说明职责的项目。
    """
    votes = Counter()
    for claim in claims:
        text = (claim or "").strip()
        if len(text) < 8:
            continue
        hits = [
            p.project_id
            for p in rows
            if len(p.contribution.strip()) >= 8
            and (text == p.contribution.strip() or text in p.contribution or p.contribution in text)
        ]
        if len(hits) == 1:
            votes[hits[0]] += 1
    if not votes:
        return None
    top = votes.most_common()
    return top[0][0] if len(top) == 1 or top[0][1] > top[1][1] else None


def with_corrections(catalog: Catalog, turns, session_id) -> Catalog:
    """只应用本场、未撤回的本人更正：切换目标项目、改归属。后出现的更正覆盖先出现的。"""
    focus, focus_stage = catalog.focus, catalog.focus_stage
    changes = {key: {"ownership": "confirmed", "responsibility": text}
               for key, text in catalog.handoff_roles}
    # 案卷页上的更正按写下的时间排进来：之后本人口头又改过的，以口头那次为准。
    spoken = [turn["turn_id"] for turn in turns]
    waiting = dict(catalog.case_roles)
    changes.update({key: waiting.pop(key) for key in [k for k, v in waiting.items() if v.get("after") not in spoken]})
    replaced = {t.get("correction_of") for t in turns if t.get("correction_of")}
    known = {p.project_id for p in catalog.projects}

    def settle(turn_id):
        for key in [k for k, v in waiting.items() if v["after"] == turn_id]:
            changes[key] = waiting.pop(key)

    for index, turn in enumerate(turns):
        if index:
            settle(turns[index - 1]["turn_id"])
        if turn.get("session_id") != session_id or turn.get("retracted") or turn.get("muted") or turn["turn_id"] in replaced:
            continue
        switch = (turn.get("decision") or {}).get("project_switch")
        if not isinstance(switch, dict):
            continue
        if switch.get("project_id") in known:
            focus = switch["project_id"]
            # 源码推演里点名别的项目，要到下一环节才聊得上，跟着换过去的那个环节走。
            focus_stage = switch.get("stage_id") or turn.get("stage_id")
            if switch.get("ownership") in OWNERSHIP_LABEL:
                changes[focus] = switch
    for key in tuple(waiting):
        changes[key] = waiting.pop(key)
    projects = []
    for project in catalog.projects:
        update = changes.get(project.project_id)
        if update:
            # 不把原职责对应的代码、成绩或引文继承给更正后的个人分工。更正以后重新读过仓库的，代码照用。
            project = replace(project, ownership=update["ownership"], contribution=update.get("responsibility", ""),
                              code=project.code if update.get("reread") else (), quote="", result="", exclusions="", shared="",
                              unstated="", corrected=True)
        projects.append(project)
    return replace(catalog, projects=tuple(projects), focus=focus, focus_stage=focus_stage,
                   claim="" if changes else catalog.claim)


def catalog_for(plan: dict, turns=(), session_id=None) -> Catalog:
    catalog = build(plan.get("material") or {}, plan.get("profile") or {})
    sid = session_id or plan.get("session_id")
    carry, chosen = plan.get("handoff_roles", {}), plan.get("case_roles", {})
    if carry or chosen:
        catalog = replace(catalog, handoff_roles=tuple(carry.items()), case_roles=tuple(chosen.items()))
    return with_corrections(catalog, turns, sid) if turns or carry or chosen else catalog


def target_for(catalog: Catalog, stage: dict):
    """本题项目：本人当场切换优先于开场绑定；岗位情境允许没有项目。"""
    # 跨环节尊重新题的冻结绑定。未绑定的经历/设计题沿用本人选项，
    # 但岗位情境、源码题和执行题不能无意中继承另一个项目。
    selected = catalog.entry(catalog.focus) if catalog.focus else None
    bound = catalog.entry(stage.get("project_id")) if stage.get("project_id") else None
    if stage["id"] == "project":
        return bound
    if selected and (catalog.focus_stage in {None, stage["id"]} or (not bound and stage["id"] in PROJECT_STAGES)):
        return selected
    return bound


def bind_stages(stages, catalog: Catalog, *, code_stage_ids=frozenset({"project"}), chosen=None) -> list[dict]:
    """开场时把目标项目写进环节，客户端只选环节与位置，绑定由服务端决定。

    本人点选的位置优先于默认绑定；越界或没有项目时回退默认，不报错也不猜。
    """
    first = next((p for p in catalog.projects if p.contribution.strip()), next(iter(catalog.projects), None))
    out = []
    for stage in stages:
        picked = (chosen or {}).get(stage["id"])
        entry = catalog.projects[picked] if isinstance(picked, int) and 0 <= picked < len(catalog.projects) else None
        if entry is None:
            if stage["id"] in PROJECT_STAGES:
                entry = first
            elif stage["id"] in code_stage_ids:
                entry = catalog.first_with_code
        out.append(
            {**stage, "project_id": entry.project_id if entry else None, "project_name": entry.name if entry else ""}
        )
    return out


def _fit(data: dict) -> int:
    return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def directory(catalog: Catalog, target: ProjectEntry | None) -> dict:
    """装箱顺序：本题项目完整，其他项目整条装入、装不下就整条省略并计数。

    分工绝不能按字截断：句尾的"实际由队友负责"被截掉会让意思反过来。
    """
    data = {"本题项目": None, "其他项目": []}
    if target is not None:
        data["本题项目"] = {
            "编号": target.project_id,
            "名称": target.name,
            "本人陈述的分工": target.contribution,
            "已报告结果": target.result or "未提供",
            "项目技术": target.stack,
            "归属": OWNERSHIP_LABEL.get(target.ownership, target.ownership),
        }
        if target.ownership != "confirmed":
            data["本题项目"]["本人陈述的分工"] = "以本场更正为准"
            data["本题项目"]["已报告结果"] = "未归属本人"
        if target.code and target.ownership == "confirmed":
            data["本题项目"]["代码"] = {
                "位置": f"{target.code[0].path}:{target.code[0].line or '?'}",
                "版本": target.version[:12],
                "归属": CODE_ORIGIN_LABEL.get(target.code[0].origin, "归属未确认"),
            }
        elif not target.code and (catalog.unbound_code or catalog.has_code):
            data["本题项目"]["代码"] = {"归属": "仓库实现，归属未确认，不能当作本人项目"}
        if catalog.scan_origin == "example":
            data["本题项目"]["代码归属"] = CODE_ORIGIN_LABEL["example"]
    data["说明"] = (
        "存在同名项目，以编号区分；未展示的内容需先询问，不可推断。"
        if catalog.same_names
        else "其他项目只可用于本人主动提到的事项，不可推断。"
    )
    others = [p for p in catalog.projects if target is None or p.project_id != target.project_id]
    for index, project in enumerate(others):
        row = {
            "编号": project.project_id,
            "名称": project.name,
            "本人陈述的分工": project.contribution if project.ownership == "confirmed" else "以本场更正为准",
            "归属": OWNERSHIP_LABEL.get(project.ownership, project.ownership),
        }
        data["其他项目"].append(row)
        if _fit(data) > ITEM_LIMIT:
            data["其他项目"].pop()
            data["说明"] = f"另有{len(others) - index}个项目未展示，需先询问，不可推断。" + data["说明"]
            break
    if target is not None and _fit(data) > ITEM_LIMIT:
        # 单个目标项目就超限时只去掉可省的字段，分工原样保留。
        data["本题项目"].pop("项目技术", None)
        if _fit(data) > ITEM_LIMIT:
            data["本题项目"]["已报告结果"] = "未提供"
    return data


def additional_references(target, query, existing, limit, *, locators=None):
    """只在同一个已绑定的版本中补充不同位置，返回短编号，不能按文件名跨项目查找。"""
    if not target or target.ownership != "confirmed" or not target.version or limit < 1:
        return []
    terms = _terms(*query)
    candidates = sorted(target.code, key=lambda ref: sum(terms[t] for t in _terms(ref.excerpt)), reverse=True)
    rows = []
    seen = {existing}
    for ref in candidates:
        if ref.version != target.version or ref.origin not in {"repository", "file"} or not ref.excerpt.strip():
            continue
        location = f"{ref.path}:{ref.line or '?'}"
        if location in seen:
            continue
        seen.add(location)
        if locators is not None:
            locators[f"code_alt{len(rows) + 1}"] = ref.locator
        rows.append({
            "id": f"code_alt{len(rows) + 1}",
            "path": f"同一项目另一处实现 {location}（版本 {ref.version[:12]}，不证明个人分工）"[:500],
            "excerpt": ref.excerpt,
            "source_type": "repository",
            "repository_role": "user_project",
        })
        if len(rows) == limit:
            break
    return rows


def pick_code(catalog: Catalog, target: ProjectEntry | None, query) -> CodeRef | None:
    """只取与本题最相关的一段实现；归属不是本人确认时不给。"""
    if target is None or target.ownership != "confirmed" or not target.code or target.code[0].origin == "example":
        return None
    if len(target.code) == 1:
        return target.code[0]
    if found := code_words.best(target.code, query):
        return found
    terms = _terms(*query)
    return max(target.code, key=lambda ref: sum(terms[t] for t in _terms(ref.excerpt)) / (1 + len(ref.excerpt) / 300))


def scans_of(material: dict) -> dict[str, str]:
    """能真跑的代码各是哪次扫描来的，属于哪个项目。单独传上来的那份没有项目名。"""
    found = {material["scan_id"]: ""} if material.get("scan_id") else {}
    return found | {p["repository_scan"]: p.get("name") or "" for p in (material.get("dossier") or {}).get("projects", ()) if p.get("repository_scan")}


def pinned_source(scan):
    """保存可追溯行段的只读投影，不把未读文件和其他提交带入提示。"""
    data = scan.data
    version = data.get("commit")
    if scan.kind != "studio_scan" or data.get("evidence_origin") != "repository" or not version:
        return None
    pieces, seen = [], set()
    for audit in data.get("audits", []):
        for span in audit.get("evidence", []):
            if not span.get("path") or not span.get("excerpt") or span.get("commit", version) != version:
                continue
            location = (span["path"], span.get("line_start"))
            if location in seen:
                continue
            seen.add(location)
            pieces.append({"path": span["path"], "line": span.get("line_start"), "excerpt": span["excerpt"][:900]})
    return {"scan_id": scan.id, "version": version, "pieces": pieces[:6],
            "scope": (data.get("read_scope") or {}).get("scope", ""), "repository": data.get("repository", "")}
