"""用同一用户的真实 HTTP 数据验证跨模块关系。"""

from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from proofpilot.api.main import create_app
from proofpilot.core.db import db_manager
from proofpilot.domain import public_page


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    for name in ("JIUWEN_URL", "JIUWEN_SERVICE_TOKEN", "DASHSCOPE_API_KEY", "BASE_URL", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "")
    await db_manager.close()
    db_manager.initialize(f"sqlite+aiosqlite:///{(tmp_path / 'practice.db').as_posix()}")
    await db_manager.create_tables()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/") as c:
            c.headers["Authorization"] = "Bearer " + (await c.post("auth/demo")).json()["access_token"]
            yield c
    finally:
        await db_manager.close()


async def target(client):
    mission = (await client.post("proofpilot/missions", json={"title": "技术面", "role": "后端开发"})).json()
    mid = mission["id"]
    profile = {"role": "后端开发", "company": "星海", "jd": "异步任务处理"}
    data = {**profile, "projects": [{"name": "队列", "contribution": "只负责订单去重，解决重复投递"}]}
    res = await client.put(f"studio/dossiers/{mid}", json=data)
    res.raise_for_status()
    return mid, profile, data, res.json()["id"]


async def test_version_is_bound_to_target_and_account(client):
    mid, profile, data, version = await target(client)
    path = f"studio/dossiers/{mid}"
    new = await client.put(
        path, json={**data, "base_id": version, "projects": [{"name": "修正", "contribution": "只负责评估"}]}
    )
    assert new.status_code == 200
    assert (await client.put(path, json={**data, "base_id": version})).status_code == 409
    session = {
        "operation": "start",
        "duration_minutes": 45,
        "expected_revision": 0,
        "plan": {"minutes": 45, "dossier_id": version, "profile": profile, "stages": [{"id": "intro", "minutes": 45}]},
    }
    response = await client.post(f"studio/interview-session/{mid}", json=session)
    assert response.status_code == 409
    session["plan"]["dossier_id"] = new.json()["id"]
    saved = (await client.post(f"studio/interview-session/{mid}", json=session)).json()
    assert saved["agenda"]["plan"]["material"]["claim"] == "只负责评估"
    await client.put(path, json={**data, "base_id": new.json()["id"]})
    reopened = (await client.get(f"studio/state/{mid}")).json()["interview_session"]
    assert reopened["agenda"]["plan"]["material"]["claim"] == "只负责评估"
    client.headers["Authorization"] = "Bearer " + (await client.post("auth/demo")).json()["access_token"]
    assert not (await client.get("studio/dossiers")).json()["items"]
    assert (await client.put(path, json=data)).status_code in (403, 404)


@pytest.mark.parametrize("mode,skip", [("code", False), ("vibe", True)])
async def test_invite_run_and_return_to_same_question(client, mode, skip):
    mid, profile, data, version = await target(client)
    url = f"studio/interview-session/{mid}"
    body = {
        "operation": "start",
        "duration_minutes": 45,
        "expected_revision": 0,
        "plan": {
            "profile": {**profile, "track": "rounds"},
            "dossier_id": version,
            "minutes": 45,
            "stages": [{"id": mode, "minutes": 45}],
        },
    }
    session = (await client.post(url, json=body)).json()
    assert session["agenda"]["plan"]["stages"][0]["lab_id"] == "agent-python-idempotent-deliveries"
    ans = await client.post(
        url + "/answer",
        json={
            "session_id": session["session_id"],
            "expected_revision": session["revision"],
            "answer": "先看队列重复消费时，是否会有第二笔订单。",
        },
    )
    first = ans.json()
    assert first["next_action"] == "challenge"
    inv = await client.post(
        url + "/challenge",
        json={
            "expected_revision": first["session_revision"],
            "mode": mode,
            "turn_id": first["turn_id"],
            "workbench": True,
        },
    )
    cid = inv.json()["challenge"]["id"]
    challenge = (await client.get(f"workbench/challenges/{cid}", params={"mission_id": mid})).json()
    req = {"challenge_id": cid, "mission_id": mid, "mode": mode, "request_id": uuid4().hex}
    if not skip:
        req["source"] = challenge["task"]["starter"]
    action = "workbench/skip" if skip else "workbench/submit"
    response = await client.post(action, json=req)
    assert response.is_success, response.text
    result = response.json()
    assert (await client.post(action, json=req)).json()["record_id"] == result["record_id"]
    state = (await client.get(f"studio/state/{mid}")).json()
    resumed = state["interview_session"]
    assert resumed["status"] == "running" and resumed["session_id"] == session["session_id"]
    if skip:
        assert state["counterfactual_turns"][-1]["challenge_left"] is True
    else:
        assert state["counterfactual_turns"][-1]["challenge_receipt"]["attempt_id"] == result["record_id"]
    report = (await client.get(f"studio/report/{mid}")).json()
    review = report["interview_review"]["turns"][0]
    assert review["turn_id"] == first["turn_id"]
    assert len(review["attempts"]) == int(not skip)
    if not skip:
        assert {e["stage"] for e in report["interview_timelines"][0]["events"]}.isdisjoint({"practice_left"})


def test_public_link_private_network_and_job_extraction():
    for link in (
        "http://example.com",
        "https://127.0.0.1",
        "https://[::1]",
        "https://user@company.org",
        "https://10.0.0.1/",
    ):
        with pytest.raises(ValueError):
            public_page.destination(link)
    result = public_page.extract(
        '<script type="application/ld+json">{"@type":"JobPosting","title":"后端开发",'
        '"hiringOrganization":{"name":"星海"},"description":"<p>异步任务处理</p>"}</script>'
    )
    assert result == {"company": "星海", "title": "后端开发", "role": "后端开发", "text": "异步任务处理", "kind": "jd"}


def test_proxy_dns_requires_named_opt_in(monkeypatch):
    monkeypatch.setattr(public_page.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("198.18.0.6", 443))])
    monkeypatch.setenv("STUDIO_PROXY_PUBLIC_HOSTS", "careers.tencent.com")
    assert public_page.destination("https://careers.tencent.com/")[1] == "198.18.0.6"
    for url in ("https://bad.test/", "https://careers.tencent.com.bad.test", "https://198.18.0.6/"):
        with pytest.raises(ValueError):
            public_page.destination(url)
    monkeypatch.setattr(public_page.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("10.1.2.3", 443))])
    with pytest.raises(ValueError):
        public_page.destination("https://careers.tencent.com/")


async def test_a_page_behind_a_local_proxy_can_be_read_or_says_why(client, monkeypatch):
    """开着代理软件时，所有域名都指到198.18段。本机自己用的入口全部放行，否则要说清是代理的缘故。"""
    monkeypatch.setattr(public_page.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("198.18.0.6", 443))])
    monkeypatch.setenv("STUDIO_PROXY_PUBLIC_HOSTS", "*")
    assert public_page.destination("https://jobs.example.com/1")[:2] == ("jobs.example.com", "198.18.0.6")
    with pytest.raises(ValueError):
        public_page.destination("https://198.18.0.6/")
    monkeypatch.setattr(public_page.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("192.168.1.8", 443))])
    with pytest.raises(ValueError):
        public_page.destination("https://jobs.example.com/1")
    monkeypatch.setattr(public_page.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("198.18.0.6", 443))])
    monkeypatch.setenv("STUDIO_PROXY_PUBLIC_HOSTS", "none")
    refused = await client.post("studio/dossiers/page", json={"url": "https://jobs.example.com/1", "purpose": "job"})
    assert refused.status_code == 422 and "代理" in refused.text and "粘贴" in refused.text


async def test_guest_can_keep_the_same_records_without_access_to_an_existing_account(client):
    ident = await client.get("auth/me")
    assert ident.json()["is_guest"]
    old = client.headers["Authorization"]
    mid, _, _, _ = await target(client)
    credentials = {"username": "candidate-" + uuid4().hex[:12], "password": uuid4().hex}
    separate = {"username": "reserved-" + uuid4().hex[:12], "password": uuid4().hex}
    assert (await client.post("auth/register", json=separate)).is_success
    assert (await client.post("auth/claim", json=separate)).status_code == 409
    assert (await client.get("studio/dossiers")).json()["items"][0]["mission"] == mid
    result = await client.post("auth/claim", json=credentials)
    assert result.status_code == 201
    assert result.json()["user"]["id"] == ident.json()["id"]
    assert not result.json()["user"]["is_guest"] and not result.json()["user"]["is_admin"]
    assert (await client.get("auth/me", headers={"Authorization": old})).status_code == 401
    client.headers["Authorization"] = "Bearer " + result.json()["access_token"]
    assert (await client.post("auth/claim", json=separate)).status_code == 403
    assert (await client.get("studio/dossiers")).json()["items"][0]["mission"] == mid
    fresh = (await client.post("auth/login", json=credentials)).json()
    assert fresh["user"]["id"] == ident.json()["id"]
    other = (await client.post("auth/login", json=separate)).json()
    assert not (
        await client.get("studio/dossiers", headers={"Authorization": "Bearer " + other["access_token"]})
    ).json()["items"]


async def test_local_materials_keep_provenance_and_responsibilities_separate(client, monkeypatch):
    from proofpilot.api.routers import dossier

    def no_cloud(**kwargs):
        pytest.fail("local preparation cannot request cloud")

    monkeypatch.setattr(dossier, "call_llm_json", no_cloud)
    resume = (
        "姓名：小陈\n手机：13800000000\n邮箱：applicant@example.invalid\n"
        "求职意向：后端工程师\n教育经历：计算机专业，本科\n技术栈：Python、Redis\n"
        "项目：订单工具\n我负责重试，检索由同事负责。\n结果：重放只写一条。\n"
        "项目二：任务队列\n个人职责：修复重复消费。"
    )
    body = {
        "materials": [
            {"kind": "resume", "text": resume},
            {"kind": "jd", "text": "负责推荐排序，精通SQL。"},
            {"kind": "company", "text": "团队目前专注教育行业。"},
            {"kind": "page", "text": "这是产品文档，支持全文搜索。"},
        ]
    }
    r = await client.post("studio/dossiers/draft", json=body)
    assert r.status_code == 200
    result = r.json()
    assert result["role"] == "后端工程师" and result["education"] == "计算机专业，本科"
    assert result["jd"] == "负责推荐排序，精通SQL。"
    assert "教育行业" in result["company_context"]
    assert [p["name"] for p in result["projects"]] == ["订单工具", "任务队列"]
    assert "同事" in result["projects"][0]["exclusions"] and result["exclusions"] == ""
    assert "同事" not in result["projects"][0]["contribution"]
    assert "修复重复消费" in result["projects"][1]["contribution"]
    assert not any(value in str(result["projects"]) for value in ["负责推荐排序", "全文搜索", "教育行业"])
    assert not any(value in str(result) for value in ["13800000000", "example.invalid", "小陈"])
    assert result["redacted"]


async def test_organize_model_only_points_at_candidate_text(client, monkeypatch):
    from proofpilot.api.routers import dossier

    seen = []

    async def fake(**kwargs):
        seen.append(kwargs["user_prompt"])
        return {"projects": [{"title": 1, "name": "错误项目", "mine": [2, 99]}], "jd": "模型编的要求"}, {}

    monkeypatch.setattr(dossier, "call_llm_json", fake)
    body = {
        "materials": [
            {"kind": "project", "text": "项目：助手。我负责重试，邮箱：applicant@example.invalid，电话13800000000。"},
            {"kind": "jd", "text": "负责推荐排序，精通SQL。"},
        ]
    }
    response = await client.post("studio/dossiers/organize", json=body)
    assert response.status_code == 200
    assert len(seen) == 1 and "example.invalid" not in seen[0] and "13800000000" not in seen[0]
    assert "负责推荐排序" not in seen[0]  # 招聘要求不发给模型
    assert response.json()["method"] == "model"
    assert [p["name"] for p in response.json()["projects"]] == ["助手"]
    assert response.json()["projects"][0]["contribution"] == "我负责重试"
    assert response.json()["jd"] == "负责推荐排序，精通SQL。"


def test_job_ad_inside_graph_and_plain_posting_without_metadata():
    import json

    post = {
        "@type": ["Thing", "JobPosting"],
        "title": "后端开发",
        "description": "<p>有异步任务经验</p>",
        "hiringOrganization": {"name": "星海科技"},
    }
    html = '<script type="application/ld+json">' + json.dumps({"@graph": [post]}) + "</script>"
    result = public_page.extract(html)
    assert result["kind"] == "jd" and result["role"] == "后端开发" and result["company"] == "星海科技"
    posting = "<main><h1>AI应用工程师</h1><h2>岗位职责</h2><p>开发应用后端和消息处理功能，负责日常发布和变更管理。</p><h2>任职要求</h2><p>熟悉Python和关系型数据库，有团队项目经验。</p></main>"
    assert public_page.extract(posting)["kind"] == "jd"


def test_reject_credential_links_before_public_resolution(monkeypatch):
    monkeypatch.setattr(public_page.socket, "getaddrinfo", lambda *a, **kw: pytest.fail("must not resolve"))
    for addr in [
        "https://example.com/?token=fake",
        "https://example.com/?%61pi_key=fake",
        "https://example.com/#access_token=fake",
    ]:
        with pytest.raises(ValueError):
            public_page.destination(addr)


@pytest.mark.parametrize("prediction", ["pass", "fail"])
async def test_run_explicit_prediction_only_for_the_confirmed_source_and_examples(client, prediction):
    mid, profile, data, version = await target(client)

    def scan_payload(limit):
        return dict(
            mission_id=mid,
            resume_text="我负责重试规则和错误处理。",
            source_file={
                "name": "retry.py",
                "text": f"def retry(code):\n    return code < {limit}\n\nassert retry(599) == True\nassert retry(600) == True\n",
            },
        )

    first = (await client.post("studio/quickscan", json=scan_payload(600))).json()
    scan = first["scan_id"]
    saved = (await client.put(f"studio/dossiers/{mid}", json={**data, "scan_id": scan, "base_id": version})).json()
    plan = {
        "minutes": 3,
        "profile": profile,
        "live": {"kind": "challenge"},
        "dossier_id": saved["id"],
        "scan_id": scan,
        "stages": [{"id": "project", "minutes": 3}],
    }
    url = f"studio/interview-session/{mid}"
    response = await client.post(
        url, json={"operation": "start", "duration_minutes": 3, "expected_revision": 0, "plan": plan}
    )
    assert response.is_success, response.text
    session = response.json()
    probe = session["agenda"]["plan"]["stages"][0]["probe"]
    assert probe["mutation_type"] == "project_example" and "assert retry(599)" in probe["lab_prompt"]
    second = (await client.post("studio/quickscan", json=scan_payload(601))).json()
    question = probe["question"]
    packet = dict(
        session_id=session["session_id"],
        expected_revision=session["revision"],
        client_submission_id=uuid4().hex,
        answer="我想核对边界。",
    )
    binding = {"prediction": prediction, "snapshot": probe["assessment_snapshot"], "consent": True}
    for invalid in [{"snapshot": "suite:" + "0" * 64}, {"consent": False}, {"source": "changed"}]:
        denied = await client.post(url + "/answer", json={**packet, "source_check": {**binding, **invalid}})
        assert denied.status_code in (409, 422)
    result = await client.post(url + "/answer", json={**packet, "source_check": binding})
    assert result.is_success, result.text
    row = result.json()
    assert row["question"] == question and row["verdict"] == "ungraded"
    check = row["source_check"]
    assert check["source_hash"] == first["source_file_sha256"] != second["source_file_sha256"]
    assert check["passed_count"] == 1 and check["total_count"] == 2
    assert check["matches_prediction"] is (prediction == "fail")
    assert check["tests"][1]["actual_preview"] == "False"
    assert check["tests"][1]["expected_preview"] == "True"
    replay = await client.post(url + "/answer", json={**packet, "source_check": binding})
    assert replay.json() == row
    follow = {**packet, "expected_revision": session["revision"] + 1, "client_submission_id": uuid4().hex}
    assert (await client.post(url + "/answer", json={**follow, "source_check": binding})).status_code == 409
    assert (await client.post(url + "/answer", json={**follow, "correction_of": row["turn_id"]})).status_code == 409
    report = (await client.get(f"studio/report/{mid}")).json()
    assert report["turns"][0]["source_check"] == check and not report["interview_review"]["other_attempts"]


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("how", ["button", "answer"])
async def test_source_question_reached_from_another_stage_can_still_be_checked(client, how, language):
    """转场时题面前会加一句接话，核对原函数不能因此对不上题。"""
    mid, profile, data, version = await target(client)
    text = "def retry(code):\n    return code < 600\n\nassert retry(599) == True\nassert retry(600) == True\n"
    scan = (await client.post("studio/quickscan", json={
        "mission_id": mid, "resume_text": "我负责重试规则。", "source_file": {"name": "retry.py", "text": text}})).json()["scan_id"]
    saved = (await client.put(f"studio/dossiers/{mid}", json={**data, "scan_id": scan, "base_id": version})).json()
    url = f"studio/interview-session/{mid}"
    stages = [{"id": "intro", "minutes": 5}, {"id": "project", "minutes": 7}, {"id": "questions", "minutes": 3}]
    session = (await client.post(url, json={
        "operation": "start", "duration_minutes": 15, "expected_revision": 0,
        "plan": {"minutes": 15, "profile": {**profile, "language": language}, "live": {"kind": "full"},
                 "dossier_id": saved["id"], "scan_id": scan, "stages": stages}})).json()

    async def now():
        return (await client.get(f"studio/state/{mid}")).json()["interview_session"]

    async def say(answer, **extra):
        return await client.post(url + "/answer", json={
            "session_id": session["session_id"], "expected_revision": (await now())["revision"],
            "client_submission_id": uuid4().hex, "answer": answer, **extra})

    if how == "button":
        moved = await client.post(url, json={"operation": "next", "expected_revision": session["revision"]})
        assert moved.is_success, moved.text
    else:
        for _ in range(4):
            if (await now())["agenda"]["index"]:
                break
            assert (await say("我做过一个订单系统，重试规则是我写的。" if language == "zh" else "I built the retry rules.")).is_success
    stage = (await now())["agenda"]["plan"]["stages"][1]
    probe = stage["probe"]
    assert stage["lead_in"] and stage["opening"] == stage["lead_in"] + probe["question"]
    checked = await say("我想核对边界。", source_check={
        "prediction": "fail", "snapshot": probe["assessment_snapshot"], "consent": True})
    assert checked.is_success, checked.text
    assert checked.json()["source_check"]["matches_prediction"] is True


async def test_native_startup_readiness_and_cross_origin_bounds(client):
    app = client._transport.app
    response = await client.get("system/ready")
    assert response.json()["workflow_state"] == "offline"
    for state in ["starting", "unavailable"]:
        app.state.workflow_state = state
        info = (await client.get("system/ready")).json()
        assert info["workflow_state"] == state
        assert not info["jiuwen_configured"]
        assert info["status"] == "ready"
    foreign = await client.options(
        "auth/demo", headers={"Origin": "https://elsewhere.invalid", "Access-Control-Request-Method": "POST"}
    )
    assert "access-control-allow-origin" not in foreign.headers
    same = await client.options(
        "auth/demo", headers={"Origin": "http://127.0.0.1:5175", "Access-Control-Request-Method": "POST"}
    )
    assert same.headers["access-control-allow-origin"] == "http://127.0.0.1:5175"


async def test_preview_is_authenticated_and_rejects_freetext_roles(client):
    url = "studio/live/preview"
    assert (await client.get(url, headers={"Authorization": ""}, params={"role": "综合面"})).status_code == 401
    assert (await client.get(url, params={"role": "伪造文本"})).status_code == 422
    assert (await client.get(url, params={"role": "综合面"})).status_code == 503
