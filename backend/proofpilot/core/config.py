"""统一配置管理：支持零 Docker SQLite 极速启动与 PostgreSQL + openJiuwen 完整部署。"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

_SESSION_SECRET = secrets.token_urlsafe(48)
REPO_ROOT = Path(__file__).resolve().parents[3]
# 优先加载仓库根目录 .env；本地开发时兼容加载上层工作区 .env（不覆盖已设环境变量）
for _candidate in (REPO_ROOT / ".env", REPO_ROOT.parent / ".env", REPO_ROOT.parent.parent / ".env"):
    if _candidate.is_file():
        load_dotenv(_candidate, override=False)


DASHSCOPE = "https://dashscope.aliyuncs.com"


def dashscope_url() -> str:
    """百炼入口，语音、联网检索与文本共用。国际站、专有网络或自建网关改DASHSCOPE_URL。"""
    return (os.environ.get("DASHSCOPE_URL", "").strip() or DASHSCOPE).rstrip("/")


def is_dashscope(base_url: str) -> bool:
    """决定能否使用百炼专有参数，例如关闭思考模式和约束JSON。/compatible-mode/是百炼自己的路径，转给它的网关也认得出。"""
    at = urlsplit(base_url)
    return at.hostname in {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com"} or "/compatible-mode/" in at.path + "/" or base_url.startswith(dashscope_url() + "/")


def _default_sqlite_url() -> str:
    data_dir = REPO_ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = (data_dir / "proofpilot.db").as_posix()
    return f"sqlite+aiosqlite:///{db_path}"


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    jwt_expire_hours: int
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    jiuwen_url: str
    jiuwen_service_token: str
    sandbox_mode: str  # "local" | "docker"
    challenge_runner_url: str
    challenge_runner_token: str
    cors_origins: tuple[str, ...]
    github_token: str
    atomgit_token: str
    workbench_demo_enabled: bool = False
    vibe_prompt_limit: int = 5

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def jiuwen_configured(self) -> bool:
        return bool(self.jiuwen_url and self.jiuwen_service_token)


def get_settings() -> Settings:
    cors_raw = os.environ.get(
        "CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:5175,http://localhost:5175"
    )
    origins = tuple(item.strip() for item in cors_raw.split(",") if item.strip())
    vibe_limit_raw = (os.environ.get("PROOFPILOT_VIBE_PROMPT_LIMIT") or "").strip()
    if vibe_limit_raw and (not vibe_limit_raw.isascii() or not vibe_limit_raw.isdecimal() or len(vibe_limit_raw) > 9):
        raise ValueError("PROOFPILOT_VIBE_PROMPT_LIMIT须为非负整数，设为0可关闭在线提示。")
    return Settings(
        database_url=os.environ.get("DATABASE_URL") or _default_sqlite_url(),
        jwt_secret=os.environ.get("JWT_SECRET_KEY") or _SESSION_SECRET,
        jwt_expire_hours=int(os.environ.get("JWT_EXPIRE_HOURS", "168")),
        llm_base_url=(
            os.environ.get("LLM_BASE_URL") or os.environ.get("BASE_URL") or os.environ.get("API_URL") or ""
        ).rstrip("/"),
        llm_api_key=os.environ.get("LLM_API_KEY")
        or os.environ.get("API_KEY")
        or os.environ.get("SILICONFLOW_API_KEY")
        or "",
        llm_model=os.environ.get("LLM_MODEL") or os.environ.get("MODEL") or "",
        jiuwen_url=(os.environ.get("JIUWEN_URL") or "").rstrip("/"),
        jiuwen_service_token=os.environ.get("JIUWEN_SERVICE_TOKEN") or "",
        sandbox_mode=(os.environ.get("SANDBOX_MODE") or "local").lower(),
        challenge_runner_url=(os.environ.get("CHALLENGE_RUNNER_URL") or "").rstrip("/"),
        challenge_runner_token=os.environ.get("CHALLENGE_RUNNER_TOKEN") or "",
        cors_origins=origins,
        github_token=os.environ.get("GITHUB_TOKEN") or "",
        atomgit_token=os.environ.get("ATOMGIT_TOKEN") or "",
        workbench_demo_enabled=os.environ.get("PROOFPILOT_WORKBENCH_DEMO", "").strip() == "1",
        vibe_prompt_limit=int(vibe_limit_raw or "5"),
    )
