"""平台适配器共享的流式 JSON 读取与失败分类。"""

import asyncio
import json
from http import HTTPStatus

import httpx

from .errors import PlatformUnavailableError, RateLimitedError, RepositoryNotFoundError

MAX_JSON_BYTES = 2 * 1024 * 1024
USER_AGENT = "ProofPilot"


class JsonClient:
    """带大小上限的流式 JSON GET；按状态码把平台失败分类为结构化错误。"""

    def __init__(self, client: httpx.AsyncClient, platform: str, token: str | None):
        self._client = self.client = client
        self._platform = platform
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._headers = headers

    async def get_json(self, url: str) -> dict:
        try:
            async with asyncio.timeout(120):
                async with self._client.stream("GET", url, headers=self._headers) as response:
                    if response.status_code == HTTPStatus.NOT_FOUND:
                        raise RepositoryNotFoundError(f"{self._platform}上找不到该仓库或资源，请确认地址公开可访问")
                    if response.status_code in {HTTPStatus.FORBIDDEN, HTTPStatus.TOO_MANY_REQUESTS}:
                        # GitHub 用 403 同时表达限流与无权访问，只有配额耗尽头存在时才是限流。
                        remaining = response.headers.get("X-RateLimit-Remaining")
                        if response.status_code == HTTPStatus.TOO_MANY_REQUESTS or remaining == "0":
                            self._raise_rate_limited(response.headers.get("Retry-After"))
                        raise PlatformUnavailableError(f"{self._platform}拒绝读取该资源，请确认仓库公开且地址正确", detour=True)
                    if response.is_server_error:
                        raise PlatformUnavailableError(f"{self._platform}暂时不可用（{response.status_code}），请稍后重试", detour=True)
                    response.raise_for_status()
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        content.extend(chunk)
                        if len(content) > MAX_JSON_BYTES:
                            raise PlatformUnavailableError(f"{self._platform}返回内容超出读取上限，请选择更小的项目", detour=True)
                    try:
                        return json.loads(content)
                    except json.JSONDecodeError:
                        raise PlatformUnavailableError(f"{self._platform}返回了非预期内容，请稍后重试") from None

        except httpx.HTTPStatusError as exc:
            raise PlatformUnavailableError(f"{self._platform}返回非预期状态（{exc.response.status_code}），请稍后重试") from exc
        except (httpx.RequestError, TimeoutError) as exc:
            raise PlatformUnavailableError(f"{self._platform}连接失败或超时，请检查网络后重试", detour=True) from exc

    def _raise_rate_limited(self, retry_after: str | None) -> None:
        seconds: int | None = None
        if retry_after and retry_after.isdigit():
            seconds = int(retry_after)
        raise RateLimitedError(self._platform, seconds)
