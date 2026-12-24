"""受限的Python表达式。

写检查的可能是模型，要能用真实的值来算，又不能碰到解释器，也不能把机器拖垮。做法是先按白名单检查语法树，
再把会放大开销的运算换成有上限的版本，最后编译执行。能用的只有数据、下面列出的函数和方法。
"""

import ast
import functools

STEPS = 5_000
SIZE = 5_000


class Refused(ValueError):
    """写法不在允许范围内。args是(原因键, 细节)。"""


class Overrun(Exception):
    """算得太久或太大。"""


class Unknown(Exception):
    """算到一半要用没有读过的输入，说不准结果是什么。"""


class Anything:
    """代码没有读过的输入。它取什么值结果都一样，和它有关的比较既可能成立，也可能不成立。"""

    def _maybe(self, *_, **__):
        return self

    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __rtruediv__ = __floordiv__ = __mod__ = __neg__ = __getitem__ = _maybe
    get = lower = upper = strip = _maybe

    def __iter__(self):
        raise Unknown()

    def __repr__(self):
        return "任意值"


class Nothing:
    """函数抛了异常，没有返回值。拿它做任何比较都不成立。"""

    def __bool__(self):
        raise TypeError("没有返回值")

    def __repr__(self):
        return "没有返回值"


ANY, NOTHING = Anything(), Nothing()


class Ref:
    """没有具体内容的外部对象。同一条路径就是同一个东西。

    fields是代码读过的属性。loose表示它来自输入，内容可以是任何值；sure表示它在那次执行里确实为真。labels是给人看的几种写法。
    """

    def __init__(self, path: str, fields: dict | None = None, loose: bool = False, sure: bool = False, labels: tuple = ()):
        self.path, self.fields, self.loose, self.sure, self.labels = path, fields or {}, loose, sure, labels or (path,)

    def __eq__(self, other):
        return self.path == other.path if isinstance(other, (Ref, Box)) else other.strip("‹›") in self.labels if isinstance(other, str) else False

    def __hash__(self):
        return hash(self.path)

    def __bool__(self):
        if vague(self):
            raise Unknown()
        return True

    def __getitem__(self, key):
        return self.fields.get(key, ANY)

    def get(self, key, default=None):
        return self.fields.get(key, ANY)

    def __iter__(self):
        raise Unknown() if self.loose else TypeError(f"{self.labels[0]}没有具体内容")

    def __repr__(self):
        return self.labels[0]


class Box(dict):
    """外部给回来的字典。代码读过的键有真实内容，明确没有的键取不到，其余的说不准。"""

    def __init__(self, items, path: str, gone=()):
        super().__init__(items)
        self.path, self.gone = path, tuple(gone)

    def __missing__(self, key):
        if key in self.gone:
            raise KeyError(key)
        return ANY

    def get(self, key, default=None):
        return self[key] if dict.__contains__(self, key) else default if key in self.gone else ANY

    def _all(self):
        raise Unknown()

    __iter__ = keys = values = items = _all


def vague(x) -> bool:
    """说不准是真是假。"""
    return x is ANY or isinstance(x, Ref) and x.loose and not x.sure


def same(a, b):
    """和True、False比较时看真假。外部给的同一样东西按来路比较。"""
    if isinstance(a, (Ref, Box)) and isinstance(b, (Ref, Box)):
        return a.path == b.path
    if isinstance(a, bool) != isinstance(b, bool) and not (type(a) in (int, float) or type(b) in (int, float)):
        return bool(a) == bool(b)
    if isinstance(a, float) and type(b) in (int, float) or isinstance(b, float) and type(a) in (int, float):
        return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return dict.keys(a) == dict.keys(b) and all(same(v, b[k]) for k, v in dict.items(a))
    return a == b


def figure(x=0, *_):
    """文本能当数字看时转成数字，否则给None，让后面的比较不成立。"""
    if x is ANY or isinstance(x, (int, float)):
        return x
    text = x.strip().lstrip("-") if isinstance(x, str) else ""
    if not text.replace(".", "", 1).isdigit():
        return None
    return float(x) if "." in text else int(x)


def _size(value):
    if isinstance(value, (str, list, tuple, dict, set)) and len(value) > SIZE:
        raise Overrun()
    return value


def _mul(a, b):
    if a is ANY or b is ANY:
        return ANY
    for box, times in ((a, b), (b, a)):
        if isinstance(box, (str, list, tuple)):
            if not isinstance(times, int) or len(box) * times > SIZE:
                raise Overrun()
            return box * times
    if isinstance(a, int) and isinstance(b, int) and a.bit_length() + b.bit_length() > 4000:
        raise Overrun()
    return a * b


def _pow(a, b):
    if not isinstance(b, (int, float)) or abs(b) > 64 or (isinstance(a, int) and a.bit_length() > 60):
        raise Overrun()
    return a**b


def _range(*parts):
    out = range(*parts)
    if len(out) > STEPS:
        raise Overrun()
    return out


def _replace(text, old, new, *rest):
    if isinstance(text, str) and len(text) * max(1, len(new)) > SIZE * 20:
        raise Overrun()
    return _size(text.replace(old, new, *rest))


def _join(sep, items):
    rows = list(items)
    if sum(len(r) + len(sep) for r in rows if isinstance(r, str)) > SIZE:
        raise Overrun()
    return sep.join(rows)


KINDS = {int: int, figure: (int, float), str: str, list: list, dict: dict, set: set, tuple: tuple, bool: bool}


def _isinstance(x, kinds):
    if x is ANY or isinstance(x, Ref):  # 外部给的对象没有说明是什么类型，说不准就不当反例
        return ANY
    flat = []
    for k in kinds if isinstance(kinds, tuple) else (kinds,):
        found = KINDS.get(k, k)
        flat += found if isinstance(found, tuple) else [found]
    return isinstance(x, tuple(flat))


def _len(x):
    return ANY if x is ANY or isinstance(x, Box) or isinstance(x, Ref) and x.loose else len(x)


FUNCTIONS = {
    "len": _len, "sum": sum, "max": max, "min": min, "abs": abs, "round": round, "sorted": sorted, "set": set, "list": list, "tuple": tuple, "dict": dict,
    "str": str, "repr": repr, "int": figure, "float": figure, "bool": bool, "any": any, "all": all, "range": _range, "enumerate": enumerate, "zip": zip,
    "reversed": lambda x: list(reversed(x)), "isinstance": _isinstance, "ord": ord, "chr": chr,
}
METHODS = frozenset(
    "startswith endswith strip lstrip rstrip split rsplit partition rpartition splitlines lower upper title isdigit isalpha isalnum isspace isupper islower "
    "replace find rfind index count join removeprefix removesuffix get keys values items union intersection difference issubset issuperset isdisjoint".split()
)
NODES = (
    ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.UAdd, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.BitAnd, ast.BitOr, ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot, ast.Call, ast.keyword,
    ast.Name, ast.Load, ast.Store, ast.Constant, ast.Attribute, ast.Subscript, ast.Slice, ast.List, ast.Tuple, ast.Set, ast.Dict, ast.IfExp, ast.ListComp,
    ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.Lambda, ast.arguments, ast.arg, ast.JoinedStr, ast.FormattedValue,
)
OPS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.In: "in", ast.NotIn: "not in", ast.Is: "==", ast.IsNot: "!="}


def _open(x) -> bool:
    return x is ANY or isinstance(x, Ref) and x.loose


def _among(a, box):
    """这个外部对象在不在里面。在，或者里面都是写明了的值，就说得准；还有别的来路不明的东西时，说不准。"""
    if isinstance(box, Box):
        return True if dict.__contains__(box, a) else False if a in box.gone else ANY
    if any(isinstance(x, Ref) and x.path == a.path for x in box):
        return True
    return ANY if not isinstance(box, dict) and any(_open(x) for x in box) else any(same(a, x) for x in box)


def _pair(op, a, b):
    if a is NOTHING or b is NOTHING:
        return False
    if op in {"in", "not in"} and isinstance(a, Ref) and isinstance(b, (dict, list, tuple, set)):
        found = _among(a, b)
        return found if op == "in" or found is ANY else not found
    if _open(a) or _open(b):
        settled = isinstance(a, Ref) and isinstance(b, Ref) or any(isinstance(x, Ref) for x in (a, b)) and any(x is None or x is False or x == "" for x in (a, b) if not isinstance(x, Ref))
        if not settled or op not in {"==", "!="}:
            return ANY
    if op == "==":
        return same(a, b)
    if op == "!=":
        return not same(a, b)
    if isinstance(b, Box):
        found = True if dict.__contains__(b, a) else False if a in b.gone else ANY
        return found if op == "in" or found is ANY else not found
    if op == "in":
        return any(same(a, x) for x in b) if isinstance(b, (list, tuple)) else a in b
    if op == "not in":
        return not any(same(a, x) for x in b) if isinstance(b, (list, tuple)) else a not in b
    if a is None or b is None or isinstance(a, str) != isinstance(b, str):
        return False
    return a < b if op == "<" else a <= b if op == "<=" else a > b if op == ">" else a >= b


def _cmp(*parts):
    """a < b < c这样的连写逐段比较。"""
    out = True
    for i in range(0, len(parts) - 2, 2):
        got = _pair(parts[i + 1], parts[i], parts[i + 2])
        if got is not ANY and not got:
            return False
        out = ANY if got is ANY else out
    return out


def _not(x):
    return ANY if vague(x) else not x


def _and(*parts):
    """有一段明确不成立就不成立，否则只要有一段说不准，整体就说不准。"""
    out = True
    for part in parts:
        got = part()
        if vague(got):
            out = ANY
        elif not got:
            return got
        elif out is not ANY:
            out = got
    return out


def _or(*parts):
    out = False
    for part in parts:
        got = part()
        if vague(got):
            out = ANY
        elif got:
            return got
        elif out is not ANY:
            out = got
    return out


class _Guard(ast.NodeTransformer):
    """把会放大开销的运算换成有上限的版本，把比较和逻辑换成认识“没读过”的版本。"""

    @staticmethod
    def _call(name, *args):
        return ast.Call(func=ast.Name(id=name, ctx=ast.Load()), args=list(args), keywords=[])

    @staticmethod
    def _later(node):
        return ast.Lambda(args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]), body=node)

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, (ast.Mult, ast.Pow)):
            return self._call("_mul" if isinstance(node.op, ast.Mult) else "_pow", node.left, node.right)
        return self._call("_size", node) if isinstance(node.op, ast.Add) else node

    def visit_BoolOp(self, node):
        self.generic_visit(node)
        return self._call("_and" if isinstance(node.op, ast.And) else "_or", *(self._later(v) for v in node.values))

    def visit_Compare(self, node):
        self.generic_visit(node)
        parts = [node.left]
        for op, right in zip(node.ops, node.comparators, strict=True):
            parts += [ast.Constant(value=OPS[type(op)]), right]
        return self._call("_cmp", *parts)

    def visit_UnaryOp(self, node):
        self.generic_visit(node)
        return self._call("_not", node.operand) if isinstance(node.op, ast.Not) else node

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"replace", "join"}:
            return self._call("_" + node.func.attr, node.func.value, *node.args)
        return node

    def visit_comprehension(self, node):
        self.generic_visit(node)
        node.iter = self._call("_loop", node.iter)
        return node


def read(text: str, names, fields=()) -> ast.expr:
    """解析并检查。names是可以引用的名字，fields是可以从某一次调用上读的字段，例如second.result、earlier[-1].raised。用到的名字记在used里。"""
    tree = ast.parse(text.strip(), mode="eval").body
    own = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    own |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.Lambda) for a in (*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs)}
    for name in own:
        if name.startswith("_") and name != "_" or name in names or name in FUNCTIONS:
            raise Refused("name", name)
    for node in ast.walk(tree):
        if not isinstance(node, NODES):
            raise Refused("node", type(node).__name__)
        if isinstance(node, ast.Name) and node.id not in own and node.id not in names and node.id not in FUNCTIONS:
            raise Refused("name", node.id)
        if isinstance(node, ast.Attribute) and node.attr not in METHODS and node.attr not in fields:  # 别的取值上没有这些字段，读了只会算不出来
            raise Refused("read", node.attr)
        if isinstance(node, ast.Call) and (not isinstance(node.func, (ast.Name, ast.Attribute)) or isinstance(node.func, ast.Name) and node.func.id in own):
            raise Refused("form", "")
        if isinstance(node, ast.FormattedValue) and node.format_spec is not None:
            raise Refused("node", "format_spec")
        if isinstance(node, ast.Constant) and (isinstance(node.value, (bytes, complex)) or type(node.value) is int and node.value.bit_length() > 200):
            raise Refused("node", "Constant")
    tree.used = frozenset(n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in names)
    tree.source = ast.unparse(tree)
    return tree


@functools.lru_cache(maxsize=1024)
def _code(source: str):
    tree = ast.Expression(body=_Guard().visit(ast.parse(source, mode="eval").body))
    return compile(ast.fix_missing_locations(tree), "<检查>", "eval")


def run(tree: ast.expr, look):
    """执行已经通过read检查的表达式。look(名字)给出它的取值。结果为ANY表示说不准。"""
    left = [STEPS]

    def loop(items):
        for item in items:
            left[0] -= 1
            if left[0] < 0:
                raise Overrun()
            yield item

    scope = {**FUNCTIONS, **{n: look(n) for n in tree.used}, "_mul": _mul, "_pow": _pow, "_size": _size, "_cmp": _cmp, "_not": _not, "_and": _and, "_or": _or,
             "_replace": _replace, "_join": _join, "_loop": loop, "__builtins__": {}}
    try:
        return eval(_code(tree.source), scope)  # noqa: S307 语法树已按白名单检查，作用域里没有内建函数
    except Unknown:
        return ANY
