"""从源码中选出值得问的函数，并切出能单独运行的最小片段。"""

import ast
import builtins
import re
from dataclasses import dataclass, field

from mindiff.messages import Explained
from mindiff.runner import LIST_METHODS, assigned, is_service

MAX_SOURCE = 200_000
MAX_FUNCTION_LINES = 140


class NotAskable(Explained):
    """这段代码暂时问不出可靠的问题。信息直接展示给用户。"""


@dataclass
class Slice:
    text: str
    entry: str
    first_line: int
    """目标函数在切片中的起始行（含装饰器之后的def行）。"""
    origin_line: int
    """目标函数在原文件中的起始行。"""
    last_line: int = 0
    helpers: list[str] = field(default_factory=list)

    @property
    def function_text(self) -> str:
        return "\n".join(self.text.splitlines()[self.first_line - 1 : self.last_line])


def parse(source: str) -> ast.Module:
    if len(source) > MAX_SOURCE:
        raise NotAskable("too_big")
    try:
        return ast.parse(source)
    except SyntaxError as error:
        raise NotAskable("syntax", line=error.lineno or "?") from error
    except (ValueError, RecursionError) as error:
        raise NotAskable("unparsable") from error


def _walk_functions(tree):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node, None
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{node.name}.{item.name}", item, node


def _weight(node) -> int:
    """分支、循环、异常处理和对外调用越多，越可能存在没意识到的行为。"""
    score = 0
    for item in ast.walk(node):
        if isinstance(item, (ast.If, ast.IfExp, ast.While, ast.For, ast.AsyncFor, ast.comprehension)):
            score += 2
        elif isinstance(item, (ast.Try, ast.ExceptHandler, ast.Raise)):
            score += 2
        elif isinstance(item, (ast.Compare, ast.BoolOp)):
            score += 1
        elif isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute):
            score += 1
    return score


def list_functions(source: str) -> list[dict]:
    """列出可以发问的函数，按行为丰富程度排序。"""
    tree = parse(source)
    rows = []
    for name, node, owner in _walk_functions(tree):
        leaf = name.rsplit(".", 1)[-1]
        if leaf.startswith("__") and leaf != "__call__":
            continue
        lines = node.end_lineno - node.lineno + 1
        if lines > MAX_FUNCTION_LINES:
            continue
        weight = _weight(node)
        if weight < 2:
            continue
        doc = (ast.get_docstring(node) or "").strip().splitlines()
        rows.append({
            "name": name, "line_start": node.lineno, "line_end": node.end_lineno, "lines": lines, "weight": weight,
            "summary": doc[0][:80] if doc else "", "is_async": isinstance(node, ast.AsyncFunctionDef),
            "owner": owner.name if owner else "",
        })
    rows.sort(key=lambda r: (-min(r["weight"], 14), r["line_start"]))
    return rows


def cut(source: str, entry: str) -> Slice:
    """保留目标函数和它依赖的顶层定义，其余代码不带入执行环境。"""
    tree = parse(source)
    lines = source.splitlines()
    top = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            top[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            top.update({name.id: node for name, _ in assigned(node)})
    owner, _, leaf = entry.rpartition(".")
    root = owner or leaf
    if root not in top or not isinstance(top[root], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        raise NotAskable("not_found", entry=entry)
    needed, todo = set(), [root]
    while todo:
        name = todo.pop()
        if name in needed:
            continue
        needed.add(name)
        for item in ast.walk(top[name]):
            if isinstance(item, ast.Name) and item.id in top and item.id not in needed:
                todo.append(item.id)
    parts, first, origin, last = [], 0, 0, 0

    def emit(node):
        nonlocal first, origin, last
        begin = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
        offset = len(parts) - begin + 1
        target = None
        if owner and node is top.get(owner):
            target = next((n for n in node.body if getattr(n, "name", None) == leaf), None)
        elif not owner and node is top.get(leaf):
            target = node
        parts.extend(lines[begin - 1 : node.end_lineno])
        if target is not None:
            first, origin, last = target.lineno + offset, target.lineno, target.end_lineno + offset
        parts.append("")

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            emit(node)
        elif isinstance(node, (ast.Try, ast.If)):
            for item in node.body:
                if isinstance(item, (ast.Import, ast.ImportFrom)):
                    segment = ast.get_source_segment(source, item)
                    if segment:
                        parts.extend(segment.splitlines())
        else:
            names = [n.id for n, _ in assigned(node)] if isinstance(node, (ast.Assign, ast.AnnAssign)) else [getattr(node, "name", None)]
            if any(n in needed and top.get(n) is node for n in names):
                emit(node)
    if not first:
        raise NotAskable("not_found", entry=entry)
    text = "\n".join(parts) + "\n"
    return Slice(text, entry, first, origin, last, sorted(needed - {root}))


def target_node(tree, entry):
    owner, _, leaf = entry.rpartition(".")
    for name, node, _ in _walk_functions(tree):
        if name == entry or (not owner and name == leaf):
            return node
    raise NotAskable("not_found", entry=entry)


_SIMPLE = {"int": "int", "float": "float", "str": "str", "bool": "bool"}
_LISTS = {"list", "List", "Sequence", "Iterable", "tuple", "Tuple", "set", "Set", "Iterator", "Collection"}
_DICTS = {"dict", "Dict", "Mapping", "MutableMapping", "defaultdict"}


def _annotate(path, note, hints, classes, depth=0):
    """类型标注决定替身的具体形态。看不懂的标注交给运行时推断。"""
    if note is None or depth > 3:
        return
    if isinstance(note, ast.Constant) and isinstance(note.value, str):
        try:
            note = ast.parse(note.value, mode="eval").body
        except SyntaxError:
            return
    if isinstance(note, ast.BinOp) and isinstance(note.op, ast.BitOr):
        sides = [note.left, note.right]
        real = [s for s in sides if not (isinstance(s, ast.Constant) and s.value is None)]
        if len(real) == 1 and len(real) != len(sides):
            hints.setdefault(path, "optional")
            inner = {}
            _annotate(path, real[0], inner, classes, depth + 1)
            hints.update({k: v for k, v in inner.items() if k != path})
        return
    if isinstance(note, ast.Name):
        if note.id in _SIMPLE:
            hints[path] = _SIMPLE[note.id]
        elif note.id in _LISTS:
            hints[path] = "list"
        elif note.id in _DICTS:
            hints[path] = "dict"
        elif note.id in classes:
            for item in classes[note.id].body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    _annotate(f"{path}.{item.target.id}", item.annotation, hints, classes, depth + 1)
        return
    if isinstance(note, ast.Attribute):
        _annotate(path, ast.Name(id=note.attr, ctx=ast.Load()), hints, classes, depth)
        return
    if isinstance(note, ast.Subscript):
        base = note.value.id if isinstance(note.value, ast.Name) else getattr(note.value, "attr", "")
        inside = note.slice
        if base == "Optional":
            hints[path] = "optional"
            extra = {}
            _annotate(path, inside, extra, classes, depth + 1)
            hints.update({k: v for k, v in extra.items() if k != path})
        elif base == "Literal":
            values = inside.elts if isinstance(inside, ast.Tuple) else [inside]
            hints[path] = {"literal": [v.value for v in values if isinstance(v, ast.Constant)]}
        elif base in _LISTS:
            hints[path] = "list"
            item = inside.elts[0] if isinstance(inside, ast.Tuple) and inside.elts else inside
            for i in range(6):
                _annotate(f"{path}[{i}]", item, hints, classes, depth + 1)
        elif base in _DICTS:
            hints[path] = "dict"
            if isinstance(inside, ast.Tuple) and len(inside.elts) == 2:
                _annotate(f"{path}[*]", inside.elts[1], hints, classes, depth + 1)


BUILTIN = {name for kind in (str, bytes, list, dict, set, tuple, int, float) for name in dir(kind) if not name.startswith("__")}


REMOTE = re.compile(r"Connect|Timeout|Network|HTTP|Request|Transport|RateLimit|Socket|Redis|\b(OS|IO|API)Error")


def objects_in(node, params) -> set[str]:
    """有自己的方法或属性、不是普通容器的参数，例如仓库、客户端和业务对象。"""
    awaited = {id(n.value) for n in ast.walk(node) if isinstance(n, ast.Await)}
    called, objects = set(), set()
    for item in ast.walk(node):
        if isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute) and isinstance(item.func.value, ast.Name) and item.func.value.id in params:
            called.add(id(item.func))
            if item.func.attr not in BUILTIN or id(item) in awaited:
                objects.add(item.func.value.id)
    for item in ast.walk(node):
        if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name) and item.value.id in params and id(item) not in called:
            objects.add(item.value.id)
    return objects | {n for n in services_in(node, params) if n not in objects}


def services_in(node, params) -> set[str]:
    """方法名和列表、字典重名，但从没被当成容器用过，名字又像外部服务：counter.count(x)、store.update(x)。"""
    calls, boxes = set(), set()
    for item in ast.walk(node):
        inside = []
        if isinstance(item, ast.Call):
            if isinstance(item.func, ast.Attribute) and isinstance(item.func.value, ast.Name) and item.func.attr not in LIST_METHODS:
                calls.add(item.func.value.id)
            elif isinstance(item.func, ast.Name) and item.func.id in {"len", "sorted", "sum", "min", "max", "any", "all", "list", "set", "dict", "tuple", "enumerate", "zip", "reversed", "iter"}:
                inside = item.args
        elif isinstance(item, ast.Subscript):
            inside = [item.value]
        elif isinstance(item, (ast.For, ast.AsyncFor, ast.comprehension)):
            inside = [item.iter]
        elif isinstance(item, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in item.ops):
            inside = item.comparators
        boxes |= {part.id for part in inside if isinstance(part, ast.Name)}
    return {name for name in calls & params - boxes if is_service(name) or name in remote_in(node)}


def remote_in(node) -> set[str]:
    """写在try里、接的又是连接或超时这类异常，说明对方在外面：primary.get(key)接ConnectionError。"""
    names = set()
    for item in ast.walk(node):
        if isinstance(item, ast.Try) and any(h.type and REMOTE.search(ast.unparse(h.type)) for h in item.handlers):
            names |= {c.func.value.id for s in item.body for c in ast.walk(s)
                      if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)}
    return names


def digits_in(node, params) -> set[str]:
    """最后要转成数字的文字参数。默认给一个能转的写法，不然每个情形都卡在转换那一步。"""
    origin = {name: {name} for name in params}
    for item in ast.walk(node):
        if isinstance(item, ast.Assign):
            source = set().union(*(origin.get(n.id, set()) for n in ast.walk(item.value) if isinstance(n, ast.Name)), set())
            for name in {n.id for t in item.targets for n in ast.walk(t) if isinstance(n, ast.Name)}:
                origin[name] = origin.get(name, set()) | source
    turned = [n.args[0] for n in ast.walk(node) if isinstance(n, ast.Call) and n.args and isinstance(n.func, ast.Name) and n.func.id in {"int", "float", "Decimal"}]
    return {p for arg in turned for n in ast.walk(arg) if isinstance(n, ast.Name) for p in origin.get(n.id, ())}


def _usage(node, params, hints):
    """没有标注时，从用法推断参数更像文本、列表、字典，还是一个有自己方法的对象。"""
    text = {"strip", "lower", "upper", "split", "splitlines", "startswith", "endswith", "isdigit", "encode", "casefold", "partition"}
    objects = objects_in(node, params)
    for item in ast.walk(node):
        if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name) and item.value.id in params:
            name = item.value.id
            if name in objects:
                continue
            if item.attr in text:
                hints.setdefault(name, "str")
            elif item.attr in {"append", "extend", "sort", "insert"}:
                hints.setdefault(name, "list")
            elif item.attr in {"items", "values", "setdefault", "update"}:
                hints.setdefault(name, "dict")
        elif isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id == "dict" and len(item.args) == 1:
            if isinstance(item.args[0], ast.Name) and item.args[0].id in params:
                hints.setdefault(item.args[0].id, "dict")  # dict(defaults)，照着原来的字典另建一份
        elif isinstance(item, ast.Dict):
            for key, value in zip(item.keys, item.values, strict=True):
                if key is None and isinstance(value, ast.Name) and value.id in params:
                    hints.setdefault(value.id, "dict")  # {**defaults, ...}
        elif isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute) and item.func.attr == "join":
            for arg in item.args:
                if isinstance(arg, ast.Name) and arg.id in params:
                    for i in range(6):
                        hints.setdefault(f"{arg.id}[{i}]", "str")
    for name in digits_in(node, params):
        if hints.get(name, "str") == "str":
            hints[name] = "digits"
    for name in objects:
        hints.setdefault(name, "service")
    for item in ast.walk(node):
        if isinstance(item, (ast.For, ast.AsyncFor, ast.comprehension)):
            inner = {id(n.value) for n in ast.walk(item.iter) if isinstance(n, ast.Subscript) or isinstance(n, ast.Attribute) and n.attr not in {"items", "keys", "values", "copy"}}  # 遍历的是data["rows"]，不是data本身
            for name in {n.id for n in ast.walk(item.iter) if isinstance(n, ast.Name) and id(n) not in inner} & set(params):
                if hints.get(name) == "dict":
                    hints[name] = "entries"  # 要遍历的字典，默认里面有内容


def hints_for(piece: Slice) -> dict:
    tree = parse(piece.text)
    node = target_node(tree, piece.entry)
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    hints: dict = {}
    args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    for a in args:
        _annotate(a.arg, a.annotation, hints, classes)
    owner = piece.entry.rpartition(".")[0]
    if owner:
        init = next((n for n in classes[owner].body if getattr(n, "name", "") == "__init__"), None)
        for a in (init.args.args[1:] if init else []):
            _annotate(f"self.{a.arg}", a.annotation, hints, classes)
        for item in classes[owner].body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                _annotate(f"self.{item.target.id}", item.annotation, hints, classes)
    _usage(node, {a.arg for a in args}, hints)
    return hints


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def failures_for(piece: Slice) -> list[str]:
    """外部调用可能怎样失败：函数自己接住的类型，加一种它没有接住的类型。"""
    tree = parse(piece.text)
    node = target_node(tree, piece.entry)
    names = []
    for item in ast.walk(node):
        if isinstance(item, ast.ExceptHandler):
            kinds = item.type.elts if isinstance(item.type, ast.Tuple) else [item.type] if item.type else []
            for kind in kinds:
                name = _dotted(kind)
                if name and name not in names:
                    names.append(name)
    caught = [getattr(builtins, n) for n in names if isinstance(getattr(builtins, n, None), type)]
    narrow = [n for n in names if n not in {"Exception", "BaseException"}]
    kept = [n for n in narrow if not n.endswith(("JSONDecodeError", "CancelledError", "KeyError", "IndexError"))][:2]
    # httpx.TimeoutException已经在列时，再造一个内置的TimeoutError只会让人困惑，换成别的失败
    for extra, stem in (("TimeoutError", "Timeout"), ("ConnectionError", "Connect"), ("RuntimeError", "Runtime")):
        slips = not issubclass(getattr(builtins, extra), tuple(c for c in caught if c not in (Exception, BaseException)))
        if slips and not any(stem in n for n in kept):
            return [*kept, extra]
    return kept or ["TimeoutError"]


def known_builtin(name: str) -> bool:
    return hasattr(builtins, name)
