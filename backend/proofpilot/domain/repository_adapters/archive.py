"""平台接口限流或连不上时的退路：从git的公开引用取版本号，再把这一版整包下载下来。

匿名接口每小时只给几十次，同一个网络出口的人共用，读一个仓库就要二十多次。这两步都不占接口额度。
只匿名读取，部署者的令牌不会发到这里。压缩包只在内存里过一遍，不落盘，也不按里面的路径写任何文件。
"""

import hashlib
import io
import re
import tarfile
from http import HTTPStatus
from typing import NamedTuple

import httpx

from .errors import PlatformUnavailableError, RepositoryNotFoundError

PACKED_LIMIT = 40 * 1024 * 1024
UNPACKED_LIMIT = 400 * 1024 * 1024
ENTRIES_LIMIT = 40_000
FILE_LIMIT = 300_000  # 再大的文件上层也不读，只留名字和大小
KEPT_LIMIT = 64 * 1024 * 1024
_HEAD = re.compile(rb"([0-9a-f]{40}) HEAD\0")


class Pack(NamedTuple):
    tree: list[dict]
    files: dict[str, bytes]
    truncated: bool


async def _read(client: httpx.AsyncClient, platform: str, url: str, limit: int, *, enough=None) -> bytes:
    """enough返回真就不再往下读：引用清单可能有几兆，版本号在第一行。"""
    try:
        async with client.stream("GET", url, headers={"User-Agent": "ProofPilot"}) as response:
            if response.status_code == HTTPStatus.UNAUTHORIZED:
                raise RepositoryNotFoundError(f"{platform}上找不到该仓库或资源，请确认地址公开可访问")
            if response.status_code != HTTPStatus.OK:
                raise PlatformUnavailableError(f"{platform}没有给出这个仓库（{response.status_code}）")
            content = bytearray()
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                if enough and enough(content):
                    break
                if len(content) > limit:
                    raise PlatformUnavailableError(f"{platform}上这个仓库太大，请选择更小的项目")
            return bytes(content)
    except httpx.HTTPError as exc:
        raise PlatformUnavailableError(f"{platform}连接失败或超时，请检查网络后重试") from exc


async def head(client: httpx.AsyncClient, platform: str, root: str) -> str:
    """默认分支最新一版的编号。"""
    listed = await _read(client, platform, f"{root}.git/info/refs?service=git-upload-pack", 65536, enough=_HEAD.search)
    if not (found := _HEAD.search(listed)):
        raise PlatformUnavailableError(f"{platform}上这个仓库还没有可读的版本")
    return found[1].decode()


def unpack(raw: bytes) -> Pack:
    """只认普通文件，链接和设备都跳过。解开后太大就停下，标明目录不全。"""
    tree, files, seen, kept, cut = [], {}, 0, 0, False
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r|gz") as pack:
        for entry in pack:
            path = entry.name.partition("/")[2]
            if not entry.isfile() or not path or ".." in path.split("/"):
                continue
            seen += entry.size
            if len(tree) >= ENTRIES_LIMIT or seen > UNPACKED_LIMIT:
                cut = True
                break
            item = {"path": path, "mode": "100644", "type": "blob", "size": entry.size, "sha": ""}
            if entry.size <= FILE_LIMIT and kept + entry.size <= KEPT_LIMIT:
                body = pack.extractfile(entry).read()
                kept += len(body)
                files[path] = body
                item["sha"] = hashlib.sha1(b"blob %d\0" % len(body) + body, usedforsecurity=False).hexdigest()
            tree.append(item)
    return Pack(tree, files, cut)


async def download(client: httpx.AsyncClient, platform: str, url: str) -> bytes:
    return await _read(client, platform, url, PACKED_LIMIT)
