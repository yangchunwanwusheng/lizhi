"""有大小边界的材料解析，原文须由用户确认后用于评估。"""

import logging
import re
from pathlib import Path

from .material_adapters import MAX_BYTES, MaterialParseError, parse_bytes

__all__ = ["MAX_BYTES", "extract_claims", "parse_material"]

_logger = logging.getLogger(__name__)


def parse_material(name: str, content: bytes) -> dict:
    """在受限子进程中解析材料，返回原文、定位偏移与解析器来源；不自动确认。"""
    try:
        return parse_bytes(name, content)
    except MaterialParseError as exc:
        # 路由把异常统一成用户提示，失败原因在这里留下可追溯记录；不写正文内容。
        _logger.warning(
            "材料解析失败 name=%s code=%s retryable=%s detail=%s",
            Path(name).name,
            exc.code,
            exc.retryable,
            exc.detail,
        )
        raise


def extract_claims(text: str) -> list[str]:
    """按段落提出待确认主张，不将启发式提取当事实验证。"""
    parts = re.split(r"[\n。；]+", text)
    return [part.strip(" -•\t")[:1000] for part in parts if len(part.strip()) >= 10][:20]
