"""投递目标的可编辑档案。每次保存生成不可变版本，面试只能引用本任务已保存版本。"""

import asyncio
import json
import os
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPException as NetworkError
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from proofpilot.core.auth import get_required_user
from proofpilot.core.config import get_settings
from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import get_db
from proofpilot.domain import casefile, cloud_speech, evidence, public_page, resume_assist, revocations, web_search
from proofpilot.domain.candidate_materials import Inputs, organize_sources, redact, shared_exclusions
from proofpilot.domain.llm_client import call_llm_json
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.workbench_repository import lock_mission_write

router = APIRouter(prefix="/studio/dossiers")


class Page(BaseModel):
    url: str = Field(min_length=8, max_length=1800)
    hint: str = Field(default="", max_length=120)
    purpose: Literal["page", "job"] = "page"
    allow_search: bool = False
    mission_id: str | None = Field(None, max_length=64)
    request_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")


class SearchReference(BaseModel):
    original: str = Field(max_length=1800)
    urls: list[str] = Field(min_length=1, max_length=8)
    text: str = Field(min_length=1, max_length=1200)
    kind: Literal["search"] = "search"


class WebSource(BaseModel):
    """这一栏文字来自哪个网页。读的日期由服务端补。"""

    url: str = Field(pattern=r"^https?://\S+$", max_length=500)


class Project(BaseModel):
    material_ids: list[str] = Field(default_factory=list, max_length=16)
    id: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=100)
    repository_scan: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    contribution: str = Field(max_length=800)
    exclusions: str = Field(default="", max_length=500)
    shared: str = Field(default="", max_length=800)
    unstated: str = Field(default="", max_length=1200)
    stack: str = Field(default="", max_length=250)
    result: str = Field(default="", max_length=350)
    quote: str = Field(default="", max_length=300)
    basis: str = Field(default="", max_length=200)  # 记为本人所做的出处
    likely: str = Field(default="", max_length=1200)  # 待认领里模型认为像本人做的
    hint: str = Field(default="", max_length=200)  # 模型据以判断的原句


class Profile(BaseModel):
    role: str = Field(default="", max_length=80)
    company: str = Field(default="", max_length=80)
    jd: str = Field(default="", max_length=1200)
    projects: list[Project] = Field(default_factory=list, max_length=8)
    education: str = Field(default="", max_length=250)
    skills: str = Field(default="", max_length=400)


class Duplicate(BaseModel):
    version: str = Field(pattern=r"^[0-9a-f]{32}$")
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class Dossier(Profile):
    company_context: str = Field(default="", max_length=600)
    priority: str = Field(default="", max_length=1200)  # 多个重点一行一条
    exclusions: str = Field(default="", max_length=500)
    links: list[str] = Field(default_factory=list, max_length=8)
    web_sources: dict[Literal["role", "company", "jd", "company_context"], WebSource] = Field(default_factory=dict)
    search_references: list[SearchReference] = Field(default_factory=list, max_length=8)
    example: bool = False
    sources: list[str] = Field(default_factory=list, max_length=16)
    material_ids: list[str] | None = Field(default=None, max_length=32)
    base_id: str | None = None
    scan_id: str | None = None


@router.get("")
async def index(user=Depends(get_required_user), db=Depends(get_db)):
    data = await db.execute(
        select(Mission.id, Mission.title, Record.id, Record.data, Record.created_at)
        .join(Record, Record.mission_id == Mission.id)
        .where(Mission.user_id == user.id, Mission.status != "archived", Record.kind == "dossier")
        .order_by(Record.created_at.desc(), Record.id.desc())
    )
    seen = {}
    for mid, title, rid, item, saved in data:
        if mid not in seen:
            seen[mid] = {"mission": mid, "title": title, "id": rid, "saved_at": format_utc_datetime(saved),
                         "profile": {**item, "exclusions": shared_exclusions(item)}}
    if seen:
        sessions = await db.execute(
            select(Record.mission_id, Record.data["session_id"].as_string(), Record.data["status"].as_string(), Record.created_at)
            .where(
                Record.mission_id.in_(list(seen)),
                Record.kind == "event",
                Record.data["action"].as_string() == "studio_interview",
            )
            .order_by(Record.created_at.desc(), Record.id.desc())
        )
        known = {}
        for mid, sid, status, at in sessions:
            seen[mid].setdefault("practiced_at", format_utc_datetime(at))
            if (mid, sid) in known:
                known[mid, sid]["started_at"] = format_utc_datetime(at)
                continue
            known[mid, sid] = {"id": sid, "kind": "interview", "title": "", "status": status, "started_at": format_utc_datetime(at)}
            item = seen[mid]
            item.setdefault("sessions", []).append(known[mid, sid])
            item.setdefault("latest", sid)
            item.setdefault("status", status)
            if status == "finished":
                item["finished"] = item.get("finished", 0) + 1
                item.setdefault("last_finished", sid)
        details = await db.execute(
            select(
                Record.mission_id, Record.data["session_id"].as_string(), Record.data["title"].as_string(),
                Record.data["material"]["rehearsal"]["session_id"].as_string(), Record.data["context_selection"]["mode"].as_string(),
                Record.data["live"]["kind"].as_string(),
            ).where(Record.mission_id.in_(list(seen)), Record.kind.in_(("interview_plan", "session_title")))
        )
        for mid, sid, title, drill, mode, sprint in details:
            if entry := known.get((mid, sid)):
                entry["title"] = title or entry["title"]
                if drill:
                    entry["kind"] = "branch" if mode == "branch" else "rehearsal"
                elif mode in {"practice", "continuation"} or sprint in {"sprint", "challenge"}:
                    entry["kind"] = mode if mode in {"practice", "continuation"} else sprint
    # 尚未保存或撤回后剩余的文件只列名称。不把混有撤权内容的旧档案复活。
    remaining = {}
    unfiled = await db.execute(
        select(Record.mission_id, Record.id, Record.data["name"].as_string(), Record.data["category"].as_string())
        .join(Mission, Mission.id == Record.mission_id)
        .where(Mission.user_id == user.id, Mission.status == "active", Record.kind == "material",
               Record.data["category"].as_string().in_(("resume", "project", "jd", "company")))
        .order_by(Record.created_at.desc(), Record.id.desc())
    )
    for mid, key, name, category in unfiled:
        if mid not in seen:
            remaining.setdefault(mid, []).append({"id": key, "name": name, "category": category})
    settings = get_settings()
    return {
        "items": list(seen.values()),
        "unfiled": [{"mission": mid, "files": files} for mid, files in remaining.items()],
        "voice": cloud_speech.configured(),
        "ai": settings.jiuwen_configured,
        "organize": settings.llm_configured,
        "bounded_evidence": settings.jiuwen_configured and os.getenv("STUDIO_EVIDENCE_SELECTION") == "1",
        "search_provider": web_search.provider() if web_search.configured() else None,
    }


@router.post("/page")
async def page(body: Page, user=Depends(get_required_user), db=Depends(get_db)):
    """普通网页只尝试直读。已通过地址校验的招聘空壳页可按次授权检索。"""
    try:
        public_page.validate_address(body.url)
        return await asyncio.wait_for(asyncio.to_thread(public_page.fetch, body.url), 12)
    except public_page.UnreadablePage:
        if not (body.purpose == "job" and body.allow_search and web_search.configured()):
            raise HTTPException(422, public_page.explain(body.url)) from None
    except OSError:
        raise HTTPException(422, public_page.explain(body.url)) from None
    except public_page.ProxiedAddress as exc:
        raise HTTPException(422, str(exc)) from None
    except (ValueError, NetworkError, RecursionError):
        raise HTTPException(422, "网页无法读取，请检查公开地址或粘贴所需段落。") from None
    query = web_search.derive_query(body.url, body.hint)
    if not query:
        raise HTTPException(422, "请填写简短的目标岗位与公司，不要包含联系方式或链接。")
    if not body.request_id or not body.mission_id:
        raise HTTPException(422, "请在当前档案中确认搜索。")

    mission = await lock_mission_write(db, body.mission_id, user.id)
    if mission.status == "archived":
        raise HTTPException(409, "该投递已归档。")
    key = "search:" + body.request_id
    fingerprint = sha256(json.dumps([body.url, query, web_search.provider()]).encode()).hexdigest()
    previous = await db.scalar(select(Record).filter_by(mission_id=mission.id, request_id=key))
    if previous:
        if previous.data.get("fingerprint") != fingerprint:
            raise HTTPException(409, "搜索编号已用于另一份材料。")
        if previous.data.get("result"):
            return previous.data["result"]
        raise HTTPException(409, "本次检索已发出，请核对状态，不会重复请求。")
    count = await db.scalar(select(func.count()).select_from(Record).filter_by(mission_id=mission.id, kind="job_search"))
    if count >= web_search.limit():
        raise HTTPException(429, "本投递的检索额度已用完，可直接粘贴招聘原文。")
    pending = Record(mission_id=mission.id, request_id=key, kind="job_search",
                     data={"fingerprint": fingerprint, "state": "pending", "provider": web_search.provider()})
    db.add(pending)
    await db.commit()
    try:
        result = await asyncio.wait_for(asyncio.to_thread(web_search.fetch, query), 30)
    except TimeoutError:
        result = None
    if not result or not result.get("links"):
        pending.data = {**pending.data, "state": "usage_unknown"}
        await db.commit()
        raise HTTPException(422, "网页无法读取，联网搜索也未取得可用岗位信息。可粘贴关键段落或上传文件。")
    pending.data = {**pending.data, "state": "received", "result": result}
    await db.commit()
    return result


async def _check_uploads(db, owner, body):
    uploaded = [item for item in body.materials if item.material_id]
    if not uploaded:
        return
    rows = await db.scalars(select(Record).join(Mission).where(
        Mission.id == body.mission_id, Mission.user_id == owner, Mission.status != "archived",
        Record.kind == "material", Record.id.in_([item.material_id for item in uploaded])))
    records = {row.id: row.data for row in rows}
    for item in uploaded:
        data = records.get(item.material_id, {})
        if data.get("category") != item.kind or not data.get("text", "").startswith(item.text):
            raise HTTPException(409, "原文件已移除或修订，请重新选择材料。")


@router.post("/draft")
async def draft(body: Inputs, user=Depends(get_required_user), db=Depends(get_db)):
    """按材料类别在本服务内初步整理，不调用云模型或改变存档。"""
    await _check_uploads(db, user.id if any(item.material_id for item in body.materials) else None, body)
    data, _ = organize_sources(body)
    return data


@router.post("/organize")
async def organize(body: Inputs, user=Depends(get_required_user), db=Depends(get_db)):
    """只整理用户提交的文本。模型只标编号，档案里的字全部来自原文；模型不可用时按规则整理。"""
    owner = user.id if any(item.material_id for item in body.materials) else None
    if owner is not None:
        await _check_uploads(db, owner, body)
        await db.rollback()
    result, _usage = await resume_assist.organize(body, call_llm_json)
    if owner is not None:
        await _check_uploads(db, owner, body)
    return result


def _linked(url, links):
    """比较完整的仓库身份，目录页、项目名或普通网页不代表仓库。"""
    if not url:
        return False
    target = evidence.repository_identity(url)
    for link in links:
        try:
            if evidence.repository_identity(link) == target:
                return True
        except ValueError:
            continue
    return False


@router.put("/{mission_id}")
async def save(mission_id: str, body: Dossier, user=Depends(get_required_user), db=Depends(get_db)):
    mission = await lock_mission_write(db, mission_id, user.id)
    if mission.status == "archived" or not body.role.strip():
        raise HTTPException(422, "请检查任务状态和目标岗位。")
    if any(len(value) > 1800 for value in body.links + body.sources):
        raise HTTPException(422, "材料链接或名称过长。")
    urls = list(body.links)
    for reference in body.search_references:
        urls.extend([reference.original, *reference.urls])
        if body.jd.strip() and body.jd.strip() == reference.text.strip():
            raise HTTPException(422, "搜索摘要只作参考，请另填招聘原文。")
    urls.extend(page.url for page in body.web_sources.values())
    for url in urls:
        try:
            public_page.validate_address(url)
        except ValueError:
            raise HTTPException(422, "请使用不含私密参数的公开HTTPS链接。") from None
    old = await db.scalar(
        select(Record)
        .where(Record.mission_id == mission_id, Record.kind == "dossier")
        .order_by(Record.created_at.desc(), Record.id.desc())
        .limit(1)
    )
    if (old.id if old else None) != body.base_id:
        raise HTTPException(409, "档案已在其他页面更新，请刷新后核对。")
    if old and bool(old.data.get("example")) != body.example and (
        old.data.get("example")
        or await db.scalar(select(Record.id).filter_by(mission_id=mission_id, kind="interview_plan").limit(1))
    ):
        raise HTTPException(409, "示例和你自己的材料要分开保存，请新建一个投递。")
    pinned_urls = {}
    for item in body.projects:
        if item.repository_scan:
            attached = await db.get(Record, item.repository_scan)
            if not attached or attached.kind != "studio_scan" or attached.mission_id != mission_id:
                raise HTTPException(422, "项目依据不存在或不属于本投递。")
            if attached.data.get("evidence_origin") != "repository" or body.example:
                raise HTTPException(422, "只能关联本人确认的公开仓库版本。")
            pinned_urls[item.repository_scan] = attached.data.get("repo_url", "")
            if not _linked(attached.data.get("repo_url", ""), body.links):
                raise HTTPException(422, "仓库已从材料移除，请解除该项目的源码关联。")
    if body.scan_id:
        scan = await db.get(Record, body.scan_id)
        if not scan or scan.mission_id != mission_id or scan.kind != "studio_scan":
            raise HTTPException(422, "项目源码与投递目标不匹配。")
        origin = scan.data.get("evidence_origin")
        if (origin == "example") != body.example:
            raise HTTPException(422, "示例与个人材料不能共用源码，请重新核对档案。")
        if origin == "repository" and not _linked(scan.data.get("repo_url", ""), body.links):
            raise HTTPException(422, "仓库已更换，请重新核对源码。")
    value = body.model_dump(exclude={"base_id"})
    # 旧版把各项目的限制又抄了一份到通用栏。随项目删除，且不与项目内重复。
    kept = {item.id for item in body.projects}
    removed = {text for p in (old.data if old else {}).get("projects", ()) if p.get("id") not in kept
               for text in (p.get("exclusions") or "").split("；") if text}
    value["exclusions"] = "；".join(
        text for text in shared_exclusions(value).split("；") if text and text not in removed)
    uploads = {row.id: row.data for row in await db.scalars(
        select(Record).filter_by(mission_id=mission_id, kind="material"))}
    materials = {key: upload.get("name") for key, upload in uploads.items()}
    # 旧页面只发文件名。同名文件无法区分时保留全部依赖，撤权时不猜是哪一份。
    if body.material_ids is None:
        refs = {key for key, name in materials.items() if name in body.sources}
    else:
        refs = set(body.material_ids)
    existing = set((old.data.get("material_ids") or ()) if old else ())
    if not refs.issubset(materials) or any(materials[key] not in body.sources for key in refs - existing):
        raise HTTPException(409, "原始材料已移除或不属于这个档案，请重新选择。")
    if old and not body.example:
        # 用户可以改写提取出的文字，改写不能让原文件丢失撤权路径。
        refs.update(old.data.get("material_ids") or ())
        if old.data.get("copied_from"):
            value["copied_from"] = old.data["copied_from"]
    if len(refs) > 32:
        raise HTTPException(422, "关联文件已达上限，请在新档案中整理材料。")
    value["material_ids"] = sorted(refs)
    # 字段级来源只保留不透明编号。旧值被手工编辑后仍沿用先前的依赖，防止残留片段被当成新输入。
    field_sources = {}
    for field in ("role", "company", "jd", "priority", "company_context", "education", "skills", "exclusions"):
        content = value.get(field) or ""
        bound = set((old.data.get("field_sources", {}) if old and not body.example else {}).get(field, ()))
        if content:
            for key in refs:
                original = redact(uploads[key].get("text", ""))
                if content.strip() in original or original and original in content:
                    bound.add(key)
                if field == "jd" and uploads[key].get("category") == "jd":
                    bound.add(key)
        field_sources[field] = sorted(bound) if content else []
    value["field_sources"] = field_sources
    # 从网页读来的栏目记下网址和日期。文字没变就沿用上次的，没有网页来源的旧档案不多出这一项。
    before = (old.data if old and not body.example else {})
    pages = {}
    for field in ("role", "company", "jd", "company_context"):
        known = (before.get("web_sources") or {}).get(field)
        given = value["web_sources"].get(field)
        if given and value.get(field):
            pages[field] = known if known and known["url"] == given["url"] and before.get(field) == value[field] else {
                "url": given["url"], "read_at": format_utc_datetime(utc_now())}
        elif known and value.get(field) and before.get(field) == value[field]:
            pages[field] = known
    value.pop("web_sources")
    if pages:
        value["web_sources"] = pages
    seen = set()
    for item in value["projects"]:
        if item.get("repository_scan"):
            item["repository_url"] = pinned_urls[item["repository_scan"]]
        if not item.get("id"):
            matches = [p for p in (old.data if old else {}).get("projects", [])
                       if p.get("id") and all(item[k] == p.get(k, "") for k in ("name", "contribution", "quote"))]
            item["id"] = matches[0]["id"] if len(matches) == 1 else uuid4().hex
        if item["id"] in seen:
            raise HTTPException(422, "同一项目编号出现多次，请重新核对。")
        seen.add(item["id"])
        prior = next((p for p in (old.data if old else {}).get("projects", ()) if p.get("id") == item["id"]), {})
        bindings = set(prior.get("material_ids") or ()) | set(item["material_ids"])
        if not bindings <= refs:
            raise HTTPException(409, "项目引用的原文件已变化，请核对材料。")
        # 兼容未传逐项目引用的旧客户端。只接受完整原文逐字一致，不按名称、顺序或相似度推断。
        matches = {key for key in refs if uploads[key].get("text", "").strip() in
                   {item.get("contribution", "").strip(), item.get("quote", "").strip()}
                   and uploads[key].get("text", "").strip()}
        if not bindings and len(matches) == 1:
            bindings.update(matches)
        item["material_ids"] = sorted(bindings)
        if prior.get("source_project"):
            item["source_project"] = prior["source_project"]
    if old and old.data == value:
        return {"id": old.id}
    title = " · ".join(x for x in [body.company, body.role] if x)[:120]
    mission.title = title
    if not mission.role_id:
        mission.role = body.role[:40]
        mission.jd = body.jd
    row = Record(mission_id=mission_id, kind="dossier", data=value)
    db.add(row)
    await db.commit()
    return {"id": row.id}


@router.post("/{mission_id}/copy")
async def copy_target(mission_id: str, body: Duplicate, user=Depends(get_required_user), db=Depends(get_db)):
    """复用选定的经历和冻结源码，不带走上一家公司的要求和面试记录。"""
    mission = await lock_mission_write(db, mission_id, user.id)
    if mission.status == "archived":
        raise HTTPException(409, "请先恢复此档案")
    key = "copy:" + body.request_id
    receipt = await db.scalar(select(Record).filter_by(mission_id=mission_id, request_id=key))
    if receipt:
        if receipt.kind != "dossier_copy" or receipt.data["version"] != body.version:
            raise HTTPException(409, "同一次操作已经选择了另一个版本")
        if receipt.data.get("withdrawn"):
            raise HTTPException(409, "复用的材料已撤回，请重新选择。")
        target = await db.get(Mission, receipt.data["target"])
        if not target or target.user_id != user.id:
            raise HTTPException(404, "新投递目标已不存在")
        row = await db.scalar(
            select(Record)
            .filter_by(mission_id=target.id, kind="dossier")
            .order_by(Record.created_at.desc(), Record.id.desc())
            .limit(1)
        )
    else:
        source = await db.scalar(
            select(Record)
            .filter_by(mission_id=mission_id, kind="dossier")
            .order_by(Record.created_at.desc(), Record.id.desc())
            .limit(1)
        )
        if not source or source.id != body.version:
            raise HTTPException(409, "档案已更新，请重新确认版本")
        data = deepcopy(source.data)
        data.update(material_ids=[], copied_from=source.id)
        data.update(company="", company_context="", jd="", priority="", search_references=[], sources=["从个人档案复用的项目经历"], links=[])
        target = Mission(
            user_id=user.id,
            title="新目标 · " + data["role"],
            role=data["role"][:40],
            daily_minutes=mission.daily_minutes,
            mode="training",
        )
        db.add(target)
        await db.flush()
        copied = {}
        if scan_id := data.get("scan_id"):
            original = await db.get(Record, scan_id)
            if not original or original.mission_id != mission_id or original.kind != "studio_scan":
                raise HTTPException(409, "旧源码已不可用，请先更新档案。")
            snapshot = Record(mission_id=target.id, kind="studio_scan", data=deepcopy(original.data))
            db.add(snapshot)
            await db.flush()
            data["scan_id"] = snapshot.id
            copied[scan_id] = snapshot.id
            if original.data.get("evidence_origin") == "repository":
                data["links"] = [original.data["repo_url"]]
        for item in data.get("projects", []):
            item.update(material_ids=[], source_project=item.get("id"))
            if not (source_id := item.get("repository_scan")):
                continue
            if source_id not in copied:
                original = await db.get(Record, source_id)
                if not original or original.mission_id != mission_id or original.kind != "studio_scan":
                    raise HTTPException(409, "项目版本已失效，请重新核对。")
                snapshot = Record(mission_id=target.id, kind="studio_scan", data=deepcopy(original.data))
                db.add(snapshot)
                await db.flush()
                copied[source_id] = snapshot.id
                if original.data["repo_url"] not in data["links"]:
                    data["links"].append(original.data["repo_url"])
            item["repository_scan"] = copied[source_id]
        row = Record(mission_id=target.id, kind="dossier", data=data)
        db.add(row)
        await db.flush()
        db.add_all(
            [
                Record(
                    mission_id=mission_id,
                    kind="dossier_copy",
                    request_id=key,
                    data={"target": target.id, "version": body.version},
                ),
            ]
        )
        for item_id in await casefile.carry(db, user.id, mission_id, target.id, {**copied, source.id: row.id}):
            await revocations.remember("case", user.id, target.id, item_id)
        await db.commit()
    if row is None:
        raise HTTPException(409, "复用的材料已撤回，请重新选择。")
    return {"id": row.id, "mission": target.id, "title": target.title, "profile": row.data}
