"""脑内代码在哪里执行。默认是本机上受限的单独进程，不是隔离边界；docker模式每次开一个一次性容器，沿用判题容器的参数。"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import zlib
from uuid import uuid4

import httpx
from mindiff import NotAskable, use_executor

from proofpilot.domain.sandbox_runner import INSTANCE, JudgeUnavailable

SLOTS = 3
WAIT = 20
OUTPUT_LIMIT = 4_000_000
_slots: dict[asyncio.AbstractEventLoop, asyncio.Semaphore] = {}

# 任务经压缩后分段放进参数，绕开单参数长度上限。执行器与任务都不落到镜像或宿主机磁盘。
BOOT = (
    "import base64,json,subprocess,sys,zlib\n"
    "job=json.loads(zlib.decompress(base64.b64decode(''.join(sys.argv[2:]))))\n"
    "open('/tmp/runner.py','w',encoding='utf-8').write(job['runner'])\n"
    "try:\n"
    " done=subprocess.run([sys.executable,'-s','-P','-X','utf8','/tmp/runner.py'],input=job['task'].encode('utf-8'),"
    "stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=float(sys.argv[1]),env={'PYTHONIOENCODING':'utf-8','PYTHONHASHSEED':'0'})\n"
    "except subprocess.TimeoutExpired:\n sys.exit(124)\n"
    "sys.stdout.write(base64.b64encode(zlib.compress(done.stdout)).decode('ascii'))\n"
    "sys.exit(done.returncode)\n"
)


class Slot:
    """限制同时执行的数量。排队太久就如实告诉用户稍后再试，不让请求一直挂着。"""

    async def __aenter__(self):
        self.gate = _slots.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(SLOTS))
        try:
            await asyncio.wait_for(self.gate.acquire(), WAIT)
        except TimeoutError:
            raise JudgeUnavailable() from None

    async def __aexit__(self, *_):
        self.gate.release()


def configure() -> None:
    """按部署方式选择执行器，应用启动时调用一次。"""
    use_executor(run_in_container if os.environ.get("SANDBOX_MODE", "local").lower() == "docker" else None)


def _config(command: list[str]) -> dict:
    return {
        "Image": os.environ.get("CHALLENGE_IMAGE", "python:3.12-slim"), "Cmd": command, "User": "65534:65534", "WorkingDir": "/tmp",
        "NetworkDisabled": True, "Env": ["PYTHONIOENCODING=utf-8"],
        "Labels": {"proofpilot.challenge": "true", "proofpilot.instance": INSTANCE},
        "HostConfig": {
            "NetworkMode": "none", "ReadonlyRootfs": True, "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"], "PidsLimit": 48,
            "Memory": 268435456, "MemorySwap": 268435456, "NanoCpus": 1000000000, "Tmpfs": {"/tmp": "rw,noexec,nosuid,size=16777216"},
            "LogConfig": {"Type": "json-file", "Config": {"max-size": "8m", "max-file": "1"}},
        },
    }


def _frames(raw: bytes) -> bytes:
    """拆开Docker日志的多路复用帧。"""
    parts, offset = [], 0
    while offset + 8 <= len(raw):
        size = int.from_bytes(raw[offset + 4 : offset + 8], "big")
        parts.append(raw[offset + 8 : offset + 8 + size])
        offset += 8 + size
    return b"".join(parts)


async def run_in_container(runner: str, task: dict, timeout: float) -> dict:
    """在无网络、只读、非特权的一次性容器里执行探查器。"""
    if not os.path.exists("/var/run/docker.sock"):
        raise JudgeUnavailable()
    packed = json.dumps({"runner": runner, "task": json.dumps(task, ensure_ascii=False)}, ensure_ascii=False).encode("utf-8")
    text = base64.b64encode(zlib.compress(packed)).decode("ascii")
    command = ["python", "-I", "-c", BOOT, str(timeout), *(text[i : i + 16000] for i in range(0, len(text), 16000))]
    transport = httpx.AsyncHTTPTransport(uds="/var/run/docker.sock")
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=timeout + 8, trust_env=False) as docker:
            created = await docker.post("/containers/create", params={"name": "proofpilot-mind-" + uuid4().hex}, json=_config(command))
            created.raise_for_status()
            key = created.json()["Id"]
            try:
                (await docker.post(f"/containers/{key}/start")).raise_for_status()
                try:
                    waited = await docker.post(f"/containers/{key}/wait", params={"condition": "not-running"})
                    waited.raise_for_status()
                except httpx.TimeoutException:
                    raise NotAskable("too_slow") from None
                status = waited.json()["StatusCode"]
                if status == 124:
                    raise NotAskable("too_slow")
                logs = await docker.get(f"/containers/{key}/logs", params={"stdout": "1", "stderr": "0"})
                logs.raise_for_status()
            finally:
                await docker.delete(f"/containers/{key}", params={"force": "1", "v": "1"})
    except (OSError, httpx.HTTPError) as error:
        raise JudgeUnavailable() from error
    if status != 0:
        raise NotAskable("crashed")
    try:
        unpack = zlib.decompressobj()
        body = unpack.decompress(base64.b64decode(_frames(logs.content), validate=True), OUTPUT_LIMIT)
        if unpack.unconsumed_tail:
            raise NotAskable("crashed")
        return json.loads(body)
    except (ValueError, zlib.error):
        raise NotAskable("crashed") from None
