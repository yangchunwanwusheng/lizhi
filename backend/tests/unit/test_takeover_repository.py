"""合成仓库的快照、选材隔离与读取并发验收。"""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager

import pytest

from proofpilot.domain import evidence
from proofpilot.domain.repository_reads import read_selected


class Synthetic:
    def __init__(self):
        self.active = Counter()
        self.peak = Counter()
        self.total_peak = 0
        self.host_active = Counter()
        self.host_peak = Counter()
        self.calls = []
        self.fail = None

    @asynccontextmanager
    async def client(self):
        yield self

    def json_client(self, client, authorized=False):
        return authorized

    async def head_commit(self, reader, owner, name):
        return ("a" if name == "alpha" else "b") * 40

    async def list_tree(self, reader, owner, name, commit, terms):
        return {"tree": [{"path": p, "size": 120, "type": "blob"} for p in
                         ["auth.py", "cache.py", "tests/test_auth.py", "README.md"]],
                "truncated": False}

    async def read_blob(self, reader, owner, name, item, commit):
        path = item["path"]
        self.calls.append((name, path, commit))
        self.host_active[reader] += 1
        self.host_peak[reader] = max(self.host_peak[reader], self.host_active[reader])
        self.active[name] += 1
        self.peak[name] = max(self.peak[name], self.active[name])
        self.total_peak = max(self.total_peak, self.active.total())
        try:
            await asyncio.sleep(.002 if path == "auth.py" else .001)
            if self.fail == (name, path):
                raise OSError("rate limited")
            marker = "ALPHA" if name == "alpha" else "BETA"
            return (f'def verify_token(token):\n    """{marker} token authentication."""\n'
                    '    return bool(token)\n').encode()
        finally:
            self.active[name] -= 1
            self.host_active[reader] -= 1


async def test_snapshot_matches_serial_and_isolates_repositories(monkeypatch):
    fake = Synthetic()
    monkeypatch.setattr(evidence, "adapter_for", lambda host: fake)
    urls = ["https://github.com/demo/alpha", "https://github.com/demo/beta"]
    async def run():
        return await asyncio.gather(*(evidence.snapshot(u, "token authentication",
            individual_claims=["verify token"], model_terms=False) for u in urls))
    concurrent = await run()
    async def serial(adapter, reader, host, owner, name, commit, entries):
        return [await adapter.read_blob(reader, owner, name, e, commit) for e in entries]
    monkeypatch.setattr(evidence, "read_selected", serial)
    baseline = await run()
    assert concurrent == baseline
    for result, marker, other in zip(concurrent, ["ALPHA", "BETA"], ["BETA", "ALPHA"], strict=True):
        assert result["evidence"]
        for item in result["evidence"]:
            assert marker in item["excerpt"] and other not in item["excerpt"]
            assert result["commit"] in item["url"]
            assert item["line_start"] <= item["line_end"]
            assert len(item["sha256"]) == 64


async def test_limits_and_cancel():
    fake = Synthetic()
    entries = [{"path": str(i)} for i in range(20)]
    jobs = [asyncio.create_task(read_selected(fake, host, host, "o", str(i), "pin", entries))
            for i, host in enumerate(["a", "a", "b", "c"])]
    await asyncio.sleep(.0005)
    assert fake.active.total() > 0
    for job in jobs:
        job.cancel()
    results = await asyncio.gather(*jobs, return_exceptions=True)
    assert all(isinstance(r, asyncio.CancelledError) for r in results)
    assert fake.active.total() == 0
    await asyncio.gather(*(read_selected(fake, host, host, "o", str(i), "pin", entries)
                           for i, host in enumerate(["a", "a", "b", "c"])))
    assert fake.total_peak <= 8
    assert max(fake.host_peak.values()) <= 4
    assert fake.peak["0"] <= 4
    assert fake.active.total() == 0


async def test_snapshot_rate_limit_propagates(monkeypatch):
    fake = Synthetic()
    fake.fail = ("alpha", "auth.py")
    monkeypatch.setattr(evidence, "adapter_for", lambda host: fake)
    with pytest.raises(OSError, match="rate limited"):
        await evidence.snapshot("https://github.com/demo/alpha", "token authentication", model_terms=False)
    assert fake.active.total() == 0


def selection_plan(origin="repository", ownership="confirmed"):
    from proofpilot.domain import interview_catalog
    duty = "我负责订单提交页面的请求处理和状态展示。"
    code = [{"path": "src/submit.py", "line": 10, "excerpt": "def submit(): return 1"},
            {"path": "src/status.py", "line": 20, "excerpt": "def status(): return 2"}]
    stage = {"id": "design", "title": "系统设计", "minutes": 8, "host": "技术负责人"}
    plan = {"session_id": "s", "stages": [stage], "profile": {
        "role": "开发", "company": "", "jd": "", "goal": ""},
        "material": {"origin": origin, "commit": "abc123456789",
        "claim": duty, "dossier": {"projects": [{"name": "订单台", "contribution": duty,
        "ownership": ownership}]}, "code_audits": [{"claim": duty, "evidence": code}]}}
    stage["project_id"] = interview_catalog.catalog_for(plan).projects[0].project_id
    return plan, stage


@pytest.mark.parametrize("enabled,origin,ownership,expected", [
    (True, "repository", "confirmed", True),
    (False, "repository", "confirmed", False),
    (True, "example", "confirmed", False),
    (True, "repository", "teammate", False),
])
async def test_live_selection_authorization_and_budget(monkeypatch, enabled, origin, ownership, expected):
    from types import SimpleNamespace

    from proofpilot.domain import live_dialogue as live
    monkeypatch.setenv("STUDIO_EVIDENCE_SELECTION", "1" if enabled else "0")
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    plan, stage = selection_plan(origin, ownership)
    pace = dict(index=0, elapsed=98, budget_seconds=480, spent_seconds=98)
    body = SimpleNamespace(answer="我处理提交状态。", correction_of=None, interaction_mode="text", oral_only=False)
    async def generate(purpose, mid, instruction, evidence, **kwargs):
        ids = [e["id"] for e in evidence]
        assert ("code_alt1" in ids) is expected
        if expected:
            assert kwargs["budget"]["max_tool_calls"] == len(evidence) - 1
            codes = [e for e in evidence if e["id"] in {"code", "code_alt1"}]
            assert len(codes) == 2
            assert all(e["source_type"] == "repository" and e["repository_role"] == "user_project" for e in codes)
            used = [key for key in ids if key != "code"]
            return {"action": "observe", "line": "你如何核对提交状态？", "evidence_ids": ["reply"],
                    "retrieval_used_ids": used, "retrieval_tool_calls": len(used)}
        return {"action": "observe", "line": "你如何核对提交状态？", "evidence_ids": ["reply"]}
    await live.respond("m", plan, stage, [], "提交怎么处理？", body, pace, None, generate)



@pytest.mark.parametrize("bad", ["missing_reply", "unknown", "unread_citation", "all_codes"])
async def test_live_rejects_invalid_selection_receipts(monkeypatch, bad):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from proofpilot.domain import live_dialogue as live
    monkeypatch.setenv("STUDIO_EVIDENCE_SELECTION", "1")
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    plan, stage = selection_plan()
    pace = dict(index=0, elapsed=98, budget_seconds=480, spent_seconds=98)
    body = SimpleNamespace(answer="我处理提交状态。", correction_of=None, interaction_mode="text", oral_only=False)
    async def generate(purpose, mid, instruction, evidence, **kwargs):
        ids = [e["id"] for e in evidence]
        assert "code_alt1" in ids
        used = [key for key in ids if key != "code"]
        cited = ["reply"]
        if bad == "missing_reply":
            used.remove("reply")
            cited = ["code_alt1"]
        elif bad == "unknown":
            used.append("unknown")
        elif bad == "unread_citation":
            cited = ["code"]
        else:
            used = ids
        return {"action": "observe", "line": "你如何核对提交状态？", "evidence_ids": cited,
                "retrieval_used_ids": used, "retrieval_tool_calls": len(used)}
    with pytest.raises(HTTPException) as exc:
        await live.respond("m", plan, stage, [], "提交怎么处理？", body, pace, None, generate)
    assert exc.value.status_code == 502
