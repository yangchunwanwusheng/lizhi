"""PP-C02：仓库适配的失败分类、截断投影与身份拒绝负例（离线）。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile

import httpx
import pytest

from proofpilot.domain.evidence import repository_identity, snapshot
from proofpilot.domain.repository_adapters import archive as archive_module
from proofpilot.domain.repository_adapters import (
    AtomGitAdapter,
    GitHubAdapter,
    PlatformUnavailableError,
    RateLimitedError,
    RepositoryNotFoundError,
    adapter_for,
)


def transport_with(handlers: dict) -> httpx.MockTransport:
    """按 URL 前缀返回预设响应的离线传输。"""

    def handler(request: httpx.Request) -> httpx.Response:
        target = str(request.url)
        for prefix, response in handlers.items():
            if target.startswith(prefix):
                return response
        return httpx.Response(404, json={"message": "not found"})

    return httpx.MockTransport(handler)


@pytest.mark.unit
def test_repository_identity_rejects_malicious_urls():
    bad_urls = [
        "https://user:pass@github.com/owner/name",
        "http://github.com/owner/name",
        "https://github.com:8443/owner/name",
        "https://github.com/owner/name?ref=main",
        "https://evil.com/owner/name",
        "https://github.com/../etc/passwd",
        "https://github.com/owner/name/tree/main",
        "https://github.com/owner",
    ]
    for url in bad_urls:
        with pytest.raises(ValueError):
            repository_identity(url)


@pytest.mark.unit
def test_same_name_repositories_have_distinct_identity():
    assert repository_identity("https://github.com/ownerA/common") != repository_identity("https://github.com/ownerB/common")
    host, owner, name = repository_identity("https://atomgit.com/org/repo.git")
    assert (host, owner, name) == ("atomgit.com", "org", "repo")


@pytest.mark.unit
async def test_rate_limit_surfaces_retry_after_instead_of_partial_result():
    handlers = {
        "https://api.github.com/repos/owner/name": httpx.Response(
            403,
            headers={"X-RateLimit-Remaining": "0", "Retry-After": "42"},
            json={"message": "API rate limit exceeded"},
        )
    }
    adapter = GitHubAdapter()
    reader = adapter.json_client(httpx.AsyncClient(transport=transport_with(handlers), trust_env=False))
    with pytest.raises(RateLimitedError) as exc_info:
        await adapter.head_commit(reader, "owner", "name")
    assert exc_info.value.retry_after == 42
    assert "限流" in str(exc_info.value)


@pytest.mark.unit
async def test_forbidden_without_quota_headers_is_not_rate_limit():
    handlers = {"https://api.github.com/repos/owner/name": httpx.Response(403, json={"message": "forbidden"})}
    adapter = GitHubAdapter()
    reader = adapter.json_client(httpx.AsyncClient(transport=transport_with(handlers), trust_env=False))
    with pytest.raises(PlatformUnavailableError):
        await adapter.head_commit(reader, "owner", "name")


@pytest.mark.unit
async def test_missing_repository_maps_to_explicit_not_found():
    handlers = {"https://api.atomgit.com/api/v5/repos/org/missing": httpx.Response(404, json={"error_message": "Project not found"})}
    adapter = AtomGitAdapter()
    reader = adapter.json_client(httpx.AsyncClient(transport=transport_with(handlers), trust_env=False))
    with pytest.raises(RepositoryNotFoundError):
        await adapter.head_commit(reader, "org", "missing")


@pytest.mark.unit
async def test_github_truncated_tree_is_projected_into_result(monkeypatch):
    tree = {
        "sha": "a" * 40,
        "tree": [{"path": "requests/sessions.py", "type": "blob", "mode": "100644", "size": 3000, "sha": "b" * 40}],
        "truncated": True,
    }
    blob_content = base64.b64encode(b"class Session:\n    retry = True\n").decode()
    handlers = {
        "https://api.github.com/repos/owner/name/git/blobs/": httpx.Response(200, json={"encoding": "base64", "content": blob_content}),
        "https://api.github.com/repos/owner/name/git/trees/": httpx.Response(200, json=tree),
        "https://api.github.com/repos/owner/name/commits/HEAD": httpx.Response(200, json={"sha": "c" * 40}),
    }
    adapter = GitHubAdapter()
    monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=transport_with(handlers), trust_env=False))
    monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
    result = await snapshot("https://github.com/owner/name", "session retry handling")
    assert result["truncated"] is True, "截断必须投影为覆盖不足"
    assert result["repository"] == "owner/name"
    assert result["platform"] == "github.com"
    assert len(result["evidence"]) == 1
    assert result["evidence"][0]["sha256"] and result["evidence"][0]["excerpt"]


@pytest.mark.unit
async def test_oversized_json_response_is_rejected_as_platform_failure():
    huge = json.dumps({"sha": "x" * 3 * 1024 * 1024})
    handlers = {"https://api.atomgit.com/api/v5/repos/org/name": httpx.Response(200, text=huge)}
    adapter = AtomGitAdapter()
    reader = adapter.json_client(httpx.AsyncClient(transport=transport_with(handlers), trust_env=False))
    with pytest.raises(PlatformUnavailableError):
        await adapter.head_commit(reader, "org", "name")


@pytest.mark.unit
def test_adapter_factory_rejects_unknown_host():
    with pytest.raises(ValueError):
        adapter_for("evil.com")


@pytest.mark.unit
async def test_non_base64_blob_is_skipped_not_fatal(monkeypatch):
    tree = {
        "tree": [
            {"path": "tool/iso.py", "type": "blob", "mode": "100644", "size": 10, "sha": "b" * 40},
            {"path": "readme.md", "type": "blob", "mode": "100644", "size": 10, "sha": "d" * 40},
        ],
        "truncated": False,
    }
    readme = base64.b64encode(b"retry and session guide\n").decode()
    handlers = {
        "https://api.github.com/repos/owner/name/git/blobs/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb": httpx.Response(
            200, json={"encoding": "none", "content": ""}
        ),
        "https://api.github.com/repos/owner/name/git/blobs/dddddddddddddddddddddddddddddddddddddddd": httpx.Response(
            200, json={"encoding": "base64", "content": readme}
        ),
        "https://api.github.com/repos/owner/name/git/trees/": httpx.Response(200, json=tree),
        "https://api.github.com/repos/owner/name/commits/HEAD": httpx.Response(200, json={"sha": "c" * 40}),
    }
    adapter = GitHubAdapter()
    monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=transport_with(handlers), trust_env=False))
    monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
    result = await snapshot("https://github.com/owner/name", "retry session")
    assert [item["path"] for item in result["evidence"]] == ["readme.md"]
    assert result["scanned_files"] == 1


@pytest.mark.unit
async def test_token_readable_private_repo_is_rejected_for_both_platforms(monkeypatch):
    """部署令牌可读的私有仓库，匿名核验不过闸门时必须拒绝，令牌不得代理私有访问。"""
    cases = [
        (GitHubAdapter(token="deployment-token"), "https://github.com/owner/private", "https://api.github.com/repos/owner/private", 404),
        (
            AtomGitAdapter(token="deployment-token"),
            "https://atomgit.com/owner/private",
            "https://api.atomgit.com/api/v5/repos/owner/private",
            403,
        ),
    ]
    for adapter, repo_url, api_root, anonymous_status in cases:
        seen_headers = []
        requests_made = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(request.headers.get("Authorization"))
            requests_made.append(str(request.url))
            return httpx.Response(anonymous_status, json={"message": "not found anonymously"})

        monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False))
        monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
        with pytest.raises((RepositoryNotFoundError, PlatformUnavailableError)):
            await snapshot(repo_url, "retry session")
        assert len(requests_made) == 1, "公开性核验失败后不得继续读取目录或文件"
        assert seen_headers == [None], "公开性核验必须匿名执行，不能携带部署令牌"


@pytest.mark.unit
async def test_public_repo_still_uses_token_for_quota(monkeypatch):
    """匿名核验通过的公开仓库，后续读取携带令牌提升配额。"""
    tree = {
        "tree": [{"path": "readme.md", "type": "blob", "mode": "100644", "size": 10, "sha": "b" * 40}],
        "truncated": False,
    }
    readme = base64.b64encode(b"retry and session guide\n").decode()
    auth_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/commits/HEAD" in url:
            assert request.headers.get("Authorization") is None, "公开性核验必须匿名"
            return httpx.Response(200, json={"sha": "c" * 40})
        auth_seen.append(request.headers.get("Authorization"))
        if "/git/trees/" in url:
            return httpx.Response(200, json=tree)
        return httpx.Response(200, json={"encoding": "base64", "content": readme})

    adapter = GitHubAdapter(token="deployment-token")
    monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False))
    monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
    result = await snapshot("https://github.com/owner/name", "retry session")
    assert result["evidence"] and auth_seen
    assert all(token == "Bearer deployment-token" for token in auth_seen), "核验通过后读取应携带令牌提升配额"


@pytest.mark.unit
@pytest.mark.parametrize("error_type", [httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError])
async def test_network_failure_is_controlled_and_hides_internal_details(error_type):
    """平台传输失败转为稳定错误，不把网络细节暴露给用户。"""
    def handler(request: httpx.Request) -> httpx.Response:
        raise error_type("private network detail", request=request)

    adapter = GitHubAdapter()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        reader = adapter.json_client(client)
        with pytest.raises(PlatformUnavailableError) as caught:
            await adapter.head_commit(reader, "owner", "name")
    assert caught.value.code == "proofpilot.repository.unavailable"
    assert "超时" in str(caught.value)
    assert "private network detail" not in str(caught.value)


@pytest.mark.unit
@pytest.mark.parametrize("adapter_type", [GitHubAdapter, AtomGitAdapter])
def test_platform_clients_use_deployment_network_configuration_without_redirects(adapter_type):
    """平台请求使用部署代理，禁止跟随重定向以保持固定目的地。"""
    client = adapter_type().client()
    assert client.trust_env is True
    assert client.follow_redirects is False


@pytest.mark.unit
async def test_redirect_is_not_followed_or_misreported_as_network_failure():
    """重定向不能改变平台请求的目的地。"""
    requests = []
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://other.invalid/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        with pytest.raises(PlatformUnavailableError, match="302"):
            await GitHubAdapter().head_commit(GitHubAdapter().json_client(client), "owner", "name")
    assert len(requests) == 1


def _packed(files: dict[str, bytes], top="name-" + "c" * 40) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as pack:
        for path, body in files.items():
            entry = tarfile.TarInfo(f"{top}/{path}")
            entry.size = len(body)
            pack.addfile(entry, io.BytesIO(body))
        link = tarfile.TarInfo(f"{top}/link.py")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        pack.addfile(link)
    return raw.getvalue()


LIMITED = {"status_code": 403, "headers": {"X-RateLimit-Remaining": "0"}, "json": {"message": "API rate limit exceeded"}}
REFS = b"001e# service=git-upload-pack\n00000155" + b"c" * 40 + b" HEAD\0multi_ack symref=HEAD:refs/heads/main\n" + b"003d" + b"d" * 40 + b" refs/heads/dev\n"


@pytest.mark.unit
@pytest.mark.parametrize("served", [0, 1, 2, 3])
async def test_a_used_up_quota_does_not_stop_the_reading(monkeypatch, served):
    """接口额度在哪一步用完都读得到同一版的同样内容；整包只下载一次，令牌不发给下载站。"""
    files = {"pkg/session.py": b"class Session:\n    retry = True\n", "pkg/guard.py": b"def retry_session(times):\n    return times > 0\n",
             "docs/guide.md": b"# retry\nretry a session twice\n"}
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append((url, request.headers.get("Authorization")))
        if url.startswith("https://api.github.com/"):
            if sum(u.startswith("https://api.github.com/") for u, _ in seen) > served:
                return httpx.Response(**LIMITED)
            if "/commits/HEAD" in url:
                return httpx.Response(200, json={"sha": "c" * 40})
            if "/git/trees/" in url:
                return httpx.Response(200, json={"tree": [{"path": p, "type": "blob", "size": len(b), "sha": f"{i:040x}"} for i, (p, b) in enumerate(files.items())]})
            return httpx.Response(200, json={"encoding": "base64", "content": base64.b64encode([*files.values()][int(url[-40:], 16)]).decode()})
        if url == "https://github.com/owner/name.git/info/refs?service=git-upload-pack":
            return httpx.Response(200, content=REFS)
        assert url == "https://codeload.github.com/owner/name/tar.gz/" + "c" * 40
        return httpx.Response(200, content=_packed(files))

    adapter = GitHubAdapter(token="deployment-token")
    monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False))
    monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
    result = await snapshot("https://github.com/owner/name", "retry session")
    assert result["commit"] == "c" * 40 and result["scanned_files"] == 3 and not result["unread_files"] and not result["truncated"]
    assert {e["path"] for e in result["evidence"]} == set(files)
    assert all(e["sha256"] == hashlib.sha256(files[e["path"]]).hexdigest() for e in result["evidence"])
    elsewhere = [(u, token) for u, token in seen if not u.startswith("https://api.github.com/")]
    assert sum("codeload" in u for u, _ in elsewhere) == 1
    assert not any(token for _, token in elsewhere)


@pytest.mark.unit
@pytest.mark.parametrize(("refs", "archive", "error"), [
    (401, None, RepositoryNotFoundError), (404, None, RateLimitedError), (200, httpx.Response(200, content=b"not a tarball"), RateLimitedError),
    (200, httpx.Response(302, headers={"location": "https://other.invalid/"}), RateLimitedError)])
async def test_when_the_other_way_fails_the_real_reason_is_kept(monkeypatch, refs, archive, error):
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        assert host in {"api.github.com", "github.com", "codeload.github.com"}
        return httpx.Response(**LIMITED) if host == "api.github.com" else httpx.Response(refs, content=REFS) if host == "github.com" else archive

    adapter = GitHubAdapter()
    monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False))
    monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
    with pytest.raises(error):
        await snapshot("https://github.com/owner/name", "retry session")


@pytest.mark.unit
def test_unpacking_keeps_plain_files_only_and_says_when_it_stopped(monkeypatch):
    big = b"x" * (archive_module.FILE_LIMIT + 1)
    pack = archive_module.unpack(_packed({"a.py": b"a = 1\n", "../../outside.py": b"b = 2\n", "big.py": big}))
    assert pack.files == {"a.py": b"a = 1\n"} and not pack.truncated
    assert [(e["path"], e["size"]) for e in pack.tree] == [("a.py", 6), ("big.py", len(big))]
    monkeypatch.setattr(archive_module, "ENTRIES_LIMIT", 1)
    assert archive_module.unpack(_packed({"a.py": b"", "b.py": b""})).truncated


@pytest.mark.unit
async def test_gitee_has_no_second_way():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(429))) as client:
        adapter = adapter_for("gitee.com")
        with pytest.raises(RateLimitedError):
            await adapter.head_commit(adapter.json_client(client), "owner", "name")
