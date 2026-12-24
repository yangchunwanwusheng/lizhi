"""A 线交接包对面试与复盘模块的契约样例：共用样例走完全流程后的最终形状（材料中心 v2）。

这是《砺知 2.0 分工与整合约定》第 3 节共用样例的可执行版本：简历与项目材料上传后，
项目材料登记公开仓库地址，系统读取代码位置并经用户确认来源，最后确认本场材料。
B（面试官）与 D（复盘报告）按这里断言的形状读取交接包；字段增删时必须显式更新
本测试并与双方同步。
"""

from __future__ import annotations

import uuid

import pytest
from test_preparation_api import client as client
from test_preparation_api import confirm, get_pack, prepared, upload
from test_preparation_repository import _snapshot, read_repository, settled

from proofpilot.domain import jobs

pytestmark = pytest.mark.integration

REPOSITORY_URL = "https://github.com/fw1111/PentAgentX"
PROJECT_TEXT = "负责多智能体协同调度与检索问答链路的设计与实现，主导接口幂等化改造。"


async def test_handoff_pack_contract_for_interviewer_and_report(client, monkeypatch):
    headers, mission_id, pack = await prepared(client, "handoff-a")
    assert pack["materials"][0]["id"]
    uploaded = await upload(client, headers, mission_id, "岗位职责\n处理工具调用失败", "招聘说明.txt", "jd")
    assert uploaded.status_code == 200, uploaded.text
    project = await upload(client, headers, mission_id, PROJECT_TEXT, "项目说明.txt", "project")
    assert project.status_code == 200, project.text
    project_id = project.json()["materials"][2]["id"]

    repo_saved = await client.post(
        f"/api/preparation/{mission_id}/materials/{project_id}/repo",
        json={"request_id": uuid.uuid4().hex, "url": REPOSITORY_URL},
        headers=headers,
    )
    assert repo_saved.status_code == 200, repo_saved.text

    async def instant(url: str, claim: str) -> dict:
        return _snapshot(url, claim)

    monkeypatch.setattr(jobs, "snapshot", instant)
    assert (await read_repository(client, headers, mission_id, [project_id])).status_code == 200
    read_done = await settled(client, headers, mission_id)
    (read_view,) = read_done["repository_reads"]
    confirmed_source = await client.post(
        f"/api/proofpilot/missions/{mission_id}/commands",
        json={
            "request_id": uuid.uuid4().hex,
            "action": "confirm_source",
            "payload": {"record_id": read_view["source_id"]},
        },
        headers=headers,
    )
    assert confirmed_source.status_code == 200, confirmed_source.text

    assert (await confirm(client, headers, mission_id)).status_code == 200

    done = await get_pack(client, headers, mission_id)

    # —— 以下就是 B 与 D 可以依赖的形状 ——
    assert set(done) == {
        "schema_version",
        "mission",
        "role",
        "role_text",
        "mission_jd",
        "confirmed",
        "materials",
        "requirements",
        "omitted",
        "repository_reads",
        "vocabulary",
        "limitations",
    }
    assert done["schema_version"] == "preparation-v2"
    assert set(done["mission"]) == {"id", "title", "status", "mode", "material_revision"}
    assert set(done["confirmed"]) == {"revision", "current"}
    assert done["confirmed"]["current"] is True
    assert done["vocabulary"]["source"] == "role_package"
    assert done["omitted"] == {"requirements": 0}
    assert len(done["limitations"]) == 3
    assert [item["category"] for item in done["materials"]] == ["resume", "jd", "project"]

    for item in done["materials"]:
        assert set(item) == {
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

    # 简历与招聘说明没有仓库，也没有代码位置：如实标注“只有自述”。
    resume = done["materials"][0]
    assert resume["links"] == [] and resume["repo_url"] is None and resume["evidence"] == [] and resume["evidence_state"] == "self_only"

    # 项目材料：仓库已登记、代码位置带固定版本与链接，来源经确认后支撑结论。
    project = done["materials"][2]
    assert project["repo_url"] == REPOSITORY_URL
    assert project["evidence_state"] == "code" and len(project["evidence"]) == 2
    assert {item["source_id"] for item in project["evidence"]} == {read_view["source_id"]}
    assert set(project["evidence"][0]) == {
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

    # 招聘说明逐行成条，技能词带位置；没有关联与经历侧字段。
    assert len(done["requirements"]) == 2
    (tooling,) = [item for item in done["requirements"] if item["quote"] == "处理工具调用失败"]
    assert set(tooling) == {
        "id",
        "material_id",
        "material_name",
        "quote",
        "start",
        "end",
        "segments",
        "skills",
    }
    assert tooling["skills"] == [
        {"skill_id": "tool-calling", "name": "工具调用与函数编排", "quote": "工具调用", "start": 2, "end": 6}
    ]

    (read,) = done["repository_reads"]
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
    assert read["status"] == "success" and read["material_ids"] == [project_id] and read["evidence_count"] == 2
    # 来源经用户确认后才能支撑结论；这个字段是 D 判断证据可否引用的依据。
    assert read["review_status"] == "reviewed" and read["supports_evidence"] is True
