"""直读失败后的联网搜索兜底。结果仅供本人核对，必须携带来源链接，不得自动写入个人经历。"""

import logging
import os
import re

import httpx

from proofpilot.core.config import dashscope_url
from proofpilot.domain.public_page import validate_address

_logger = logging.getLogger(__name__)

# 百炼原生文本接口。qwen3.8-flash 走多模态通道，在该接口会报 url error，
# 因此兜底默认使用纯文本的 qwen-flash，可用 STUDIO_SEARCH_MODEL 覆盖。
SEARCH_URL = dashscope_url() + "/api/v1/services/aigc/text-generation/generation"
# Tavily 免费档（每月1000次，不绑卡）。国内网络可直连，密钥在 app.tavily.com 注册获取。
TAVILY_URL = "https://api.tavily.com/search"
SEARCH_MODEL = "qwen-flash"
TIMEOUT = httpx.Timeout(5, read=30)

SYSTEM_PROMPT = (
    "你是岗位信息检索员。只依据搜索结果总结该岗位的职责与任职要求："
    "先给职位名称与公司，无法确认就写未能核实；再分职责、任职要求两组要点。"
    "不得编造，搜索结果不足以覆盖的内容明确写未能核实。全文不超过800字。"
)


def provider() -> str:
    """搜索渠道：默认百炼；STUDIO_WEB_SEARCH_PROVIDER=tavily 时走 Tavily 免费档。"""
    return os.getenv("STUDIO_WEB_SEARCH_PROVIDER", "").strip().lower() or "dashscope"


def limit() -> int:
    """管理员给每份投递设置检索上限，未配额度时不发出请求。"""
    raw = os.getenv("STUDIO_WEB_SEARCH_LIMIT", "0").strip()
    return int(raw) if raw.isascii() and raw.isdecimal() and len(raw) <= 6 else 0


def configured() -> bool:
    """只有管理员显式开启并配置了已知渠道时才允许用户选择。"""
    key = {"dashscope": "DASHSCOPE_API_KEY", "tavily": "TAVILY_API_KEY"}.get(provider())
    return os.getenv("STUDIO_WEB_SEARCH", "").strip() == "1" and limit() > 0 and bool(key and os.getenv(key, "").strip())


def derive_query(url: str, hint: str) -> str:
    """只使用本人预览的岗位与公司。URL及其参数不参与查询。"""
    query = " ".join(hint.split())
    if not re.fullmatch(r"[\w\u3400-\u9fff ·.+#（）()/-]{2,60}", query) or re.search(r"\d{7}|https?[:/]|www\.", query, re.I):
        return ""
    return query


def _address(row) -> str:
    """剔除无出处、非公开地址、含敏感参数的结果。"""
    if not isinstance(row, dict) or not isinstance(row.get("url"), str):
        return ""
    url = row["url"].strip()
    try:
        validate_address(url)
    except ValueError:
        return ""
    return url if len(url) <= 1800 else ""


def parse(output: dict, query: str) -> dict | None:
    """把百炼原生响应整理成网页材料形状；正文过短或缺失视为搜索失败。"""
    if not isinstance(output, dict):
        return None
    choices = output.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))
    text = content.strip() if isinstance(content, str) else ""
    search = output.get("search_info")
    if len(text) < 60 or not isinstance(search, dict):
        return None
    rows = search.get("search_results")
    links = []
    for row in rows[:8] if isinstance(rows, list) else []:
        address = _address(row)
        if address.startswith("https://"):
            links.append({"title": str(row.get("title") or "")[:80], "url": address})
    if not links:
        return None
    return {
        "title": f"联网搜索：{query}",
        "role": "",
        "company": "",
        "kind": "search",
        "text": text[:9000],
        "links": links,
        "query": query,
    }


def fetch(query: str) -> dict | None:
    """按渠道调用联网搜索；任何失败都返回 None，由调用方回落到原有的无法读取提示。"""
    if provider() == "tavily":
        return _tavily(query)
    return _dashscope(query) if provider() == "dashscope" else None


def _tavily(query: str) -> dict | None:
    """返回有公开出处的摘要，渠道计费由供应商决定。"""
    try:
        response = httpx.post(
            TAVILY_URL,
            json={
                "api_key": os.getenv("TAVILY_API_KEY", "").strip(),
                "query": query,
                "max_results": 6,
                "include_answer": False,
            },
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        rows = response.json()["results"]
    except httpx.HTTPStatusError as error:
        _logger.warning("招聘检索被拒绝 status=%s", error.response.status_code)
        return None
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        _logger.warning("招聘检索未取得可用结果")
        return None
    sections = []
    links = []
    for row in rows[:6] if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "")[:80]
        address = _address(row)
        content = row["content"].strip() if isinstance(row.get("content"), str) else ""
        if not address or not content:
            continue
        sections.append(
            f"【{title}】\n{content}\n来源：{address}" if address.startswith("https://") else f"【{title}】\n{content}"
        )
        if address.startswith("https://"):
            links.append({"title": title, "url": address})
    text = "\n\n".join(sections).strip()
    if len(text) < 60:
        _logger.warning("招聘检索未取得可用结果")
        return None
    if not links:
        return None
    return {
        "title": f"联网搜索：{query}",
        "role": "",
        "company": "",
        "kind": "search",
        "text": text[:9000],
        "links": links,
        "query": query,
    }


def _dashscope(query: str) -> dict | None:
    """百炼联网搜索：模型只依据搜索结果总结，附来源链接。"""
    payload = {
        "model": os.getenv("STUDIO_SEARCH_MODEL", "").strip() or SEARCH_MODEL,
        "input": {
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"岗位或主题：{query}。请检索并总结典型职责与任职要求。"},
            ]
        },
        "parameters": {
            "result_format": "message",
            "enable_search": True,
            "search_options": {"forced_search": True, "enable_source": True, "search_strategy": "turbo"},
            "enable_thinking": False,
            "max_tokens": 900,
        },
    }
    try:
        response = httpx.post(
            SEARCH_URL,
            json=payload,
            headers={"Authorization": "Bearer " + os.getenv("DASHSCOPE_API_KEY", "").strip()},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        result = parse(response.json()["output"], query)
        if result is None:
            _logger.warning("招聘检索未取得可用结果")
        return result
    except httpx.HTTPStatusError as error:
        # 账户欠费、限流等可恢复原因要留下可观察的记录，不让兜底静默失效。
        _logger.warning("招聘检索被拒绝 status=%s", error.response.status_code)
        return None
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        _logger.warning("招聘检索未取得可用结果")
        return None
