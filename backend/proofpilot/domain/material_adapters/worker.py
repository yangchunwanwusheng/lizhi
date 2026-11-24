"""受限解析进程入口：从 stdin 读请求，把结果或结构化失败写到 stdout。"""

import base64
import json
import sys

from . import dispatch
from .errors import MaterialParseError
from .limits import MAX_CPU_SECONDS, MAX_MEMORY_BYTES, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES

_GENERIC_MESSAGE = "材料解析失败，请确认文件未损坏后重试"
_FILE_SIZE_LIMIT = 4 * 1024 * 1024
_MAX_DETAIL = 500


def main() -> int:
    """执行一次解析并返回退出码；0 表示成功，2 表示已结构化的拒绝。"""
    try:
        apply_process_limits()
    except OSError as exc:
        return _fail(
            MaterialParseError("sandbox_unavailable", "解析进程无法应用资源上限，已拒绝本次解析", retryable=False, detail=repr(exc))
        )
    try:
        name, content = _read_request()
        result = dispatch(name, content)
    except MaterialParseError as exc:
        return _fail(exc)
    except MemoryError:
        return _fail(MaterialParseError("memory", "材料解析超出内存上限，请拆分成更小的文件后重试", retryable=True))
    except RecursionError:
        return _fail(MaterialParseError("too_complex", "材料结构过于复杂，请简化后重试", retryable=False))
    except Exception as exc:  # 解析库的意外错误不外泄堆栈，父进程仍收到可判定原因
        detail = f"{type(exc).__name__}: {exc}"[-_MAX_DETAIL:]
        return _fail(MaterialParseError("parse_failed", _GENERIC_MESSAGE, retryable=True, detail=detail))
    output = json.dumps({"result": result}, ensure_ascii=False).encode("utf-8")
    if len(output) > MAX_RESPONSE_BYTES:
        return _fail(MaterialParseError("too_long", "材料文字过多，请按项目拆分上传", retryable=True))
    sys.stdout.buffer.write(output)
    return 0


def apply_process_limits() -> None:
    """设定 CPU、地址空间与写文件上限；开发机缺少 resource 模块时保持原状。"""
    try:
        import resource
    except ImportError:
        return
    for kind, value in (
        (resource.RLIMIT_CPU, MAX_CPU_SECONDS),
        (resource.RLIMIT_AS, MAX_MEMORY_BYTES),
        (resource.RLIMIT_FSIZE, _FILE_SIZE_LIMIT),
    ):
        _lower_limit(resource, kind, value)


def _lower_limit(resource, kind: int, value: int) -> None:
    """软上限同时不超过当前软上限与硬上限，容器已有更小限制时保持收紧。"""
    soft, hard = resource.getrlimit(kind)
    target = value if soft == resource.RLIM_INFINITY else min(value, soft)
    if hard != resource.RLIM_INFINITY:
        target = min(target, hard)
    resource.setrlimit(kind, (target, hard))


def _read_request() -> tuple[str, bytes]:
    """按上限读取父进程请求，拒绝超量或结构错误的输入。"""
    raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    if not raw or len(raw) > MAX_REQUEST_BYTES:
        raise MaterialParseError("parse_failed", "解析请求为空或过大", retryable=True)
    request = json.loads(raw)
    name, encoded = request["name"], request["content"]
    if not isinstance(name, str) or not isinstance(encoded, str):
        raise MaterialParseError("parse_failed", "解析请求结构无效", retryable=True)
    return name, base64.b64decode(encoded, validate=True)


def _fail(error: MaterialParseError) -> int:
    """把失败写成 stdout JSON 并返回 2，父进程据此重建异常。"""
    sys.stdout.buffer.write(json.dumps({"error": error.as_dict()}, ensure_ascii=False).encode("utf-8"))
    return 2


if __name__ == "__main__":
    sys.exit(main())
