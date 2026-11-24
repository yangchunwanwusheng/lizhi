"""AtomGit 平台适配：按目录有界展开的目录树与 contents 读取。"""

import base64
import re
from urllib.parse import quote

import httpx

from .base import JsonClient
from .errors import PlatformUnavailableError

API_BASE = "https://api.atomgit.com/api/v5/repos"
COMMIT_PATTERN = re.compile(r"[a-fA-F0-9]{40}")
# 有界展开：目录队列上限与单页条数上限共同约束一次扫描的平台请求量。
MAX_FOLDERS = 12
PAGE_SIZE = 100
SKIPPED_PREFIXES = (".", "node_modules", "vendor")


class AtomGitAdapter:
    """封装 AtomGit v5 特有的目录展开策略与可选令牌。"""

    platform = "AtomGit"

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
        """按目录有界展开收集文件；先返回实际文件的分页接口要求逐目录读取。"""
        entries: list[dict] = []
        queue = [""]
        truncated = False
        for _ in range(MAX_FOLDERS):
            if not queue:
                break
            folder = queue.pop(0)
            part = await reader.get_json(
                f"{self.api_root(owner, name)}/git/trees/{commit}?per_page={PAGE_SIZE}&file_path={quote(folder, safe='')}"
            )
            children = part.get("tree", [])
            entries.extend(children)
            truncated |= len(children) == PAGE_SIZE
            queue.extend(item["path"] for item in children if item.get("type") == "tree" and not item["path"].startswith(SKIPPED_PREFIXES))
            # 关键词相关的目录优先展开，使有限请求预算倾向命中主张的子树。
            queue.sort(
                key=lambda path: (
                    path.startswith(("docs", "test")),
                    not any(term in path.lower() for term in terms),
                    path.count("/"),
                    path,
                )
            )
        return {"tree": entries, "truncated": truncated or bool(queue)}

    async def read_blob(self, reader: JsonClient, owner: str, name: str, item: dict, commit: str) -> bytes | None:
        """按路径读取固定版本文件；非 base64 编码返回 None 由上层跳过。"""
        endpoint = f"{self.api_root(owner, name)}/contents/{quote(item['path'], safe='/')}?ref={commit}"
        blob = await reader.get_json(endpoint)
        if blob.get("encoding") != "base64":
            return None
        return base64.b64decode(blob.get("content", ""), validate=False)
