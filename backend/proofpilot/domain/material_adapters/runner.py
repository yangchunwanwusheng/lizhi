"""在独立进程中执行解析，父进程只接受有界 JSON 与结构化失败。"""

import base64
import json
import os
import subprocess
import sys
import tempfile

from .errors import MaterialParseError
from .limits import MAX_RESPONSE_BYTES, PARSE_TIMEOUT_SECONDS, WORKER_MODULE

_GENERIC_MESSAGE = "材料解析失败，请确认文件未损坏后重试"
_INHERITED_KEYS = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG")
_RESOURCE_SIGNALS = (9, 24, 25)  # SIGKILL、SIGXCPU、SIGXFSZ（Linux 数值）；其他信号按解析库崩溃处理


def parse_in_subprocess(name: str, content: bytes, *, timeout_seconds: float = PARSE_TIMEOUT_SECONDS) -> dict:
    """启动受限解析进程；超时、崩溃与不可解析输出都转成结构化拒绝。"""
    request = json.dumps({"name": name, "content": base64.b64encode(content).decode("ascii")}).encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="proofpilot-material-") as workdir:
        try:
            completed = subprocess.run(
                [sys.executable, "-m", WORKER_MODULE],
                input=request,
                capture_output=True,
                cwd=workdir,
                env=_child_environment(),
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise MaterialParseError("timeout", "材料解析超时，请拆分成更小的文件后重试", retryable=True) from None
    payload = _decode_payload(completed.stdout)
    if completed.returncode == 2:
        if payload and isinstance(payload.get("error"), dict):
            raise MaterialParseError.from_dict(payload["error"])
        raise MaterialParseError("parse_failed", _GENERIC_MESSAGE, retryable=True, detail=_detail(completed.stderr))
    if completed.returncode != 0:
        raise _failure(completed)
    if not payload or "result" not in payload:
        raise MaterialParseError("parse_failed", _GENERIC_MESSAGE, retryable=True, detail=_detail(completed.stderr))
    return payload["result"]


def _failure(completed: subprocess.CompletedProcess) -> MaterialParseError:
    """把被信号终止的进程映射为资源上限或通用解析失败；其他信号多为解析库崩溃。"""
    if completed.returncode < 0:
        signal_number = -completed.returncode
        if signal_number in _RESOURCE_SIGNALS:
            return MaterialParseError(
                "resource_limit",
                "材料解析超过 CPU 或内存上限，请简化后重试",
                retryable=True,
                detail=f"signal {signal_number}",
            )
        return MaterialParseError("parse_failed", _GENERIC_MESSAGE, retryable=True, detail=f"signal {signal_number}")
    return MaterialParseError("parse_failed", _GENERIC_MESSAGE, retryable=True, detail=_detail(completed.stderr))


def _decode_payload(stdout: bytes) -> dict | None:
    """stdout 只接受有界 JSON；其他输出按解析失败处理。"""
    if not stdout or len(stdout) > MAX_RESPONSE_BYTES:
        return None
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _detail(stderr: bytes) -> str:
    """只保留诊断尾部，避免把解析库整段输出带进记录。"""
    return stderr.decode("utf-8", "replace").strip()[-500:]


def _child_environment() -> dict[str, str]:
    """只保留子进程启动与导入所需变量，不把调用方的凭据继承进去。"""
    environment = {key: value for key in _INHERITED_KEYS if (value := os.environ.get(key))}
    environment["PYTHONPATH"] = os.pathsep.join(os.path.abspath(path) for path in sys.path if path)
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment
