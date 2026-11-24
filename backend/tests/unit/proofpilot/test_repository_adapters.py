"""PP-C02：仓库适配的失败分类、截断投影与身份拒绝负例（离线）。"""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from proofpilot.domain.evidence import repository_identity, snapshot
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
