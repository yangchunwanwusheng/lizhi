"""用户主动粘贴的单页公开资料。固定连接到已校验的地址，每次跳转单独验证。"""

import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
from urllib.parse import parse_qs, parse_qsl, quote, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

LIMIT = 2_000_000
# 反爬站点的加载/验证壳页正文很短；这些标记出现时宁可当读取失败，走联网搜索兜底。
SHELL_PATTERN = re.compile(
    "请稍候|正在加载|加载中|人机验证|安全验证|访问验证|浏览器验证|请开启javascript|"
    "just a moment|checking your browser|enable javascript|ddos protection",
    re.IGNORECASE,
)


# 代理软件接管网址解析时用的映射段，从本机看不到真实地址。
_PROXY_RANGE = ipaddress.ip_network("198.18.0.0/15")


class ProxiedAddress(ValueError):
    """网址解析被代理接管，部署者没有放行。文字可以直接给用户看。"""


def validate_address(url):
    parsed = urlsplit(url.strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.port not in (443, None)
        or "\\" in url
        or "%" in parsed.hostname
    ):
        raise ValueError("请使用无登录凭据的公开 HTTPS 链接。")
    host = parsed.hostname.rstrip(".").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith((".local", ".localhost", ".internal")):
            raise ValueError("只支持公开网页。") from None
    else:
        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, "ipv4_mapped", None):
            raise ValueError("只支持公开网页。")
    sensitive = {
        "access_token",
        "api_key",
        "token",
        "secret",
        "signature",
        "key",
        "authorization",
        "password",
        "auth",
        "x-amz-signature",
        "x-amz-credential",
        "x-amz-security-token",
        "code_verifier",
    }
    for part in (parsed.query, parsed.fragment.rsplit("?", 1)[-1]):
        if any(k.lower() in sensitive for k, _ in parse_qsl(part, keep_blank_values=True, max_num_fields=128)):
            raise ValueError("链接中不能携带私密参数。")
    return parsed


def destination(url):
    parsed = validate_address(url)
    host = parsed.hostname.encode("idna").decode("ascii")
    entries = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not entries:
        raise ValueError("无法解析站点。")
    # 代理接管解析时看不到真实地址，默认只放行部署者逐个列出的域名。写“*”全部放行，给只绑在本机、自己用的启动方式。
    # 连接始终校验原站证书：就算代理把它转到了内网，那边也拿不出这个域名的有效证书。
    allowed = {name.strip().lower() for name in os.getenv("STUDIO_PROXY_PUBLIC_HOSTS", "").split(",") if name}
    for entry in entries:
        ip = ipaddress.ip_address(entry[4][0])
        if ip in _PROXY_RANGE and "." in host and host[-1].isalpha():
            if "*" in allowed or host in allowed:
                continue
            raise ProxiedAddress("服务器的代理接管了网址解析，没法确认这是不是公开网页，所以没有读。请把网页里的文字粘贴过来。")
        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, "ipv4_mapped", None):
            raise ValueError("只支持公开网页，请改为粘贴文字。")
    uri = quote(urlunsplit(("", "", parsed.path or "/", parsed.query, "")), safe="/?%=:&+;,@$!()*'-._~")
    return host, entries[0][4][0], uri


class PublicConnection(http.client.HTTPSConnection):
    def __init__(self, host, ip):
        super().__init__(host, timeout=5)
        self.ip = ip

    def connect(self):
        sock = socket.create_connection((self.ip, 443), timeout=5)
        self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)


class UnreadablePage(ValueError):
    """仅限已通过地址校验、没有可读取正文的页面。"""


_SITES = (
    ("zhipin.com", "BOSS直聘要求登录和人机验证，系统不会代你登录。", "“职位描述”整段"),
    ("gitlink.org.cn", "GitLink页面靠浏览器脚本显示内容，直接读取拿不到正文。", "项目说明或README"),
    ("liepin.com", "猎聘会拦截自动读取。", "职位描述和任职要求"),
    ("lagou.com", "拉勾需要登录或验证才能看到职位正文。", "职位描述和任职要求"),
    ("zhaopin.com", "智联招聘会拦截自动读取。", "职位描述和任职要求"),
    ("51job.com", "前程无忧会拦截自动读取。", "职位描述和任职要求"),
)


def explain(url: str) -> str:
    """读不到时说明原因，并给出不需要登录信息的下一步。"""
    host = (urlsplit(url.strip()).hostname or "").lower()
    why, what = "这个网页没有返回可读取的正文，可能需要登录、验证或靠脚本显示。", "职位描述和任职要求"
    for domain, reason, part in _SITES:
        if host == domain or host.endswith("." + domain):
            why, what = reason, part
    return f"网页无法读取。{why}请在浏览器里复制{what}，粘贴到下方文本框，或上传文件。"


# 整块的页脚、广告、认证与推荐位。含职位正文标题的容器不会因为类名删掉。
_NOISE_BLOCK = re.compile(
    r"(?i)(?:^|[-_ ])(?:footer|foot|ad|ads|advert\w*|banner|sidebar|recommend\w*|related|similar|copyright|breadcrumb|share|comments?|qrcode|cert\w*|license|hot-?jobs?|top-?nav|navbar|menu|toolbar)(?=$|[-_ ])"
)
_NOISE_LINE = re.compile(
    r"ICP备|ICP证|公网安备|营业执照|经营许可|版权所有|©|(?i:copyright)|扫码|下载APP|下载客户端|广告|限时特惠|开通VIP|企业认证|已认证|认证信息"
    r"|违法和不良信息|^(?:举报|投递简历|立即沟通|收藏|分享|登录|注册|首页)$"
)
_JOB_HEAD = r"岗位职责|工作职责|职位描述|工作内容|岗位描述|任职资格|任职要求|岗位要求|职位要求|加分项|优先条件"
_SECTIONS = (
    ("job", re.compile(rf"^(?:{_JOB_HEAD})")),
    ("company", re.compile(r"^(?:公司介绍|公司简介|企业介绍|企业简介|关于我们|公司背景)")),
    ("drop", re.compile(
        r"^(?:相似职位|热门职位|推荐职位|相关职位|相关推荐|看了又看|更多职位|工商信息|认证资质|公司地址|工作地址|福利待遇|友情链接|热门城市|热门搜索)")),
)


def _clean_lines(text: str) -> list[str]:
    lines = (line.strip() for line in text.splitlines())
    return list(dict.fromkeys(line for line in lines if line and not _NOISE_LINE.search(line)))


def _sections(lines: list[str]) -> dict[str, list[str]]:
    """按小标题分开职责要求与公司介绍，推荐职位、工商信息等整段丢弃。"""
    parts = {"lead": [], "job": [], "company": [], "drop": []}
    current = "lead"
    for line in lines:
        head = line.lstrip("【[#■◆●· ")
        current = next((name for name, pattern in _SECTIONS if pattern.match(head)), current)
        parts[current].append(line)
    return parts


def extract(html):
    soup = BeautifulSoup(html, "html.parser")
    jobs = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except (ValueError, RecursionError):
            continue
        rows = data if isinstance(data, list) else [data]
        for row in rows[:40]:
            if isinstance(row, dict) and isinstance(row.get("@graph"), list):
                rows.extend(row["@graph"][:40])
        for row in rows[:80]:
            if not isinstance(row, dict):
                continue
            types = row.get("@type")
            if types != "JobPosting" and not (isinstance(types, list) and "JobPosting" in types):
                continue
            company = row.get("hiringOrganization")
            title = str(row.get("title") or "")[:80]
            jd = BeautifulSoup(str(row.get("description") or ""), "html.parser").get_text("\n", strip=True)
            if jd:
                posting = {
                    "title": title,
                    "role": title,
                    "company": str(company.get("name", ""))[:80] if isinstance(company, dict) else "",
                    "text": jd[:12000],
                    "kind": "jd",
                }
                if posting not in jobs:
                    jobs.append(posting)
                if len(jobs) == 3:
                    return {"kind": "list", "candidates": jobs}
    if jobs:
        return jobs[0] if len(jobs) == 1 else {"kind": "list", "candidates": jobs}
    for tag in soup.select("script,style,noscript,nav,footer,header,iframe,form,svg,aside"):
        tag.decompose()
    for tag in soup.find_all(True):
        if tag.decomposed or tag.name in {"html", "body", "main", "article"}:
            continue
        marker = " ".join([*(tag.get("class") or []), str(tag.get("id") or "")])
        if _NOISE_BLOCK.search(marker) and not tag.find("h1") and not re.search(_JOB_HEAD, tag.get_text()):
            tag.decompose()
    raw = (soup.find("article") or soup.find("main") or soup).get_text("\n", strip=True)
    text = "\n".join(_clean_lines(raw))
    title = soup.title.get_text(strip=True)[:100] if soup.title else ""
    # 无结构化数据时，必须同时出现职责和任职条件，通用文章不会自动填成岗位。
    if re.search("岗位职责|工作职责|职位描述|工作内容", text) and re.search(
        "任职资格|任职要求|岗位要求|职位要求", text
    ):
        heading = soup.find("h1")
        job = heading.get_text(strip=True) if heading else ""
        if not 2 <= len(job) <= 48 or job in {"岗位职责", "工作职责", "职位描述", "招聘信息"}:
            job = ""
        parts = _sections(text.splitlines())
        found = {"title": title or job, "role": job, "text": "\n".join(parts["job"] or parts["lead"])[:12000], "kind": "jd"}
        if company := "\n".join(parts["company"][1:])[:600]:
            found["company_context"] = company
        return found
    if SHELL_PATTERN.search(title) or (SHELL_PATTERN.search(raw) and (len(raw) < 500 or not soup.find(["article", "main"]))):
        raise UnreadablePage("此页是访问验证或加载页，请直接粘贴职位或项目介绍。")
    if len(raw) < 60 or not text:
        raise UnreadablePage("此页没有可用正文。请直接粘贴职位或项目介绍。")
    return {"title": title, "text": text[:12000], "kind": "page"}


def fetch(url):
    for _ in range(4):
        host, ip, path = destination(url)
        post = None
        parsed = urlsplit(url)
        if host == "careers.tencent.com" and parsed.path in ("/jobdesc.html", "/zh-cn/jobdesc.html"):
            post = parse_qs(parsed.query).get("postId", [""])[0]
            if not re.fullmatch(r"[0-9]{1,24}", post):
                raise ValueError("职位编号无效。")
            path = "/tencentcareer/api/post/ByPostId?postId=" + post + "&language=zh-cn"
        conn = PublicConnection(host, ip)
        try:
            conn.request(
                "GET",
                path,
                headers={
                    "Accept": "application/json" if post else "text/html",
                    "User-Agent": "Lizhi/2.0 (user-requested single page)",
                },
            )
            response = conn.getresponse()
            if response.status in {301, 302, 303, 307, 308} and response.getheader("location"):
                url = urljoin(url, response.getheader("location"))
                continue
            if response.status != 200 or (
                not post and response.headers.get_content_type() not in {"text/html", "text/plain"}
            ):
                break
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("页面超过2MB，请粘贴所需段落。")
            if post:
                body = json.loads(raw)
                job = body.get("Data") if isinstance(body, dict) else None
                if not isinstance(job, dict) or str(job.get("PostId")) != post:
                    raise ValueError("职位已下线。")
                title = str(job.get("RecruitPostName") or "")[:80]
                description = "\n".join(str(job.get(key) or "") for key in ("Responsibility", "Requirement")).strip()
                if not title or not description:
                    raise ValueError("职位描述为空。")
                return {"kind": "jd", "text": description[:12000], "title": title, "company": "腾讯", "role": title}
            return extract(raw)
        finally:
            conn.close()
    raise UnreadablePage("无法直接读取此页。请粘贴正文，无需提供登录信息。")
