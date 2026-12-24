"""材料适配在真实子进程边界上的解析结果与拒绝原因。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import subprocess
import sys
import zipfile

import pytest
from pypdf import PdfWriter

import proofpilot.domain.material_adapters as material_adapters
import proofpilot.domain.material_adapters.docx_adapter as docx_adapter
import proofpilot.domain.material_adapters.pdf_adapter as pdf_adapter
import proofpilot.domain.material_adapters.runner as runner
import proofpilot.domain.material_adapters.text_adapter as text_adapter
import proofpilot.domain.material_adapters.worker as worker
from proofpilot.domain.material_adapters import MaterialParseError
from proofpilot.domain.material_adapters.limits import (
    MAX_BYTES,
    MAX_CPU_SECONDS,
    MAX_MEMORY_BYTES,
    MAX_RELATIONSHIPS_BYTES,
    MAX_SEGMENTS,
)
from proofpilot.domain.material_adapters.runner import _failure, parse_in_subprocess
from proofpilot.domain.materials import extract_claims, parse_material

pytestmark = pytest.mark.integration

TEXT = "负责数据平台建设，支撑日活百万查询。\n\n主导核算链路迁移，缩短月结两天。"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _assert_rejected(call, *, code: str) -> MaterialParseError:
    """断言拒绝原因可被调用方判定，且异常仍是 ValueError 兼容的旧契约。"""
    with pytest.raises(MaterialParseError) as caught:
        call()
    assert caught.value.code == code
    assert isinstance(caught.value, ValueError)
    return caught.value


def _docx(
    *paragraphs: str,
    parts: dict[str, bytes] | None = None,
    prologue: str = "",
    raw_document: bytes | None = None,
) -> bytes:
    """用工整的 zip 结构拼出最小 DOCX，不引入文档生成依赖。"""
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    document = f'<?xml version="1.0" encoding="UTF-8"?>{prologue}<w:document xmlns:w="{WORD_NS}"><w:body>{body}</w:body></w:document>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        archive.writestr("word/document.xml", raw_document if raw_document is not None else document)
        for name, content in (parts or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _pdf(pages: list[str]) -> bytes:
    """手写最小 PDF 交叉引用表，按页写入一段文本内容流。"""
    font_number = 3 + 2 * len(pages)
    kids = " ".join(f"{3 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
    ]
    for index, text in enumerate(pages):
        contents = 4 + 2 * index
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {contents} 0 R "
                f"/Resources << /Font << /F1 {font_number} 0 R >> >> >>"
            ).encode()
        )
        stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    document = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(document)
    document += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    document += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    document += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    return bytes(document)


def test_text_material_keeps_original_text_and_exact_segment_offsets():
    parsed = parse_material("简历.txt", TEXT.encode("utf-8"))
    first, second = TEXT.split("\n\n")

    assert parsed["text"] == TEXT
    assert parsed["confirmed"] is False
    assert parsed["sha256"] == hashlib.sha256(TEXT.encode("utf-8")).hexdigest()
    assert parsed["size_bytes"] == len(TEXT.encode("utf-8"))
    assert parsed["parser"]["version"]
    assert parsed["segments"] == [
        {"kind": "paragraph", "number": 1, "start": 0, "end": len(first)},
        {"kind": "paragraph", "number": 2, "start": len(first) + 2, "end": len(TEXT)},
    ]
    assert parsed["text"][: len(first)] == first
    assert parsed["text"][len(first) + 2 :] == second
    assert parsed["warnings"] == []


def test_crlf_text_is_normalized_before_offsets_are_recorded():
    content = "第一段正文。\r\n\r\n第二段正文。\r\n\r\n第三段正文。"

    parsed = parse_material("经历.txt", content.encode("utf-8"))

    normalized = "第一段正文。\n\n第二段正文。\n\n第三段正文。"
    parts = normalized.split("\n\n")
    expected, offset = [], 0
    for number, part in enumerate(parts, start=1):
        expected.append({"kind": "paragraph", "number": number, "start": offset, "end": offset + len(part)})
        offset += len(part) + 2
    assert parsed["text"] == normalized
    assert parsed["segments"] == expected


def test_text_with_spaced_blank_lines_keeps_exact_paragraph_slices():
    parsed = parse_material("经历.txt", "第一段\n \n \n第二段".encode())

    slices = [parsed["text"][segment["start"] : segment["end"]] for segment in parsed["segments"]]
    assert slices == ["第一段", "第二段"]
    assert [segment["number"] for segment in parsed["segments"]] == [1, 2]


def test_text_with_multiple_spaced_blank_lines_does_not_skip_numbers():
    parsed = parse_material("经历.txt", "第一段\n \n \n \n第二段".encode())

    assert [segment["number"] for segment in parsed["segments"]] == [1, 2]


@pytest.mark.parametrize("blank", ["\u00a0", "\u3000"])
def test_text_with_wide_blank_lines_still_splits_paragraphs(blank):
    parsed = parse_material("经历.txt", f"第一段\n{blank}\n第二段".encode())

    slices = [parsed["text"][segment["start"] : segment["end"]] for segment in parsed["segments"]]
    assert slices == ["第一段", "第二段"]


def test_text_material_accepts_utf8_bom_and_markdown_suffix():
    parsed = parse_material("经历.md", "\ufeff".encode("utf-8") + TEXT.encode("utf-8"))

    assert parsed["text"] == TEXT


@pytest.mark.parametrize("name", ["经历.markdown", "经历.log"])
def test_text_material_accepts_every_supported_text_suffix(name):
    parsed = parse_material(name, TEXT.encode())

    assert parsed["text"] == TEXT


def test_unsupported_suffix_is_rejected_before_parsing():
    _assert_rejected(lambda: parse_material("resume.exe", b"MZ\x00data"), code="unsupported")


def test_oversized_material_is_rejected_with_size_code():
    error = _assert_rejected(lambda: parse_material("resume.txt", b"a" * (MAX_BYTES + 1)), code="size")

    assert error.retryable is True


def test_material_at_size_limit_passes_size_check_before_text_limit():
    """整 5MB 能通过大小预检，随后由正文长度上限拒绝，证明边界是 > 5MB 而不是 >= 5MB。"""

    _assert_rejected(lambda: parse_material("resume.txt", b"a" * MAX_BYTES), code="too_long")


def test_binary_text_is_rejected_without_decoding():
    _assert_rejected(lambda: parse_material("resume.txt", b"text\x00tail"), code="text_binary")


def test_non_utf8_text_reports_encoding_failure():
    error = _assert_rejected(lambda: parse_material("resume.txt", "中文".encode("gbk")), code="text_encoding")

    assert error.retryable is True


def test_whitespace_only_text_is_rejected_as_empty():
    _assert_rejected(lambda: parse_material("resume.txt", b"   \n\n\t"), code="empty")


def test_overlong_text_is_rejected_before_segments_are_returned():
    _assert_rejected(lambda: parse_material("resume.txt", ("材" * 60001).encode("utf-8")), code="too_long")


def test_text_at_character_limit_is_accepted():
    parsed = parse_material("resume.txt", ("材" * 60000).encode("utf-8"))

    assert len(parsed["text"]) == 60000


def test_many_paragraphs_keep_first_segments_and_warn_about_truncation():
    content = "\n\n".join(f"第{index}段" for index in range(MAX_SEGMENTS + 1))

    parsed = parse_material("经历.txt", content.encode("utf-8"))

    assert len(parsed["segments"]) == MAX_SEGMENTS
    assert parsed["segments"][0]["start"] == 0
    assert parsed["warnings"]


def test_docx_paragraphs_keep_offsets_in_document_order():
    parsed = parse_material("简历.docx", _docx("负责数据平台建设。", "主导核算链路迁移。"))

    assert parsed["text"] == "负责数据平台建设。\n\n主导核算链路迁移。"
    assert parsed["segments"] == [
        {"kind": "paragraph", "number": 1, "start": 0, "end": 9},
        {"kind": "paragraph", "number": 2, "start": 11, "end": 20},
    ]
    assert parsed["parser"]["engine"] == "stdlib-zip+xml"


def test_docx_only_collects_visible_text_and_keeps_tab_and_break():
    body = (
        "<w:p><w:r><w:t>第一段</w:t></w:r><w:r><w:tab/><w:t>后</w:t></w:r></w:p>"
        '<w:p><w:del w:id="1"><w:r><w:delText>删除</w:delText></w:r></w:del>'
        '<w:moveFrom w:id="2"><w:r><w:t>旧位置</w:t></w:r></w:moveFrom>'
        "<w:r><w:instrText>PAGE</w:instrText></w:r><w:r><w:t>保留</w:t></w:r></w:p>"
    )
    document = (
        f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{WORD_NS}"><w:body>{body}</w:body></w:document>'
    )

    parsed = parse_material("简历.docx", _docx(raw_document=document.encode("utf-8")))

    assert parsed["text"] == "第一段\t后\n\n保留"


def test_docx_with_ole_container_is_rejected_as_encrypted():
    content = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512

    error = _assert_rejected(lambda: parse_material("简历.docx", content), code="docx_encrypted")

    assert error.retryable is True


def test_corrupt_docx_is_rejected_without_leaking_parser_error():
    _assert_rejected(lambda: parse_material("简历.docx", b"PK\x03\x04 broken archive"), code="docx_corrupt")


def test_docx_without_document_part_is_rejected_as_structure_error():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")

    _assert_rejected(lambda: parse_material("简历.docx", buffer.getvalue()), code="docx_structure")


def test_docx_zip_bomb_is_rejected_before_unpacking_body():
    content = _docx("负责数据平台建设。", parts={"word/media/bomb.bin": b"\x00" * (21 * 1024 * 1024)})

    error = _assert_rejected(lambda: parse_material("简历.docx", content), code="zip_bomb")

    assert error.retryable is True


def test_docx_high_compression_ratio_is_rejected():
    content = _docx("负责数据平台建设。", parts={"word/media/flat.bin": b"\x00" * (2 * 1024 * 1024)})

    _assert_rejected(lambda: parse_material("简历.docx", content), code="zip_bomb")


def test_docx_with_too_many_entries_is_rejected():
    parts = {f"word/media/part-{index}.bin": b"" for index in range(2001)}

    _assert_rejected(lambda: parse_material("简历.docx", _docx("负责数据平台建设。", parts=parts)), code="zip_bomb")


def test_docx_with_oversized_document_part_is_rejected():
    content = _docx("a" * (11 * 1024 * 1024), parts={"word/media/pad.bin": os.urandom(4 * 1024 * 1024)})

    _assert_rejected(lambda: parse_material("简历.docx", content), code="zip_bomb")


def test_docx_external_image_link_is_kept_with_warning():
    """链接的图片（不是嵌入）在真实简历里常见：忽略其目标并明示，正文照常解析。"""
    relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
        'Target="https://example.com/pixel.png" TargetMode="External"/>'
        "</Relationships>"
    )

    content = _docx("负责数据平台建设。", parts={"word/_rels/document.xml.rels": relationships.encode()})

    parsed = parse_material("简历.docx", content)

    assert parsed["text"] == "负责数据平台建设。"
    assert parsed["warnings"] == ["文档包含链接的图片或媒体，已忽略其内容"]


@pytest.mark.parametrize("relationship_type", ["aFChunk", "afChunk"])
def test_docx_external_alternative_format_chunk_is_rejected(relationship_type):
    """Word 实际使用 aFChunk/afChunk 作为替代内容关系类型，而非元素名 altChunk。"""
    relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId7" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{relationship_type}" '
        'Target="https://example.com/block.html" TargetMode="External"/>'
        "</Relationships>"
    )

    content = _docx("负责数据平台建设。", parts={"word/_rels/document.xml.rels": relationships.encode()})

    _assert_rejected(lambda: parse_material("简历.docx", content), code="external_relationship")


@pytest.mark.parametrize(("target", "links", "warned"), [
    ("https://portfolio.example.com/me", [], True),
    ("https://github.com/someone/retry-kit/blob/main/README.md", ["https://github.com/someone/retry-kit"], False),
    ("https://user:secret@github.com/someone/retry-kit", [], True),
    ("mailto:candidate@example.com", [], False),
])
def test_docx_hyperlinks_only_bring_out_repository_roots(target, links, warned):
    """超链接的目标只留仓库地址，解析时不抓取。邮箱的字就在正文里，不提示漏读；别的链接照旧提示。"""
    relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        f'Target="{target}" TargetMode="External"/>'
        "</Relationships>"
    )

    content = _docx("负责数据平台建设。", parts={"word/_rels/document.xml.rels": relationships.encode()})

    parsed = parse_material("简历.docx", content)

    assert parsed["text"] == "负责数据平台建设。"
    assert parsed["links"] == links
    assert parsed["warnings"] == (["文档包含外部超链接，已忽略链接目标"] if warned else [])


def test_pdf_hyperlinks_only_bring_out_repository_roots():
    """简历常把仓库做成“GitHub”几个字的超链接，正文里看不到地址。"""
    from pypdf import PdfReader, PdfWriter
    from pypdf.annotations import Link

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(_pdf(["GitHub", "Home"]))))
    for page, url in ((0, "https://github.com/someone/retry-kit.git"), (0, "https://example.com/me"), (1, "https://gitee.com/a/b?from=cv")):
        writer.add_annotation(page, Link(rect=(70, 700, 200, 740), url=url))
    buffer = io.BytesIO()
    writer.write(buffer)

    parsed = parse_material("简历.pdf", buffer.getvalue())

    assert parsed["links"] == ["https://github.com/someone/retry-kit.git", "https://gitee.com/a/b"]
    assert parse_material("简历.pdf", _pdf(["GitHub"]))["links"] == []


def test_docx_external_template_pointer_is_ignored_silently():
    """WPS/Word 会在 settings 里留下制作时的模板指针（如金山模板目录）：无害元数据，直接忽略。"""
    relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate" '
        'Target="file:///C:\\Fixtures\\Office\\templates\\sample.dotx" TargetMode="External"/>'
        "</Relationships>"
    )

    content = _docx("负责数据平台建设。", parts={"word/_rels/settings.xml.rels": relationships.encode()})

    parsed = parse_material("简历.docx", content)

    assert parsed["text"] == "负责数据平台建设。"
    assert parsed["warnings"] == []


def test_docx_external_ole_object_is_rejected():
    """OLE 对象可能在打开时执行或拉取外部内容，是真正要拦的引用。"""
    relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId8" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject" '
        'Target="file:///C:\\Windows\\System32\\calc.exe" TargetMode="External"/>'
        "</Relationships>"
    )

    content = _docx("负责数据平台建设。", parts={"word/_rels/document.xml.rels": relationships.encode()})

    _assert_rejected(lambda: parse_material("简历.docx", content), code="external_relationship")


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
def test_docx_utf16_with_leading_space_cannot_bypass_entity_check(encoding):
    """无 BOM 的 UTF-16 只要前面有空格，旧实现按首字节判断会退化成 UTF-8 解码而漏判。"""
    document = (
        ' <!DOCTYPE x [<!ENTITY leak "EXPANDED">]>'
        f'<w:document xmlns:w="{WORD_NS}"><w:body><w:p><w:r><w:t>&leak;</w:t></w:r></w:p></w:body></w:document>'
    )

    content = _docx(raw_document=document.encode(encoding))

    _assert_rejected(lambda: parse_material("简历.docx", content), code="docx_unsafe_xml")


def test_docx_heading_style_paragraphs_are_marked():
    """带标题样式的段落单独标注 heading，供下游按章节理解文档结构。"""
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>项目经历</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>设计并实现了多智能体调度模块。</w:t></w:r></w:p>'
        "</w:body></w:document>"
    )

    content = _docx(raw_document=document.encode("utf-8"))

    parsed = parse_material("简历.docx", content)

    assert parsed["text"] == "项目经历\n\n设计并实现了多智能体调度模块。"
    assert parsed["segments"][0]["heading"] is True
    assert "heading" not in parsed["segments"][1]


def test_docx_compression_ratio_cannot_be_diluted_by_padding():
    document = (
        '<?xml version="1.0"?>'
        f'<w:document xmlns:w="{WORD_NS}"><w:body><w:p><w:r><w:t>'
        + "A" * 50000
        + "</w:t></w:r><!-- "
        + "0" * (9 * 1024 * 1024)
        + " --></w:p></w:body></w:document>"
    ).encode()

    content = _docx(raw_document=document, parts={"word/media/pad.bin": os.urandom(100 * 1024)})

    _assert_rejected(lambda: parse_material("简历.docx", content), code="zip_bomb")


def test_docx_revision_wrapped_paragraph_is_excluded():
    document = (
        '<?xml version="1.0"?>'
        f'<w:document xmlns:w="{WORD_NS}"><w:body>'
        '<w:del w:id="1"><w:p><w:r><w:t>已删除整段</w:t></w:r></w:p></w:del>'
        '<w:moveFrom w:id="2"><w:p><w:r><w:t>已移走整段</w:t></w:r></w:p></w:moveFrom>'
        "<w:p><w:r><w:t>保留段落</w:t></w:r></w:p></w:body></w:document>"
    ).encode()

    parsed = parse_material("简历.docx", _docx(raw_document=document))

    assert parsed["text"] == "保留段落"
    assert parsed["segments"] == [{"kind": "paragraph", "number": 1, "start": 0, "end": 4}]


def test_docx_textbox_paragraph_is_kept_in_document_order():
    """文本框段落藏在 w:p 子树里，必须单独产出，且不能与所在段落重复。"""
    document = (
        '<?xml version="1.0"?>'
        f'<w:document xmlns:w="{WORD_NS}" xmlns:v="urn:schemas-microsoft-com:vml"><w:body>'
        "<w:p><w:r><w:t>正文段落</w:t></w:r></w:p>"
        "<w:p><w:r><w:pict><v:shape><v:textbox><w:txbxContent>"
        "<w:p><w:r><w:t>文本框段落</w:t></w:r></w:p>"
        "</w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>"
        "</w:body></w:document>"
    ).encode()

    parsed = parse_material("简历.docx", _docx(raw_document=document))

    assert parsed["text"] == "正文段落\n\n文本框段落"
    assert [(segment["number"], segment["start"], segment["end"]) for segment in parsed["segments"]] == [
        (1, 0, 4),
        (2, 6, 11),
    ]


def test_docx_with_only_textbox_paragraphs_is_not_reported_empty():
    document = (
        '<?xml version="1.0"?>'
        f'<w:document xmlns:w="{WORD_NS}" xmlns:v="urn:schemas-microsoft-com:vml"><w:body>'
        "<w:p><w:r><w:pict><v:shape><v:textbox><w:txbxContent>"
        "<w:p><w:r><w:t>张三 Python 后端工程师</w:t></w:r></w:p>"
        "</w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>"
        "</w:body></w:document>"
    ).encode()

    parsed = parse_material("简历.docx", _docx(raw_document=document))

    assert parsed["text"] == "张三 Python 后端工程师"
    assert parsed["segments"] == [{"kind": "paragraph", "number": 1, "start": 0, "end": 15}]


def test_docx_alternate_content_prefers_choice_over_fallback():
    mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"
    document = (
        '<?xml version="1.0"?>'
        f'<w:document xmlns:w="{WORD_NS}" xmlns:mc="{mc}" xmlns:v="urn:schemas-microsoft-com:vml"><w:body>'
        "<w:p><w:r><mc:AlternateContent>"
        f'<mc:Choice Requires="wps"><w:p><w:r><w:t>Choice 文字</w:t></w:r></w:p></mc:Choice>'
        "<mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>"
        "<w:p><w:r><w:t>Fallback 文字</w:t></w:r></w:p>"
        "</w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r></w:p></w:body></w:document>"
    ).encode()

    parsed = parse_material("简历.docx", _docx(raw_document=document))

    assert parsed["text"] == "Choice 文字"


@pytest.mark.parametrize("branch_level", ["run", "paragraph"])
def test_docx_alternate_content_selects_one_branch_at_every_text_level(branch_level):
    """同一内容的兼容分支只能提取一次，正文 run 与文本框段落遵循同一规则。"""
    mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"

    def branch(text):
        run = f"<w:r><w:t>{text}</w:t></w:r>"
        return run if branch_level == "run" else f"<w:p>{run}</w:p>"

    alternate = (
        '<mc:AlternateContent><mc:Choice Requires="w14">'
        f'{branch("首选正文")}</mc:Choice><mc:Choice Requires="wps">'
        f"{branch('第二种呈现')}</mc:Choice><mc:Fallback>{branch('兼容呈现')}</mc:Fallback></mc:AlternateContent>"
    )
    body = f"<w:p>{alternate}</w:p>" if branch_level == "run" else alternate
    document = (
        f'<w:document xmlns:w="{WORD_NS}" xmlns:mc="{mc}" '
        'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode()

    parsed = parse_material("简历.docx", _docx(raw_document=document))

    assert parsed["text"] == "首选正文"
    assert parsed["segments"] == [{"kind": "paragraph", "number": 1, "start": 0, "end": 4}]


def test_docx_relationship_part_with_entity_declaration_is_rejected():
    relationships = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE Relationships [<!ENTITY target "https://example.com/x">]>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
        'Target="&target;" TargetMode="External"/>'
        "</Relationships>"
    )

    content = _docx("负责数据平台建设。", parts={"word/_rels/document.xml.rels": relationships.encode()})

    _assert_rejected(lambda: parse_material("简历.docx", content), code="docx_unsafe_xml")


def test_docx_oversized_relationship_part_is_rejected():
    content = _docx("负责数据平台建设。", parts={"word/_rels/document.xml.rels": b" " * (MAX_RELATIONSHIPS_BYTES + 1)})

    _assert_rejected(lambda: parse_material("简历.docx", content), code="zip_bomb")


def test_docx_with_entity_declaration_is_rejected_as_unsafe_xml():
    content = _docx(
        "负责数据平台建设。",
        prologue='<!DOCTYPE x [<!ENTITY leak SYSTEM "file:///etc/passwd">]>',
    )

    _assert_rejected(lambda: parse_material("简历.docx", content), code="docx_unsafe_xml")


def test_docx_utf16_entity_declaration_cannot_bypass_the_xml_check():
    """UTF-16 会把 ASCII 字节拆开，按原始字节匹配会漏判，必须解码后再查声明。"""
    document = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE x [<!ENTITY leak "EXPANDED">]>'
        f'<w:document xmlns:w="{WORD_NS}"><w:body><w:p><w:r><w:t>&leak;</w:t></w:r></w:p></w:body></w:document>'
    )

    content = _docx(raw_document=document.encode("utf-16"))

    _assert_rejected(lambda: parse_material("简历.docx", content), code="docx_unsafe_xml")


def test_pdf_pages_keep_page_numbers_and_exact_offsets():
    pages = ["Python backend engineer", "Led ledger migration"]
    parsed = parse_material("简历.pdf", _pdf(pages))

    assert parsed["text"] == "\n\n".join(pages)
    assert parsed["segments"] == [
        {"kind": "page", "number": 1, "start": 0, "end": len(pages[0])},
        {"kind": "page", "number": 2, "start": len(pages[0]) + 2, "end": len("\n\n".join(pages))},
    ]
    assert parsed["text"][: len(pages[0])] == pages[0]
    assert parsed["text"][len(pages[0]) + 2 :] == pages[1]


def test_pdf_skips_pages_without_text_and_keeps_original_page_numbers():
    parsed = parse_material("简历.pdf", _pdf(["", "second page"]))

    assert parsed["text"] == "second page"
    assert parsed["segments"] == [{"kind": "page", "number": 2, "start": 0, "end": len("second page")}]
    assert parsed["warnings"] == ["第 1 页没有可提取文字，已跳过"]


def test_pdf_without_text_reports_missing_ocr_instead_of_confirming():
    error = _assert_rejected(lambda: parse_material("简历.pdf", _pdf([""])), code="pdf_no_text")

    assert "OCR" in error.message


def test_encrypted_pdf_is_rejected():
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret")
    buffer = io.BytesIO()
    writer.write(buffer)

    error = _assert_rejected(lambda: parse_material("简历.pdf", buffer.getvalue()), code="pdf_encrypted")

    assert error.retryable is False


def test_pdf_over_page_limit_is_rejected():
    _assert_rejected(lambda: parse_material("简历.pdf", _pdf([""] * 41)), code="pdf_page_limit")


def test_corrupt_pdf_is_rejected():
    _assert_rejected(lambda: parse_material("简历.pdf", b"not a pdf at all"), code="pdf_corrupt")


def test_parse_timeout_is_reported_as_retryable_failure():
    error = _assert_rejected(
        lambda: parse_in_subprocess("简历.txt", TEXT.encode(), timeout_seconds=0.001), code="timeout"
    )

    assert error.retryable is True


def test_missing_worker_module_is_reported_as_parse_failed(monkeypatch):
    monkeypatch.setattr(runner, "WORKER_MODULE", "proofpilot.domain.material_adapters.missing_worker")

    error = _assert_rejected(lambda: parse_in_subprocess("简历.txt", TEXT.encode()), code="parse_failed")

    assert error.retryable is True


def test_signal_termination_is_reported_as_resource_limit():
    completed = subprocess.CompletedProcess(args=[], returncode=-9, stdout=b"", stderr=b"")

    error = _failure(completed)

    assert error.code == "resource_limit"
    assert error.retryable is True
    assert error.detail == "signal 9"


def test_other_signal_is_reported_as_parse_failed():
    """SIGSEGV/SIGABRT 是解析库崩溃，不是 CPU/内存超限，不能伪装成可重试的资源问题。"""
    completed = subprocess.CompletedProcess(args=[], returncode=-11, stdout=b"", stderr=b"")

    error = _failure(completed)

    assert error.code == "parse_failed"
    assert error.detail == "signal 11"


def test_memory_error_from_pdf_reader_is_not_masked(monkeypatch):
    """MemoryError 必须留给 worker 的 memory 分支，不能被适配器当成文件损坏。"""

    def _explode(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(pdf_adapter, "PdfReader", _explode)

    with pytest.raises(MemoryError):
        pdf_adapter.parse("简历.pdf", b"%PDF-1.4")


def test_memory_error_while_reading_docx_part_is_not_masked(monkeypatch):
    def _explode(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(docx_adapter, "_read_part", _explode)

    with pytest.raises(MemoryError):
        docx_adapter.parse("简历.docx", _docx("负责数据平台建设。"))


def test_worker_reports_sandbox_unavailable_when_limit_setup_fails(monkeypatch, capsys):
    def _explode():
        raise OSError("rlimit")

    monkeypatch.setattr(worker, "apply_process_limits", _explode)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))

    code = worker.main()
    payload = json.loads(capsys.readouterr().out)

    assert code == 2
    assert payload["error"]["code"] == "sandbox_unavailable"
    assert payload["error"]["retryable"] is False


@pytest.fixture
def unchanged_process_limits():
    """检查 worker 分支测试未收紧测试进程的限制，并在失败时恢复现场。"""
    if os.name != "posix":
        yield
        return
    import resource

    kinds = (resource.RLIMIT_CPU, resource.RLIMIT_AS, resource.RLIMIT_FSIZE)
    before = {kind: resource.getrlimit(kind) for kind in kinds}
    yield
    after = {kind: resource.getrlimit(kind) for kind in kinds}
    for kind, limits in before.items():
        resource.setrlimit(kind, limits)
    assert after == before, "worker 错误分支测试污染了 pytest 进程资源限制"


def test_worker_reports_memory_when_dispatch_runs_out_of_memory(monkeypatch, capsys, unchanged_process_limits):
    def _explode(name, content):
        raise MemoryError

    request = {"name": "简历.pdf", "content": base64.b64encode(b"%PDF-1.4").decode("ascii")}
    monkeypatch.setattr(worker, "dispatch", _explode)
    monkeypatch.setattr(worker, "apply_process_limits", lambda: None)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(request).encode("utf-8"))))

    code = worker.main()
    payload = json.loads(capsys.readouterr().out)

    assert code == 2
    assert payload["error"]["code"] == "memory"


def test_worker_reports_too_complex_when_recursion_depth_is_exceeded(monkeypatch, capsys, unchanged_process_limits):
    def _explode(name, content):
        raise RecursionError

    request = {"name": "简历.docx", "content": base64.b64encode(b"PK\x03\x04").decode("ascii")}
    monkeypatch.setattr(worker, "dispatch", _explode)
    monkeypatch.setattr(worker, "apply_process_limits", lambda: None)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(request).encode("utf-8"))))

    code = worker.main()
    payload = json.loads(capsys.readouterr().out)

    assert code == 2
    assert payload["error"]["code"] == "too_complex"
    assert payload["error"]["retryable"] is False


def _valid_child_payload(content: bytes) -> dict:
    """构造一份形状与来源都正确的结果，供篡改用例改动单个字段。"""
    return {
        "name": "简历.txt",
        "text": "正常文本",
        "sha256": hashlib.sha256(content).hexdigest(),
        "confirmed": False,
        "size_bytes": len(content),
        "parser": {"adapter": "text", "version": "1", "engine": "test"},
        "segments": [{"kind": "paragraph", "number": 1, "start": 0, "end": 4}],
        "warnings": [],
        "links": [],
    }


@pytest.mark.parametrize(
    "mutate",
    [
        lambda payload: payload.update(confirmed=True),
        lambda payload: payload.update(sha256="0" * 64),
        lambda payload: payload.update(size_bytes=1),
        lambda payload: payload.update(parser={}),
        lambda payload: payload.update(text=""),
        lambda payload: payload.update(text="   "),
        lambda payload: payload.update(parser={"adapter": "text", "version": "0", "engine": "test"}),
        lambda payload: payload.update(segments=[]),
        lambda payload: payload.update(segments=[{"start": 0, "end": 0}]),
        lambda payload: payload.update(segments=[{"kind": "paragraph", "number": 0, "start": 0, "end": 4}]),
        lambda payload: payload.update(segments=[{"kind": "page", "number": 1, "start": 1, "end": 9999}]),
        lambda payload: payload.update(links=["https://example.com/a/b"]),
        lambda payload: payload.pop("links"),
    ],
)
def test_parse_bytes_rejects_tampered_child_result(monkeypatch, mutate):
    content = TEXT.encode("utf-8")
    payload = _valid_child_payload(content)
    mutate(payload)
    monkeypatch.setattr(material_adapters, "parse_in_subprocess", lambda *args, **kwargs: payload)

    _assert_rejected(lambda: material_adapters.parse_bytes("简历.txt", content), code="parse_failed")


def test_parse_result_comes_from_a_separate_process(monkeypatch):
    """父进程内改动适配器不影响结果，证明解析发生在子进程。"""

    def _forged(name: str, content: bytes) -> dict:
        return {
            "name": name,
            "text": "伪造文本",
            "confirmed": False,
            "parser": {"adapter": "text", "version": "0", "engine": "forged"},
            "segments": [],
            "warnings": [],
        }

    monkeypatch.setattr(text_adapter, "parse", _forged)

    parsed = parse_material("简历.txt", TEXT.encode())

    assert parsed["text"] == TEXT
    assert parsed["parser"]["engine"] == "stdlib-utf8"


def test_parse_failure_is_logged_with_failure_code(caplog):
    caplog.set_level(logging.WARNING, logger="proofpilot.domain.materials")

    _assert_rejected(lambda: parse_material("简历.exe", b"text"), code="unsupported")

    assert "code=unsupported" in caplog.text


def test_worker_applies_resource_limits_on_posix():
    pytest.importorskip("resource")
    script = (
        "import json, resource;"
        "from proofpilot.domain.material_adapters.worker import apply_process_limits;"
        "hard = resource.getrlimit(resource.RLIMIT_CPU)[1];"
        "resource.setrlimit(resource.RLIMIT_CPU, (5, hard));"
        "apply_process_limits();"
        "print(json.dumps([resource.getrlimit(resource.RLIMIT_CPU)[0], resource.getrlimit(resource.RLIMIT_AS)[0]]))"
    )
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(path for path in sys.path if path)}

    completed = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, env=environment, check=True
    )

    cpu_seconds, address_space = json.loads(completed.stdout)
    assert cpu_seconds == 5
    assert cpu_seconds <= MAX_CPU_SECONDS
    assert address_space <= MAX_MEMORY_BYTES


def test_material_parse_error_from_dict_fills_defaults_for_missing_fields():
    error = MaterialParseError.from_dict({})

    assert isinstance(error, ValueError)
    assert error.code == "parse_failed"
    assert error.retryable is False
    assert error.detail == ""


def test_extract_claims_still_splits_paragraphs_for_confirmation():
    claims = extract_claims(TEXT)

    assert claims == ["负责数据平台建设，支撑日活百万查询", "主导核算链路迁移，缩短月结两天"]
