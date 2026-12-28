"""常见误解目录：把一处容易记错的理解，写成一版只差这一处的代码。

每一版都来自对原文的定点改动，保留原有排版，方便直接当作差异展示。权重表示这种误解的常见程度，
只影响提问次序，不影响事实判断。
"""

import ast
import re
from dataclasses import dataclass, replace

from mindiff.analysis import Slice, _dotted, hints_for, parse, target_node
from mindiff.messages import REPEAT_NOTE, say
from mindiff.runner import PIPE, _spelt, habits, looks_like_dict, only_tested
from mindiff.usage import Usage, joins_path

WRITES = {
    "post", "put", "patch", "insert", "insert_one", "create", "save", "send", "publish", "enqueue", "execute", "add", "commit", "delete",
    "push", "emit", "dispatch", "upsert", "write", "charge", "pay", "refund", "submit", "invoke", "append_message", "insert_order",
}
SLOW = {"post", "get", "put", "request", "create", "chat", "invoke", "run", "send", "execute", "fetch", "call", "complete", "generate", "ainvoke"}
BUILTIN_METHODS = {name for kind in (dict, list, set, str) for name in dir(kind) if not name.startswith("_")}
BOXES = ("dict", "list", "set", "defaultdict", "deque", "Counter", "OrderedDict", "Dict", "List", "Set", "Mapping", "MutableMapping")
TOTAL = {"zh": ("总共", "最多"), "en": ("in total", "at most")}
RETRY = re.compile(r"attempt|retr|tries|trial", re.IGNORECASE)
CHANGING = frozenset({"append", "extend", "insert", "pop", "remove", "sort", "reverse", "clear", "update", "setdefault", "popitem", "add", "discard"})
FAMILIES = {
    "boundary": ("边界算不算在内", "off-by-one boundary"), "count": ("次数或数量记错一个", "wrong count"), "logic": ("同时满足还是满足其一", "and / or"),
    "guard_drop": ("忘了前面还有一道检查", "forgotten check"), "guard_add": ("以为空值已经处理", "assumed empty check"),
    "swallow": ("以为失败会被接住", "assumed error handling"), "catch": ("哪些异常会被接住", "which errors are caught"),
    "rethrow": ("异常吞掉还是继续抛", "swallow or re-raise"), "order": ("先后顺序记反", "wrong order"), "drop": ("忘了还会做这一步", "forgotten step"),
    "loop": ("跳过这一个还是整个停下", "skip or stop"), "alias": ("以为不会改动传入的数据", "in-place change"),
    "shared": ("默认参数每次都是新的", "shared default"), "lent": ("拿到的是一份新的还是原来那份", "copy or the same object"), "sort": ("排序或取值方向记反", "sort direction"),
    "missing": ("缺失时报错还是给默认值", "missing key"), "divide": ("取整还是保留小数", "rounding"), "repeat": ("以为重复请求会被拦住", "assumed idempotency"),
    "timeout": ("以为设置了超时", "assumed timeout"), "normalize": ("以为会忽略大小写和空格", "assumed normalization"), "negate": ("条件正好相反", "inverted condition"),
    "concurrent": ("逐个进行还是同时进行", "one by one or at once"), "falsy": ("空值算不算没有", "empty versus missing"),
    "tidy": ("以为原样保留", "assumed left as is"), "evict": ("腾位置时先去掉谁", "which entry goes first"), "scope": ("分开算还是合在一起算", "counted apart or together"),
}


def family_name(family: str, lang: str = "zh") -> str:
    names = FAMILIES.get(family)
    return (names[0] if lang == "zh" else names[1]) if names else family


@dataclass
class Variant:
    id: str
    family: str
    line: int
    text: str
    belief: str
    fact: str
    weight: float
    memo: bool = False


class Text:
    """按语法树位置改写源码。语法树给出的列号是UTF-8字节偏移。"""

    def __init__(self, text):
        self.text = text
        self.lines = text.split("\n")
        self.starts = []
        total = 0
        for line in self.lines:
            self.starts.append(total)
            total += len(line) + 1

    def at(self, line, column):
        raw = self.lines[line - 1].encode("utf-8")[:column].decode("utf-8", "ignore")
        return self.starts[line - 1] + len(raw)

    def span(self, node):
        return self.at(node.lineno, node.col_offset), self.at(node.end_lineno, node.end_col_offset)

    def of(self, node):
        a, b = self.span(node)
        return self.text[a:b]

    def edit(self, *changes):
        out = self.text
        for start, end, text in sorted(changes, key=lambda c: -c[0]):
            out = out[:start] + text + out[end:]
        return out

    def block(self, first, last):
        """整行范围，含行尾换行。"""
        end = self.starts[last] if last < len(self.starts) else len(self.text)
        return self.starts[first - 1], end


def _indent(node):
    return " " * node.col_offset


def _lead(node):
    """语句的起始行，算上装饰器。"""
    return min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])


def _bodies(node):
    for item in ast.walk(node):
        for name in ("body", "orelse", "finalbody"):
            body = getattr(item, name, None)
            if isinstance(body, list) and body and isinstance(body[0], ast.stmt):
                yield item, body


def _calls(node):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)]


def _call_leaf(call):
    return _dotted(call.func).rsplit(".", 1)[-1] if _dotted(call.func) else getattr(call.func, "attr", "")


def _is_log(node):
    if isinstance(node, ast.Expr):
        node = node.value
    if isinstance(node, ast.Await):
        node = node.value
    if not isinstance(node, ast.Call):
        return False
    root = _dotted(node.func).split(".")[0].lower().lstrip("_")
    return root in {"logger", "logging", "log", "print", "tracer", "metrics", "console"}


def _effect(stmt):
    """这条语句是否对外产生动作。"""
    if _is_log(stmt):
        return None
    value = stmt.value if isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign)) else None
    if isinstance(value, ast.Await):
        value = value.value
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and not (value.func.attr == "get" and looks_like_dict(value)):
        return value
    return None


def _clip(text, size=46):
    text = " ".join(text.split()).replace("`", "'")
    return text if len(text) <= size else text[: size - 1] + "…"


class Catalogue:
    def __init__(self, piece: Slice, lang: str = "zh"):
        self.piece = piece
        self.lang = lang
        self.src = Text(piece.text)
        self.tree = parse(piece.text)
        self.fn = target_node(self.tree, piece.entry)
        self.rows: list[Variant] = []
        self.seen = {piece.text}
        self.retries = {
            id(n.iter) for n in ast.walk(self.fn)
            if isinstance(n, (ast.For, ast.AsyncFor)) and RETRY.search(self.src.of(n.target) + self.src.of(n.iter))
            and any(isinstance(x, ast.Try) for s in n.body for x in ast.walk(s))
        }
        self.awaited = {id(n.value) for n in ast.walk(self.fn) if isinstance(n, ast.Await)}
        notes = [self.fn.returns, *(a.annotation for a in ast.walk(self.fn) if isinstance(a, (ast.arg, ast.AnnAssign)))]
        self.notes = {id(n) for note in notes if note is not None for n in ast.walk(note)}
        self.boxes = self._boxes()
        self.tests = self._tests()
        self.params = [a.arg for a in [*self.fn.args.posonlyargs, *self.fn.args.args, *self.fn.args.kwonlyargs] if a.arg not in {"self", "cls"}]
        self.objects = Usage(self.tree, piece.entry).objects(self.params)
        self.lasting = self._lasting()

    def _boxes(self):
        """函数里就地创建的容器，以及标注为容器的参数。对它们增删不算对外动作。"""
        names = {a.arg for a in ast.walk(self.fn) if isinstance(a, ast.arg) and a.annotation is not None
                 and self.src.of(a.annotation).rsplit(".", 1)[-1].startswith(BOXES)}
        for n in ast.walk(self.fn):
            value = n.value if isinstance(n, (ast.Assign, ast.AnnAssign)) else None
            made = isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp))
            if made or (isinstance(value, ast.Call) and _dotted(value.func).rsplit(".", 1)[-1] in BOXES):
                names.update(t.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name))
        return names

    def _tests(self):
        """真正用来做判断的and/or。用or给默认值的写法不算。"""
        found, stack = set(), []
        for n in ast.walk(self.fn):
            if isinstance(n, (ast.If, ast.While, ast.IfExp, ast.Assert)):
                stack.append(n.test)
            elif isinstance(n, ast.comprehension):
                stack += n.ifs
            elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
                stack.append(n.operand)
            elif isinstance(n, ast.BoolOp) and all(isinstance(v, ast.Compare) or (isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not)) for v in n.values):
                stack.append(n)
        while stack:
            n = stack.pop()
            if isinstance(n, ast.BoolOp) and id(n) not in found:
                found.add(id(n))
                stack += n.values
        return found

    def _outside(self, call, names) -> bool:
        """这个调用会不会离开当前进程。查字典、往本地集合里加东西都不算。"""
        func = call.func
        if not isinstance(func, ast.Attribute) or func.attr not in names or _is_log(call):
            return False
        if id(call) in self.awaited:
            return True
        if func.attr == "get" and looks_like_dict(call):
            return False
        return not (isinstance(func.value, ast.Name) and func.value.id in self.boxes)

    def add(self, family, node, text, key, weight, memo=False, **args):
        if text in self.seen and not memo:
            return
        belief, fact = say(key, self.lang, args)
        try:
            ast.parse(text)
        except (SyntaxError, ValueError):
            return
        self.seen.add(text)
        line = (node if isinstance(node, int) else node.lineno) - self.piece.first_line + 1
        self.rows.append(Variant(f"{family}-{len(self.rows) + 1}", family, line, text, belief, fact, weight, memo))

    def build(self) -> list[Variant]:
        for node in ast.walk(self.fn):
            if id(node) in self.notes:
                continue
            for name in ("compare", "constant", "logic", "handler", "loop_control", "arithmetic", "ordering", "lookup", "timeout"):
                getattr(self, name)(node)
        self.concurrency()
        self.between()
        self.falsy()
        self.guards()
        self.sequence()
        self.empty_guard()
        self.swallow()
        self.aliasing()
        self.copying()
        self.sharing()
        self.shared_default()
        self.repeat()
        self.normalize()
        if not self.rows:
            self.tidying()
        return self.rows

    # ---- 单点改动 ----

    def compare(self, node):
        if not isinstance(node, ast.Compare):
            return
        left = node.left
        flips = {ast.Lt: ("<", "<="), ast.LtE: ("<=", "<"), ast.Gt: (">", ">="), ast.GtE: (">=", ">")}
        for op, right in zip(node.ops, node.comparators, strict=True):
            pair = flips.get(type(op))
            if pair:
                start, end = self.src.span(left)[1], self.src.span(right)[0]
                gap = self.src.text[start:end]
                if pair[0] in gap:
                    text = self.src.edit((start, end, gap.replace(pair[0], pair[1], 1)))
                    a, b = _clip(self.src.of(left), 30), _clip(self.src.of(right), 24)
                    inclusive = "=" in pair[0]
                    self.add("boundary", node, text, "boundary.closed" if inclusive else "boundary.open", 1.0, a=a, b=b, op=pair[0])
            left = right

    def constant(self, node):
        if not isinstance(node, (ast.Compare, ast.Call, ast.Slice, ast.BinOp)):
            return
        spots = []
        if isinstance(node, ast.Compare):
            spots = [c for c in node.comparators]
        elif isinstance(node, ast.Call) and _dotted(node.func) == "range":
            spots = list(node.args)
            self._range(node)
        elif isinstance(node, ast.Slice):
            spots = [s for s in (node.lower, node.upper) if s is not None]
            self._slice(node)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            spots = [node.right]
        for spot in spots:
            if isinstance(spot, ast.Constant) and type(spot.value) is int and 0 < abs(spot.value) <= 1000:
                for delta in (1, -1):
                    new = spot.value + delta
                    a, b = self.src.span(spot)
                    x, y = self.src.span(node)
                    self.add("count", node, self.src.edit((a, b, str(new))), "count.literal", 0.45 if spot.value < 20 else 0.15,
                             new=_clip(f"{self.src.text[x:a]}{new}{self.src.text[b:y]}"), old=_clip(self.src.text[x:y]))

    def _range(self, node):
        if len(node.args) == 1 and not isinstance(node.args[0], ast.Constant):
            a, b = self.src.span(node.args[0])
            inner = self.src.text[a:b]
            loop = next((n for n in ast.walk(self.fn) if isinstance(n, (ast.For, ast.AsyncFor)) and n.iter is node), None)
            early = loop is not None and any(isinstance(n, (ast.Break, ast.Return)) for s in loop.body for n in ast.walk(s))
            total = TOTAL["zh" if self.lang == "zh" else "en"][early]
            self.add("count", node, self.src.edit((a, b, f"{inner} + 1")), "count.retry" if id(node) in self.retries else "count.more", 0.8, n=_clip(inner, 24), total=total)
            self.add("count", node, self.src.edit((a, b, f"{inner} - 1")), "count.less", 0.4, n=_clip(inner, 24), total=total)

    def _slice(self, node):
        if node.upper is not None and not isinstance(node.upper, ast.Constant):
            a, b = self.src.span(node.upper)
            inner = self.src.text[a:b]
            wrapped = inner if isinstance(node.upper, (ast.Name, ast.Attribute)) else f"({inner})"
            self.add("count", node.upper, self.src.edit((a, b, f"{wrapped} + 1")), "count.slice", 0.35, n=_clip(inner, 24))

    def logic(self, node):
        if not isinstance(node, ast.BoolOp) or id(node) not in self.tests:
            return
        old, new = ("and", "or") if isinstance(node.op, ast.And) else ("or", "and")
        changes = []
        for a, b in zip(node.values, node.values[1:], strict=False):
            start, end = self.src.span(a)[1], self.src.span(b)[0]
            gap = self.src.text[start:end]
            if old not in gap:
                return
            changes.append((start, end, gap.replace(old, new, 1)))
        self.add("logic", node, self.src.edit(*changes), f"logic.{old}", 0.7, cond=_clip(self.src.of(node)))

    def handler(self, node):
        if not isinstance(node, ast.ExceptHandler) or node.type is None:
            return
        a, b = self.src.span(node.type)
        kinds = self.src.text[a:b]
        if kinds not in {"Exception", "BaseException"}:
            self.add("catch", node, self.src.edit((a, b, "Exception")), "catch.wide", 0.9, kinds=_clip(kinds, 40))
        body = node.body
        if any(isinstance(n, ast.Raise) for s in body for n in ast.walk(s)):
            for stmt in body:
                if isinstance(stmt, ast.Raise):
                    x, y = self.src.span(stmt)
                    self.add("rethrow", stmt, self.src.edit((x, y, "pass")), "rethrow.swallowed", 0.6)
        else:
            last = body[-1]
            if not isinstance(last, (ast.Return, ast.Continue, ast.Break)):
                _, y = self.src.block(last.lineno, last.end_lineno)
                self.add("rethrow", node, self.src.edit((y, y, f"{_indent(last)}raise\n")), "rethrow.raised", 0.6)
            elif isinstance(last, (ast.Return, ast.Continue)):
                x, y = self.src.span(last)
                self.add("rethrow", node, self.src.edit((x, y, "raise")), "rethrow.returned" if isinstance(last, ast.Return) else "rethrow.continued", 0.55)

    def loop_control(self, node):
        if isinstance(node, (ast.Continue, ast.Break)):
            a, b = self.src.span(node)
            holder = next((n for n in ast.walk(self.fn) if isinstance(n, ast.If) and node in n.body), None)
            word, key = ("break", "loop.stop") if isinstance(node, ast.Continue) else ("continue", "loop.skip")
            self.add("loop", node, self.src.edit((a, b, word)), key if holder else key + ".here", 0.8, cond=_clip(self.src.of(holder.test)) if holder else "")

    def arithmetic(self, node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv)) and not joins_path(node):
            start, end = self.src.span(node.left)[1], self.src.span(node.right)[0]
            gap = self.src.text[start:end]
            if isinstance(node.op, ast.FloorDiv) and "//" in gap:
                self.add("divide", node, self.src.edit((start, end, gap.replace("//", "/", 1))), "divide.keep", 0.6, expr=_clip(self.src.of(node), 34))
            elif isinstance(node.op, ast.Div) and "/" in gap:
                self.add("divide", node, self.src.edit((start, end, gap.replace("/", "//", 1))), "divide.floor", 0.4, expr=_clip(self.src.of(node), 34))

    def ordering(self, node):
        if not isinstance(node, ast.Call):
            return
        name = _call_leaf(node)
        if name in {"sorted", "sort"}:
            self._unsorted(node)
            flag = next((k for k in node.keywords if k.arg == "reverse"), None)
            if flag is not None and isinstance(flag.value, ast.Constant):
                a, b = self.src.span(flag.value)
                big = bool(flag.value.value)
                self.add("sort", node, self.src.edit((a, b, str(not big))), "sort.up" if big else "sort.down", 0.6)
            elif flag is None:
                _, b = self.src.span(node)
                sep = ", " if node.args or node.keywords else ""
                self.add("sort", node, self.src.edit((b - 1, b - 1, f"{sep}reverse=True")), "sort.down", 0.5)
        if _dotted(node.func) in {"min", "max"}:
            a, b = self.src.span(node.func)
            other = "max" if _dotted(node.func) == "min" else "min"
            self.add("sort", node, self.src.edit((a, b, other)), f"sort.{other}", 0.5, expr=_clip(self.src.of(node)))

    def _unsorted(self, node):
        """以为按传进来的顺序处理，没注意到这里先排过序。"""
        if _dotted(node.func) == "sorted" and node.args:
            self.add("sort", node, self.src.edit((*self.src.span(node), f"list({self.src.of(node.args[0])})")), "sort.none", 0.55, name=_clip(self.src.of(node.args[0]), 30))
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "sort":
            a, b = self.src.span(node)
            self.add("sort", node, self.src.edit((a, b, "None")), "sort.none", 0.55, name=_clip(self.src.of(node.func.value), 30))

    def lookup(self, node):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and 1 <= len(node.args) <= 2 and not node.keywords:
            if id(node) in self.awaited or not looks_like_dict(node):
                return
            a, b = self.src.span(node)
            self.add("missing", node, self.src.edit((a, b, f"{self.src.of(node.func.value)}[{self.src.of(node.args[0])}]")),
                     "missing.raises", 0.4, item=_clip(self.src.of(node.args[0]), 24),
                     default=_clip(self.src.of(node.args[1]), 24) if len(node.args) == 2 else "None")
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and isinstance(node.slice, (ast.Name, ast.Constant, ast.Attribute)):
            if isinstance(node.slice, ast.Constant) and not isinstance(node.slice.value, str):
                return
            a, b = self.src.span(node)
            self.add("missing", node, self.src.edit((a, b, f"{self.src.of(node.value)}.get({self.src.of(node.slice)})")),
                     "missing.none", 0.4, item=_clip(self.src.of(node.slice), 24))

    def timeout(self, node):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or _is_log(node):
            return
        flag = next((k for k in node.keywords if k.arg == "timeout"), None)
        if flag is not None:
            index = node.keywords.index(flag)
            prior = [*node.args, *(k.value for k in node.keywords[:index])]
            if prior:
                a, b = self.src.span(prior[-1])[1], self.src.span(flag.value)[1]
                self.add("timeout", node, self.src.edit((a, b, "")), "timeout.absent", 0.45,
                         call=_clip(self.src.of(node.func), 30), value=self.src.of(flag.value))
        elif self._outside(node, SLOW) and _dotted(node.func).split(".")[0] not in {"os", "json", "re", "self", "dict"}:
            _, b = self.src.span(node)
            sep = ", " if node.args or node.keywords else ""
            self.add("timeout", node, self.src.edit((b - 1, b - 1, f"{sep}timeout=30")), "timeout.present", 0.6, call=_clip(self.src.of(node.func), 30))

    def concurrency(self):
        """一件做完再做下一件，还是同时发起。只改写结果相同、先后不同的几种写法。"""
        for node in ast.walk(self.fn):
            if isinstance(node, ast.Await) and isinstance(node.value, ast.Call) and _dotted(node.value.func) in {"asyncio.gather", "gather"}:
                call, one = node.value, node.value.args[0] if len(node.value.args) == 1 else None
                if call.keywords:
                    if [k.arg for k in call.keywords] == ["return_exceptions"] and call.args:
                        flag, a = self.src.of(call.keywords[0].value), self.src.span(call.args[0])[0]
                        jobs = self.src.text[a: self.src.span(call.args[-1])[1]]
                        what = self.src.of(one.value.elt) if isinstance(one, ast.Starred) and isinstance(one.value, (ast.ListComp, ast.GeneratorExp)) else self.src.of(call.args[0])
                        text = f"[(await asyncio.gather(_one, return_exceptions={flag}))[0] for _one in [{jobs}]]"
                        self.add("concurrent", node, self.src.edit((*self.src.span(node), text)), "concurrent.sequential", 0.9, what=_clip(what, 34))
                    continue
                if isinstance(one, ast.Starred) and isinstance(one.value, (ast.ListComp, ast.GeneratorExp)):
                    text, what = f"[await {self.src.of(one.value)[1:-1].strip()}]", self.src.of(one.value.elt)
                elif isinstance(one, ast.Starred):
                    text, what = f"[await _one for _one in {self.src.of(one.value)}]", self.src.of(one.value)
                elif len(call.args) > 1 and all(isinstance(a, ast.Call) for a in call.args):
                    text, what = "[" + ", ".join(f"await {self.src.of(a)}" for a in call.args) + "]", self.src.of(call.args[0])
                else:
                    continue
                self.add("concurrent", node, self.src.edit((*self.src.span(node), text)), "concurrent.sequential", 0.9, what=_clip(what, 34))
            elif isinstance(node, ast.ListComp) and isinstance(node.elt, ast.Await) and "asyncio" in self.src.text and not any(g.is_async for g in node.generators):
                a, b = self.src.span(node)
                start, _ = self.src.span(node.elt.value)
                text = f"await asyncio.gather(*[{self.src.text[start:b - 1]}])"
                self.add("concurrent", node, self.src.edit((a, b, text)), "concurrent.together", 0.9, what=_clip(self.src.of(node.elt.value), 34))
            elif isinstance(node, ast.AsyncWith) and len(node.items) == 1 and re.search(r"sem|limit|slot|lock", self.src.of(node.items[0].context_expr), re.I):
                a, b = self.src.block(node.lineno, node.end_lineno)
                first, _ = self.src.block(node.body[0].lineno, node.end_lineno)
                shift = node.body[0].col_offset - node.col_offset
                body = "".join(line[shift:] if line[:shift].isspace() else line for line in self.src.text[first:b].splitlines(keepends=True))
                self.add("concurrent", node, self.src.edit((a, b, body)), "concurrent.unlimited", 0.7, what=_clip(self.src.of(node.items[0].context_expr), 30))

    def falsy(self):
        """只认None，还是空字典、空串、0也算没有。两种写法只在取值为空又不是None时才有差别。"""
        found = only_tested(self.fn)
        for node in ast.walk(self.fn):
            tests = [node.test] if isinstance(node, (ast.If, ast.While, ast.IfExp)) else []
            while tests:
                test = tests.pop()
                if isinstance(test, ast.BoolOp):
                    tests += test.values
                    continue
                turned = isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not)
                what = test.operand if turned else test
                a, b = self.src.span(test)
                if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Is, ast.IsNot)) and getattr(test.comparators[0], "value", 0) is None:
                    name = self.src.of(test.left)
                    text = f"not {name}" if isinstance(test.ops[0], ast.Is) else name
                    self.add("falsy", test, self.src.edit((a, b, text)), "falsy.wide", 0.75, name=_clip(name, 30))
                elif isinstance(what, (ast.Name, ast.Attribute, ast.Subscript)) and id(what) not in found and id(test) not in found and not self._listed(what):
                    name = self.src.of(what)
                    self.add("falsy", test, self.src.edit((a, b, f"{name} is {'' if turned else 'not '}None")), "falsy.narrow", 0.6, name=_clip(name, 30))

    def _listed(self, node) -> bool:
        """本来就是列表、字典的变量，判断空不空就是本意，没有人会当成在判断None。"""
        return isinstance(node, ast.Name) and node.id in self.boxes

    # ---- 前后几次调用之间 ----

    def between(self):
        """一次调用会给后一次留下东西时才有的误解：腾位置先去掉谁、用过算不算新的、改没改状态、按谁分开算。"""
        habit = habits(parse(self.piece.text), self.piece.entry)
        if not habit["lasting"]:
            return
        self._eviction(habit)
        self._states(habit)
        self._always()
        self._together(habit)

    def _before(self, stmt, line):
        """在一条语句前面加一句。写在同一行里的用分号隔开。"""
        a, _ = self.src.span(stmt)
        alone = not self.src.lines[stmt.lineno - 1][: stmt.col_offset].strip()
        return self.src.edit((a, a, f"{line}\n{_indent(stmt)}" if alone else f"{line}; "))

    def _without(self, stmt):
        body = next((b for _, b in _bodies(self.fn) if stmt in b), [])
        if len(body) == 1:
            return self.src.edit((*self.src.span(stmt), "pass"))
        return self.src.edit((*self.src.block(stmt.lineno, stmt.end_lineno), ""))

    def _eviction(self, habit):
        queued = set()  # 按放进去的先后淘汰的容器
        for node in _calls(self.fn):
            inner = node.args[0] if len(node.args) == 1 else None
            if _dotted(node.func) == "next" and isinstance(inner, ast.Call) and _dotted(inner.func) == "iter" and len(inner.args) == 1 and _spelt(inner.args[0]) in habit["boxes"]:
                queued.add(_spelt(inner.args[0]))
                self.add("evict", node, self.src.edit((*self.src.span(inner.func), "reversed")), "evict.newest", 0.7)
            elif isinstance(node.func, ast.Attribute) and _spelt(node.func.value) in habit["boxes"]:
                a, b = self.src.span(node)
                box = self.src.of(node.func.value)
                if node.func.attr == "popitem" and node.keywords and getattr(node.keywords[0].value, "value", None) is False:
                    queued.add(_spelt(node.func.value))
                    self.add("evict", node, self.src.edit((a, b, f"{box}.popitem()")), "evict.newest", 0.7)
                elif node.func.attr == "popleft":
                    self.add("evict", node, self.src.edit((a, b, f"{box}.pop()")), "evict.newest", 0.7)
        for stmt in (s for _, body in _bodies(self.fn) for s in body):
            value = getattr(stmt, "value", None)
            if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Attribute):
                continue
            box, again = _spelt(value.func.value), isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Subscript)
            if value.func.attr == "move_to_end" or again and value.func.attr == "pop" and value.args and _spelt(stmt.targets[0].value) == box and self.src.of(stmt.targets[0].slice) == self.src.of(value.args[0]):
                queued.discard(box)
                self.add("evict", stmt, self._without(stmt), "evict.placed", 0.9)
        for box in queued:
            for stmt, key in self._found(box):
                name = self.src.of(key)
                self.add("evict", stmt, self._before(stmt, f"{box}[{name}] = {box}.pop({name})"), "evict.used", 0.9)

    def _found(self, box):
        """在容器里找到了之后先执行的那条语句，以及用的是哪个键。"""
        looked = {n.targets[0].id: n.value.args[0] for n in ast.walk(self.fn) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Call)
                  and isinstance(n.value.func, ast.Attribute) and n.value.func.attr == "get" and n.value.args and _spelt(n.value.func.value) == box}
        for _, body in _bodies(self.fn):
            for i, stmt in enumerate(body):
                if not isinstance(stmt, ast.If):
                    continue
                test, there, key = stmt.test, True, None
                if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
                    test, there = test.operand, False
                if isinstance(test, ast.Compare) and len(test.ops) == 1:
                    if isinstance(test.ops[0], (ast.In, ast.NotIn)) and _spelt(test.comparators[0]) == box:
                        key, there = test.left, there == isinstance(test.ops[0], ast.In)
                    elif isinstance(test.ops[0], (ast.Is, ast.IsNot)) and getattr(test.comparators[0], "value", 0) is None and isinstance(test.left, ast.Name):
                        key, there = looked.get(test.left.id), there == isinstance(test.ops[0], ast.IsNot)
                elif isinstance(test, ast.Name):
                    key = looked.get(test.id)
                if key is not None:
                    after = stmt.body[0] if there else stmt.orelse[0] if stmt.orelse else body[i + 1] if i + 1 < len(body) else None
                    if after is not None:
                        yield after, key

    def _states(self, habit):
        """漏记了某一步会改状态：成功后清零、失败后累加、加载完存起来。"""
        for stmt in (s for _, body in _bodies(self.fn) for s in body):
            spot = stmt.targets[0] if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 else stmt.target if isinstance(stmt, ast.AugAssign) else None
            kept = isinstance(spot, ast.Subscript) and _spelt(spot.value) in habit["boxes"] or isinstance(spot, ast.Attribute) and _spelt(spot.value) in {"self", *self.params}
            if kept:
                shown = {"slot": _clip(self.src.of(spot), 34), "value": _clip(self.src.of(stmt.value), 30)}
                self.add("drop", stmt, self._without(stmt), "drop.tally" if isinstance(stmt, ast.AugAssign) else "drop.state", 0.6, **shown)

    def _always(self):
        for stmt in (s for _, body in _bodies(self.fn) for s in body):
            if isinstance(stmt, ast.If) and not stmt.orelse and not isinstance(stmt.body[-1], (ast.Raise, ast.Return, ast.Continue, ast.Break)):
                self.add("guard_drop", stmt, self.src.edit((*self.src.span(stmt.test), "True")), "guard.always", 0.6, cond=_clip(self.src.of(stmt.test)), what=_clip(self.src.of(stmt.body[0]), 40))

    def _together(self, habit):
        """不同的人、不同的键合在一起算。"""
        changes, first = [], None
        for node in ast.walk(self.fn):
            spot = None
            if isinstance(node, ast.Subscript) and _spelt(node.value) in habit["boxes"]:
                spot = node.slice
            elif isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)) and _spelt(node.comparators[0]) in habit["boxes"]:
                spot = node.left
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args and (
                    _spelt(node.func.value) in habit["boxes"] or _spelt(node.func.value).partition(PIPE)[0] in habit["vaults"]):
                spot = node.args[0]
            if spot is not None and any(isinstance(n, ast.Name) and n.id in habit["filed"] for n in ast.walk(spot)):
                changes.append((*self.src.span(spot), "'all'"))
                first = first or node
        if changes:
            self.add("scope", first, self.src.edit(*dict.fromkeys(changes)), "scope.shared", 0.7, name=habit["keys"][0])

    # ---- 结构改动 ----

    def guards(self):
        for _, body in _bodies(self.fn):
            for stmt in body:
                if not isinstance(stmt, ast.If):
                    continue
                if stmt.orelse:
                    self._branch(stmt)
                    continue
                exits = stmt.body and isinstance(stmt.body[-1], (ast.Raise, ast.Return, ast.Continue, ast.Break))
                condition = _clip(self.src.of(stmt.test))
                a, b = self.src.block(stmt.lineno, stmt.end_lineno)
                if len(body) == 1:
                    text = self.src.edit((a, b, f"{_indent(stmt)}pass\n"))
                else:
                    text = self.src.edit((a, b, ""))
                if exits:
                    what = {ast.Raise: "raise", ast.Return: "return", ast.Continue: "continue", ast.Break: "break"}[type(stmt.body[-1])]
                    self.add("guard_drop", stmt, text, f"guard.{what}", 0.75, cond=condition)
                else:
                    self.add("guard_drop", stmt, text, "guard.extra", 0.5, cond=condition, what=_clip(self.src.of(stmt.body[0]), 40))
                x, y = self.src.span(stmt.test)
                inner = self.src.text[x:y]
                flipped = inner[4:].strip() if inner.startswith("not ") else f"not ({inner})"
                self.add("negate", stmt, self.src.edit((x, y, flipped)), "negate", 0.25, flipped=_clip(flipped), cond=condition)

    def _branch(self, stmt):
        """后面还有elif或else时，模拟“没想到这种情况会单独处理”，直接按后面的分支走。"""
        a, b = self.src.block(stmt.lineno, stmt.end_lineno)
        after = stmt.orelse[0]
        rest = self.src.text[self.src.block(_lead(after), after.end_lineno)[0]:b]
        nested, chained = self.src.text[a:b].lstrip().startswith("elif"), rest.lstrip().startswith("elif")
        if nested:
            text = rest if chained else f"{_indent(stmt)}else:\n{rest}"
        elif chained:
            text = rest.replace("elif", "if", 1)
        else:
            step = after.col_offset - stmt.col_offset
            text = "".join(line[step:] if not line[:step].strip() else line for line in rest.splitlines(keepends=True))
        self.add("guard_drop", stmt, self.src.edit((a, b, text)), "guard.branch", 0.6, cond=_clip(self.src.of(stmt.test)))

    def sequence(self):
        for _, body in _bodies(self.fn):
            for one, two in zip(body, body[1:], strict=False):
                first, second = _effect(one), _effect(two)
                if first is None or second is None:
                    continue
                stored = {n.id for n in ast.walk(one) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
                used = {n.id for n in ast.walk(two) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
                if stored & used:
                    continue
                a1, b1 = self.src.block(one.lineno, one.end_lineno)
                a2, b2 = self.src.block(two.lineno, two.end_lineno)
                text = self.src.edit((a1, b1, self.src.text[a2:b2]), (a2, b2, self.src.text[a1:b1]))
                x, y = _clip(self.src.of(first.func), 30), _clip(self.src.of(second.func), 30)
                self.add("order", one, text, "order", 0.9, first=x, second=y)
            for stmt in body:
                if isinstance(stmt, ast.Expr) and _effect(stmt) is not None and len(body) > 1:
                    a, b = self.src.block(stmt.lineno, stmt.end_lineno)
                    name = _clip(self.src.of(_effect(stmt).func), 34)
                    self.add("drop", stmt, self.src.edit((a, b, "")), "drop", 0.5, what=name)

    def _first(self):
        body = self.fn.body
        head = 1 if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and len(body) > 1 else 0
        return body[head]

    def _empty_value(self):
        kinds = [type(n.value) for n in ast.walk(self.fn) if isinstance(n, ast.Return) and n.value is not None]
        returns = [n.value for n in ast.walk(self.fn) if isinstance(n, ast.Return) and n.value is not None]
        if any(k in (ast.List, ast.ListComp) for k in kinds) or any(isinstance(r, ast.Subscript) and isinstance(r.slice, ast.Slice) for r in returns):
            return "[]"
        names = {r.id for r in returns if isinstance(r, ast.Name)}
        for n in ast.walk(self.fn):
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in n.targets) and isinstance(n.value, ast.List):
                return "[]"
        if any(isinstance(r, ast.BinOp) for r in returns):
            return "0"
        return "None"

    def empty_guard(self):
        """人往往记得自己的意图。这里模拟“我以为空值已经处理过”。"""
        first = self._first()
        a, _ = self.src.block(_lead(first), first.end_lineno)
        value = self._empty_value()
        services = {
            _dotted(c.func).split(".")[0] for c in _calls(self.fn)
            if isinstance(c.func, ast.Attribute) and (self._outside(c, SLOW | WRITES) or c.func.attr not in BUILTIN_METHODS)
        }
        for name in self.params[:4]:
            if name in services:
                continue
            touched = any(
                (isinstance(n, (ast.Subscript, ast.Attribute)) and isinstance(n.value, ast.Name) and n.value.id == name)
                or (isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.iter, ast.Name) and n.iter.id == name)
                or (isinstance(n, ast.Call) and _dotted(n.func) in {"len", "sum", "max", "min"} and any(isinstance(x, ast.Name) and x.id == name for x in n.args))
                for n in ast.walk(self.fn)
            )
            if touched:
                guard = f"{_indent(first)}if not {name}:\n{_indent(first)}    return {value}\n"
                # 多行推导式先读迭代对象，出错时还没走到赋值那一行。
                value_node = getattr(first, "value", None)
                at = value_node.generators[0].iter if isinstance(value_node, (ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)) else first
                self.add("guard_add", at, self.src.edit((a, a, guard)), "empty.param", 0.6, name=name, value=value)
        for _, body in _bodies(self.fn):
            for stmt, following in zip(body, body[1:], strict=False):
                value_node = getattr(stmt, "value", None)
                if isinstance(value_node, ast.Await):
                    value_node = value_node.value
                if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name) and isinstance(value_node, ast.Call) and isinstance(value_node.func, ast.Attribute):
                    name = stmt.targets[0].id
                    checked = isinstance(following, ast.If) and any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(following.test))
                    later = any(isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.value, ast.Name) and n.value.id == name
                                for s in body[body.index(stmt) + 1:] for n in ast.walk(s))
                    if later and not checked:
                        _, end = self.src.block(stmt.lineno, stmt.end_lineno)
                        guard = f"{_indent(stmt)}if not {name}:\n{_indent(stmt)}    return None\n"
                        self.add("guard_add", stmt, self.src.edit((end, end, guard)), "empty.result", 0.6, call=_clip(self.src.of(value_node.func), 30), name=name)

    def swallow(self):
        """外部调用没有被try包住时，模拟“我以为失败会被接住”。"""
        covered = set()
        for node in ast.walk(self.fn):
            if isinstance(node, ast.Try):
                covered.update(id(n) for s in node.body for n in ast.walk(s))
        for _, body in _bodies(self.fn):
            for stmt in body:
                if id(stmt) in covered or not isinstance(stmt, (ast.Expr, ast.Assign, ast.Return)) or _is_log(stmt):
                    continue
                value = stmt.value
                if isinstance(value, ast.Await):
                    value = value.value
                if not (isinstance(value, ast.Call) and self._outside(value, SLOW | WRITES)):
                    continue
                a, b = self.src.block(stmt.lineno, stmt.end_lineno)
                pad = _indent(stmt)
                inner = "".join("    " + line for line in self.src.text[a:b].splitlines(keepends=True))
                text = self.src.edit((a, b, f"{pad}try:\n{inner}{pad}except Exception:\n{pad}    return None\n"))
                name = _clip(self.src.of(value.func), 30)
                self.add("swallow", stmt, text, "swallow", 0.6, call=name)

    def _maker(self, name):
        """复制一份该用dict、set还是list，先看标注，再看代码怎么用它。"""
        note = next((ast.unparse(a.annotation).lower() for a in (*self.fn.args.posonlyargs, *self.fn.args.args, *self.fn.args.kwonlyargs) if a.arg == name and a.annotation), "")
        for word in ("dict", "set", "list"):
            if word in note.split("[")[0] or word == "dict" and note.split("[")[0].endswith(("mapping", "counter")):
                return word
        slots = [n.slice for n in ast.walk(self.fn) if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == name]
        tested = {ast.dump(n.left) for n in ast.walk(self.fn) if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn)) and isinstance(n.comparators[0], ast.Name) and n.comparators[0].id == name}
        asked = {n.func.attr for n in ast.walk(self.fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == name}
        if asked & {"update", "setdefault", "popitem", "items", "keys", "values", "get"} or any(isinstance(s, ast.Constant) and isinstance(s.value, str) or ast.dump(s) in tested for s in slots):
            return "dict"
        return "set" if asked & {"add", "discard"} else "list"

    def _changed(self, name):
        """代码在哪里就地改动了它。"""
        for n in ast.walk(self.fn):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == name and n.func.attr in CHANGING:
                return n
            if isinstance(n, ast.Subscript) and isinstance(n.ctx, (ast.Store, ast.Del)) and isinstance(n.value, ast.Name) and n.value.id == name:
                return n
        return None

    def _copied(self, value):
        """dict(x)、x.copy()、x[:]、{**x}这类先复制一份的写法，返回被复制的那个。"""
        if isinstance(value, ast.Call) and not value.keywords:
            name = _dotted(value.func) or ""
            if len(value.args) == 1 and name.rpartition(".")[2] in {"copy", "deepcopy"}:
                return value.args[0]
            if len(value.args) == 1 and name in {"dict", "list", "set"} and (self.src.of(value.args[0]) in self.lasting or isinstance(value.args[0], ast.Name) and self._maker(value.args[0].id) == name):
                return value.args[0]
            if not value.args and isinstance(value.func, ast.Attribute) and value.func.attr == "copy":
                return value.func.value
        if isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice) and not (value.slice.lower or value.slice.upper or value.slice.step):
            return value.value
        if isinstance(value, ast.Dict) and value.keys == [None]:
            return value.values[0]
        return value.elts[0].value if isinstance(value, ast.List) and len(value.elts) == 1 and isinstance(value.elts[0], ast.Starred) else None

    def copying(self):
        """先复制一份再改时，模拟“我以为直接改的就是传进来的那份”。"""
        for stmt in ast.walk(self.fn):
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and self._changed(stmt.targets[0].id):
                source = self._copied(stmt.value)
                if source is not None and re.split(r"[.\[(]", self.src.of(source))[0] in self.params:
                    self.add("alias", stmt, self.src.edit((*self.src.span(stmt.value), self.src.of(source))), "copied", 0.9, name=_clip(self.src.of(source), 30))

    def aliasing(self):
        first = self._first()
        a, _ = self.src.block(_lead(first), first.end_lineno)
        optional = {x.arg for x in self.fn.args.args[len(self.fn.args.args) - len(self.fn.args.defaults):]} if self.fn.args.defaults else set()
        for name in self.params:
            if name in optional or name in self.objects:
                continue
            if hit := self._changed(name):
                self.add("alias", hit, self.src.edit((a, a, f"{_indent(first)}{name} = {self._maker(name)}({name})\n")), "alias", 0.8, name=name)

    def _lasting(self):
        """调用结束后还留着的容器：模块级变量、对象的字段。写成代码里的样子，例如DEFAULTS、self.defaults。"""
        def boxed(value):
            return isinstance(value, (ast.List, ast.Dict, ast.Set)) or isinstance(value, ast.Call) and (_dotted(value.func) or "").rpartition(".")[2] in BOXES

        made = [n for n in ast.walk(self.tree) if isinstance(n, (ast.Assign, ast.AnnAssign)) and boxed(n.value)]
        names = {self.src.of(t) for n in made for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if n in self.tree.body or self.src.of(t).startswith("self.")}
        return names | {k for k, v in hints_for(self.piece).items() if k.startswith("self.") and k.count(".") == 1 and v in ("dict", "entries", "list", "set")}

    def sharing(self):
        """交出去的、拿来改的就是一直留着的那份东西本身，模拟“我以为是一份新的”。先复制再交出去的，反过来模拟。"""
        same = {}
        for stmt in ast.walk(self.fn):
            if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                continue
            name, source, inner = stmt.targets[0].id, self.src.of(stmt.value), self._copied(stmt.value)
            if source in self.lasting:
                same[name] = source
                if self._changed(name):
                    self.add("lent", stmt, self.src.edit((*self.src.span(stmt.value), f"{source}.copy()")), "borrowed", 0.9, name=name, source=source)
            elif inner is not None and self._changed(name) and ((source := self.src.of(inner)) in self.lasting or source.startswith("self.")):
                self.add("lent", stmt, self.src.edit((*self.src.span(stmt.value), source)), "cloned", 0.9, name=name, source=source)
        for stmt in ast.walk(self.fn):
            if not isinstance(stmt, ast.Return) or stmt.value is None:
                continue
            text, inner = self.src.of(stmt.value), self._copied(stmt.value)
            if (source := same.get(text, text)) in self.lasting:
                self.add("lent", stmt, self.src.edit((*self.src.span(stmt.value), f"{text}.copy()")), "handed", 0.9, name=source)
            elif inner is not None and (source := same.get(self.src.of(inner), self.src.of(inner))) in self.lasting:
                self.add("lent", stmt, self.src.edit((*self.src.span(stmt.value), self.src.of(inner))), "fresh", 0.9, name=source)

    def shared_default(self):
        args = self.fn.args
        named = args.args[len(args.args) - len(args.defaults):] if args.defaults else []
        first = self._first()
        a, _ = self.src.block(_lead(first), first.end_lineno)
        for arg, default in zip(named, args.defaults, strict=False):
            if isinstance(default, (ast.List, ast.Dict)) and not getattr(default, "elts", getattr(default, "keys", None)):
                x, y = self.src.span(default)
                empty = self.src.text[x:y]
                text = self.src.edit((x, y, "None"), (a, a, f"{_indent(first)}if {arg.arg} is None:\n{_indent(first)}    {arg.arg} = {empty}\n"))
                self.add("shared", self.fn, text, "shared", 1.0, name=arg.arg)

    def repeat(self):
        writes = [c for c in _calls(self.fn) if self._outside(c, WRITES)]
        if not writes:
            return
        # 查到旧记录就返回时，再查一次不能说明重复写入。更新已有记录也算写。
        write = min(writes, key=lambda c: c.lineno)
        for node in ast.walk(self.fn):
            if isinstance(node, ast.Return) and node.lineno < write.lineno and not any(self._outside(c, WRITES | {"update"}) for c in _calls(node)):
                return
        first = self._first()
        a, _ = self.src.block(_lead(first), first.end_lineno)
        shown = self.src.edit((a, a, f"{_indent(first)}{REPEAT_NOTE.get(self.lang, REPEAT_NOTE['en'])}\n"))
        self.add("repeat", write, shown, "repeat", 0.7, memo=True)

    def normalize(self):
        """文本比较时，模拟“我以为会忽略大小写和首尾空格”。"""
        for node in ast.walk(self.fn):
            if not isinstance(node, ast.Compare) or len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
                continue
            left, right = node.left, node.comparators[0]
            literal = isinstance(right, ast.Constant) and isinstance(right.value, str) and right.value == right.value.lower()
            literal = literal or (isinstance(right, (ast.Tuple, ast.List, ast.Set)) and right.elts
                                  and all(isinstance(e, ast.Constant) and isinstance(e.value, str) and e.value == e.value.lower() for e in right.elts))
            if literal and isinstance(left, ast.Name) and left.id in self.params:
                a, b = self.src.span(left)
                self.add("normalize", node, self.src.edit((a, b, f"{left.id}.strip().lower()")), "normalize", 0.5, name=left.id)


    def tidying(self):
        """整理文字的函数没有分支，容易记错的是最后有没有改大小写、去空格。别处问得出来就不问这个。"""
        for node in _calls(self.fn):
            kind = {"lower": "tidy.lower", "casefold": "tidy.lower", "upper": "tidy.upper", "strip": "tidy.strip"}.get(getattr(node.func, "attr", ""))
            if kind and not node.args and not node.keywords and id(node) not in self.notes and not _is_log(node):
                kept = self.src.of(node.func.value)
                name = f"`{kept}`" if len(kept) <= 40 else "这一步得到的文字" if self.lang == "zh" else "the text at this step"
                self.add("tidy", node, self.src.edit((*self.src.span(node), kept)), kind, 0.5, name=name)


def build_variants(piece: Slice, lang: str = "zh") -> list[Variant]:
    rows = Catalogue(piece, lang).build()
    if piece.inner:  # 壳里没什么可记错的，容易记错的地方在真正干活的那个函数里
        seen = {v.text for v in rows}
        rows += [replace(v, id=f"in-{v.id}") for v in Catalogue(replace(piece, entry=piece.inner, inner=""), lang).build() if v.text not in seen and not v.memo]
    return rows
