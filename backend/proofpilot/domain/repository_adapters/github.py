"""GitHub 平台适配：递归目录树与 blob 读取。"""

import base64
import re

import httpx

from .base import JsonClient
from .errors import PlatformUnavailableError

API_BASE = "https://api.github.com/repos"
COMMIT_PATTERN = re.compile(r"[a-fA-F0-9]{40}")


class GitHubAdapter:
    """封装 GitHub 特有的端点、截断标志与可选令牌。"""

    platform = "GitHub"

    def __init__(self, token: str | None = None):
        self._token = token

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=True)

    def json_client(self, client: httpx.AsyncClient, *, authorized: bool = True) -> JsonClient:
        """authorized=False 构造匿名读取器，用于公开性核验与配额无关的探测。"""
        return JsonClient(client, self.platform, self._token if authorized else None)

    @staticmethod
    def api_root(owner: str, name: str) -> str:
        return f"{API_BASE}/{owner}/{name}"

    async def head_commit(self, reader: JsonClient, owner: str, name: str) -> str:
        """读取默认分支 HEAD 并校验可固定的 40 位版本号。"""
        head = await reader.get_json(f"{self.api_root(owner, name)}/commits/HEAD")
        commit = head.get("sha", "")
        if not COMMIT_PATTERN.fullmatch(commit):
            raise PlatformUnavailableError(f"{self.platform}未返回可固定的版本号")
        return commit

    async def list_tree(self, reader: JsonClient, owner: str, name: str, commit: str, terms: list[str]) -> dict:
        """递归目录树透传平台的截断标志，由上层投影为覆盖不足；terms 仅为接口对齐。"""
        tree = await reader.get_json(f"{self.api_root(owner, name)}/git/trees/{commit}?recursive=1")
        return {"tree": tree.get("tree", []), "truncated": bool(tree.get("truncated"))}

    async def read_blob(self, reader: JsonClient, owner: str, name: str, item: dict, commit: str) -> bytes | None:
        """按 sha 读取文件内容；commit 仅为接口对齐，非 base64 编码返回 None 由上层跳过。"""
        blob = await reader.get_json(f"{self.api_root(owner, name)}/git/blobs/{item['sha']}")
        if blob.get("encoding") != "base64":
            return None
        return base64.b64decode(blob.get("content", ""), validate=False)


class GiteeAdapter(GitHubAdapter):
    """公开 Gitee v5 与 GitHub 共用 HEAD、树和 blob 数据格式，不携带 GitHub 令牌。"""

    platform = "Gitee"

    @staticmethod
    def api_root(owner: str, name: str) -> str:
        return f"https://gitee.com/api/v5/repos/{owner}/{name}"
