"""GitHub 平台适配：递归目录树与 blob 读取；接口限流时改为整包读同一版。"""

import asyncio
import base64
import re
import tarfile
import zlib

import httpx

from . import archive
from .base import JsonClient
from .errors import PlatformUnavailableError, RateLimitedError

API_BASE = "https://api.github.com/repos"
COMMIT_PATTERN = re.compile(r"[a-fA-F0-9]{40}")


class GitHubAdapter:
    """封装 GitHub 特有的端点、截断标志与可选令牌。每读一个仓库新建一个实例。"""

    platform = "GitHub"
    whole = True  # 能不经接口整包下载

    def __init__(self, token: str | None = None):
        self._token = token
        self._pack: archive.Pack | None = None
        self._packing = asyncio.Lock()

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=True)

    def json_client(self, client: httpx.AsyncClient, *, authorized: bool = True) -> JsonClient:
        """authorized=False 构造匿名读取器，用于公开性核验与配额无关的探测。"""
        return JsonClient(client, self.platform, self._token if authorized else None)

    @staticmethod
    def api_root(owner: str, name: str) -> str:
        return f"{API_BASE}/{owner}/{name}"

    async def _instead(self, reader: JsonClient, failed: Exception, owner: str, name: str, commit: str | None = None):
        """接口用不了时换条路。换了也不行就报接口原来的原因；查明仓库不存在时照实说。"""
        if not (self.whole and failed.detour):
            raise failed
        try:
            if commit is None:
                return await archive.head(reader.client, self.platform, f"https://github.com/{owner}/{name}")
            async with self._packing:
                if self._pack is None:
                    raw = await archive.download(reader.client, self.platform, f"https://codeload.github.com/{owner}/{name}/tar.gz/{commit}")
                    self._pack = await asyncio.to_thread(archive.unpack, raw)
            return self._pack
        except (PlatformUnavailableError, tarfile.TarError, zlib.error, EOFError):
            raise failed from None

    async def head_commit(self, reader: JsonClient, owner: str, name: str) -> str:
        """读取默认分支 HEAD 并校验可固定的 40 位版本号。"""
        try:
            head = await reader.get_json(f"{self.api_root(owner, name)}/commits/HEAD")
        except (RateLimitedError, PlatformUnavailableError) as exc:
            return await self._instead(reader, exc, owner, name)
        commit = head.get("sha", "")
        if not COMMIT_PATTERN.fullmatch(commit):
            raise PlatformUnavailableError(f"{self.platform}未返回可固定的版本号")
        return commit

    async def list_tree(self, reader: JsonClient, owner: str, name: str, commit: str, terms: list[str]) -> dict:
        """递归目录树透传平台的截断标志，由上层投影为覆盖不足；terms 仅为接口对齐。"""
        try:
            tree = await reader.get_json(f"{self.api_root(owner, name)}/git/trees/{commit}?recursive=1")
        except (RateLimitedError, PlatformUnavailableError) as exc:
            pack = await self._instead(reader, exc, owner, name, commit)
            return {"tree": pack.tree, "truncated": pack.truncated}
        return {"tree": tree.get("tree", []), "truncated": bool(tree.get("truncated"))}

    async def read_blob(self, reader: JsonClient, owner: str, name: str, item: dict, commit: str) -> bytes | None:
        """按 sha 读取文件内容；非 base64 编码返回 None 由上层跳过。整包已经在手里就不再请求接口。"""
        if self._pack is None:
            try:
                blob = await reader.get_json(f"{self.api_root(owner, name)}/git/blobs/{item['sha']}")
            except (RateLimitedError, PlatformUnavailableError) as exc:
                await self._instead(reader, exc, owner, name, commit)
            else:
                return base64.b64decode(blob.get("content", ""), validate=False) if blob.get("encoding") == "base64" else None
        return self._pack.files.get(item["path"])


class GiteeAdapter(GitHubAdapter):
    """公开 Gitee v5 与 GitHub 共用 HEAD、树和 blob 数据格式，不携带 GitHub 令牌。"""

    platform = "Gitee"
    whole = False

    @staticmethod
    def api_root(owner: str, name: str) -> str:
        return f"https://gitee.com/api/v5/repos/{owner}/{name}"
