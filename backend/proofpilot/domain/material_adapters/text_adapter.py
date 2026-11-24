"""UTF-8 文本适配：严格解码并按空行段落保留字符偏移。"""

import re

from .errors import MaterialParseError
from .limits import MAX_SEGMENTS, MAX_TEXT, PARSER_VERSION

_ADAPTER = "text"
_SEPARATOR = re.compile(r"(?:\n[^\S\n]*){2,}")


def parse(name: str, content: bytes) -> dict:
    """解码文本并给出段落定位；二进制内容与坏编码都明确拒绝。"""
    if b"\x00" in content:
        raise MaterialParseError("text_binary", "文本包含二进制内容，请确认文件类型后重试", retryable=False)
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MaterialParseError(
            "text_encoding", "文本不是 UTF-8 编码，请另存为 UTF-8 后重试", retryable=True, detail=f"offset {exc.start}"
        ) from None
    # 统一换行后再分段，保证 text 与偏移基于同一个字符串（Windows 文本常见 CRLF）。
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise MaterialParseError("empty", "未读到可编辑文字。扫描件请先识别文字，或直接粘贴内容", retryable=True)
    if len(text) > MAX_TEXT:
        raise MaterialParseError("too_long", "材料文字过多，请按项目拆分上传", retryable=True)
    segments, warnings = _paragraph_segments(text)
    return {
        "name": name,
        "text": text,
        "confirmed": False,
        "parser": {"adapter": _ADAPTER, "version": PARSER_VERSION, "engine": "stdlib-utf8"},
        "segments": segments,
        "warnings": warnings,
    }


def _paragraph_segments(text: str) -> tuple[list[dict], list[str]]:
    """把空行分隔的段落换算成半开区间偏移，超出上限时降级为可定位的前缀。"""
    ranges = []
    start = 0
    for match in _SEPARATOR.finditer(text):
        ranges.append((start, match.start()))
        start = match.end()
    ranges.append((start, len(text)))
    segments = []
    for begin, end in ranges:
        while begin < end and text[begin].isspace():
            begin += 1
        while end > begin and text[end - 1].isspace():
            end -= 1
        if begin == end:
            continue
        segments.append({"kind": "paragraph", "number": len(segments) + 1, "start": begin, "end": end})
    if len(segments) <= MAX_SEGMENTS:
        return segments, []
    return segments[:MAX_SEGMENTS], [f"段落超过 {MAX_SEGMENTS} 个，仅保留前 {MAX_SEGMENTS} 段定位"]
