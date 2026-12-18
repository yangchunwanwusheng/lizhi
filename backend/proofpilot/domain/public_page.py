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
    # 本机 TUN 代理的映射只对部署者逐个列出的公开域名开放。始终校验原站证书。
    allowed = {name.strip().lower() for name in os.getenv("STUDIO_PROXY_PUBLIC_HOSTS", "").split(",") if name}
    for entry in entries:
        ip = ipaddress.ip_address(entry[4][0])
        if host in allowed and "." in host and host[-1].isalpha() and ip in ipaddress.ip_network("198.18.0.0/15"):
            continue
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


def extract(html):
    soup = BeautifulSoup(html, "html.parser")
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
                return {
                    "title": title,
                    "role": title,
                    "company": str(company.get("name", ""))[:80] if isinstance(company, dict) else "",
                    "text": jd[:12000],
                    "kind": "jd",
                }
    for tag in soup.select("script,style,noscript,nav,footer,header,iframe,form,svg"):
        tag.decompose()
    text = (soup.find("article") or soup.find("main") or soup).get_text("\n", strip=True)
    if len(text) < 60:
        raise ValueError("此页没有可用正文。请直接粘贴职位或项目介绍。")
    title = soup.title.get_text(strip=True)[:100] if soup.title else ""
    # 无结构化数据时，必须同时出现职责和任职条件，通用文章不会自动填成岗位。
    if re.search("岗位职责|工作职责|职位描述|工作内容", text) and re.search(
        "任职资格|任职要求|岗位要求|职位要求", text
    ):
        heading = soup.find("h1")
        job = heading.get_text(strip=True) if heading else ""
        if not 2 <= len(job) <= 48 or job in {"岗位职责", "工作职责", "职位描述", "招聘信息"}:
            job = ""
        return {"title": title or job, "role": job, "text": text[:12000], "kind": "jd"}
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
    raise ValueError("无法直接读取此页。请粘贴正文，无需提供登录信息。")
