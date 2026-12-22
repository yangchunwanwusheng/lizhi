"""G1 真实入口：档案 → 真实源文件扫描 → 开场 → 作答 → 持久化回读 → 送工作流请求的真实契约链。

合成身份、临时 SQLite、本机 ASGI。只在 _generate 处截获实际送出的请求并返回固定动作，
档案、扫描、开场、作答、落库、回读均走真实路由。送工作流的请求再交给 services/jiuwen 的
虚拟环境真实执行 Request→workflow_inputs→校验→有界检索（read_evidence_probe.py）。
"""

import json
import os
import pathlib
import subprocess
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import interview_dialogue as dialogue

REPO = pathlib.Path(__file__).resolve().parents[3]
JIUWEN_PYTHON = os.environ.get("PP_JIUWEN_PYTHON") or str(REPO / "services/jiuwen/.venv/Scripts/python.exe")
PROBE = REPO / "services/jiuwen/tests/contract/read_evidence_probe.py"

JD = ("负责智能体工具调用与异常恢复。" * 46 + "。需要独立搭建检索评测集并解释召回失败的原因。")[:1190]
assert JD.index("需要独立搭建检索评测集") > 620
PROJECTS = [
    {
        "name": f"项目{i}",
        "contribution": f"我负责模块{i}的请求封装与错误提示，不涉及调度。",
        "stack": "Python",
        "result": "",
        "quote": "",
    }
    for i in range(1, 6)
] + [
    {
        "name": "报表助手",
        "contribution": "我负责报表调度，dispatch 之后校验结果文件是否已经生成，避免重复出报表。",
        "stack": "Python / ARQ",
        "result": "报表按时生成",
        "quote": "",
    }
]
SIXTH_DUTY = PROJECTS[5]["contribution"]
SOURCE = '''"""合成源码：只用于验证真实扫描与绑定，不含任何真实项目。"""


def wrap_request(module, payload):
    """请求封装：补请求编号，超时给出错误提示，不涉及调度。"""
    request_id = new_request_id()
    try:
        send(module, payload)
    except TimeoutError:
        show_error("请求超时，请稍后重试")
    return request_id


def dispatch(task):
    """报表调度：先执行，再校验结果文件是否已生成。"""
    request_id = task.get("request_id")
    run(task)
    assert result_file(task).exists()
    return {"request_id": request_id}


def run(task):
    return task


def result_file(task):
    raise FileNotFoundError(task)
'''
WRAP_LINE = SOURCE[: SOURCE.index("def wrap_request")].count(chr(10)) + 1
DISPATCH_LINE = SOURCE[: SOURCE.index("def dispatch")].count(chr(10)) + 1


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JIUWEN_URL", "http://not-called.invalid")
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", "synthetic")
    for name in ("DASHSCOPE_API_KEY", "BASE_URL", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'g1.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/") as c:
            c.headers["Authorization"] = "Bearer " + (await c.post("auth/demo")).json()["access_token"]
            yield c
    finally:
        await db_manager.close()


async def material(client):
    """真实路由建立任务、档案与带源码的扫描，回读 dossier_id 与真实扫描结果。"""
    mid = (
        await client.post(
            "proofpilot/missions", json={"title": "G1 真实入口", "role_id": "agent-app-dev", "daily_minutes": 30}
        )
    ).json()["id"]
    dossier = {
        "role": "AI应用开发工程师",
        "company": "星海科技（示例）",
        "jd": JD,
        "projects": PROJECTS,
        "sources": ["某聚合页摘要：该岗位需要熟悉评测。"],
    }
    saved = await client.put(f"studio/dossiers/{mid}", json=dossier)
    assert saved.status_code == 200, saved.text
    scan = await client.post(
        "studio/quickscan",
        json={
            "mission_id": mid,
            "model_terms": False,
            "resume_text": "\n".join(p["contribution"] for p in PROJECTS),
            "source_file": {"name": "dispatch.py", "text": SOURCE},
        },
    )
    assert scan.status_code == 200, scan.text
    # 真实流程：扫描后再次保存档案并带上 scan_id，开场才认这份材料
    saved = await client.put(
        f"studio/dossiers/{mid}", json={**dossier, "scan_id": scan.json()["scan_id"], "base_id": saved.json()["id"]}
    )
    assert saved.status_code == 200, saved.text
    return mid, saved.json()["id"], scan.json()


def plan(dossier_id, scan, stages=None):
    return {
        "profile": {"role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD},
        "live": {"kind": "sprint", "round": "technical", "focus": "project", "practice": "oral"},
        "dossier_id": dossier_id,
        "scan_id": scan["scan_id"],
        "minutes": 15,
        "stages": stages or [{"id": "resume", "minutes": 15}],
    }


async def start(client, mid, body):
    response = await client.post(
        f"studio/interview-session/{mid}",
        json={"operation": "start", "duration_minutes": 15, "expected_revision": 0, "plan": body},
    )
    assert response.status_code == 200, response.text
    return response.json()


def capture_generate(monkeypatch, captured):
    async def generate(purpose, mission, instruction, evidence, **extra):
        captured.append({"purpose": purpose, "instruction": instruction, "evidence": evidence, **extra})
        actions = [c["action"] for c in extra["candidates"] if c.get("eligible")]
        action = "observe" if "observe" in actions else actions[0]
        return {
            "action": action,
            "line": "结果文件没生成时你会怎么处理？",
            "evidence_ids": ["reply"],
            "engine": "openjiuwen",
            "sdk_version": "stub",
            "workflow_trace": [],
            "usage": {"elapsed_ms": 1},
        }

    monkeypatch.setattr(dialogue, "_generate", generate)


def run_contract(request, tmp_path):
    if not pathlib.Path(JIUWEN_PYTHON).exists():
        pytest.skip("services/jiuwen 虚拟环境不存在，无法运行真实契约链")
    out = tmp_path / "request.json"
    out.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    run = subprocess.run(
        [JIUWEN_PYTHON, "-I", "-B", "-X", "utf8", str(PROBE), str(out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def workflow_request(mid, sent):
    return {
        "request_id": uuid4().hex,
        "trace_id": uuid4().hex,
        "mission_id": mid,
        "purpose": sent["purpose"],
        "claim": sent["instruction"],
        "evidence": sent["evidence"],
        "budget": {"total_timeout_s": 10},
        **{k: v for k, v in sent.items() if k not in {"purpose", "instruction", "evidence"}},
    }


@pytest.mark.asyncio
async def test_default_binding_code_line_and_contract_pass_through(client, monkeypatch, tmp_path):
    """默认开场：真实扫描主张与行号一路传到冻结材料；作答后绑定从数据库回读；送出的请求通过真实契约链。"""
    mid, dossier_id, scan = await material(client)
    claims = [a["claim"] for a in scan["audits"] if a.get("claim")]
    assert SIXTH_DUTY in claims
    sixth_audit = next(a for a in scan["audits"] if a.get("claim") == SIXTH_DUTY)
    dispatch_line = SOURCE[: SOURCE.index("def dispatch")].count("\n") + 1
    assert sixth_audit["evidence"] and sixth_audit["evidence"][0]["line_start"] == dispatch_line, (
        "第六项主张应对应 dispatch 所在行"
    )

    session = await start(client, mid, plan(dossier_id, scan))
    stages = session["agenda"]["plan"]["stages"]
    assert stages[0]["project_name"] == "项目1" and stages[0]["project_id"].startswith("p-")
    frozen = session["agenda"]["plan"]["material"]
    assert [a["claim"] for a in frozen["code_audits"]] == claims, "每条主张及其证据必须从真实扫描传到冻结材料"
    assert frozen["code_evidence"] and all("line" in piece for piece in frozen["code_evidence"])
    assert frozen["commit"] == scan["source_file_sha256"]

    captured = []
    capture_generate(monkeypatch, captured)
    answered = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": session["session_id"], "expected_revision": 1, "answer": "超时了一定会回滚。"},
    )
    assert answered.status_code == 200, answered.text
    turn = answered.json()
    assert turn["decision"]["project_id"] == stages[0]["project_id"]
    assert turn["decision"]["source_version"] == scan["source_file_sha256"][:40]
    reloaded = (await client.get(f"studio/state/{mid}")).json()
    stored = next(t for t in reloaded["counterfactual_turns"] if t["turn_id"] == turn["turn_id"])
    assert stored["decision"]["project_id"] == stages[0]["project_id"]
    assert stored["decision"]["source_version"] == scan["source_file_sha256"][:40]

    ids = {item["id"]: item for item in captured[0]["evidence"]}
    assert {"job", "cv", "reply"} <= set(ids)
    cv = json.loads(ids["cv"]["excerpt"])
    assert cv["本题项目"]["名称"] == "项目1"
    sixth = next(row for row in cv["其他项目"] if row["名称"] == "报表助手")
    assert sixth["本人陈述的分工"] == SIXTH_DUTY, "第六个项目分工整条出现，不能截断"
    # 代码跟着各自的主张：首项拿到的是它自己审计到的请求封装，不是第六项的调度实现
    assert f"项目1 仓库 dispatch.py:{WRAP_LINE}" in ids["code"]["path"]
    assert "def wrap_request" in ids["code"]["excerpt"] and "def dispatch" not in ids["code"]["excerpt"]
    assert "本题问的是「项目1」" in captured[0]["instruction"]
    assert "JD" not in json.loads(ids["job"]["excerpt"]), "resume 环节不下发 JD"
    assert ids["job"]["source_type"] == "job_posting"
    assert "某聚合页摘要" not in json.dumps(captured[0], ensure_ascii=False), "检索摘要不进入面试材料"

    result = run_contract(workflow_request(mid, captured[0]), tmp_path)
    assert result["ok"] and result["used"] == result["ids"] == list(ids)
    assert result["types"]["job"] == "job_posting"
    assert "报表助手" in result["digest"] and SIXTH_DUTY in result["digest"]


@pytest.mark.asyncio
async def test_explicit_sixth_project_selection_binds_code_with_real_line(client, monkeypatch, tmp_path):
    """本人在开场时点选第 6 个项目：成为本题项目，代码按真实扫描主张绑到它，行号来自真实扫描。"""
    mid, dossier_id, scan = await material(client)
    session = await start(
        client, mid, plan(dossier_id, scan, stages=[{"id": "resume", "minutes": 15, "project_index": 5}])
    )
    stage = session["agenda"]["plan"]["stages"][0]
    assert stage["project_name"] == "报表助手"

    captured = []
    capture_generate(monkeypatch, captured)
    answered = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={
            "session_id": session["session_id"],
            "expected_revision": 1,
            "answer": "结果文件没生成我会先查任务状态。",
        },
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["decision"]["project_id"] == stage["project_id"]
    reloaded = (await client.get(f"studio/state/{mid}")).json()
    assert reloaded["interview_session"]["agenda"]["plan"]["stages"][0]["project_id"] == stage["project_id"]

    ids = {item["id"]: item for item in captured[0]["evidence"]}
    cv = json.loads(ids["cv"]["excerpt"])
    assert cv["本题项目"]["名称"] == "报表助手" and cv["本题项目"]["本人陈述的分工"] == SIXTH_DUTY
    assert cv["本题项目"]["已报告结果"] == "报表按时生成"
    assert all(row["名称"] != "报表助手" for row in cv["其他项目"])
    assert "code" in ids and f"报表助手 仓库 dispatch.py:{DISPATCH_LINE}" in ids["code"]["path"]
    assert "def dispatch" in ids["code"]["excerpt"] and "def wrap_request" not in ids["code"]["excerpt"]
    assert ids["code"]["source_type"] == "repository" and ids["code"]["repository_role"] == "user_project"
    assert "assert result_file(task).exists()" in ids["code"]["excerpt"]
    assert "本题问的是「报表助手」" in captured[0]["instruction"]

    result = run_contract(workflow_request(mid, captured[0]), tmp_path)
    assert result["ok"] and result["used"] == result["ids"] == list(ids)
    assert result["types"]["code"] == "repository"


@pytest.mark.asyncio
async def test_example_scan_with_personal_dossier_is_not_personal_evidence(client, monkeypatch):
    """先用内置示例、再填个人项目：示例描述与代码只作假设，目录保持个人自述，代码不绑到任何项目。"""
    mid = (
        await client.post(
            "proofpilot/missions", json={"title": "示例串入", "role_id": "agent-app-dev", "daily_minutes": 30}
        )
    ).json()["id"]
    dossier = {"role": "AI应用开发工程师", "company": "星海科技（示例）", "jd": JD, "projects": PROJECTS[:2]}
    saved = await client.put(f"studio/dossiers/{mid}", json=dossier)
    scan = await client.post(
        "studio/quickscan",
        json={"mission_id": mid, "demo_preset": "demo-agent-platform", "resume_text": PROJECTS[0]["contribution"]},
    )
    assert scan.status_code == 200, scan.text
    assert scan.json()["evidence_origin"] == "example"
    saved = await client.put(
        f"studio/dossiers/{mid}", json={**dossier, "scan_id": scan.json()["scan_id"], "base_id": saved.json()["id"]}
    )
    assert saved.status_code == 422, saved.text
    # 必须显式选择示例来源才可作为题设，永不升级为本人代码。
    items = (await client.get("studio/dossiers")).json()["items"]
    current = next(item for item in items if item["mission"] == mid)
    assert not current["profile"].get("scan_id")
    saved = await client.put(
        f"studio/dossiers/{mid}",
        json={**dossier, "example": True, "scan_id": scan.json()["scan_id"], "base_id": current["id"]},
    )
    assert saved.status_code == 200, saved.text
    session = await start(client, mid, plan(saved.json()["id"], scan.json()))
    captured = []
    capture_generate(monkeypatch, captured)
    answered = await client.post(
        f"studio/interview-session/{mid}/answer",
        json={"session_id": session["session_id"], "expected_revision": 1, "answer": "我只做页面。"},
    )
    assert answered.status_code == 200, answered.text
    ids = {item["id"]: item for item in captured[0]["evidence"]}
    assert ids["cv"]["source_type"] == "self_declared"
    assert json.loads(ids["cv"]["excerpt"])["本题项目"]["代码归属"] == "示例，非本人项目"
    assert "code" not in ids
    assert any(i["source_type"] == "example" and "非本人" in i["path"] for i in captured[0]["evidence"])
