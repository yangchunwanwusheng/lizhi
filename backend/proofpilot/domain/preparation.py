"""面试前准备：把用户提供的材料与其公开仓库投影成带材料版本号的交接包。

材料（简历、项目、招聘说明、公司资料）上传后即进入交接包；项目材料可以登记一个
公开仓库地址（GitHub/AtomGit 的仓库根），系统按材料内容在该仓库里检索候选代码位置。
所有材料都只是用户自行提供的资料，系统不核实其真实性，也不推断能力结论。

“确认本场材料”记下确认时的材料版本号和材料清单。版本号覆盖材料正文与仓库地址的
变更，材料清单覆盖不推进版本号的旧入口新增的材料；两者任一与现在不同，这次确认就
显示为过期。

招聘说明（类别 ``jd`` 的材料）按行列成要求，命中的岗位技能词单独标注；这份对照
只为面试官提供“岗位要什么”的清单，不构成任何能力结论。

读取公开仓库得到的代码位置沿用现有的 ``source`` 与 ``evidence`` 记录，按材料归入
交接包的 ``evidence``，每次读取的进度或失败提示归入 ``repository_reads``。重新读取
是替换语义：材料带的是最近一次成功读取的结果。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re

from sqlalchemy import select

from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.core.jobs import BackgroundJobRecord
from proofpilot.domain import service, sources
from proofpilot.domain.commands import invalidate_derived
from proofpilot.domain.contracts import match_skills_in_text, skill_terms
from proofpilot.domain.errors import CODE_COMMAND_CONFLICT, CODE_MISSION_NOT_ACTIVE, CODE_SOURCE_NOT_FOUND
from proofpilot.domain.evidence import repository_identity
from proofpilot.domain.material_adapters import MAX_BYTES, MAX_BYTES_MB, MaterialParseError
from proofpilot.domain.materials import parse_material
from proofpilot.domain.models import Mission, Receipt, Record
from proofpilot.domain.projections import record_dict, role_view
from proofpilot.domain.repository import owned, records_for, require_idle

PACK_SCHEMA_VERSION = "preparation-v2"
CONFIRM_ACTION = "confirm_preparation"
MATERIAL_CATEGORIES = ("resume", "project", "jd", "company")
# 可以登记公开仓库的材料类别：仓库对应的是“项目”，简历与参考资料没有仓库。
REPO_CATEGORIES = ("project",)
# 交接包里要求的条数上限：读交接包在请求线程上同步计算，条数不设限会让超长材料拖慢整个服务。
MAX_REQUIREMENT_ITEMS = 300
REQUIREMENT_CATEGORY = "jd"
REPOSITORY_ACTION = "repository"
# 读取的内部字段：匹配材料与来源时用，不进入对外交接包。
_READ_INTERNAL_FIELDS = {"claim_ids"}
CLEARED_READ_MESSAGE = "这次读取的代码位置已随相关材料的删除而清除"
_MARKDOWN_HEADING = re.compile(r"#{1,6}\s+\S")
PACK_LIMITATIONS = (
    "材料由用户自行提供并确认，系统没有核实其真实性或与项目的从属关系。",
    "代码位置由系统在用户提供的公开仓库里检索得到，只是候选位置，"
    "不代表这些代码出自用户之手，也不是能力结论；来源经用户确认后才支撑结论。",
    f"岗位要求最多列出前 {MAX_REQUIREMENT_ITEMS} 条，省略的条数记在 omitted 里，省略不代表那些要求不存在。",
)


async def pack(db, mission: Mission) -> dict:
    """读取当前交接包：任务记录的只读投影，加上读取仓库这类后台作业的状态。

    先读作业再读记录：作业的终态与它写入的记录在同一次提交里落地，反过来读会让一次响应里
    出现“作业已结束、结果还没出现”的组合。
    """
    jobs = [
        {
            "id": job.id,
            "status": job.status,
            "message": job.to_observation_dict(include_result=False)["message"],
        }
        for job in (
            await db.scalars(
                select(BackgroundJobRecord).where(
                    BackgroundJobRecord.type == "proofpilot_action",
                    BackgroundJobRecord.payload["mission_id"].as_string() == mission.id,
                )
            )
        ).all()
    ]
    rows = await records_for(db, mission.id)
    return build_pack(mission, [record_dict(row) for row in rows], jobs)


async def add_material(
    db, mission_id: str, user_id: int, name: str, content: bytes, category: str, request_id: str
) -> dict:
    """解析并保存一份带类别的材料；解析失败的记录沿用任务制上传的做法。

    解析在受限子进程里进行、不持有行锁，所以先做一次不持锁的归属与状态检查；保存前再持锁复核
    并登记幂等回执，材料记录、回执和版本号推进在同一次提交里完成。
    """
    mission = await owned(db, mission_id, user_id)
    if mission.status != "active":
        raise StateConflictError("请先继续准备，再上传材料", code=CODE_MISSION_NOT_ACTIVE)
    try:
        if not content or len(content) > MAX_BYTES:
            raise MaterialParseError("size", f"请选择不超过 {MAX_BYTES_MB} MB 的非空文件", retryable=True)
        parsed = await asyncio.to_thread(parse_material, name, content)
    except MaterialParseError as exc:
        await service.save_material_failure(db, mission_id, user_id, name, exc)
        raise InvalidInputError(exc.message, code=exc.code) from None
    uploaded = {"name": parsed["name"], "category": category, "sha256": parsed["sha256"]}
    mission, fingerprint, repeated = await _begin(db, mission_id, user_id, "add_material", uploaded, request_id)
    if not repeated:
        db.add(Record(mission_id=mission.id, kind="material", request_id=request_id, data={**parsed, "category": category}))
        await _commit(db, mission, request_id, fingerprint)
    # 只交还本次提交的记录。已撤回的旧请求不能按同名文件重新匹配。
    uploaded_id = await db.scalar(select(Record.id).filter_by(
        mission_id=mission_id, kind="material", request_id=request_id))
    return {**await pack(db, mission), "uploaded_id": uploaded_id}


async def set_material_repo(db, mission_id: str, user_id: int, record_id: str, url: str, request_id: str) -> dict:
    """为项目材料登记公开仓库地址；地址必须是 GitHub/AtomGit 的公开仓库根。

    仓库地址属于“确认过的材料”的一部分：修改它会推进材料版本号，让已确认的交接包
    显示为过期，提示用户重新确认。登记同一个地址不产生新事实，只登记回执。
    """
    mission, fingerprint, repeated = await _begin(
        db, mission_id, user_id, "set_material_repo", {"record_id": record_id, "url": url}, request_id
    )
    if repeated:
        return await pack(db, mission)
    row = next((item for item in await records_for(db, mission_id) if item.id == record_id), None)
    if row is None or row.kind != "material":
        raise ResourceNotFoundError("材料不存在或你没有访问权限", code=CODE_SOURCE_NOT_FOUND)
    if (row.data.get("category") or "other") not in REPO_CATEGORIES:
        raise InvalidInputError("只有项目材料可以登记公开仓库")
    try:
        repository_identity(url)
    except (ValueError, TypeError, AttributeError):
        raise InvalidInputError("请提供 GitHub 或 AtomGit 的 HTTPS 公开仓库根地址") from None
    if row.data.get("repo_url") != url:
        row.data = {**row.data, "repo_url": url}
        await _commit(db, mission, request_id, fingerprint)
    else:
        await _commit(db, mission, request_id, fingerprint, materials_changed=False)
    return await pack(db, mission)


async def confirm_preparation(db, mission_id: str, user_id: int, request_id: str) -> dict:
    """用户确认本场材料：记下当时的材料版本号和材料清单，之后材料再有变更就显示为过期。

    只和最近一次确认比较：它仍然对应当前材料时，这次点击不产生新事实，只登记回执。
    """
    mission, fingerprint, repeated = await _begin(db, mission_id, user_id, CONFIRM_ACTION, {}, request_id)
    if repeated:
        return await pack(db, mission)
    records = [record_dict(row) for row in await records_for(db, mission.id)]
    confirmation = _confirmation(records, mission.material_revision)
    if confirmation is None or not confirmation["current"]:
        db.add(
            Record(
                mission_id=mission.id,
                kind="event",
                request_id=request_id,
                data={
                    "action": CONFIRM_ACTION,
                    "revision": mission.material_revision,
                    "material_ids": _material_ids(records),
                },
            )
        )
    # 确认只是给当前材料拍照，不改变材料，所以不推进材料版本号。
    await _commit(db, mission, request_id, fingerprint, materials_changed=False)
    return await pack(db, mission)


def build_pack(mission: Mission, records: list[dict], jobs: list[dict] | None = None) -> dict:
    """从任务记录投影交接包；纯函数，不改记录，也不推断能力结论。"""
    reads = _repository_reads(records, jobs or [])
    evidence_by_source: dict[str, list[dict]] = {}
    for row in records:
        if row["kind"] == "evidence" and row["data"].get("source_id"):
            evidence_by_source.setdefault(row["data"]["source_id"], []).append(row)
    terms = skill_terms(mission.role_id, mission.profile_revision)
    requirements, omitted_requirements = _requirement_items(records, terms)
    return {
        "schema_version": PACK_SCHEMA_VERSION,
        "mission": {
            "id": mission.id,
            "title": mission.title,
            "status": mission.status,
            "mode": mission.mode,
            "material_revision": mission.material_revision,
        },
        "role": role_view(mission),
        "role_text": mission.role,
        "mission_jd": mission.jd,
        "confirmed": _confirmation(records, mission.material_revision),
        "materials": [_material_item(row, reads, evidence_by_source) for row in records if row["kind"] == "material"],
        "requirements": requirements,
        "omitted": {"requirements": omitted_requirements},
        "repository_reads": [
            {key: value for key, value in read.items() if key not in _READ_INTERNAL_FIELDS} for read in reads
        ],
        "vocabulary": {
            "source": "unavailable" if terms is None else ("role_package" if mission.role_id else "legacy"),
            "role_id": mission.role_id,
            "profile_revision": mission.profile_revision,
        },
        "limitations": list(PACK_LIMITATIONS),
    }


def source_text_of(material: dict) -> str:
    """解析器给出的原文：经旧接口确认并改过正文的材料，原文保留在 source_text。"""
    return material.get("source_text") or material.get("text") or ""


def segments_of(material: dict) -> list[dict]:
    """材料的分段定位；没有分段信息的旧材料按整篇一段处理。"""
    segments = material.get("segments") or []
    if segments:
        return segments
    length = len(source_text_of(material))
    return [{"kind": "paragraph", "number": 1, "start": 0, "end": length}] if length else []


def selectable_units(material: dict) -> list[dict]:
    """要求对照用最小文字单元：统一按行列出，行首行尾的空白不计入。

    粘贴进来的文字常常一行一条、行间不空行，按段落切会把整篇并成一条；PDF 解析又只
    给到页。所以这里把每段、每页再拆成逐行区间；``kind`` 与 ``number`` 仍指原来所在的
    段或页。``heading`` 标出解析器标注的标题段（如 Word 的标题样式）与文本材料里单独
    成行的 Markdown 标题，PDF 里的井号只是正文；标题行不构成岗位要求。
    """
    text = source_text_of(material)
    return [
        {
            "kind": segment["kind"],
            "number": segment["number"],
            "start": start,
            "end": end,
            "heading": segment.get("heading") is True
            or (segment["kind"] != "page" and bool(_MARKDOWN_HEADING.match(text[start:end]))),
        }
        for segment in segments_of(material)
        for start, end in _line_ranges(text, segment["start"], segment["end"])
    ]


def _line_ranges(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """把一段原文拆成非空行的区间，行首行尾的空白不计入。"""
    ranges = []
    position = start
    while position < end:
        stop = text.find("\n", position, end)
        stop = end if stop == -1 else stop
        raw = text[position:stop]
        line = raw.strip()
        if line:
            offset = position + len(raw) - len(raw.lstrip())
            ranges.append((offset, offset + len(line)))
        position = stop + 1
    return ranges


async def _begin(
    db, mission_id: str, user_id: int, action: str, payload: dict, request_id: str
) -> tuple[Mission, str, bool]:
    """持锁校验归属与幂等；同一请求重复提交返回 True，调用方不得再写入新事实。"""
    mission = await owned(db, mission_id, user_id, lock=True)
    fingerprint = _fingerprint({"action": action, "payload": payload})
    prior = await db.scalar(select(Receipt).where(Receipt.mission_id == mission_id, Receipt.request_id == request_id))
    if prior is not None:
        if prior.fingerprint != fingerprint:
            raise StateConflictError("此操作已提交不同内容，请刷新后重试", code=CODE_COMMAND_CONFLICT)
        return mission, fingerprint, True
    if mission.status != "active":
        raise StateConflictError("请先继续准备，再修改材料", code=CODE_MISSION_NOT_ACTIVE)
    # 仓库读取等后台作业进行时修改材料会让其结果作废，这里直接拒绝而不是静默丢弃。
    await require_idle(db, mission_id)
    return mission, fingerprint, False


async def _commit(db, mission: Mission, request_id: str, fingerprint: str, *, materials_changed: bool = True) -> None:
    """登记幂等回执并提交；材料发生变更时推进版本号，使基于旧材料的派生结果失效。"""
    db.add(Receipt(mission_id=mission.id, request_id=request_id, fingerprint=fingerprint))
    if materials_changed:
        invalidate_derived(mission)
    mission.version += 1
    await db.flush()
    await db.commit()


def _fingerprint(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _material_item(row: dict, reads: list[dict], evidence_by_source: dict[str, list[dict]]) -> dict:
    data = row["data"]
    evidence, state = _evidence_projection(row["id"], reads, evidence_by_source)
    return {
        "id": row["id"],
        "category": data.get("category") or "other",
        "name": data.get("name", ""),
        "sha256": data.get("sha256", ""),
        "size_bytes": data.get("size_bytes", 0),
        "parser": data.get("parser"),
        "warnings": list(data.get("warnings") or []),
        "links": list(data.get("links") or []),
        "text": source_text_of(data),
        "repo_url": data.get("repo_url"),
        "evidence": evidence,
        "evidence_state": state,
    }


def _repository_reads(records: list[dict], jobs: list[dict]) -> list[dict]:
    """每次“读取仓库”的投影：状态、提示、对应材料与来源契约，加上内部用的目标集合。

    失败提示优先用提示记录里的受控文案（面向用户、不带错误码前缀），没有提示记录时退回
    作业自己的进度消息。关联的材料都被删除的读取不再进入交接包。
    """
    job_by_id = {job["id"]: job for job in jobs}
    failure_messages = {
        row["data"].get("job_id"): row["data"].get("text", "")
        for row in records
        if row["kind"] == "notice" and row["data"].get("job_id")
    }
    live_materials = {row["id"] for row in records if row["kind"] == "material"}
    evidence_counts: dict[str, int] = {}
    for row in records:
        if row["kind"] == "evidence" and row["data"].get("source_id"):
            source_id = row["data"]["source_id"]
            evidence_counts[source_id] = evidence_counts.get(source_id, 0) + 1
    reads = []
    for row in records:
        if row["kind"] != "action" or row["data"].get("action") != REPOSITORY_ACTION:
            continue
        data = row["data"]
        job = job_by_id.get(data.get("job_id"))
        if job is None:
            continue
        payload = data.get("input") or {}
        mentioned = [target_id for target_id in payload.get("claim_ids") or [] if target_id in live_materials]
        if not mentioned:
            continue
        source = next((item for item in records if item["id"] == data.get("result_record_id")), None)
        source_data = source["data"] if source is not None and source["kind"] == "source" else None
        contract = sources.public_source(source_data) if source_data is not None else {}
        # 目标材料被删除会沿引用链清掉来源；这时如实说明，不伪装成“没找到”。
        cleared = data.get("result_record_id") is not None and source_data is None
        message = failure_messages.get(data.get("job_id")) or job.get("message", "")
        reads.append(
            {
                "job_id": data.get("job_id"),
                "url": payload.get("url", ""),
                "repository": source_data.get("repository") if source_data else None,
                "commit": source_data.get("commit") if source_data else None,
                "status": job.get("status", ""),
                "message": CLEARED_READ_MESSAGE if cleared else message,
                "material_ids": mentioned,
                "source_id": source["id"] if source is not None else None,
                "evidence_count": evidence_counts.get(source["id"], 0) if source is not None else 0,
                "review_status": contract.get("review_status"),
                "supports_evidence": bool(source_data) and sources.supports_evidence(source_data),
                "claim_ids": payload.get("claim_ids") or [],
            }
        )
    return reads


def _evidence_projection(
    material_id: str, reads: list[dict], evidence_by_source: dict[str, list[dict]]
) -> tuple[list[dict], str]:
    """一份材料的代码位置：带最近一次成功读取的结果，状态二选一。

    ``code`` 是有有效的代码位置；``self_only`` 是没有读取、读取还在进行或失败、或读了
    但没有命中。“重新读取”是替换语义：材料带的是最近一次成功读取的结果，不是历次叠加。
    """
    latest_valid = None
    for read in reads:
        if material_id not in read["claim_ids"] or read["status"] != "success":
            continue
        latest_valid = read
    if latest_valid is None:
        return [], "self_only"
    evidence = [
        _evidence_item(candidate)
        for candidate in evidence_by_source.get(latest_valid.get("source_id"), [])
        if material_id in (candidate["data"].get("claim_ids") or [])
    ]
    return evidence, ("code" if evidence else "self_only")


def _evidence_item(row: dict) -> dict:
    data = row["data"]
    return {
        "id": row["id"],
        "source_id": data.get("source_id"),
        "path": data.get("path"),
        "commit": data.get("commit"),
        "line_start": data.get("line_start"),
        "line_end": data.get("line_end"),
        "url": data.get("url"),
        "symbol": data.get("symbol"),
        "kind": data.get("kind"),
        "excerpt": data.get("excerpt"),
    }


def _requirement_items(records: list[dict], terms) -> tuple[list[dict], int]:
    """招聘说明里的每一条要求：按原文顺序列出，带上出处和其中提到的岗位技能词。

    超过条数上限的要求不再列出，返回省略的条数。
    """
    items, omitted = [], 0
    for row in records:
        data = row["data"]
        if row["kind"] != "material" or data.get("category") != REQUIREMENT_CATEGORY:
            continue
        text = source_text_of(data)
        for unit in selectable_units(data):
            if unit["heading"]:
                continue
            if len(items) == MAX_REQUIREMENT_ITEMS:
                omitted += 1
                continue
            quote = text[unit["start"] : unit["end"]]
            items.append(
                {
                    "id": f"{row['id']}:{unit['start']}",
                    "material_id": row["id"],
                    "material_name": data.get("name", ""),
                    "quote": quote,
                    "start": unit["start"],
                    "end": unit["end"],
                    "segments": _covering_segments(data, unit["start"], unit["end"]),
                    "skills": _text_skills(quote, terms),
                }
            )
    return items, omitted


def _text_skills(text: str, terms) -> list[dict]:
    """文字里出现的岗位技能词及位置；只是原文提及，不是能力结论。"""
    if not terms:
        return []
    return [
        {
            "skill_id": hit["skill_id"],
            "name": hit["name"],
            "quote": found["quote"],
            "start": found["start"],
            "end": found["end"],
        }
        for hit in match_skills_in_text(text, terms)
        for found in hit["evidence"]
    ]


def _covering_segments(material: dict, start: int, end: int) -> list[dict]:
    return [
        {"kind": segment["kind"], "number": segment["number"]}
        for segment in segments_of(material)
        if segment["start"] < end and start < segment["end"]
    ]


def _material_ids(records: list[dict]) -> list[str]:
    """进入交接包的全部材料编号，排序后作为确认时的材料清单。"""
    return sorted(row["id"] for row in records if row["kind"] == "material")


def _covers(data: dict, revision: int, material_ids: list[str]) -> bool:
    """一条确认记录是否正好对应当前的材料版本号和材料清单。"""
    return data.get("revision") == revision and data.get("material_ids") == material_ids


def _confirmation(records: list[dict], revision: int) -> dict | None:
    """最近一次“确认本场材料”及其是否仍然对应当前材料；从未确认时返回 None。"""
    confirmed = [
        row["data"] for row in records if row["kind"] == "event" and row["data"].get("action") == CONFIRM_ACTION
    ]
    if not confirmed:
        return None
    latest = confirmed[-1]
    return {"revision": latest["revision"], "current": _covers(latest, revision, _material_ids(records))}
