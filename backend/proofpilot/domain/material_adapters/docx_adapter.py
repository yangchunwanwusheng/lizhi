"""DOCX 适配：只读 word/document.xml，拒绝压缩炸弹、危险外链与不安全 XML。"""

import io
import re
import zipfile
from xml.etree import ElementTree

from .errors import MaterialParseError
from .limits import (
    MAX_ARCHIVE_ENTRIES,
    MAX_COMPRESSION_RATIO,
    MAX_DOCUMENT_XML_BYTES,
    MAX_RATIO_SAMPLE_BYTES,
    MAX_RELATIONSHIPS_BYTES,
    MAX_SEGMENTS,
    MAX_TEXT,
    MAX_UNCOMPRESSED_BYTES,
    PARSER_VERSION,
)
from .links import repositories

_ADAPTER = "docx"
_WORD_TAG = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_RELATIONSHIP_NAMESPACE = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HYPERLINK_WARNING = "文档包含外部超链接，已忽略链接目标"
_LINKED_MEDIA_WARNING = "文档包含链接的图片或媒体，已忽略其内容"
# 无害元数据：制作工具留下的模板指针，不含正文内容（WPS 与 Word 都会写）。
_INERT_EXTERNAL_TYPES = ("/attachedTemplate",)
# 内容类链接：文档里放的是“链接”而不是文件本身，解析时忽略其目标并明示用户。
_LINKED_CONTENT_TYPES = ("/image", "/thumbnail", "/video", "/audio", "/media")
_ROW_LABEL = r"(?:目标岗位|求职意向|岗位职责|个人职责|本人职责|项目名称|项目经历|目标公司|教育经历|技术栈|技能|项目成果|结果|个人贡献|团队职责|我的工作|主要职责|作品名称|项目)[:：]?"
_HIDDEN_TAGS = (f"{{{_WORD_TAG}}}del", f"{{{_WORD_TAG}}}moveFrom")
_MC_ALTERNATE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent"
_MC_CHOICE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Choice"
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def parse(name: str, content: bytes) -> dict:
    """提取正文段落；每个段落保留在文稿中的序号与字符偏移。"""
    if content.startswith(_OLE_MAGIC):
        raise MaterialParseError("docx_encrypted", "文件已加密或为旧版 .doc，请另存为未加密的 .docx", retryable=True)
    archive = _open(content)
    _validate_archive(archive)
    warnings, targets = _reject_external_content(archive)
    root = _document_root(archive)
    paragraphs, segments = _paragraphs(root)
    text = "\n\n".join(paragraphs)
    if not text:
        raise MaterialParseError("empty", "未读到可编辑文字。扫描件请先识别文字，或直接粘贴内容", retryable=True)
    if len(segments) > MAX_SEGMENTS:
        segments = segments[:MAX_SEGMENTS]
        warnings.append(f"段落超过 {MAX_SEGMENTS} 个，仅保留前 {MAX_SEGMENTS} 段定位")
    return {
        "name": name,
        "text": text,
        "confirmed": False,
        "parser": {"adapter": _ADAPTER, "version": PARSER_VERSION, "engine": "stdlib-zip+xml"},
        "segments": segments,
        "warnings": warnings,
        "links": repositories(targets),
    }


def _open(content: bytes) -> zipfile.ZipFile:
    """压缩包结构损坏统一报为损坏文件。"""
    try:
        return zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise MaterialParseError(
            "docx_corrupt", "DOCX 文件损坏或不是有效的 Word 文档", retryable=False, detail=repr(exc)
        ) from None


def _validate_archive(archive: zipfile.ZipFile) -> None:
    """拒绝解压后超量、条目过多或压缩比异常的包，避免解压炸弹。"""
    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise MaterialParseError("zip_bomb", "文档包含过多内部文件，请简化内容", retryable=True)
    total = sum(info.file_size for info in infos)
    if total > MAX_UNCOMPRESSED_BYTES:
        raise MaterialParseError("zip_bomb", "文档解压后过大，请简化内容", retryable=True)
    packed = sum(info.compress_size for info in infos)
    if total > MAX_RATIO_SAMPLE_BYTES and packed and total / packed > MAX_COMPRESSION_RATIO:
        raise MaterialParseError("zip_bomb", "文档压缩比异常，请简化内容后重试", retryable=True)
    for info in infos:
        if (
            info.file_size > MAX_RATIO_SAMPLE_BYTES
            and info.compress_size
            and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO
        ):
            raise MaterialParseError("zip_bomb", "文档压缩比异常，请简化内容后重试", retryable=True)


def _reject_external_content(archive: zipfile.ZipFile) -> tuple[list[str], list[str]]:
    """扫描包内所有关系部件，按引用的性质分档处理。

    超链接与链接的图片/媒体只降级提示；制作工具留下的模板指针（WPS/Word 都会写）
    是无害元数据，直接忽略；其余外部关系（替代内容合并 aFChunk、OLE 对象、
    外部数据等会在打开时拉取或合并外部内容）一律拒绝。
    """
    warnings: list[str] = []
    targets: list[str] = []
    for name in archive.namelist():
        if not name.endswith(".rels"):
            continue
        try:
            relationships = _read_part(archive, name, MAX_RELATIONSHIPS_BYTES)
        except KeyError:
            continue
        if _declares_entities(relationships):
            raise MaterialParseError("docx_unsafe_xml", "文档包含不支持的结构", retryable=False)
        root = _xml_root(relationships, "文档关系文件损坏")
        for node in root.findall(f"{_RELATIONSHIP_NAMESPACE}Relationship"):
            if node.get("TargetMode") != "External":
                continue
            relationship_type = node.get("Type", "")
            if relationship_type.endswith("/hyperlink"):
                target = node.get("Target", "")
                targets.append(target)
                # 邮箱和电话的字就在正文里，仓库地址会带出去，都没有漏读。
                if not (target.lower().startswith(("mailto:", "tel:")) or repositories([target])) and _HYPERLINK_WARNING not in warnings:
                    warnings.append(_HYPERLINK_WARNING)
                continue
            if relationship_type.endswith(_INERT_EXTERNAL_TYPES):
                continue
            if relationship_type.endswith(_LINKED_CONTENT_TYPES):
                if _LINKED_MEDIA_WARNING not in warnings:
                    warnings.append(_LINKED_MEDIA_WARNING)
                continue
            raise MaterialParseError("external_relationship", "文档包含外部引用，请移除后重试", retryable=True)
    return warnings, targets


def _document_root(archive: zipfile.ZipFile) -> ElementTree.Element:
    """读取有上限的正文部件；缺少正文或含外部实体声明都拒绝。"""
    try:
        document = _read_part(archive, "word/document.xml", MAX_DOCUMENT_XML_BYTES)
    except KeyError:
        raise MaterialParseError("docx_structure", "文件不是有效的 DOCX，缺少正文部件", retryable=False) from None
    if _declares_entities(document):
        raise MaterialParseError("docx_unsafe_xml", "文档包含不支持的结构", retryable=False)
    return _xml_root(document, "DOCX 正文结构损坏")


def _declares_entities(document: bytes) -> bool:
    """去掉 NUL 后再匹配：UTF-16/32 会把 ASCII 标记拆成隔字节形式，BOM 与前导空白都无影响。"""
    compact = document.replace(b"\x00", b"")
    return b"<!DOCTYPE" in compact or b"<!ENTITY" in compact


def _read_part(archive: zipfile.ZipFile, member: str, limit: int) -> bytes:
    """按上限读取单个部件；中央目录声明的尺寸不可信，以实际读到长度为准。"""
    try:
        with archive.open(member) as stream:
            data = stream.read(limit + 1)
    except KeyError:
        raise
    except MemoryError:
        raise
    except Exception as exc:
        raise MaterialParseError("docx_corrupt", "DOCX 内部部件损坏", retryable=False, detail=repr(exc)) from None
    if len(data) > limit:
        raise MaterialParseError("zip_bomb", "文档解压后过大，请简化内容", retryable=True)
    return data


def _xml_root(document: bytes, message: str) -> ElementTree.Element:
    """XML 解析失败统一报为结构损坏。"""
    try:
        return ElementTree.fromstring(document)
    except ElementTree.ParseError as exc:
        raise MaterialParseError("docx_corrupt", message, retryable=False, detail=repr(exc)) from None


def _paragraphs(root: ElementTree.Element) -> tuple[list[str], list[dict]]:
    """按文稿顺序拼接正文段落，记录每段在返回文本中的区间；标题样式单独标注。"""
    parts, segments = [], []
    offset = 0
    for paragraph in _iter_paragraphs(root):
        text = _paragraph_text(paragraph).strip()
        if not text:
            continue
        if parts:
            offset += 2
        segment = {"kind": "paragraph", "number": len(segments) + 1, "start": offset, "end": offset + len(text)}
        # 标题样式（Heading*/Title）单独标注，供上游按章节理解文档结构。
        style = paragraph.find(f"{{{_WORD_TAG}}}pPr/{{{_WORD_TAG}}}pStyle")
        if style is not None:
            value = style.get(f"{{{_WORD_TAG}}}val", "")
            if value.startswith("Heading") or value == "Title":
                segment["heading"] = True
        segments.append(segment)
        parts.append(text)
        offset += len(text)
        if offset > MAX_TEXT:
            raise MaterialParseError("too_long", "材料文字过多，请按项目拆分上传", retryable=True)
    return parts, segments


def _text_paragraph(text: str) -> ElementTree.Element:
    paragraph = ElementTree.Element(f"{{{_WORD_TAG}}}p")
    run = ElementTree.SubElement(paragraph, f"{{{_WORD_TAG}}}r")
    ElementTree.SubElement(run, f"{{{_WORD_TAG}}}t").text = text
    return paragraph


def _iter_paragraphs(node: ElementTree.Element):
    """按文稿顺序遍历可见段落：跳过删除/移动修订，文本框内段落也要单独产出一次。"""
    for child in _visible_children(node):
        if child.tag in _HIDDEN_TAGS:
            continue
        if child.tag == f"{{{_WORD_TAG}}}tr":
            cells = [cell for cell in _visible_children(child) if cell.tag == f"{{{_WORD_TAG}}}tc"]
            values = [[t for p in _iter_paragraphs(cell) if (t := _paragraph_text(p).strip())] for cell in cells]
            # 每格只有一段时整行一起读，列和行的对应关系就是分工依据。多段的版式表格仍逐段读。
            if len(values) >= 2 and all(len(value) <= 1 for value in values) and any(values):
                row = [value[0] if value else "" for value in values]
                if len(row) == 2 and row[1] and re.fullmatch(_ROW_LABEL, row[0]):
                    yield _text_paragraph(row[0].rstrip("：:") + "：" + row[1])
                else:
                    yield _text_paragraph("| " + " | ".join(cell.replace("|", "／") for cell in row) + " |")
                continue
            if len(values) == 2 and values[1] and re.fullmatch(_ROW_LABEL, "\n".join(values[0])):
                yield _text_paragraph("\n".join(values[0]).rstrip("：:") + "：" + "\n".join(values[1]))
                continue
        if child.tag == f"{{{_WORD_TAG}}}p":
            yield child
        yield from _iter_paragraphs(child)


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    """只取本段有效文字：跳过删除修订、域代码与嵌套段落，保留制表与换行。"""
    chunks: list[str] = []
    _collect_text(paragraph, chunks)
    return "".join(chunks)


def _collect_text(node: ElementTree.Element, chunks: list[str]) -> None:
    """递归收集可见文字；嵌套段落由外层查找单独处理，避免重复计入。"""
    for child in _visible_children(node):
        if child.tag in (
            f"{{{_WORD_TAG}}}p",
            f"{{{_WORD_TAG}}}del",
            f"{{{_WORD_TAG}}}moveFrom",
            f"{{{_WORD_TAG}}}instrText",
        ):
            continue
        if child.tag == f"{{{_WORD_TAG}}}t":
            chunks.append(child.text or "")
        elif child.tag == f"{{{_WORD_TAG}}}tab":
            chunks.append("\t")
        elif child.tag == f"{{{_WORD_TAG}}}br":
            chunks.append("\n")
        else:
            _collect_text(child, chunks)


def _visible_children(node: ElementTree.Element) -> list[ElementTree.Element]:
    """兼容内容只读取首个 Choice，无 Choice 时使用 Fallback，避免重复呈现同一正文。"""
    if node.tag != _MC_ALTERNATE:
        return list(node)
    choices = [child for child in node if child.tag == _MC_CHOICE]
    if choices:
        return choices[:1]
    return [child for child in node if child.tag == _MC_FALLBACK][:1]
