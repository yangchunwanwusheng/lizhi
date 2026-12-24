"""面试前准备的纯函数：材料投影、章节感知的要求列表与确认状态。"""

from types import SimpleNamespace

from proofpilot.domain import preparation
from proofpilot.domain.preparation import build_pack, segments_of, selectable_units

REPOSITORY_URL = "https://github.com/some-owner/some-repo"
RESUME = "参与搭建检索系统，负责相关文档整理。\n\n我在工单Agent里实现了工具调用重试，避免重复建单。"
JD_LINES = ["岗位职责：", "处理工具调用失败", "熟悉常用数据结构与算法"]
JD_TEXT = "\n".join(JD_LINES)


def _row(record_id, kind, data):
    return {"id": record_id, "kind": kind, "data": data, "created_at": "2026-12-15T00:00:00+00:00"}


def _mission(**changes):
    values = {
        "id": "mission-1",
        "title": "面试准备",
        "status": "active",
        "mode": "training",
        "material_revision": 4,
        "role": "Agent 应用开发",
        "role_id": None,
        "profile_revision": None,
        "jd": "",
    }
    return SimpleNamespace(**{**values, **changes})


def _material_record(record_id, name="简历.txt", category="resume", text=RESUME, repo=None):
    data = {"name": name, "category": category, "text": text}
    if repo:
        data["repo_url"] = repo
    return _row(record_id, "material", data)


def _jd():
    return _row("jd-1", "material", {"name": "招聘说明.md", "category": "jd", "text": JD_TEXT})


def _evidence(record_id, number, target_ids, source_id="src-1"):
    start = 3 * number
    return _row(
        record_id,
        "evidence",
        {
            "path": f"src/module{number}.py",
            "commit": "abc123",
            "line_start": start,
            "line_end": start + 4,
            "url": f"{REPOSITORY_URL}/blob/abc123/src/module{number}.py#L{start}-L{start + 4}",
            "symbol": f"retry{number}",
            "kind": "function",
            "excerpt": f"def retry{number}(): ...",
            "source_id": source_id,
            "claim_ids": list(target_ids),
            "status": "candidate",
        },
    )


def _read_records(*target_ids: str, job_status: str = "success", notice: str = "") -> tuple[list[dict], list[dict]]:
    """一次“读取仓库”留下的记录（操作记录、来源、代码位置、失败提示）和它对应的作业事实。"""
    selected = list(target_ids)
    action = _row(
        "act-1",
        "action",
        {
            "action": "repository",
            "job_id": "job-1",
            "input": {"url": REPOSITORY_URL, "claim_ids": selected},
        },
    )
    records = [action]
    if job_status == "success":
        # 来源与代码位置只在成功读取时存在；失败与进行中的读取只有操作记录。
        action["data"]["result_record_id"] = "src-1"
        records.append(
            _row(
                "src-1",
                "source",
                {
                    "url": REPOSITORY_URL,
                    "platform": "github.com",
                    "repository": "some-owner/some-repo",
                    "commit": "abc123",
                    "source_kind": "user_project",
                    "purpose": "claim_evidence",
                    "review_status": "draft",
                    "claim_ids": selected,
                },
            )
        )
        records += [_evidence("ev-1", 1, selected), _evidence("ev-2", 2, selected)]
    if notice:
        records.append(
            _row(
                "notice-1",
                "notice",
                {"job_id": "job-1", "error_code": "proofpilot.repository.not_found", "text": notice},
            )
        )
    jobs = [{"id": "job-1", "status": job_status, "message": "已完成" if job_status == "success" else "正在读取"}]
    return records, jobs


def test_segments_of_legacy_material_without_segments_is_the_whole_text():
    assert segments_of({"text": "一段没有分段信息的旧材料"}) == [
        {"kind": "paragraph", "number": 1, "start": 0, "end": 12}
    ]
    assert segments_of({"text": ""}) == []


def test_selectable_units_marks_markdown_headings_and_parser_flagged_headings():
    """Markdown 井号行与解析器标注的标题段都按标题处理，标题行不构成岗位要求。"""
    material = {
        "name": "简历.docx",
        "text": "项目经历\n\n设计并实现了调度模块。",
        "segments": [
            {"kind": "paragraph", "number": 1, "start": 0, "end": 4, "heading": True},
            {"kind": "paragraph", "number": 2, "start": 6, "end": 15},
        ],
    }

    units = selectable_units(material)

    assert [(unit["start"], unit["heading"]) for unit in units] == [(0, True), (6, False)]

    markdown = selectable_units({"name": "简历.md", "text": "# 概述\n参与搭建检索系统。"})
    assert [(unit["start"], unit["heading"]) for unit in markdown] == [(0, True), (5, False)]


def test_pack_materials_carry_repo_evidence_and_read_state():
    records, jobs = _read_records("material-1")
    project = _material_record("material-1", name="项目说明.md", category="project", repo=REPOSITORY_URL)

    pack = build_pack(_mission(role_id="agent-app-dev"), [*records, project], jobs)

    (material,) = pack["materials"]
    assert set(material) == {
        "id",
        "category",
        "name",
        "sha256",
        "size_bytes",
        "parser",
        "warnings",
        "links",
        "text",
        "repo_url",
        "evidence",
        "evidence_state",
    }
    assert material["repo_url"] == REPOSITORY_URL
    assert material["evidence_state"] == "code"
    assert [(item["path"], item["commit"]) for item in material["evidence"]] == [
        ("src/module1.py", "abc123"),
        ("src/module2.py", "abc123"),
    ]
    assert set(material["evidence"][0]) == {
        "id",
        "source_id",
        "path",
        "commit",
        "line_start",
        "line_end",
        "url",
        "symbol",
        "kind",
        "excerpt",
    }
    # 来源还没有经过用户确认，不能支撑能力结论；交接包如实写出。
    (read,) = pack["repository_reads"]
    assert set(read) == {
        "job_id",
        "url",
        "repository",
        "commit",
        "status",
        "message",
        "material_ids",
        "source_id",
        "evidence_count",
        "review_status",
        "supports_evidence",
    }
    assert read["status"] == "success" and read["material_ids"] == ["material-1"]
    assert read["review_status"] == "draft" and read["supports_evidence"] is False


def test_material_without_code_locations_is_reported_as_self_reported_only():
    pack = build_pack(_mission(role_id="agent-app-dev"), [_material_record("material-1", category="project")])

    (material,) = pack["materials"]
    assert material["repo_url"] is None
    assert material["evidence"] == [] and material["evidence_state"] == "self_only"
    assert pack["repository_reads"] == []


def test_a_reread_replaces_the_previous_code_locations():
    """重新读取之后，材料带的是最近一次成功读取的代码位置，而不是历次读取的叠加。"""
    records, jobs = _read_records("material-1")
    records += [
        _row(
            "act-2",
            "action",
            {
                "action": "repository",
                "job_id": "job-2",
                "input": {"url": REPOSITORY_URL, "claim_ids": ["material-1"]},
                "result_record_id": "src-2",
            },
        ),
        _row(
            "src-2",
            "source",
            {
                "url": REPOSITORY_URL,
                "repository": "some-owner/some-repo",
                "commit": "def456",
                "source_kind": "user_project",
                "purpose": "claim_evidence",
                "review_status": "draft",
                "claim_ids": ["material-1"],
            },
        ),
        _row(
            "ev-3",
            "evidence",
            {
                "path": "src/final.py",
                "commit": "def456",
                "line_start": 1,
                "line_end": 2,
                "url": f"{REPOSITORY_URL}/blob/def456/src/final.py#L1-L2",
                "symbol": "final",
                "kind": "function",
                "excerpt": "def final(): ...",
                "source_id": "src-2",
                "claim_ids": ["material-1"],
                "status": "candidate",
            },
        ),
    ]
    jobs = [*jobs, {"id": "job-2", "status": "success", "message": "已完成"}]

    pack = build_pack(
        _mission(), [_material_record("material-1", category="project", repo=REPOSITORY_URL), *records], jobs
    )

    (material,) = pack["materials"]
    assert [item["id"] for item in material["evidence"]] == ["ev-3"]
    assert {item["source_id"] for item in material["evidence"]} == {"src-2"}
    # 历次读取本身仍然如实列出。
    assert [read["job_id"] for read in pack["repository_reads"]] == ["job-1", "job-2"]


def test_a_failed_read_shows_the_controlled_message_and_the_material_stays_self_reported():
    text = "GitHub上找不到该仓库或资源，请确认地址公开可访问。原有记录仍保留，可稍后重试。"
    records, jobs = _read_records("material-1", job_status="failed", notice=text)
    records = [row for row in records if row["kind"] in {"action", "notice"}]

    pack = build_pack(_mission(), [*records, _material_record("material-1", category="project")], jobs)

    (read,) = pack["repository_reads"]
    assert read["status"] == "failed" and read["message"] == text
    assert read["commit"] is None and read["source_id"] is None and read["evidence_count"] == 0
    (material,) = pack["materials"]
    assert material["evidence"] == [] and material["evidence_state"] == "self_only"


def test_a_read_in_progress_is_reported_with_its_message():
    records, jobs = _read_records("material-1", job_status="running")
    records = [row for row in records if row["kind"] == "action"]

    pack = build_pack(_mission(), [*records, _material_record("material-1", category="project")], jobs)

    (read,) = pack["repository_reads"]
    assert read["status"] == "running" and read["message"] == "正在读取"
    (material,) = pack["materials"]
    assert material["evidence"] == [] and material["evidence_state"] == "self_only"


def test_a_read_whose_materials_were_all_deleted_is_not_listed():
    records, jobs = _read_records("material-gone")

    pack = build_pack(_mission(), [*records, _material_record("material-1", category="project")], jobs)

    assert pack["repository_reads"] == []
    (material,) = pack["materials"]
    assert material["evidence"] == [] and material["evidence_state"] == "self_only"


def test_a_read_whose_source_was_cleared_says_so_instead_of_no_match():
    """目标材料被删除会沿引用链清掉来源；这时如实说明，不伪装成“没找到”。"""
    records, jobs = _read_records("material-1")
    kept = [row for row in records if row["kind"] == "action"]

    pack = build_pack(_mission(), [*kept, _material_record("material-1", category="project")], jobs)

    (read,) = pack["repository_reads"]
    assert read["status"] == "success" and read["source_id"] is None and read["evidence_count"] == 0
    assert read["message"] == "这次读取的代码位置已随相关材料的删除而清除"


def test_pack_lists_job_description_lines_as_requirements_with_skills():
    pack = build_pack(_mission(role_id="agent-app-dev"), [_jd()])

    assert [item["quote"] for item in pack["requirements"]] == JD_LINES
    assert pack["requirements"][1]["skills"] == [
        {"skill_id": "tool-calling", "name": "工具调用与函数编排", "quote": "工具调用", "start": 2, "end": 6}
    ]
    assert pack["requirements"][0]["skills"] == []
    # 没有关联的概念：要求条目上没有经历侧字段。
    assert all("experience_ids" not in item for item in pack["requirements"])


def test_pack_lists_a_bounded_number_of_requirement_lines_and_reports_the_rest():
    """超长的招聘说明只列出前一段，省略的条数明确写出，不偷偷截断。"""
    lines = [f"第 {number} 条要求" for number in range(preparation.MAX_REQUIREMENT_ITEMS + 5)]
    oversized = _row("jd-1", "material", {"name": "招聘说明.md", "category": "jd", "text": "\n".join(lines)})

    pack = build_pack(_mission(role_id="agent-app-dev"), [oversized])

    assert [item["quote"] for item in pack["requirements"]] == lines[: preparation.MAX_REQUIREMENT_ITEMS]
    assert pack["omitted"] == {"requirements": 5}


def test_pack_skips_markdown_headings_when_listing_requirements():
    """Markdown 标题行不是岗位要求；数据行照常列出。"""
    jd = _row("jd-1", "material", {"name": "招聘说明.md", "category": "jd", "text": "# 岗位职责\n处理工具调用失败"})

    pack = build_pack(_mission(role_id="agent-app-dev"), [jd])

    assert [item["quote"] for item in pack["requirements"]] == ["处理工具调用失败"]


def test_no_job_description_gives_no_requirements_and_reports_the_vocabulary_in_use():
    pack = build_pack(_mission(role_id="agent-app-dev"), [_material_record("material-1")])

    assert pack["requirements"] == [] and pack["omitted"] == {"requirements": 0}
    assert pack["vocabulary"] == {"source": "role_package", "role_id": "agent-app-dev", "profile_revision": None}
    # 只写了岗位名称的旧任务退回旧词表。
    assert build_pack(_mission(), [])["vocabulary"]["source"] == "legacy"

    # 岗位版本取不到词表：不给技能标注，也不拿旧词表冒充。
    unavailable = build_pack(_mission(role_id="agent-app-dev", profile_revision="missing-revision"), [_jd()])
    assert unavailable["vocabulary"]["source"] == "unavailable"
    assert all(item["skills"] == [] for item in unavailable["requirements"])


def test_a_confirmation_survives_until_materials_change():
    confirmed = [
        _row("material-1", "material", {"name": "简历.txt", "text": RESUME}),
        _row("event-1", "event", {"action": "confirm_preparation", "revision": 4, "material_ids": ["material-1"]}),
        _row("event-2", "event", {"action": "studio_interview", "revision": 1}),
    ]

    assert build_pack(_mission(), confirmed)["confirmed"] == {"revision": 4, "current": True}
    # 材料变更：版本号变了，确认过期。
    assert build_pack(_mission(material_revision=6), confirmed)["confirmed"] == {"revision": 4, "current": False}
    # 旧入口新增材料不推进版本号，但确认时的材料集合已经不同，同样算过期。
    added = [*confirmed, _row("material-2", "material", {"name": "招聘说明", "text": "处理工具调用失败"})]
    assert build_pack(_mission(), added)["confirmed"] == {"revision": 4, "current": False}
    assert build_pack(_mission(), [])["confirmed"] is None
