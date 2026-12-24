"""PDF 适配：逐页提取文字并记录页码偏移，扫描件与加密件明确拒绝。"""

import io

from pypdf import PdfReader

from .errors import MaterialParseError
from .limits import MAX_PAGES, MAX_TEXT, PARSER_VERSION
from .links import repositories

_ADAPTER = "pdf"


def parse(name: str, content: bytes) -> dict:
    """按页提取可编辑文字；无字页降级跳过并留下警告，全无文字则拒绝。"""
    pages = _pages(content)
    parts, segments, warnings = [], [], []
    offset = 0
    for number, page in enumerate(pages, start=1):
        text = _page_text(page, number).strip()
        if not text:
            warnings.append(f"第 {number} 页没有可提取文字，已跳过")
            continue
        if parts:
            offset += 2
        segments.append({"kind": "page", "number": number, "start": offset, "end": offset + len(text)})
        parts.append(text)
        offset += len(text)
        if offset > MAX_TEXT:
            raise MaterialParseError("too_long", "材料文字过多，请按项目拆分上传", retryable=True)
    if not parts:
        raise MaterialParseError("pdf_no_text", "未读到可编辑文字。扫描件请先识别文字，或直接粘贴内容（当前未启用 OCR）", retryable=True)
    return {
        "name": name,
        "text": "\n\n".join(parts),
        "confirmed": False,
        "parser": {"adapter": _ADAPTER, "version": PARSER_VERSION, "engine": "pypdf"},
        "segments": segments,
        "warnings": warnings,
        "links": repositories(target for page in pages for target in _targets(page)),
    }


def _targets(page) -> list:
    """页面上的超链接。取不到只是少几个链接，不影响正文。"""
    found = []
    try:
        for item in page.get("/Annots") or []:
            action = item.get_object().get("/A")
            if action is not None and (target := action.get_object().get("/URI")):
                found.append(str(target))
    except MemoryError:
        raise
    except Exception:
        return found
    return found


def _pages(content: bytes) -> list:
    """读取页对象；加密、超过页数上限与损坏结构在这里收敛为可判定原因。"""
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise MaterialParseError("pdf_encrypted", "PDF 已加密，请解除密码保护后重试", retryable=False)
        pages = reader.pages
        if len(pages) > MAX_PAGES:
            raise MaterialParseError("pdf_page_limit", "请上传未加密且不超过 40 页的 PDF", retryable=True)
        pages = [pages[index] for index in range(len(pages))]
    except MaterialParseError:
        raise
    except MemoryError:
        raise
    except Exception as exc:
        raise MaterialParseError("pdf_corrupt", "PDF 文件损坏或格式不受支持", retryable=False, detail=repr(exc)) from None
    return pages


def _page_text(page, number: int) -> str:
    """单页提取失败时报出页码，避免把损坏页当成空页静默跳过。"""
    try:
        return page.extract_text() or ""
    except MemoryError:
        raise
    except Exception as exc:
        raise MaterialParseError("pdf_corrupt", f"第 {number} 页无法读取，请检查 PDF 是否完整", retryable=False, detail=repr(exc)) from None
