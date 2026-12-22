"""合成源码快照、读取配额与取消回收。"""
import asyncio
from dataclasses import asdict

import pytest

from proofpilot.domain import repository_reads as reads
from proofpilot.domain.retrieval import bilingual_ast as ast


def test_snapshot_reuse_preserves_independent_scores(monkeypatch):
    files = {
        "src/cache.py": "def cache_lookup(key):\n    return key\n",
        "src/retry.py": "def retry_request(attempt):\n    return attempt + 1\n",
    }
    queries = ["cache_lookup", "retry_request", "缓存查询", "重试请求"] * 5
    expected = [[asdict(u) for u in ast.retrieve_from_local_files(files, q)] for q in queries]
    parse = ast.extract_ast_units
    calls = []
    def counted(path, text):
        calls.append(path)
        return parse(path, text)
    monkeypatch.setattr(ast, "extract_ast_units", counted)
    index = ast.SnapshotIndex(files, "v1")
    actual = [[asdict(u) for u in ast.retrieve_from_local_files(files, q, index=index)] for q in queries]
    assert actual == expected
    assert sorted(calls) == sorted(files)
    assert actual[0] == [[asdict(u) for u in ast.retrieve_from_local_files(files, queries[0], index=index)]][0]


def test_same_path_different_snapshot_isolated():
    one = {"src/service.py": "def authorize_user(x):\n    return x == 1\n"}
    two = {"src/service.py": "def revoke_user(x):\n    return x == 2\n"}
    i1, i2 = ast.SnapshotIndex(one, "one"), ast.SnapshotIndex(two, "two")
    for files, index, query in [(one, i1, "authorize_user"), (two, i2, "revoke_user"), (one, i1, "authorize_user")]:
        result = ast.retrieve_from_local_files(files, query, index=index)
        assert result and query in result[0].code


class Reader:
    def __init__(self):
        self.active = 0
        self.hosts = {}
        self.users = {}
        self.peaks = []
        self.gate = asyncio.Event()
    async def read_blob(self, reader, owner, name, item, commit):
        host, user = reader
        self.active += 1
        self.hosts[host] = self.hosts.get(host, 0) + 1
        self.users[user] = self.users.get(user, 0) + 1
        self.peaks.append((self.active, max(self.hosts.values()), max(self.users.values())))
        try:
            await self.gate.wait()
            return item
        finally:
            self.active -= 1
            self.hosts[host] -= 1
            self.users[user] -= 1


def test_shared_limits_cancel_and_recovery():
    async def exercise():
        reader = Reader()
        async def batch(user, host):
            with reads.read_as(user):
                return await reads.read_selected(reader, (host, user), host, "owner", "repo", "commit", list(range(8)))
        tasks = [asyncio.create_task(batch(u, h)) for u, h in [(1, "a"), (1, "b"), (2, "b"), (3, "a"), (4, "c")]]
        for _ in range(100):
            await asyncio.sleep(.01)
            if reader.active == 8:
                break
        assert reader.active == 8
        assert max(x[0] for x in reader.peaks) <= 8
        assert max(x[1] for x in reader.peaks) <= 4
        assert max(x[2] for x in reader.peaks) <= 4
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        assert reader.active == 0
        reader.gate.set()
        assert await batch(1, "a") == list(range(8))
        assert reader.active == 0
    asyncio.run(exercise())

def test_snapshot_reports_unread_without_leaking_content(monkeypatch):
    from contextlib import asynccontextmanager

    from proofpilot.domain import evidence
    paths = ["src/valid.py", "src/missing.py", "src/large.py", "src/invalid.py"]
    class Adapter:
        @asynccontextmanager
        async def client(self):
            yield None
        def json_client(self, client, authorized):
            return None
        async def head_commit(self, *args):
            return "a" * 40
        async def list_tree(self, *args):
            return {"tree": [{"path": p} for p in paths], "truncated": False}
        async def read_blob(self, reader, owner, name, item, commit):
            return {"src/valid.py": b"def retry_request():\n    return True\n",
                    "src/missing.py": None, "src/large.py": b"x" * (evidence.MAX_FILE_BYTES + 1),
                    "src/invalid.py": b"\xff"}[item["path"]]
    monkeypatch.setattr(evidence, "repository_identity", lambda url: ("example.invalid", "owner", "repo"))
    monkeypatch.setattr(evidence, "adapter_for", lambda host: Adapter())
    monkeypatch.setattr(evidence, "route_repository_files", lambda tree, *a, **kw: tree)
    result = asyncio.run(evidence.snapshot("https://example.invalid/owner/repo", "retry_request", model_terms=False))
    assert result["scanned_files"] == 1
    assert result["unread_files"] == [
        {"path": paths[1], "reason": "unavailable"},
        {"path": paths[2], "reason": "too_large"},
        {"path": paths[3], "reason": "encoding"},
    ]
    assert all(row["path"] == paths[0] for row in result["evidence"])

def test_stale_index_and_mutated_result_do_not_contaminate():
    files = {"src/a.py": "def retry_request():\n    return True\n"}
    index = ast.SnapshotIndex(files, "one")
    result = ast.retrieve_from_local_files(files, "retry_request", index=index)
    result[0].score = -999
    result[0].complete_python_function = False
    again = ast.retrieve_from_local_files(files, "retry_request", index=index)
    assert again[0].score > 0
    assert again[0].complete_python_function
    with pytest.raises(ValueError, match="源码已改变"):
        ast.retrieve_from_local_files({"src/a.py": "def retry_request():\n    return False\n"},
                                      "retry_request", index=index)


def test_read_failure_cancels_siblings_and_restores_budget():
    async def exercise():
        active = 0
        class Adapter:
            async def read_blob(self, reader, owner, name, item, commit):
                nonlocal active
                active += 1
                try:
                    if item == 0:
                        await asyncio.sleep(.01)
                        raise RuntimeError("synthetic failure")
                    await asyncio.sleep(60)
                finally:
                    active -= 1
        with reads.read_as(1):
            with pytest.raises(RuntimeError, match="synthetic failure"):
                await reads.read_selected(Adapter(), None, "a", "o", "r", "v", list(range(8)))
        assert active == 0
        assert not reads._budgets
    asyncio.run(exercise())
