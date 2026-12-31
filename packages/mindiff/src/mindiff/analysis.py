"""从源码中选出值得问的函数，并切出能单独运行的最小片段。"""

import ast
import builtins
import re
from dataclasses import dataclass, field

from mindiff.messages import Explained
from mindiff.runner import Unsupported, assigned, check, makers, mark_modules
from mindiff.usage import Usage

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
    inner: str = ""
    """entry只是一层壳时，里面真正干活的函数。照旧从entry调用，改动也做在它身上，两段一起给人看。"""

    @property
    def function_text(self) -> str:
        return "\n".join(self.text.splitlines()[self.first_line - 1 : self.last_line])


def parse(source: str) -> ast.Module:
    if len(source) > MAX_SOURCE:
        raise NotAskable("too_big")
    try:
        return mark_modules(ast.parse(source))
    except SyntaxError as error:
        raise NotAskable("syntax", line=error.lineno or "?") from error
    except (ValueError, RecursionError) as error:
        raise NotAskable("unparsable") from error


def _latest(body) -> dict:
    """同一个名字定义了几遍时，起作用的是最后一遍。属性的setter和deleter跟着属性走，不单算。"""
    return {n.name: n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and not any(isinstance(d, ast.Attribute) and d.attr in {"setter", "deleter", "getter"} for d in n.decorator_list)}


def _walk_functions(tree):
    for node in _latest(tree.body).values():
        if not isinstance(node, ast.ClassDef):
            yield node.name, node, None
            continue
        for item in _latest(node.body).values():
            if not isinstance(item, ast.ClassDef):
                yield f"{node.name}.{item.name}", item, node


def _choices(node) -> int:
    """有几处分支、循环和异常处理。"""
    return sum(isinstance(n, (ast.If, ast.IfExp, ast.While, ast.For, ast.AsyncFor, ast.comprehension, ast.Try, ast.BoolOp)) for n in ast.walk(node))


def core(tree, entry: str) -> str:
    """自己几乎不做判断、只把事情交给同一份代码里另一个函数的，找出真正干活的那个。一层套一层就一直往里找。不是壳就返回空串。"""
    known = {name: node for name, node, _ in _walk_functions(tree)}
    owner, at, seen = entry.rpartition(".")[0], entry, set()
    while at in known and at not in seen and len(seen) < 4:
        seen.add(at)
        node = known[at]
        if sum(isinstance(n, ast.If) for n in ast.walk(node)) > 1 or any(isinstance(n, (ast.While, ast.For, ast.AsyncFor, ast.Try, ast.comprehension)) for n in ast.walk(node)):
            break
        called = []
        for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
            name = _dotted(call.func)
            if owner:  # 对象的方法只往同一个对象的方法里找
                root, _, name = name.rpartition(".")
                name = f"{owner}.{name}" if root in {"self", "cls", owner} else ""
            if name in known and name not in seen and _choices(known[name]) > max(_choices(node), 1):
                called.append(name)
        if not called:
            break
        at = max(dict.fromkeys(called), key=lambda n: _choices(known[n]))
    return "" if at == entry else at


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
    rows, known = [], {name: node for name, node, _ in _walk_functions(tree)}
    for name, node, owner in _walk_functions(tree):
        leaf = name.rsplit(".", 1)[-1]
        if leaf.startswith("__") and leaf != "__call__" and (owner or leaf.endswith("__")):  # 模块里叫__retry的只是不想让人直接用，照样值得问
            continue
        lines = node.end_lineno - node.lineno + 1
        if lines > MAX_FUNCTION_LINES:
            continue
        inner = core(tree, name)
        weight = _weight(node) + (_weight(known[inner]) if inner else 0)
        if weight < 2:
            # 除法的取整、结果类型和零除边界值得核对，即使只有一句返回表达式。
            params = {arg.arg for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
            division = any(
                isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.BinOp)
                and isinstance(stmt.value.op, (ast.Div, ast.FloorDiv, ast.Mod))
                and any(isinstance(part, ast.Name) and part.id in params for part in ast.walk(stmt.value))
                for stmt in node.body
            )
            if not division:
                continue
        doc = (ast.get_docstring(node) or "").strip().splitlines()
        rows.append({
            "name": name, "line_start": node.lineno, "line_end": node.end_lineno, "lines": lines, "weight": weight,
            "summary": doc[0][:80] if doc else "", "is_async": isinstance(node, ast.AsyncFunctionDef),
            "owner": owner.name if owner else "", "inner": inner,
        })
    rows.sort(key=lambda r: (-min(r["weight"], 14), r["line_start"]))
    return rows


def _slim(source: str, tree, entry: str) -> str:
    """类太长时，去掉和目标函数没有来往的方法。去掉的行留空，行号不变。"""
    keep = {entry, core(tree, entry)}
    rest = [n for n in tree.body if not isinstance(n, ast.ClassDef)] + [s for c in tree.body if isinstance(c, ast.ClassDef) for s in (*c.bases, *c.decorator_list)]
    methods = {}
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        for item in cls.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and f"{cls.name}.{item.name}" not in keep and not item.name.startswith("__"):
                methods.setdefault(item.name, []).append(item)
            else:
                rest.append(item)
    while rest:
        used = {n.attr if isinstance(n, ast.Attribute) else n.id for part in rest for n in ast.walk(part) if isinstance(n, (ast.Attribute, ast.Name))}
        rest = [item for name in used & methods.keys() for item in methods.pop(name)]
    lines = source.splitlines()
    for item in (n for rows in methods.values() for n in rows):
        lines[_lead(item) - 1: item.end_lineno] = [""] * (item.end_lineno - _lead(item) + 1)
    return "\n".join(lines) + "\n"


def cut(source: str, entry: str, room: int = 0) -> Slice:
    """保留目标函数和它依赖的顶层定义，其余代码不带入执行环境。给了room而切出来还是太长时，再去掉类里用不到的方法。"""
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
    inner, span = _together(tree, entry)

    def emit(node):
        nonlocal first, origin, last
        if span and not owner and _lead(node) >= span[0] and node.end_lineno <= span[2]:
            if not first:  # 壳和里面的函数连同中间那段原样留下，行号才对得上原文件
                first, origin, last = len(parts) + 1 + span[1] - span[0], span[1], len(parts) + 1 + span[2] - span[0]
                parts.extend([*lines[span[0] - 1 : span[2]], ""])
            return
        begin = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
        offset = len(parts) - begin + 1
        target = None
        if owner and node is top.get(owner):
            target = _latest(node.body).get(leaf)
        elif not owner and node is top.get(leaf):
            target = node
        parts.extend(lines[begin - 1 : node.end_lineno])
        if target is not None:
            first, origin, last = target.lineno + offset, target.lineno, target.end_lineno + offset
            if span:
                first, origin, last = span[1] + offset, span[1], span[2] + offset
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
    if room and len(text) > room and owner:
        return cut(_slim(source, tree, entry), entry)
    return Slice(text, entry, first, origin, last, sorted(needed - {root}), inner)


def _lead(node) -> int:
    return min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])


def _together(tree, entry: str) -> tuple[str, tuple[int, int, int] | None]:
    """壳和真正干活的函数一起占哪几行：连装饰器从哪行起、从哪行def起、到哪行止。隔得太远、中间夹着不许执行的代码时，就不往里走。"""
    if not (inner := core(tree, entry)):
        return "", None
    known = {name: node for name, node, _ in _walk_functions(tree)}
    pair = known[entry], known[inner]
    lead, a, b = min(_lead(n) for n in pair), min(n.lineno for n in pair), max(n.end_lineno for n in pair)
    between = [n for n in tree.body if lead <= _lead(n) and n.end_lineno <= b and n not in pair]
    try:
        check(ast.Module(body=between, type_ignores=[]))
    except Unsupported:
        return "", None
    return (inner, (lead, a, b)) if b - a < MAX_FUNCTION_LINES else ("", None)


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
            hints.update({f"{path}[!]" if k == path else k: v for k, v in inner.items()})  # 给了的时候是哪一类东西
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
            hints.update({f"{path}[!]" if k == path else k: v for k, v in extra.items()})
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


WORDS = re.compile(r"(?:^|_|')(?:text|content|prompt|sentence|paragraph|markdown|html|password)$")


def _usage(tree, entry, params, hints):
    """没有标注时，从用法推断参数和外部给回来的东西更像文本、列表、字典，还是一个有自己方法的对象。"""
    seen = Usage(tree, entry)
    for path in sorted({*params, *seen.votes}):
        kind = seen.verdict(path)
        if path in hints:
            if hints[path] == "dict" and "each" in seen.votes.get(path, ()):
                hints[path] = "entries"  # 要遍历的字典，默认里面有内容
        elif kind and (kind != "service" or path in params or path in seen.verbs):
            hints[path] = kind
    for path in seen.digits:  # 最后要转成数字的文字，默认给一个能转的写法，不然每个情形都卡在转换那一步
        if hints.get(path, "str" if path.removesuffix("[*]") in params and "number" not in seen.votes.get(path, ()) else "") == "str":
            hints[path] = "digits"
    for path, names in seen.keys.items():
        if hints.get(path, "dict") in ("dict", "entries"):  # 标注成几个固定取值的，这里是一个字典，不能拿去查集合
            hints[path], hints[path + "[?]"] = "entries", names[:8]  # 复制之后才读这些键，原来的字典里就该有
    for path, names in seen.reads.items():
        if hints.get(path) == "entries" and path + "[?]" not in hints:
            hints[path + "[?]"] = names[:8]  # 整个展开、又单独读了其中几项，默认就有这几项
    for path in (*params, *(p for p in seen.votes if p.endswith("password']"))):
        if path not in hints and seen.votes.get(path) and seen.votes[path] <= {"box", "each"} and not any(p.startswith(path + "[") and v - {"text"} for p, v in seen.votes.items()) and WORDS.search(path.removesuffix("']")) and not any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == path for n in ast.walk(tree)):
            hints[path] = "str"  # 只量了长度、切了几段，看不出是什么，就照名字来
    for path, text in seen.parsed.items():
        if hints.get(text) == "str":
            hints[path] = {"like": seen.sample(path)}


def _equality_sequences(node, params):
    """只遍历并比较元素的未标注参数，可以用简单标量观察相等关系。"""
    parents = {child: parent for parent in ast.walk(node) for child in ast.iter_child_nodes(parent)}
    out = set()
    for loop in (n for n in ast.walk(node) if isinstance(n, ast.For) and isinstance(n.iter, ast.Name)
                 and n.iter.id in params and isinstance(n.target, ast.Name)):
        path, names = loop.iter.id, {loop.target.id}
        if any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id == path and n is not loop.iter for n in ast.walk(node)):
            continue
        changed = True
        while changed:
            before = len(names)
            for assign in (n for n in ast.walk(node) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Name) and n.value.id in names):
                names.update(t.id for t in assign.targets if isinstance(t, ast.Name))
            changed = len(names) != before
        good = True
        for n in (n for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in names):
            parent = parents[n]
            compared = isinstance(parent, ast.Compare) and all(isinstance(op, (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)) for op in parent.ops)
            copied = isinstance(parent, ast.Assign) and parent.value is n and all(isinstance(t, ast.Name) for t in parent.targets)
            if not (compared or copied):
                good = False
                break
        if good and any(isinstance(n, ast.Compare) and any(isinstance(op, (ast.Eq, ast.NotEq)) for op in n.ops)
                        and any(isinstance(x, ast.Name) and x.id in names for x in (n.left, *n.comparators)) for n in ast.walk(node)):
            out.add(path)
    return out


def hints_for(piece: Slice) -> dict:
    tree = parse(piece.text)
    node = target_node(tree, piece.entry)
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    hints: dict = {}
    args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    if piece.entry in makers(tree):  # 返回的小函数接着也会被调用，它们的参数同样要给
        args += [a for n in ast.walk(node) if n is not node and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for a in (*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs)
                 if a.arg not in {x.arg for x in args}]
    for a in args:
        _annotate(a.arg, a.annotation, hints, classes)
    if node.args.vararg:
        _annotate(f"{node.args.vararg.arg}[*]", node.args.vararg.annotation, hints, classes)
    owner = piece.entry.rpartition(".")[0]
    if owner:
        init = next((n for n in classes[owner].body if getattr(n, "name", "") == "__init__"), None)
        # self.db = connect(db)：参数db是文字，存下来的self.db却是连上之后的那个东西，标注只管参数
        remade = {_dotted(t) for n in ast.walk(init) if isinstance(n, ast.Assign) and not isinstance(n.value, (ast.Name, ast.BoolOp, ast.IfExp, ast.Constant)) for t in n.targets if isinstance(t, ast.Attribute)} if init else set()
        for a in (init.args.args[1:] if init else []):
            if f"self.{a.arg}" not in remade or not isinstance(a.annotation, ast.Name) or a.annotation.id not in _SIMPLE:
                _annotate(f"self.{a.arg}", a.annotation, hints, classes)
        for item in classes[owner].body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                _annotate(f"self.{item.target.id}", item.annotation, hints, classes)
    _usage(tree, piece.entry, {a.arg for a in args} - {"self", "cls"}, hints)
    for arg in args:
        note = arg.annotation
        if isinstance(note, ast.Subscript) and isinstance(note.value, ast.Name) and note.value.id in {"list", "List"} and isinstance(note.slice, ast.Name) and note.slice.id in {"int", "float", "str"}:
            hints[arg.arg + "[=]"] = note.slice.id
    for path in _equality_sequences(node, {a.arg for a in args if a.annotation is None or isinstance(a.annotation, ast.Name) and a.annotation.id == "list"}):
        if hints.get(path) in (None, "list") and not any(key.startswith(path + "[") for key in hints):
            hints[path], hints[path + "[=]"] = "list", "equality"
    for name, default in _caught(piece, tree):
        if default is None or isinstance(default, ast.Constant):
            hints[name] = {"error": GIVEN}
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


# 这些总类把自己库里的超时和连不上都管起来了
COVERS = frozenset("RequestException RequestError TransportError APIError APIConnectionError OpenAIError AnthropicError RedisError SQLAlchemyError SubprocessError".split())
GIVEN = "TimeoutError"  # 要接住哪种异常由调用方传进来时，给的是这一种


def _caught(piece: Slice, tree) -> list[tuple[str, ast.expr | None]]:
    """except后面写的各种类型。写的是参数时，给出这个参数的位置和它的默认值，例如 except exceptions、except self.expected。"""
    nodes = [target_node(tree, name) for name in (piece.entry, piece.inner) if name]
    owner = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == piece.entry.rpartition(".")[0]), None)
    init = next((n for n in owner.body if getattr(n, "name", "") == "__init__"), None) if owner else None
    usual = {}
    for prefix, whole in [*(("", n) for n in nodes), *([("self.", init)] if init else [])]:
        for fn in (n for n in ast.walk(whole) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
            args = [*fn.args.posonlyargs, *fn.args.args]
            pairs = [*zip(args, [*[None] * (len(args) - len(fn.args.defaults)), *fn.args.defaults], strict=True), *zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True)]
            for a, default in pairs:
                usual.setdefault(prefix + a.arg, default)
    stored = {}  # self.expected = expected_exception
    for n in ast.walk(init) if init else ():
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Name) and f"self.{n.value.id}" in usual:
            stored.update({_dotted(t): f"self.{n.value.id}" for t in n.targets if isinstance(t, ast.Attribute)})
    out = []
    for item in (x for n in nodes for x in ast.walk(n)):
        if isinstance(item, ast.ExceptHandler):
            kinds = item.type.elts if isinstance(item.type, ast.Tuple) else [item.type] if item.type else []
            for name in filter(None, map(_dotted, kinds)):
                name = stored.get(name, name)
                out.append((name, usual[name]) if name in usual else (name, item))
    return list({name: (name, default) for name, default in reversed(out)}.values())[::-1]


def failures_for(piece: Slice) -> list[str]:
    """外部调用可能怎样失败：函数自己接住的类型，加一种它没有接住的类型。"""
    names = []
    for name, default in _caught(piece, parse(piece.text)):
        if isinstance(default, ast.ExceptHandler):  # 写死的类型
            found = [name]
        elif default is None or isinstance(default, ast.Constant):  # 接哪几种由参数说了算，见hints_for
            found = [GIVEN]
        else:
            found = [_dotted(n) for n in (default.elts if isinstance(default, (ast.Tuple, ast.List)) else [default])]
        names += [n for n in found if n and n not in names]
    caught = [getattr(builtins, n) for n in names if isinstance(getattr(builtins, n, None), type)]
    narrow = [n for n in names if n not in {"Exception", "BaseException"}]
    kept = [n for n in narrow if not n.endswith(("JSONDecodeError", "CancelledError", "KeyError", "IndexError"))][:2]
    # httpx.TimeoutException已经在列时，再造一个内置的TimeoutError只会让人困惑，换成别的失败
    for extra, stem in (("TimeoutError", "Timeout"), ("ConnectionError", "Connect"), ("RuntimeError", "Runtime")):
        if extra != "RuntimeError" and any(n == "httpx.HTTPError" or n.rpartition(".")[2] in COVERS for n in names):
            continue  # 这个库的超时和连不上都归它自己的总类管，再问“抛出内置的TimeoutError”，答的人会当成接得住
        slips = not issubclass(getattr(builtins, extra), tuple(c for c in caught if c not in (Exception, BaseException)))
        if slips and not any(stem in n for n in kept):
            return [*kept, extra]
    return kept or ["TimeoutError"]


def known_builtin(name: str) -> bool:
    return hasattr(builtins, name)
