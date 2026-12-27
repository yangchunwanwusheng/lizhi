"""从已授权的源码里挑出值得问的函数，并切成能单独执行的片段，随扫描记录一起保存。"""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from functools import cache
from importlib.resources import files

from mindiff import NotAskable, list_functions
from mindiff.analysis import cut

from proofpilot.domain.retrieval import gives_back
from proofpilot.domain.retrieval.bilingual_ast import BILINGUAL_CONCEPT_LEXICON

KEEP = 14
PER_FILE = 4
SLICE_LIMIT = 9000
BOM = chr(0xFEFF)
_SECRET = re.compile(r"(?i)(api[_-]?key|password|secret|token)\s*[:=]\s*['\"][^'\"]{8,}")
_SKIP = re.compile(r"(^|/)(tests?|docs?|examples?|migrations?|vendor|third_party)/|(^|/)(test_|tests?\.py$|conftest|setup\.py)|_test\.py$", re.I)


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
        place = 0  # 只数真的收下的。太长、切不出来的不占名额
        for item in listed:
            if place >= limit:
                break
            try:
                piece = cut(text, item["name"], SLICE_LIMIT)
            except NotAskable:
                continue
            if len(piece.text) > SLICE_LIMIT or _SECRET.search(piece.text):
                continue
            leaf = item["name"].rsplit(".", 1)[-1]
            own = "\n".join(text.splitlines()[item["line_start"] - 1:item["line_end"]])
            # 什么都不返回的排在最后，问“结果会怎样”没有答案。每个文件先取几段，代码只有一两个文件时再往下补。
            rows.append(((not gives_back(own), leaf.startswith("_"), place >= PER_FILE), {
                # line是摆出来的代码从哪行起。和真正干活的那个函数一起摆时，它自己在at那一行，整段到last为止
                "path": path, "entry": item["name"], "line": piece.origin_line, "at": item["line_start"], "last": piece.origin_line + piece.last_line - piece.first_line, "lines": item["lines"], "weight": item["weight"],
                "summary": item["summary"], "source": piece.text, "inner": piece.inner,
                "cited": any(path == p and s.rsplit(".", 1)[-1] in (leaf, piece.inner.rpartition(".")[2]) for p, s in cited if s),
            }))
            place += 1
    # 不对外的那个，已经能从调用它的函数那里一起看，就不单列
    shells = {(r["path"], r["inner"]) for _, r in rows if r["inner"]}
    rows = [r for r in rows if not (r[0][1] and (r[1]["path"], r[1]["entry"]) in shells)]
    rows.sort(key=lambda r: (r[0][0], not r[1]["cited"] or r[0][1], r[0][2], r[0][1], -min(r[1]["weight"], 14), r[1]["lines"], r[1]["path"]))
    return [row for _, row in rows[:limit]]


_THIS = r"(?:这一?|那一?)?(?:个|块|段|部分)?(?:函数|方法|装饰器|逻辑|代码|模块|那块|这块|那段|这段|那个|这个|部分)"
_POINTED = re.compile(rf"^\s*(?:的|里的?)?\s*{_THIS}|^\s*(?:这|那)一?(?:个|块|段|部分)")
_FILLER = {"call", "do", "run", "get", "with", "handle", "handler", "internal", "inner", "impl", "func", "function", "wrapper", "decorator", "helper", "sync", "async"}
_TOPICS = re.compile("|".join(sorted(map(re.escape, BILINGUAL_CONCEPT_LEXICON), key=len, reverse=True)))


def _words(name: str) -> list[str]:
    """retry_call、RetryCall、__retry_internal拆成一个个词。"""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)]


def _stem(word: str) -> str:
    for _ in range(2):  # retries、retrying、retry都是一回事
        word = re.sub(r"(?<=[a-z]{3})(?:ies|ing|ed|es|e|s|y)$", "", word)
    return word


@cache
def _topic(name: str) -> tuple[set[str], set[str]]:
    """中文说法对应的英文词：全部的，和最贴切的那几个。另一个说法的头一个词不算，“重复”就不会指到retry。"""
    english = BILINGUAL_CONCEPT_LEXICON[name]
    heads = {_stem(w) for key, row in BILINGUAL_CONCEPT_LEXICON.items() if key != name for w in _words(row[0])}
    first = {_stem(w) for w in _words(english[0])}
    return {_stem(w) for row in english for w in _words(row)}, first | {_stem(w) for row in english[1:3] for w in _words(row)} - heads


def _mentions(functions: list[dict], text: str, *, exact: bool = False) -> dict[int, int]:
    """话里提到了哪几个函数，各几次。只留最有把握的那一档：连类名一起写出来的，原样写出名字的，把名字念成几个词的，
    最后是“重试那块”这样指着一段代码说它是干什么的，这时名字里不能还有别的意思，缓存那块不会指到clear_cache。"""
    found = []
    for i, item in enumerate(functions):
        names = [item["entry"], *([item["inner"]] if item.get("inner") else [])]
        for full in names:
            name, words = full.rpartition(".")[2], _words(full.rpartition(".")[2])
            if "." in full:
                found += [(*m.span(), 5, i) for m in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(full)}(?![A-Za-z0-9_])", text)]
            for m in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text):
                if len(name) > 3 or re.match(r"\s*(?:\(|(?:这个|那个)?(?:函数|方法|装饰器))", text[m.end():]):
                    found.append((*m.span(), 4, i))
            if exact:
                continue
            if len(words) > 1:
                said = r"[\s_\-.]*".join(map(re.escape, words))
                found += [(*m.span(), 3, i) for m in re.finditer(rf"(?<![A-Za-z0-9_]){said}(?![A-Za-z0-9_])", text, re.I)]
            core = {_stem(w) for w in words if w not in _FILLER}
            if len(core) == 1:
                found += [(*m.span(), 2, i) for m in re.finditer(r"[A-Za-z]{3,}", text) if _POINTED.match(text[m.end():]) and {_stem(m.group().lower())} == core]
            for m in _TOPICS.finditer(text):
                every, main = _topic(m.group())
                if core and core <= every and core & main and _POINTED.match(text[m.end():]):
                    found.append((*m.span(), 1, i))
    # 说的是retry call，就不再算提到了retry
    found = {f for f in found if not any(o[0] <= f[0] and f[1] <= o[1] and o[1] - o[0] > f[1] - f[0] for o in found)}
    best = max((f[2] for f in found), default=0)
    return Counter(i for _, _, i in {(a, b, i) for a, b, sure, i in found if exact or sure == best})


def named_functions(functions: list[dict], answer: str) -> list[dict]:
    """只取回答里明确写出名字的函数。提到某项技术或做法，不足以换掉屏幕上的代码。"""
    return [functions[i] for i in sorted(_mentions(functions, answer, exact=True))]


def same_work(items: list[dict]) -> dict | None:
    """几个函数是不是同一回事：同一个函数存了几份，或者都把活交给同一个、连默认值都一样。"""
    first = items[0]
    if all((x["path"], x["entry"], x["source"]) == (first["path"], first["entry"], first["source"]) for x in items):
        return first
    if not first.get("inner") or any((x["path"], x.get("inner")) != (first["path"], first["inner"]) for x in items):
        return None
    usual = [_defaults(x) for x in items]
    return first if all(a[k] == b[k] for a in usual for b in usual for k in a.keys() & b.keys()) else None


def _defaults(item: dict) -> dict[str, str]:
    leaf = item["entry"].rpartition(".")[2]
    node = next((n for n in ast.walk(ast.parse(item["source"])) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == leaf), None)
    if node is None:
        return {}
    args = [*node.args.posonlyargs, *node.args.args]
    pairs = [*zip(args[len(args) - len(node.args.defaults):], node.args.defaults, strict=True), *zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)]
    return {a.arg: ast.unparse(d) for a, d in pairs if d is not None}


def spoken(functions: list[dict], question: str, answer: str) -> dict | None:
    """这一问一答在说哪个函数。问的和答的都点了名，取两边都有的；只有一边点了名，取说得最多的。分不出就返回None，不猜。"""
    asked, said = _mentions(functions, question), _mentions(functions, answer)
    if asked and said:
        rows = {i: said[i] for i in said if i in asked} or dict.fromkeys([*asked, *said], 1)
    else:
        rows = said or asked
    return same_work([functions[i] for i in sorted(rows) if rows[i] == max(rows.values())]) if rows else None


def _whole(excerpt: str) -> str | None:
    """旧扫描只留了摘录。只有恰好是一个完整函数的摘录才能拿来执行。"""
    try:
        tree = ast.parse(excerpt)
    except (SyntaxError, ValueError):
        return None
    if len(tree.body) == 1 and isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        return tree.body[0].name
    return None


def _own_line(row: dict) -> int:
    """早先存下来的只记了整段从哪行起。两个函数在段里隔几行，原文件里就隔几行。"""
    try:
        at = {f["name"]: f["line_start"] for f in list_functions(row["source"])}
    except NotAskable:
        return row["line"]
    return row["line"] + max(0, at.get(row["entry"], 0) - at.get(row["inner"], 0)) if row["entry"] in at and row["inner"] in at else row["line"]


def from_scan(scan: dict) -> list[dict]:
    """读取扫描记录里的可问函数。没有专门保存时，从完整的函数摘录里还原。"""
    if scan.get("functions"):
        return [row if "at" in row or not row.get("inner") else {**row, "at": _own_line(row)} for row in scan["functions"]]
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
