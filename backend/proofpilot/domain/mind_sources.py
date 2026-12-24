"""从已授权的源码里挑出值得问的函数，并切成能单独执行的片段，随扫描记录一起保存。"""

from __future__ import annotations

import ast
import json
import re
from functools import cache
from importlib.resources import files

from mindiff import NotAskable, list_functions
from mindiff.analysis import cut

from proofpilot.domain.retrieval import gives_back

KEEP = 14
PER_FILE = 4
SLICE_LIMIT = 9000
BOM = chr(0xFEFF)
_SECRET = re.compile(r"(?i)(api[_-]?key|password|secret|token)\s*[:=]\s*['\"][^'\"]{8,}")
_SKIP = re.compile(r"(^|/)(tests?|docs?|examples?|migrations?|vendor|third_party)/|(^|/)(test_|conftest|setup\.py)|_test\.py$", re.I)


@cache
def samples() -> dict[str, dict]:
    """随引擎带的示例代码。families是这段代码里能问出哪几类误解。"""
    folder = files("mindiff") / "corpus"
    index = folder / "index.json"
    if not index.is_file():
        return {}
    rows = json.loads(index.read_text(encoding="utf-8"))
    return {row["name"]: {**row, "source": (folder / row["file"]).read_text(encoding="utf-8")} for row in rows}


def pick(files: dict[str, str], cited: set[tuple[str, str]] = frozenset(), limit: int = KEEP) -> list[dict]:
    """行为越丰富越靠前，与本人主张有关的优先。含疑似密钥的片段整体不收。"""
    rows = []
    for path, raw in files.items():
        if not path.endswith(".py") or _SKIP.search(path):
            continue
        text = raw.removeprefix(BOM)
        try:
            listed = list_functions(text)
        except NotAskable:
            continue
        for place, item in enumerate(listed[:limit]):
            try:
                piece = cut(text, item["name"])
            except NotAskable:
                continue
            if len(piece.text) > SLICE_LIMIT or _SECRET.search(piece.text):
                continue
            leaf = item["name"].rsplit(".", 1)[-1]
            own = "\n".join(text.splitlines()[item["line_start"] - 1:item["line_end"]])
            # 什么都不返回的排在最后，问“结果会怎样”没有答案。每个文件先取几段，代码只有一两个文件时再往下补。
            rows.append(((not gives_back(own), leaf.startswith("_"), place >= PER_FILE), {
                "path": path, "entry": item["name"], "line": item["line_start"], "lines": item["lines"], "weight": item["weight"],
                "summary": item["summary"], "source": piece.text,
                "cited": any(path == p and leaf == s.rsplit(".", 1)[-1] for p, s in cited),
            }))
    rows.sort(key=lambda r: (r[0][0], not r[1]["cited"] or r[0][1], r[0][2], r[0][1], -min(r[1]["weight"], 14), r[1]["lines"], r[1]["path"]))
    return [row for _, row in rows[:limit]]


def _whole(excerpt: str) -> str | None:
    """旧扫描只留了摘录。只有恰好是一个完整函数的摘录才能拿来执行。"""
    try:
        tree = ast.parse(excerpt)
    except (SyntaxError, ValueError):
        return None
    if len(tree.body) == 1 and isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        return tree.body[0].name
    return None


def from_scan(scan: dict) -> list[dict]:
    """读取扫描记录里的可问函数。没有专门保存时，从完整的函数摘录里还原。"""
    if scan.get("functions"):
        return scan["functions"]
    seen, rows = set(), []
    spans = [span for audit in scan.get("audits", ()) for span in audit.get("evidence", ())]
    for span in spans:
        text = span.get("excerpt") or ""
        name = _whole(text) if str(span.get("path", "")).endswith(".py") else None
        if name is None or (span["path"], name) in seen or _SECRET.search(text):
            continue
        seen.add((span["path"], name))
        try:
            item = next((f for f in list_functions(text) if f["name"] == name), None)
        except NotAskable:
            continue
        if item:
            rows.append({"path": span["path"], "entry": name, "line": span.get("line_start") or 1, "lines": item["lines"],
                         "weight": item["weight"], "summary": item["summary"], "source": text + "\n", "cited": True})
    rows.sort(key=lambda r: -r["weight"])
    return rows[:KEEP]
