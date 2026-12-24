"""材料适配层：按扩展名选择适配器，并在受限子进程中执行解析。"""

import hashlib
from pathlib import Path

from . import docx_adapter, pdf_adapter, text_adapter
from .errors import MaterialParseError
from .limits import MAX_BYTES, MAX_BYTES_MB, MAX_SEGMENTS, MAX_TEXT, PARSER_VERSION
from .links import repositories
from .runner import parse_in_subprocess

_ADAPTERS = {
    ".txt": text_adapter,
    ".md": text_adapter,
    ".markdown": text_adapter,
    ".log": text_adapter,
    ".pdf": pdf_adapter,
    ".docx": docx_adapter,
}
_UNSUPPORTED_MESSAGE = "支持 PDF、DOCX、Markdown 和 UTF-8 文本"
_INCOMPLETE_MESSAGE = "材料解析结果不完整，请重试"


def parse_bytes(name: str, content: bytes) -> dict:
    """在受限子进程中解析材料；父进程只接受与输入一致且有界的解析结果。"""
    _validate_request(name, content)
    parsed = parse_in_subprocess(name, content)
    problem = _result_problem(parsed, content)
    if problem:
        raise MaterialParseError("parse_failed", _INCOMPLETE_MESSAGE, retryable=True, detail=problem)
    return parsed


def dispatch(name: str, content: bytes) -> dict:
    """子进程内按扩展名解析，并补齐哈希、大小与解析来源；确认状态始终为假。"""
    _validate_request(name, content)
    parsed = _ADAPTERS[Path(name).suffix.lower()].parse(name, content)
    return {
        "name": Path(name).name,
        "text": parsed["text"],
        "sha256": hashlib.sha256(content).hexdigest(),
        "confirmed": False,
        "size_bytes": len(content),
        "parser": parsed["parser"],
        "segments": parsed["segments"],
        "warnings": parsed["warnings"],
        "links": parsed.get("links", []),
    }


def _validate_request(name: str, content: bytes) -> None:
    """按大小与扩展名挡住明显不可解析的请求，避免为它启动子进程。"""
    if not content or len(content) > MAX_BYTES:
        raise MaterialParseError("size", f"请选择不超过 {MAX_BYTES_MB} MB 的非空文件", retryable=True)
    if Path(name).suffix.lower() not in _ADAPTERS:
        raise MaterialParseError("unsupported", _UNSUPPORTED_MESSAGE, retryable=False)


def _result_problem(parsed: dict, content: bytes) -> str:
    """校验跨进程结果的结构、边界与来源一致性；返回空串表示可以接受。"""
    if not isinstance(parsed, dict):
        return "结果不是对象"
    if not isinstance(parsed.get("name"), str):
        return "缺少材料名称"
    text = parsed.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        return "正文类型、长度或空正文无效"
    if parsed.get("confirmed") is not False:
        return "结果被标记为已确认"
    if parsed.get("size_bytes") != len(content):
        return "size_bytes 与上传不一致"
    if parsed.get("sha256") != hashlib.sha256(content).hexdigest():
        return "sha256 与上传不一致"
    parser = parsed.get("parser")
    if not isinstance(parser, dict) or parser.get("version") != PARSER_VERSION:
        return "解析器版本不一致"
    if not isinstance(parsed.get("warnings"), list):
        return "warnings 不是列表"
    if not isinstance(links := parsed.get("links"), list) or links != repositories(links):
        return "links 里有不该带出来的地址"
    segments = parsed.get("segments")
    if not isinstance(segments, list) or not segments or len(segments) > MAX_SEGMENTS:
        return "分段数量无效"
    for segment in segments:
        if not isinstance(segment, dict) or segment.get("kind") not in ("page", "paragraph"):
            return "分段类型无效"
        if type(segment.get("number")) is not int or segment["number"] < 1:
            return "分段序号无效"
        start, end = segment.get("start"), segment.get("end")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
            return "分段偏移越界"
        if not text[start:end].strip():
            return "分段内容为空"
    return ""
