"""GitHub 与 AtomGit 证据读取的平台适配层；平台差异收敛于此，编排逻辑在 evidence.py。"""

import os

from .atomgit import AtomGitAdapter
from .base import JsonClient
from .errors import (
    ActionFailureError,
    PlatformError,
    PlatformUnavailableError,
    RateLimitedError,
    RepositoryNotFoundError,
    format_controlled_job_error,
    parse_controlled_job_error,
)
from .github import GiteeAdapter, GitHubAdapter


def adapter_for(host: str):
    """按仓库域名返回平台适配器；可选令牌仅来自部署环境，不落日志。"""
    if host == "github.com":
        return GitHubAdapter(os.environ.get("GITHUB_TOKEN") or None)
    if host == "gitee.com":
        return GiteeAdapter()
    if host == "atomgit.com":
        return AtomGitAdapter(os.environ.get("ATOMGIT_TOKEN") or None)
    raise ValueError(f"不支持的平台：{host}")


__all__ = [
    "ActionFailureError",
    "AtomGitAdapter",
    "GitHubAdapter",
    "JsonClient",
    "PlatformError",
    "PlatformUnavailableError",
    "RateLimitedError",
    "RepositoryNotFoundError",
    "adapter_for",
    "format_controlled_job_error",
    "parse_controlled_job_error",
]
