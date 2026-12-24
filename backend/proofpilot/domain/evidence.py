"""读取公开代码托管平台的固定版本，使用双语 AST 代码图谱检索与主张体检（ProofPilot 2.0）。"""

from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import replace
from urllib.parse import quote, urlsplit

from proofpilot.domain import mind_sources
from proofpilot.domain.counterfactual import generate_counterfactual_probes
from proofpilot.domain.repository_adapters import adapter_for
from proofpilot.domain.repository_reads import read_selected
from proofpilot.domain.retrieval import (
    ASTUnit,
    audit_claim_evidence,
    representatives,
    retrieve_from_local_files,
    route_repository_files,
    source_lines,
)
from proofpilot.domain.retrieval.bilingual_ast import SnapshotIndex
from proofpilot.domain.retrieval.llm_decomposer import expand_query_bilingual_llm
from proofpilot.domain.studio_budget import sum_tokens


def repository_identity(url: str) -> tuple[str, str, str]:
    """仅接受公开平台的仓库根地址，拒绝凭据、端口和任意路径。"""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"github.com", "atomgit.com", "gitee.com", "gitcode.com"}
        or parsed.port
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("请使用 GitHub、Gitee、GitCode 或 AtomGit 的 HTTPS 公开仓库根地址")
    match = re.fullmatch(r"/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?", parsed.path)
    if not match:
        raise ValueError("仓库地址应为 https://平台/拥有者/仓库名")
    owner, name = match.groups()
    name = name.removesuffix(".git")
    if owner in {".", ".."} or name in {"", ".", ".."}:
        raise ValueError("仓库地址无效")
    return ("atomgit.com" if parsed.hostname == "gitcode.com" else parsed.hostname), owner, name


MAX_FILE_BYTES = 260_000
MAX_FILES_SCANNED = 25
MAX_EVIDENCE = 8
EXCERPT_WINDOW = 18
EXCERPT_LIMIT = 4200
EVIDENCE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".java", ".go", ".sql", ".md")


def _select_candidates(entries: list[dict], terms: list[str], *, query: str = "") -> list[dict]:
    """使用全仓双语路由筛选高相关实现文件（兼容旧签名）。"""
    effective_query = query or " ".join(terms)
    return route_repository_files(entries, effective_query, max_files=60, max_file_bytes=MAX_FILE_BYTES, extra_terms=terms)


def _contains_secret(text: str) -> bool:
    return bool(re.search(r"(?i)(api[_-]?key|password|secret|token)\s*[:=]\s*['\"][^'\"]{8,}", text))


def _excerpt(lines: list[str], match_line: int | None, path: str) -> tuple[int, int, str] | None:
    """兼容旧单测窗口摘录接口；含疑似密钥的片段整体丢弃。"""
    start = max(0, (match_line or 0) - 3)
    end = min(len(lines), start + EXCERPT_WINDOW)
    excerpt = "\n".join(lines[start:end])[:EXCERPT_LIMIT]
    if not excerpt.strip() or _contains_secret(excerpt):
        return None
    return start + 1, start + len(excerpt.splitlines()), excerpt


def _symbols(path: str, text: str, lines: list[str]) -> list[dict]:
    """提取 Python/Java 的声明候选。"""
    if path.endswith(".py"):
        try:
            return [
                {"name": node.name, "line": node.lineno, "kind": type(node).__name__}
                for node in ast.walk(ast.parse(text))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            ][:50]
        except SyntaxError:
            return []
    if path.endswith(".java"):
        return [
            {"name": match.group(1), "line": index + 1, "kind": "Java declaration candidate"}
            for index, line in enumerate(lines)
            if (match := re.search(r"\b(?:class|interface|enum)\s+(\w+)", line))
        ][:50]
    return []


async def snapshot(url: str, claim: str, *, individual_claims: list[str] | None = None, model_terms: bool = True) -> dict:
    """获取固定 commit 快照，执行全仓双语 AST-Graph 检索、主张体检与反事实变异探针生成。"""
    host, owner, name = repository_identity(url)
    adapter = adapter_for(host)
    # 扩词只在本次授权快照内复用。同一句再次命中不重复计算模型消耗。
    expanded = {}

    async def terms_for(text):
        if model_terms:
            if text in expanded:
                return expanded[text], {"mode": "snapshot", "query_tokens": 0}
            terms, usage = await expand_query_bilingual_llm(text, repo_hint=f"{owner}/{name}")
            expanded[text] = terms
            return terms, usage
        from proofpilot.domain.retrieval.bilingual_ast import expand_bilingual_terms
        return expand_bilingual_terms(text)[0], {"mode": "lexicon", "query_tokens": 0}

    en_terms, meta = await terms_for(claim)
    query_tokens = [meta.get("query_tokens")]
    terms = en_terms[:28]

    async with adapter.client() as client:
        commit = await adapter.head_commit(adapter.json_client(client, authorized=False), owner, name)
        reader = adapter.json_client(client, authorized=True)
        tree = await adapter.list_tree(reader, owner, name, commit, terms)
        all_entries = tree["tree"]
        routed = route_repository_files(
            all_entries,
            claim,
            max_files=MAX_FILES_SCANNED,
            max_file_bytes=MAX_FILE_BYTES,
            extra_terms=terms,
        )

        has_benchmark = any(re.search(r"bench|perf|loadtest|locust|k6", str(e.get("path", "")), re.I) for e in all_entries)
        has_tests = any(re.search(r"(^|/)tests?/|test_[^/]+\.py|\.spec\.[jt]s$", str(e.get("path", "")), re.I) for e in all_entries)

        file_texts: dict[str, str] = {}
        file_hashes: dict[str, str] = {}
        file_symbols: dict[str, list[dict]] = {}
        scanned = 0
        unread = []
        blobs = await read_selected(adapter, reader, host, owner, name, commit, routed)
        for item, raw in zip(routed, blobs, strict=True):
            if raw is None or len(raw) > MAX_FILE_BYTES:
                unread.append({"path": item["path"], "reason": "unavailable" if raw is None else "too_large"})
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                unread.append({"path": item["path"], "reason": "encoding"})
                continue
            scanned += 1
            path = item["path"]
            file_texts[path] = text
            file_hashes[path] = hashlib.sha256(raw).hexdigest()
            file_symbols[path] = _symbols(path, text, text.splitlines())

    index = SnapshotIndex(file_texts, commit)
    units = retrieve_from_local_files(file_texts, claim, top_k=MAX_EVIDENCE, index=index)
    audit = audit_claim_evidence(claim, units, has_benchmark_files=has_benchmark, has_test_files=has_tests)

    evidence: list[dict] = []
    # 对得上词的片段不够时，用代表性的实现补满，别只盯着碰巧对上的一段。补的只供提问，上面的核对只看对得上的。
    found = {(u.path, u.line_start) for u in units}
    extra = [u for u in representatives(file_texts, top_k=MAX_EVIDENCE, index=index) if (u.path, u.line_start) not in found]
    for u in [*units, *extra][:MAX_EVIDENCE]:
        if _contains_secret(u.code):
            continue
        evidence.append(
            {
                "symbols": file_symbols.get(u.path, []),
                "symbol": u.qualified_name,
                "kind": u.kind,
                "calls": list(u.calls[:12]),
                "call_neighbors": list(u.call_neighbors[:5]),
                "complexity": u.complexity,
                "matched_terms": list(u.matched_terms[:10]),
                "score": round(u.score, 4),
                "path": u.path,
                "commit": commit,
                "line_start": u.line_start,
                "line_end": u.line_end,
                "excerpt": u.code[:EXCERPT_LIMIT],
                "sha256": file_hashes.get(u.path, ""),
                "url": f"https://{host}/{owner}/{name}/blob/{commit}/{quote(u.path, safe='/')}#L{u.line_start}-L{u.line_end}",
                "status": "candidate",
            }
        )

    claim_audits = []
    for statement in individual_claims or []:
        extra_terms, meta = await terms_for(statement)
        query_tokens.append(meta.get("query_tokens"))
        source_units = _pinned_units(file_texts, statement, extra_terms=extra_terms, index=index)
        assessment = audit_claim_evidence(statement, source_units, has_benchmark_files=has_benchmark, has_test_files=has_tests)
        claim_audits.append(assessment.to_dict(commit=commit, repo_url=f"https://{host}/{owner}/{name}"))

    probes = generate_counterfactual_probes(evidence, max_probes=3)
    return {
        "url": url,
        "platform": host,
        "repository": f"{owner}/{name}",
        "commit": commit,
        "scanned_files": scanned,
        "unread_files": unread,
        "candidate_files": len(routed),
        "total_tree_files": len(all_entries),
        "truncated": bool(tree["truncated"]),
        "retrieval_mode": "bilingual_ast_graph_v2",
        "query_tokens": sum_tokens(query_tokens),
        "evidence": evidence,
        "claim_audit": audit.to_dict(commit=commit, repo_url=f"https://{host}/{owner}/{name}"),
        **({"claim_audits": claim_audits} if individual_claims is not None else {}),
        "counterfactual_probes": [p.to_dict() for p in probes],
        "functions": mind_sources.pick(file_texts, {(e["path"], e["symbol"]) for e in evidence if e["matched_terms"]}),
        "scope": (f"按固定版本读取{scanned}/{len(routed)}个候选文件。"
                  + ("平台目录有截断。" if tree["truncated"] else "")
                  + "仅就已读片段提供依据，不能推断未读文件中的实现。"),
    }


def audit_source_file(name: str, text: str, claims: list[str]) -> list[dict]:
    """仅用当前实例的解析器核对用户选定文件中的主张。"""
    files = {name: text.removeprefix("\ufeff")}
    audits = []
    index = SnapshotIndex(files, hashlib.sha256(text.encode()).hexdigest())
    for claim in claims:
        units = _pinned_units(files, claim, include_tests=True, index=index)
        audit = audit_claim_evidence(claim, units, has_benchmark_files=False, has_test_files=any(u.is_test for u in units))
        audits.append(audit.to_dict(commit=""))
    return audits


def _pinned_units(
    files: dict[str, str], claim: str, *, extra_terms: list[str] | None = None, include_tests: bool = False,
    index: SnapshotIndex | None = None,
) -> list[ASTUnit]:
    """按行从输入原文取摘录，排除检索器添加的标题、过长行与含凭据的摘录。"""
    units = []
    for match in retrieve_from_local_files(files, claim, top_k=3, extra_terms=extra_terms, include_tests=include_tests, index=index):
        lines = source_lines(files[match.path])
        excerpt = "\n".join(lines[match.line_start - 1 : match.line_end])
        if not excerpt or _contains_secret(excerpt):
            continue
        if len(excerpt) > EXCERPT_LIMIT:
            last_break = excerpt.rfind("\n", 0, EXCERPT_LIMIT + 1)
            if last_break < 1:
                continue
            excerpt = excerpt[:last_break]
        end = match.line_start + excerpt.count("\n")
        units.append(replace(
            match, code=excerpt, line_end=end,
            complete_python_function=match.complete_python_function and end == match.line_end,
        ))
    return units
