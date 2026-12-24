"""双语 AST 代码图谱检索与主张风险体检。

核心突破（解决纯中文检索 0/6 与 18 行硬截断失真）：
1. 全仓文件树智能路由（打破按路径字母截断前 25 文件导致核心源码被丢弃的缺陷）；
2. 中文行为描述 → 英文工程概念/符号双语意图扩展；
3. AST 完整语义块切片 + 1-hop 调用边扩展（绝不把第 198 行条件分支切离第 199 行返回值）；
4. 主张三类高价值体检：Ghost Claim（幽灵主张）、Paper Armor（纸面防御）、Vibe-Coding Blindspot（AI 生成盲区）。
"""

from __future__ import annotations

import ast
import math
import re
import textwrap
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import quote

from proofpilot.domain.retrieval.source_examples import check_return_example

# 核心中英双语工程概念映射词典（覆盖后端、并发、数据库、Agent/RAG、CLI、文本/时间/格式化等高频场景）
BILINGUAL_CONCEPT_LEXICON: dict[str, tuple[str, ...]] = {
    # 并发、事务、幂等、恢复
    "幂等": ("idempotency", "idempotent", "dedup", "deduplicate", "duplicate", "replay", "request_id", "fingerprint"),
    "去重": ("dedup", "deduplicate", "distinct", "unique", "seen", "duplicate", "idempotent"),
    "重复": ("duplicate", "retry", "replay", "dedup", "deduplicate", "idempotent", "redelivery"),
    "重复请求": ("idempotency", "idempotent", "deduplicate", "duplicate", "unique", "once", "seen", "replay"),
    "多次写入": ("commit", "persist", "insert", "write", "unique", "once"),
    "所有者": ("owner", "owner_id", "user_id", "ownership", "owned", "authorize", "authorization", "permission"),
    "归属": ("ownership", "author", "owner", "owned"),
    "默认值": ("default", "defaults", "get_default", "default_map"),
    "类型校验": ("type", "convert", "validate", "validation", "check_type", "type_cast_value"),
    "事务": ("transaction", "commit", "rollback", "atomic", "isolation", "lock", "for_update", "session"),
    "提交": ("commit", "submit", "flush", "persist", "enqueue", "dispatch"),
    "并发": ("concurrent", "concurrency", "lock", "mutex", "semaphore", "race", "atomic", "async", "thread"),
    "重试": ("retry", "backoff", "attempt", "max_retries", "recover", "resilient"),
    "超时": ("timeout", "deadline", "expire", "ttl", "connect_timeout", "read_timeout", "wait"),
    "取消": ("cancel", "cancelled", "abort", "revoke", "stop", "interrupt"),
    "恢复": ("recover", "recovery", "resume", "reconcile", "lease", "heartbeat", "checkpoint", "restart"),
    "租约": ("lease", "heartbeat", "owner", "expire", "reconcile", "lock"),
    # 权限、撤销、删除、安全
    "权限": ("auth", "authorize", "authorization", "permission", "acl", "role", "scope", "owner", "user_id", "owned"),
    "越权": ("unauthorized", "forbidden", "permission", "user_id", "owner", "scope", "tenant"),
    "撤销": ("revoke", "revoked", "delete", "remove", "invalidate", "cascade", "dependent", "tombstone"),
    "移除": ("remove", "delete", "revoke", "cleanup", "cascade", "dependent", "purge"),
    "删除": ("delete", "remove", "drop", "cleanup", "cascade", "dependent", "purge", "revoke"),
    "清理": ("cleanup", "clean", "clear", "remove", "delete", "reap", "cascade", "dependent", "prune"),
    "依赖": ("dependent", "dependents", "dependency", "cascade", "reference", "ref", "link", "child"),
    "回答": ("answer", "response", "reply", "assessment", "feedback", "question"),
    "来源": ("source", "evidence", "citation", "origin", "provenance", "snapshot", "material"),
    "引用": ("citation", "cite", "reference", "evidence", "source", "span", "provenance"),
    "注入": ("injection", "sanitize", "validate", "escape", "guard", "whitelist", "allowlist", "prompt"),
    # Agent / RAG / 检索 / 记忆 / 预算
    "检索": ("retrieve", "retrieval", "search", "query", "rank", "rerank", "index", "recall", "embed", "vector"),
    "过滤": ("filter", "where", "guard", "status", "active", "exclude", "allowlist", "predicate"),
    "记忆": ("memory", "context", "history", "session", "recall", "forget", "summary", "profile"),
    "工具": ("tool", "function", "schema", "call", "invoke", "execute", "dispatch", "registry", "mcp"),
    "工作流": ("workflow", "graph", "node", "edge", "pipeline", "runner", "orchestrate", "step"),
    "预算": ("budget", "quota", "limit", "token", "cost", "ledger", "reserve", "settle", "release", "rate"),
    "计费": ("billing", "cost", "price", "pricing", "usage", "token", "quota", "ledger", "micros"),
    "评测": ("eval", "evaluate", "benchmark", "metric", "score", "grade", "grader", "denominator", "accuracy"),
    "缓存": ("cache", "redis", "ttl", "evict", "invalidate", "memo", "lru", "hit", "miss"),
    "消息": ("message", "queue", "mq", "kafka", "rabbitmq", "consumer", "producer", "ack", "broker"),
    "队列": ("queue", "enqueue", "dequeue", "fifo", "worker", "job", "task", "arq", "celery"),
    "限流": ("rate_limit", "ratelimit", "throttle", "bucket", "quota", "429", "semaphore"),
    "熔断": ("circuit", "breaker", "fallback", "degrade", "health", "trip"),
    # 网络 / HTTP / 重定向 / 序列化
    "重定向": ("redirect", "redirects", "resolve_redirects", "location", "301", "302", "history"),
    "连接": ("connect", "connection", "pool", "adapter", "session", "socket", "keepalive", "transport"),
    "请求": ("request", "send", "prepare", "http", "client", "headers", "body", "url"),
    "序列化": ("serialize", "json", "encode", "dump", "dumps", "payload", "body", "prepare_body"),
    "解析": ("parse", "parser", "decode", "extract", "load", "read", "tokenize", "lex"),
    "拼接": ("join", "build", "assemble", "urljoin", "prepare_url", "format", "concat"),
    # 通用开源库行为（CLI / 颜色 / 格式化 / 日期 / 表格 / 文件大小 —— 覆盖真实开源代码检索场景）
    "终端": ("tty", "isatty", "terminal", "console", "stdout", "stderr", "stream", "color", "ansi"),
    "颜色": ("color", "colour", "ansi", "style", "strip_ansi", "escape", "resolve_color", "unstyle"),
    "转义": ("escape", "ansi", "strip_ansi", "unstyle", "control", "sequence", "regex"),
    "去除": ("strip", "remove", "unstyle", "clean", "trim", "clear", "filter"),
    "帮助": ("help", "format_help", "usage", "docstring", "epilog", "command", "option", "param"),
    "参数": ("param", "option", "argument", "arg", "flag", "cli", "parse_args", "value", "default"),
    "提示": ("prompt", "confirm", "hint", "input", "ask", "echo", "interactive"),
    "千分位": ("intcomma", "comma", "thousands", "separator", "format", "number", "digit", "ndigits"),
    "数字": ("number", "intcomma", "intword", "numeric", "float", "decimal", "digit", "format", "precision"),
    "文件大小": ("naturalsize", "filesize", "size", "byte", "bytes", "binary", "gnu", "metric", "1024", "1000"),
    "大小": ("size", "naturalsize", "byte", "bytes", "length", "limit", "max_bytes", "binary", "1024"),
    "换算": ("convert", "scale", "unit", "suffix", "binary", "gnu", "1024", "1000", "base", "naturalsize"),
    "相对时间": ("naturaltime", "naturaldelta", "precisedelta", "ago", "delta", "timedelta", "relative", "humanize"),
    "时间": ("time", "datetime", "date", "delta", "timedelta", "timezone", "tz", "parse", "naturaltime", "rrule"),
    "日期": ("date", "datetime", "calendar", "day", "month", "year", "parse", "dayfirst", "yearfirst", "fuzzy"),
    "时区": ("tz", "tzinfo", "timezone", "utc", "offset", "gettz", "dst", "zoneinfo"),
    "重复规则": ("rrule", "recurrence", "freq", "interval", "until", "count", "bymonth", "byweekday"),
    "表格": ("tabulate", "table", "row", "column", "header", "align", "colalign", "tablefmt", "border", "grid"),
    "对齐": ("align", "colalign", "numalign", "stralign", "pad", "width", "justify", "left", "right", "center"),
    "缺失值": ("missingval", "missing", "none", "null", "empty", "default", "fallback", "na"),
    "多行": ("multiline", "newline", "wrap", "maxcolwidths", "split", "lines", "cell"),
    "性能": ("latency", "qps", "throughput", "benchmark", "profile", "perf", "p99", "ms", "speedup"),
    "延迟": ("latency", "delay", "elapsed", "duration", "timeout", "p99", "ms"),
    "测试": ("test", "pytest", "assert", "mock", "fixture", "bench", "benchmark"),
}

CODE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".go", ".sql", ".rs")
DOC_SUFFIXES = (".md", ".rst", ".txt")
IGNORED_PATH_RE = re.compile(
    r"(^|/)(\.git|\.github|node_modules|vendor|dist|build|__pycache__|\.venv|venv|migrations|locales|i18n|docs/_build)(/|$)",
    re.IGNORECASE,
)
TEST_PATH_RE = re.compile(r"(^|/)(tests?|spec|__tests__|fixtures?)/|(_test\.py|test_[^/]+\.py|\.spec\.[jt]s)$", re.IGNORECASE)
QUANTITATIVE_CLAIM_RE = re.compile(
    r"((?:P\s*)?\d+(?:\.\d+)?\s*(?:%|倍|ms|毫秒|秒|qps|tps|rps|万|k|并发|吞吐|延迟|提速|降低|提升|减少|优化))",
    re.IGNORECASE,
)


@dataclass
class ASTUnit:
    """完整 AST 语义单元（绝不截断函数头、分支条件或返回值）。"""

    path: str
    symbol: str
    qualified_name: str
    kind: str  # "function" | "method" | "class" | "module_block" | "sql" | "doc"
    line_start: int
    line_end: int
    code: str
    signature: str = ""
    docstring: str = ""
    calls: tuple[str, ...] = ()
    imports: tuple[str, ...] = ()
    complexity: int = 1
    has_error_handling: bool = False
    is_test: bool = False
    score: float = 0.0
    matched_terms: tuple[str, ...] = ()
    call_neighbors: tuple[str, ...] = ()

    complete_python_function: bool = False

    def to_evidence_dict(self, *, commit: str = "local", repo_url: str = "") -> dict[str, Any]:
        return {
            "path": self.path,
            "symbol": self.qualified_name,
            "kind": self.kind,
            "commit": commit,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "excerpt": self.code[:4500],
            "complete_python_function": self.complete_python_function and len(self.code) <= 4500,
            "signature": self.signature,
            "calls": list(self.calls[:15]),
            "call_neighbors": list(self.call_neighbors[:6]),
            "complexity": self.complexity,
            "is_test": self.is_test,
            "score": round(self.score, 4),
            "matched_terms": list(self.matched_terms[:10]),
            "url": f"{repo_url.rstrip('/')}/blob/{commit}/{quote(self.path, safe='/')}#L{self.line_start}-L{self.line_end}" if repo_url else "",
        }


@dataclass
class ClaimAuditResult:
    """主张代码可信度体检结论（支持/幽灵主张/纸面防御/AI 生成盲区）。"""

    claim: str
    risk_type: str  # "verified_implementation" | "ghost_claim" | "paper_armor" | "vibe_blindspot" | "insufficient_evidence"
    severity: str  # "low" | "medium" | "high"
    headline: str
    findings: list[str] = field(default_factory=list)
    paper_armor_signals: list[str] = field(default_factory=list)
    expanded_terms: list[str] = field(default_factory=list)
    top_units: list[ASTUnit] = field(default_factory=list)

    def to_dict(self, *, commit: str = "local", repo_url: str = "") -> dict[str, Any]:
        evidence = [u.to_evidence_dict(commit=commit, repo_url=repo_url) for u in self.top_units]
        return {
            "claim": self.claim,
            "risk_type": self.risk_type,
            "severity": self.severity,
            "headline": self.headline,
            "findings": self.findings,
            "paper_armor_signals": self.paper_armor_signals,
            "expanded_terms": self.expanded_terms[:16],
            "evidence": evidence,
            "example_check": check_return_example(self.claim, evidence),
        }


def _split_identifier(name: str) -> list[str]:
    """把 camelCase / snake_case 标识符拆分为可检索词元。"""
    s1 = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    parts = [p.lower() for p in re.split(r"[^A-Za-z0-9]+", s1) if len(p) >= 2]
    return parts


def expand_bilingual_terms(query: str, extra_terms: list[str] | None = None) -> tuple[list[str], list[str]]:
    """把中文或中英混合主张扩展为 (英文代码检索词, 中文核心词)。"""
    ascii_tokens: list[str] = []
    for raw in re.findall(r"[A-Za-z_][A-Za-z0-9_.-]{1,}", query):
        low = raw.lower().strip("._-")
        if len(low) >= 2:
            ascii_tokens.append(low)
            ascii_tokens.extend(_split_identifier(low))

    zh_matched: list[str] = []
    expanded_en: list[str] = []
    # 按关键词长度降序匹配，优先命中复合词（如“文件大小”“相对时间”“重复规则”）
    for zh_key in sorted(BILINGUAL_CONCEPT_LEXICON, key=len, reverse=True):
        if zh_key in query:
            zh_matched.append(zh_key)
            expanded_en.extend(BILINGUAL_CONCEPT_LEXICON[zh_key])

    # 额外提取中文 2-gram 供中文注释/docstring 匹配
    zh_chunks = re.findall(r"[\u4e00-\u9fff]{2,}", query)
    for chunk in zh_chunks:
        if len(chunk) <= 4:
            zh_matched.append(chunk)
        else:
            for i in range(len(chunk) - 1):
                zh_matched.append(chunk[i : i + 2])

    if extra_terms:
        for term in extra_terms:
            t = term.strip().lower()
            if t:
                expanded_en.append(t)

    # 保序去重
    en_unique = list(dict.fromkeys([*ascii_tokens, *expanded_en]))
    zh_unique = list(dict.fromkeys(zh_matched))
    return en_unique, zh_unique


def route_repository_files(
    entries: list[dict[str, Any]],
    query: str,
    *,
    max_files: int = 25,
    max_file_bytes: int = 260_000,
    extra_terms: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Stage 1 全仓文件路由：永不按字母顺序截断，优先命中实现代码与高相关路径。"""
    en_terms, zh_terms = expand_bilingual_terms(query, extra_terms=extra_terms)
    term_set = set(en_terms)

    scored: list[tuple[float, dict[str, Any]]] = []
    for item in entries:
        if item.get("type", "blob") != "blob":
            continue
        size = int(item.get("size", 0) or 0)
        if size > max_file_bytes:
            continue
        path = str(item.get("path", ""))
        if not path or IGNORED_PATH_RE.search(path):
            continue
        low_path = path.lower()
        is_code = low_path.endswith(CODE_SUFFIXES)
        is_doc = low_path.endswith(DOC_SUFFIXES)
        if not (is_code or is_doc):
            continue

        is_test = bool(TEST_PATH_RE.search(path))
        path_tokens = set(_split_identifier(path))
        score = 0.0

        # 1. 实现代码强优先于 README / 文档 / 测试
        if is_code and not is_test:
            score += 4.0
            if low_path.startswith(("src/", "lib/", "backend/", "packages/", "core/")):
                score += 1.2
        elif is_test:
            score += 1.0
        else:
            score += 0.2

        # 2. 路径词元与双语扩展词命中（高权重）
        overlap = path_tokens.intersection(term_set)
        score += 3.5 * len(overlap)
        for t in term_set:
            if len(t) >= 4 and t in low_path and t not in overlap:
                score += 2.0
        for z in zh_terms:
            if z in path:
                score += 2.5

        # 3. 适度偏好核心实现体量（非空 __init__.py / 过小胶水文件）
        if is_code and not is_test:
            if low_path.endswith("__init__.py") and size < 800:
                score -= 1.5
            elif 1200 <= size <= 120_000:
                score += 1.0
            elif size > 120_000:
                score += 0.5

        scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1].get("path", "")))
    return [item for _, item in scored[:max_files]]


def _cyclomatic_complexity(node: ast.AST) -> int:
    branches = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)
    count = 1
    for child in ast.walk(node):
        if isinstance(child, branches):
            count += 1
        elif isinstance(child, ast.BoolOp):
            count += max(1, len(child.values) - 1)
    return count


def _extract_calls(node: ast.AST) -> tuple[str, ...]:
    calls: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Name):
                calls.append(child.func.id)
            elif isinstance(child.func, ast.Attribute):
                calls.append(child.func.attr)
    return tuple(dict.fromkeys(calls))[:30]


def source_lines(text: str) -> list[str]:
    """按源码物理行切分，保留字符串或注释中的 Unicode 分隔字符。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.removesuffix("\n").split("\n") if normalized else []


def _extract_python_units(path: str, text: str, is_test: bool) -> list[ASTUnit]:
    """用 Python AST 提取完整的函数/方法/类语义块，保留装饰器、签名与完整控制流。"""
    lines = source_lines(text)
    if not lines:
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _extract_generic_units(path, text, is_test)

    imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    import_tuple = tuple(dict.fromkeys(imports))[:20]

    units: list[ASTUnit] = []

    def _add_func(fn: ast.FunctionDef | ast.AsyncFunctionDef, parent_class: str | None = None) -> None:
        start = min([fn.lineno, *(d.lineno for d in fn.decorator_list)])
        end = getattr(fn, "end_lineno", fn.lineno) or fn.lineno
        snippet_lines = lines[start - 1 : end]
        qname = f"{parent_class}.{fn.name}" if parent_class else fn.name
        sig = lines[fn.lineno - 1].strip() if 0 <= fn.lineno - 1 < len(lines) else f"def {fn.name}(...)"
        doc = ast.get_docstring(fn) or ""
        has_err = any(isinstance(n, (ast.Try, ast.Raise)) for n in ast.walk(fn))
        calls = _extract_calls(fn)
        comp = _cyclomatic_complexity(fn)

        if len(snippet_lines) <= 130:
            units.append(
                ASTUnit(
                    path=path,
                    symbol=fn.name,
                    qualified_name=qname,
                    kind="method" if parent_class else "function",
                    line_start=start,
                    line_end=end,
                    code="\n".join(snippet_lines),
                    complete_python_function=type(fn) is ast.FunctionDef and not parent_class and not fn.decorator_list,
                    signature=sig,
                    docstring=doc[:600],
                    calls=calls,
                    imports=import_tuple,
                    complexity=comp,
                    has_error_handling=has_err,
                    is_test=is_test,
                )
            )
            return

        # 对超长函数（>130 行，如真实开源库主入口函数/长参数文档）按 80 行滑窗（重叠 20 行）生成保签名子块，
        # 确保中段参数说明与深层分支条件永不因头部截断而丢失。
        win, step = 80, 60
        for offset in range(0, len(snippet_lines), step):
            chunk = snippet_lines[offset : offset + win]
            if not chunk:
                break
            chunk_start = start + offset
            chunk_end = chunk_start + len(chunk) - 1
            header_prefix = "" if offset == 0 else f"# {sig} (L{chunk_start}-{chunk_end})\n"
            units.append(
                ASTUnit(
                    path=path,
                    symbol=fn.name,
                    qualified_name=qname if offset == 0 else f"{qname}@L{chunk_start}",
                    kind="method" if parent_class else "function",
                    line_start=chunk_start,
                    line_end=chunk_end,
                    code=header_prefix + "\n".join(chunk),
                    signature=sig,
                    docstring=doc[:400] if offset == 0 else "",
                    calls=calls if offset == 0 else (),
                    imports=import_tuple,
                    complexity=comp,
                    has_error_handling=has_err,
                    is_test=is_test,
                )
            )
            if offset + win >= len(snippet_lines):
                break

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _add_func(node)
        elif isinstance(node, ast.ClassDef):
            methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            if methods:
                for m in methods:
                    _add_func(m, parent_class=node.name)
            else:
                start = node.lineno
                end = getattr(node, "end_lineno", start) or start
                snippet = "\n".join(lines[start - 1 : min(end, start + 80)])
                units.append(
                    ASTUnit(
                        path=path,
                        symbol=node.name,
                        qualified_name=node.name,
                        kind="class",
                        line_start=start,
                        line_end=min(end, start + 80),
                        code=snippet,
                        signature=lines[start - 1].strip(),
                        docstring=(ast.get_docstring(node) or "")[:400],
                        calls=_extract_calls(node),
                        imports=import_tuple,
                        complexity=_cyclomatic_complexity(node),
                        is_test=is_test,
                    )
                )

    if not units:
        # 顶层脚本或常量配置模块
        end = min(len(lines), 80)
        units.append(
            ASTUnit(
                path=path,
                symbol=path.rsplit("/", 1)[-1],
                qualified_name=path,
                kind="module_block",
                line_start=1,
                line_end=end,
                code="\n".join(lines[:end]),
                imports=import_tuple,
                is_test=is_test,
            )
        )
    return units


_GENERIC_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|interface|public|private|protected|def|func|CREATE\s+(?:TABLE|INDEX|VIEW))\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)


def _extract_generic_units(path: str, text: str, is_test: bool) -> list[ASTUnit]:
    """针对 TypeScript/JS/Java/Go/SQL/Markdown 的结构边界切块（按声明或章节完整提取）。"""
    lines = source_lines(text)
    if not lines:
        return []
    low = path.lower()
    is_doc = low.endswith(DOC_SUFFIXES)
    anchors: list[tuple[int, str]] = []
    for idx, line in enumerate(lines):
        if is_doc and line.startswith("#"):
            anchors.append((idx, line.lstrip("#").strip()[:60] or f"section_{idx + 1}"))
        elif not is_doc:
            m = _GENERIC_DEF_RE.match(line)
            if m:
                anchors.append((idx, m.group(1)))

    if not anchors:
        step = 50
        return [
            ASTUnit(
                path=path,
                symbol=f"block_{i + 1}",
                qualified_name=f"{path}:L{i + 1}",
                kind="doc" if is_doc else "module_block",
                line_start=i + 1,
                line_end=min(len(lines), i + step),
                code="\n".join(lines[i : i + step]),
                is_test=is_test,
            )
            for i in range(0, min(len(lines), 250), step)
        ]

    units: list[ASTUnit] = []
    for i, (start_idx, sym) in enumerate(anchors[:40]):
        next_idx = anchors[i + 1][0] if i + 1 < len(anchors) else len(lines)
        end_idx = min(next_idx, start_idx + 75)
        snippet = "\n".join(lines[start_idx:end_idx])
        units.append(
            ASTUnit(
                path=path,
                symbol=sym,
                qualified_name=sym,
                kind="doc" if is_doc else ("sql" if low.endswith(".sql") else "function"),
                line_start=start_idx + 1,
                line_end=end_idx,
                code=snippet,
                signature=lines[start_idx].strip(),
                is_test=is_test,
            )
        )
    return units


def extract_ast_units(path: str, text: str) -> list[ASTUnit]:
    """统一入口：提取单个文件的完整 AST / 结构语义块。"""
    is_test = bool(TEST_PATH_RE.search(path))
    if path.lower().endswith(".py"):
        return _extract_python_units(path, text, is_test)
    return _extract_generic_units(path, text, is_test)


def _tokenize_unit(unit: ASTUnit) -> Counter[str]:
    """提取语义块的双语词频（符号名/路径权重最高，其次 docstring 与正文）。"""
    counts: Counter[str] = Counter()
    # 符号名与路径 3x 加权
    for tok in _split_identifier(f"{unit.path} {unit.qualified_name} {unit.signature}"):
        counts[tok] += 3
    # 正文与 docstring 标识符 1x
    body_text = f"{unit.docstring}\n{unit.code}"
    for raw in re.findall(r"[A-Za-z_][A-Za-z0-9_]{1,}", body_text):
        low = raw.lower()
        counts[low] += 1
        for part in _split_identifier(low):
            if part != low:
                counts[part] += 1
    # 中文 2-gram（匹配中文注释/字符串）
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", body_text):
        for i in range(len(chunk) - 1):
            counts[chunk[i : i + 2]] += 2
    return counts


class SnapshotIndex:
    """解析结果只在一次已授权读取内复用。每条主张独立打分，不跨版本、请求或用户留存。"""

    def __init__(self, files: dict[str, str], version: str):
        self.version = version
        self._files = files.copy()
        self._units: dict[str, tuple[ASTUnit, ...]] = {}

    def units(self, path: str, content: str):
        if self._files.get(path) != content:
            raise ValueError("源码已改变，请重新读取快照")
        if path not in self._units:
            self._units[path] = tuple(extract_ast_units(path, content))
        # ASTUnit的可变部分是每条查询的分数、匹配词、邻居和可执行标记。
        return (replace(unit) for unit in self._units[path])


def gives_back(code: str) -> bool:
    """这个函数自己有没有给出结果。里面套着的小函数给出的不算。只改别处、什么都不返回的，拿来问“结果会怎样”没有答案。"""
    try:
        body = ast.parse(textwrap.dedent(code)).body
    except (SyntaxError, ValueError):
        return bool(re.search(r"\breturn\s+[^\s;}]", code))
    nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
    waiting = [n for f in body if isinstance(f, nested[:2]) for n in f.body]
    while waiting:
        node = waiting.pop()
        if isinstance(node, (ast.Yield, ast.YieldFrom)) or isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            return True
        if not isinstance(node, nested):
            waiting.extend(ast.iter_child_nodes(node))
    return False


def representatives(files: dict[str, str], *, top_k: int = 5, index: SnapshotIndex | None = None) -> list[ASTUnit]:
    """本人的描述和代码对不上词时，挑几段最值得聊的实现：有结果、有分支、被别处调用、对外公开、长短合适。

    每个文件先取三段，不够再补。没有函数的仓库退到代码块，再退到说明文档。
    """
    units = [
        unit
        for path, content in files.items()
        if content and not IGNORED_PATH_RE.search(path)
        for unit in (index.units(path, content) if index else extract_ast_units(path, content))
        if not unit.is_test
    ]
    pool = ([u for u in units if u.kind in {"function", "method"}] or [u for u in units if u.kind != "doc"] or units)
    called = Counter(callee for unit in pool for callee in unit.calls if callee != unit.symbol)

    def worth(unit: ASTUnit) -> float:
        lines = unit.line_end - unit.line_start + 1
        return (min(unit.complexity, 8) + 1.5 * min(called[unit.symbol], 3) + 2 * (not unit.symbol.startswith("_"))
                + 4 * gives_back(unit.code) + unit.has_error_handling - max(0, lines - 60) / 20)

    first, rest, taken = [], [], Counter()
    for unit in sorted(pool, key=lambda u: (-worth(u), u.path, u.line_start)):
        (first if taken[unit.path] < 3 else rest).append(unit)
        taken[unit.path] += 1
    return [*first, *rest][:top_k]


def retrieve_from_local_files(
    files: dict[str, str],
    query: str,
    *,
    top_k: int = 5,
    extra_terms: list[str] | None = None,
    include_tests: bool = False,
    index: SnapshotIndex | None = None,
) -> list[ASTUnit]:
    """对已读取的代码文件执行 AST 切片 + 双语 BM25 排序 + 1-hop 调用图邻域增强。"""
    en_terms, zh_terms = expand_bilingual_terms(query, extra_terms=extra_terms)
    query_terms = list(dict.fromkeys([*en_terms, *zh_terms]))
    example_call = re.match(r"^assert\s+([^\W\d]\w*)\s*\(", query) if "\n" not in query else None
    if not query_terms and not example_call:
        return []

    all_units: list[ASTUnit] = []
    for path, content in files.items():
        if not content or IGNORED_PATH_RE.search(path):
            continue
        for u in (index.units(path, content) if index else extract_ast_units(path, content)):
            if not include_tests and u.is_test:
                continue
            all_units.append(u)

    if not all_units:
        return []

    if example_call:
        name = example_call.group(1)
        named = [u for u in all_units if u.qualified_name == name and u.kind == "function"]
        if len(named) > 1:
            for unit in named:
                unit.complete_python_function = False
        return named[:top_k]

    # 1. BM25 统计（完整语义块级，不截断上下文）
    tokenized = [_tokenize_unit(u) for u in all_units]
    n_docs = len(all_units)
    avg_dl = sum(sum(c.values()) for c in tokenized) / max(1, n_docs)
    df: Counter[str] = Counter()
    for c in tokenized:
        for term in query_terms:
            if c.get(term, 0) > 0:
                df[term] += 1

    k1, b = 1.5, 0.75
    raw_ascii = {t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query)}

    concepts = [set(terms) for key, terms in BILINGUAL_CONCEPT_LEXICON.items() if key in query]
    for unit, tf in zip(all_units, tokenized, strict=True):
        dl = max(1, sum(tf.values()))
        score = 0.0
        matched: list[str] = []
        for term in query_terms:
            freq = tf.get(term, 0)
            if freq <= 0:
                continue
            matched.append(term)
            idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
            bm25 = idf * (freq * (k1 + 1.0)) / (freq + k1 * (1.0 - b + b * dl / max(1.0, avg_dl)))
            # 用户原话中明确出现的英文符号给予 2.2x 强锚定加权
            if term in raw_ascii:
                bm25 *= 2.2
            score += bm25

        # 文档/纯模块块适度降权，函数/方法实现优先
        if unit.kind == "doc":
            score *= 0.35
        elif unit.kind in {"function", "method"}:
            score *= 1.15
            # 多词同时命中的语义块给予覆盖度奖励（精准定位核心实现而非碰巧出现单个通用词）
            if len(matched) >= 3:
                score *= 1.0 + 0.12 * min(len(matched), 8)

        # 人明确给出的概念在声明处命中，比正文或注释中顺带提到更有定位意义。
        declaration = set(_split_identifier(unit.qualified_name))
        anchored = sum(bool(group & declaration) for group in concepts)
        if anchored:
            score *= 1 + 0.28 * min(anchored, 3)
        unit.score = score
        unit.matched_terms = tuple(matched[:12])

    # 2. 双向调用图传播（Caller ↔ Callee）：若 A 调用 B 且至少一方命中，传播邻域语义并记录调用边
    by_symbol: dict[str, list[ASTUnit]] = {}
    callers_of: dict[str, list[ASTUnit]] = {}
    for u in all_units:
        by_symbol.setdefault(u.symbol, []).append(u)
        for callee in u.calls:
            callers_of.setdefault(callee, []).append(u)

    for u in all_units:
        if u.score <= 0:
            continue
        neighbors: list[str] = []
        # 下游 Callee 传播
        for callee in u.calls:
            targets = by_symbol.get(callee)
            if not targets:
                continue
            best_target = max(targets, key=lambda x: x.score)
            if best_target is u:
                continue
            if best_target.score > 0:
                neighbors.append(f"calls → {best_target.path}:{best_target.qualified_name}")
                u.score += 0.14 * best_target.score
                best_target.score += 0.10 * u.score
        # 上游 Caller 传播（保留分支条件守卫！）
        for caller in callers_of.get(u.symbol, [])[:4]:
            if caller is u:
                continue
            if caller.score > 0:
                neighbors.append(f"called_by ← {caller.path}:{caller.qualified_name}")
                caller.score += 0.10 * u.score
        u.call_neighbors = tuple(dict.fromkeys(neighbors))[:6]

    ranked = sorted([u for u in all_units if u.score > 0], key=lambda u: (-u.score, u.path, u.line_start))
    # 防止同一文件的重叠或冗余小块挤占全部 top_k，保留高价值实现多样性
    selected: list[ASTUnit] = []
    per_file: Counter[str] = Counter()
    for u in ranked:
        if per_file[u.path] >= 3 and len(ranked) > top_k:
            continue
        selected.append(u)
        per_file[u.path] += 1
        if len(selected) >= top_k:
            break
    return selected


# Paper Armor 静态漏洞/纸面防御模式检测
_PAPER_ARMOR_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "bare_except_swallow",
        re.compile(r"except(?:\s+\w+)?\s*:\s*\n\s*(?:pass|return\s+None|return\s+\{\}|return\s+\[\])", re.MULTILINE),
        "存在吞异常（except 后直接 pass / 返回空值），故障时可能掩盖真实失败状态",
    ),
    (
        "negative_status_filter",
        re.compile(r"status['\"]?\]?\s*!=\s*['\"](?:revoked|deleted|failed)['\"]", re.IGNORECASE),
        "采用负向状态排除（!=）而非白名单（== 'active'/'committed'），新增终态或草稿态易产生数据泄漏",
    ),
    (
        "no_timeout_http",
        re.compile(r"requests\.(?:get|post|put|delete)\([^)]*\)", re.IGNORECASE),
        "检测到同步 HTTP 调用，需核查是否显式设置了 connect/read timeout 及重试退避上限",
    ),
    (
        "commit_after_dispatch",
        re.compile(r"(?:enqueue|dispatch|publish|send_message)[\s\S]{0,160}\.commit\(", re.IGNORECASE),
        "疑似在数据库事务 commit 之前先投递了外部消息/队列，崩溃或回滚时易出现幽灵任务",
    ),
)


def audit_claim_evidence(
    claim: str,
    units: list[ASTUnit],
    *,
    has_benchmark_files: bool = False,
    has_test_files: bool = False,
) -> ClaimAuditResult:
    """对（主张, 检索到的 AST 证据）执行三类高杀伤力体检诊断。"""
    en_terms, _ = expand_bilingual_terms(claim)
    code_units = [u for u in units if u.kind != "doc" and not u.is_test]
    quant_matches = QUANTITATIVE_CLAIM_RE.findall(claim)

    # 1. Ghost Claim（幽灵主张）：无实现源码，或声称具体量化性能提升但无基准/压测证据
    if not code_units:
        return ClaimAuditResult(
            claim=claim,
            risk_type="insufficient_evidence",
            severity="low",
            headline="缺少可核对的实现源码",
            findings=["请关联包含该实现的仓库或定位对应文件，再核对这条主张。"],
            expanded_terms=en_terms,
            top_units=units[:3],
        )

    top = code_units[0]
    if quant_matches:
        return ClaimAuditResult(
            claim=claim,
            risk_type="ghost_claim",
            severity="high",
            headline=f"待核对测量结果（{'、'.join(quant_matches[:2])}）",
            findings=[
                f"已定位相关实现 `{top.path}:{top.qualified_name}` (L{top.line_start}-{top.line_end})，但静态代码无法证明“{quant_matches[0]}”这一量化收益。",
                "已发现基准相关文件，仍需核对对应运行结果。" if has_benchmark_files else "本次未找到基准文件。请补充这项指标的前后测量结果。",
            ],
            expanded_terms=en_terms,
            top_units=code_units[:3],
        )

    # 2. Paper Armor（纸面防御）：仅审查 Top-1 核心实现自身的高危模式，避免被低相关邻近函数信号串味
    armor_signals: list[str] = []
    for _code_name, pattern, desc in _PAPER_ARMOR_PATTERNS:
        if pattern.search(top.code):
            if _code_name == "no_timeout_http" and "timeout" in top.code:
                continue
            armor_signals.append(f"`{top.path}:{top.qualified_name}`：{desc}")

    if armor_signals:
        return ClaimAuditResult(
            claim=claim,
            risk_type="paper_armor",
            severity="high",
            headline="纸面防御预警：已找到实现代码，但存在高危边界/可靠性隐患",
            findings=[
                f"核心实现位于 `{top.path}:{top.qualified_name}` (L{top.line_start}-{top.line_end})。",
                *armor_signals,
                "建议立即通过反事实变异追问验证你对异常边界与状态一致性的真实掌控。",
            ],
            paper_armor_signals=armor_signals,
            expanded_terms=en_terms,
            top_units=code_units[:3],
        )

    # 3. Vibe-Coding Blindspot（AI 生成盲区）：高复杂度实现但缺测试/注释支撑
    if top.complexity >= 6 and not has_test_files:
        return ClaimAuditResult(
            claim=claim,
            risk_type="vibe_blindspot",
            severity="medium",
            headline=f"高复杂度盲区预警：核心逻辑圈复杂度达 {top.complexity} 且缺少对应测试",
            findings=[
                f"实现 `{top.path}:{top.qualified_name}` (L{top.line_start}-{top.line_end}) 包含较多条件分支与状态跳转。",
                "在 AI 辅助编码场景下，此类复杂分支最容易被面试官通过“改一行条件会怎样”的穿透问题问倒。",
            ],
            expanded_terms=en_terms,
            top_units=code_units[:3],
        )

    # 4. Verified Implementation（实现可核对，适合进入深度架构/反事实追问）
    return ClaimAuditResult(
        claim=claim,
        risk_type="source_candidate",
        severity="low",
        headline=f"候选源码：`{top.path}:{top.qualified_name}` (L{top.line_start}-{top.line_end})",
        findings=[
            f"本次检索返回 {len(code_units)} 段候选源码（排名第一的符号 `{top.qualified_name}`）。",
            "请核对返回值、分支条件及调用的依赖，再判断源码是否支持所述行为。",
        ],
        expanded_terms=en_terms,
        top_units=code_units[:3],
    )
