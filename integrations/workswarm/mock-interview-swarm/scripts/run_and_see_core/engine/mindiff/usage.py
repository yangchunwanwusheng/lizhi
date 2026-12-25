"""从代码怎么用一样东西，看出它是文字、字典、列表，还是有自己方法的外部对象。只读代码，不执行。

位置沿用探查时的写法：参数text、对象的字段self.index、外部给回来的client.chat().content，列表里的每一项写成rows[*]。
"""

import ast
import builtins
import re

from mindiff.runner import FLAG, LIST_METHODS, PLACE, STANDARD, _spelt, is_service, looks_like_dict

KINDS = {"text": (str, bytes), "dict": (dict,), "list": (list, tuple), "set": (set,)}
OWN = {name for kinds in KINDS.values() for kind in kinds for name in dir(kind) if not name.startswith("__")}
VERBS = {"encode", "find", "format", "join", "replace", "split", "translate"}  # 只有文字才有，可外部对象也常这样命名：embedder.encode、formatter.format
SEPARATOR = re.compile(r"sep|delim|mark|char|token|pattern|newline|comma|prefix|suffix", re.I)
CODEC = re.compile(r"enc|codec|charset", re.I)
REMOTE = re.compile(r"Connect|Timeout|Network|HTTP|Request|Transport|RateLimit|Socket|Redis|\b(OS|IO|API)Error")
PARSERS = {"loads", "strptime", "fromisoformat"}  # 标准库里专门读文字的几个：json.loads、datetime.strptime
MATCHERS = {"match", "search", "fullmatch", "findall", "finditer", "split", "sub"}
WAITERS = {"wait_for", "shield", "create_task", "ensure_future"}
TELLING = {"items", "values", "keys", "setdefault"}  # 别的容器都没有，见到就知道是字典。get和pop谁都可能有，不算
SAME = {"list", "tuple", "set", "frozenset", "sorted", "reversed", "iter", "dict"}
READERS = {"len", "sum", "min", "max", "any", "all", "enumerate", "zip"} | SAME
CUT = {"part", "cut"}
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
MOST = 8


def _bare_name(node) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def joins_path(node) -> bool:
    """用斜杠接路径：root / "a.txt"、directory / name，不是除法。"""
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Div):
        return False
    texts = (*((node.right.body, node.right.orelse) if isinstance(node.right, ast.IfExp) else ()), node.right)
    return any(isinstance(t, ast.JoinedStr) or isinstance(t, ast.Constant) and isinstance(t.value, str) for t in texts) or joins_path(node.left) or not isinstance(node.right, ast.Constant) and bool(PLACE.search(_spelt(node.left)))


# 内置类型的方法收几个位置参数、认哪些关键字。标准库的签名各个Python版本给得不一样全，照着查会在不同版本上得出不同的结论，所以写在这里。
MANY = 99
TAKES = {
    **dict.fromkeys("capitalize casefold lower upper swapcase title isalnum isalpha isascii isdecimal isdigit isidentifier islower isnumeric isprintable isspace istitle isupper items keys values copy clear popitem reverse".split(), (0, 0)),
    **dict.fromkeys("append extend remove add discard isdisjoint issubset issuperset symmetric_difference symmetric_difference_update removeprefix removesuffix partition rpartition join zfill format_map fromhex".split(), (1, 1)),
    **dict.fromkeys("get setdefault fromkeys ljust rjust center".split(), (1, 2)), **dict.fromkeys("strip lstrip rstrip".split(), (0, 1)),
    **dict.fromkeys("find rfind index rindex startswith endswith count maketrans".split(), (1, 3)),
    **dict.fromkeys("union intersection difference intersection_update difference_update".split(), (0, MANY)),
    "insert": (2, 2), "replace": (2, 3, "count"), "split": (0, 2, "sep", "maxsplit"), "rsplit": (0, 2, "sep", "maxsplit"), "splitlines": (0, 1, "keepends"), "expandtabs": (0, 1, "tabsize"),
    "encode": (0, 2, "encoding", "errors"), "decode": (0, 2, "encoding", "errors"), "sort": (0, 0, "key", "reverse"), "hex": (0, 2, "sep", "bytes_per_sep"), "format": (0, MANY, "*"), "update": (0, MANY, "*"), "translate": (1, 1),
}
TAKES_OWN = {(list, "count"): (1, 1), (tuple, "count"): (1, 1), (list, "pop"): (0, 1), (dict, "pop"): (1, 2), (set, "pop"): (0, 0), (set, "update"): (0, MANY), (bytes, "translate"): (1, 2, "delete")}


def _takes(kind, call) -> bool:
    """内置类型的这个方法收不收这样的参数。"""
    name = call.func.attr
    if not hasattr(kind, name):
        return False
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return True
    least, most, *words = TAKES_OWN.get((kind, name)) or TAKES.get(name) or (0, MANY, "*")
    given = {k.arg for k in call.keywords}
    late = words if most < len(words) else words[max(0, len(call.args) - most + len(words)):]  # 前面已经按位置给过的，不能再按名字给一遍
    return len(call.args) <= most and len(call.args) + len(given) >= least and ("*" in words or given <= set(late))


def _does(owner: str, verb: str) -> bool:
    """名字说的就是专门做这件事的东西：splitter.split、counter.count、formatter.format。"""
    word = re.split(r"[_\W]+", owner.lower().strip("_"))[-1]
    return is_service(owner) or word.endswith(("er", "or")) and word[:4] == verb[:4]


def _asks_text(verb: str) -> bool:
    """这个方法的第一个参数只收文字：text.find(word)、text.startswith(prefix)。"""
    def takes(*values):
        try:
            getattr("", verb)(*values)
        except (ValueError, LookupError):
            return True
        except TypeError:
            return False
        return True

    thing = object()
    return verb != "join" and hasattr(str, verb) and any(takes(*["a"] * n) and not takes(*[thing] * n) for n in (1, 2))  # replace要两个


def _leaf(path: str) -> str:
    return re.split(r"[.\[]", re.sub(r"(\(…?\)|\[[^\]]*\])+$", "", path))[-1]


class Usage:
    """顺着赋值、循环和小函数的调用，记下每个名字的值从哪里来，再看代码对每个位置做了什么。

    来源有五种：it就是那样东西本身，copy是装着同样内容的另一份，each是由它们组成的一串，part是从那段文字里切出来的，
    cut是切成几段以后的其中一段，例如name, count = line.split(",")里的count。
    """

    def __init__(self, tree, entry):
        owner, _, leaf = entry.rpartition(".")
        cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), None)
        self.defs = {n.name: n for n in tree.body if isinstance(n, DEFS)}
        self.defs.update({f"self.{n.name}": n for n in (cls.body if cls else ()) if isinstance(n, DEFS) and not any(_bare_name(d) == "property" for d in n.decorator_list)})
        self.entry = self.defs.get(f"self.{leaf}" if owner else leaf) or next(n for n in (cls or tree).body if getattr(n, "name", "") == leaf)
        self.known = {n.name for n in tree.body if isinstance(n, (*DEFS, ast.ClassDef))}
        for n in tree.body:
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.JoinedStr, ast.BinOp)):
                self.known |= {t.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
        self.patterns = {ast.unparse(t) for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and ast.unparse(n.value.func) == "re.compile" for t in n.targets}
        self.known |= {p for p in self.patterns if p.isidentifier()}
        self.dicts = set()
        for _ in range(2):  # cfg = DEFAULTS这样换个名字的，第二遍才认得出
            for n in ast.walk(tree):
                if isinstance(n, (ast.Assign, ast.AnnAssign)) and (isinstance(n.value, (ast.Dict, ast.DictComp)) or isinstance(n.value, ast.Call) and _bare_name(n.value.func) in {"dict", "defaultdict", "OrderedDict"}
                                                                   or n.value is not None and ast.unparse(n.value).removesuffix(".copy()") in self.dicts):
                    self.dicts |= {ast.unparse(t) for t in (n.targets if isinstance(n, ast.Assign) else [n.target])}
        self.awaited = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Await)}
        self.classes = {n.name: [f.target.id for f in n.body if isinstance(f, ast.AnnAssign) and isinstance(f.target, ast.Name)] for n in tree.body if isinstance(n, ast.ClassDef)}
        self.env, self.order, self.back, self.grew = {}, [], {}, False
        self.votes, self.keys, self.digits, self.verbs, self.paths, self.parsed = {}, {}, set(), set(), {}, {}
        self._join(self.entry, {a.arg: {(a.arg, "it")} for a in self._args(self.entry)})
        init = next((n for n in (cls.body if cls else ()) if getattr(n, "name", "") == "__init__"), None)
        self.foreign = {a.arg for a in self._args(self.entry) if self._foreign(a.annotation)} | {f"self.{a.arg}" for a in (self._args(init) if init else ()) if self._foreign(a.annotation)}
        for _ in range(8):  # 循环里后面的赋值会影响前面，小函数的参数要等调用处看过才知道，交回什么要等它自己看过才知道
            self.grew = False
            for fn in list(self.order):
                self._flow(fn)
            if not self.grew:
                break
        self.within, self.reads = [], {}
        for fn in self.order:
            self._look(fn)
        for part, whole, env in self.within:  # word in text，在文字里找的也是文字
            if any("text" in self.votes.get(p, ()) for p, _ in self.trace(whole, env)):
                self._vote(part, env, "text")

    # ---- 值从哪里来 ----

    @staticmethod
    def _args(fn):
        return [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]

    def _foreign(self, note) -> bool:
        """标注成了一个代码里没给出的类，例如embedder: Embedder。"""
        if isinstance(note, ast.Constant) and isinstance(note.value, str) and note.value.isidentifier():
            note = ast.Name(note.value)
        name = _bare_name(note)
        return name[:1].isupper() and name not in self.classes and not hasattr(__import__("typing"), name)

    def _join(self, fn, given):
        """这个函数会被用到。given是各参数从哪里来。"""
        if fn not in self.order:
            self.order.append(fn)
            self.env[fn] = {}
        for name, found in given.items():
            self._put(self.env[fn], name, found)

    def _put(self, env, name, found):
        size = len(env[name]) if name in env else -1
        room = env.setdefault(name, set())  # 找不到来源的也记下，免得被当成外面的名字
        room |= {f for f in sorted(found) if len(f[0]) <= 120 and len(room) < MOST}
        self.grew |= len(room) != size

    def _bind(self, env, target, found):
        """把来源记到赋值左边的名字上。左边是几个名字时，各拿一项。"""
        if isinstance(target, ast.Name):
            self._put(env, target.id, found)
        elif isinstance(target, ast.Starred):
            self._bind(env, target.value, {(p, k if k in CUT else "copy") for p, k in found})
        elif isinstance(target, (ast.Tuple, ast.List)):
            for item in target.elts:
                self._bind(env, item, self._items(found))

    @staticmethod
    def _items(found):
        """逐个取出来的每一项。"""
        return {(p if k in {*CUT, "each"} else f"{p}[*]", k if k in CUT else "it") for p, k in found}

    @staticmethod
    def _split(node) -> bool:
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"split", "rsplit"}

    def _loop(self, env, target, source):
        """for和推导式。enumerate、zip、items()给出的是几样东西凑成的一组。"""
        call = source if isinstance(source, ast.Call) else None
        name = _bare_name(call.func) if call else ""
        pair = target.elts if isinstance(target, (ast.Tuple, ast.List)) else ()
        if name == "enumerate" and isinstance(call.func, ast.Name) and call.args and len(pair) == 2:
            self._bind(env, pair[0], set())
            return self._loop(env, pair[1], call.args[0])
        if name == "zip" and isinstance(call.func, ast.Name) and len(pair) == len(call.args):
            for one, given in zip(pair, call.args, strict=True):
                self._loop(env, one, given)
            return None
        if name == "items" and isinstance(call.func, ast.Attribute) and len(pair) == 2:
            self._bind(env, pair[0], set())
            return self._bind(env, pair[1], self._items(self.trace(call.func.value, env)))
        return self._bind(env, target, self._items(self.trace(source, env)))

    def _flow(self, fn):
        env = self.env[fn]
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    pairs = zip(target.elts, node.value.elts, strict=False) if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) else [(target, node.value)]
                    for one, value in pairs:
                        found = self.trace(value, env)
                        self._bind(env, one, {(p, "cut" if k == "part" else k) for p, k in found} if isinstance(one, ast.Tuple) and self._split(value) else found)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                self._bind(env, node.target, self.trace(node.value, env))
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                self._loop(env, node.target, node.iter)
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                self._bind(env, node.optional_vars, self.trace(node.context_expr, env))
            elif isinstance(node, (*DEFS, ast.Lambda)) and node is not fn:
                for a in self._args(node):
                    self._put(env, a.arg, set())
            elif isinstance(node, ast.Call) and (key := next((k.value for k in node.keywords if k.arg == "key"), None)) and isinstance(key, ast.Lambda):
                source = node.func.value if _bare_name(node.func) == "sort" else node.args[0] if node.args else None  # 排序、取最大时逐个交给key
                if source is not None and key.args.args:
                    self._put(env, key.args.args[0].arg, self._items(self.trace(source, env)))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.attr in {"append", "add", "extend"} and len(node.args) == 1:
                whole = node.func.attr == "extend"  # parts.append(piece)，之后"".join(parts)才看得出piece是文字
                self._put(env, node.func.value.id, {(p, k if k in CUT or whole and k == "each" else "copy" if whole else "each") for p, k in self.trace(node.args[0], env) if whole or k in {"it", *CUT}})
            if isinstance(node, ast.Call) and (helper := self._helper(node)):
                names = [a.arg for a in self._args(helper) if a.arg not in {"self", "cls"}]
                given = {**dict(zip(names, node.args, strict=False)), **{k.arg: k.value for k in node.keywords if k.arg in names}}
                self._join(helper, {name: self.trace(value, env) for name, value in given.items()})
        found = set().union(*(self.trace(n.value, env) for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value is not None), set())
        self.grew |= found != self.back.get(fn, set())
        self.back[fn] = found

    def _helper(self, call):
        func = call.func
        name = func.id if isinstance(func, ast.Name) else f"self.{func.attr}" if isinstance(func, ast.Attribute) and _bare_name(func.value) in {"self", "cls"} else ""
        found = self.defs.get(name)
        return found if found is not self.entry else None

    def trace(self, node, env) -> set[tuple[str, str]]:
        """这个表达式的值来自哪些位置。"""
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            return set() if node.id in self.known or node.id in STANDARD or hasattr(builtins, node.id) else {(node.id, "it")}
        if isinstance(node, (ast.Await, ast.Starred, ast.NamedExpr)):
            return self.trace(node.value, env)
        if isinstance(node, ast.Attribute):
            return {(f"{p}.{node.attr}", "it") for p, k in self.trace(node.value, env) if k == "it"}
        if isinstance(node, ast.BoolOp):
            return set().union(*(self.trace(v, env) for v in node.values))
        if isinstance(node, ast.IfExp):
            return self.trace(node.body, env) | self.trace(node.orelse, env)
        if isinstance(node, ast.BinOp):  # 和写死的文字拼在一起，拼的就是文字
            sides = (node.left, node.right)
            joined = isinstance(node.op, ast.Add) and any(isinstance(s, ast.JoinedStr) or isinstance(s, ast.Constant) and isinstance(s.value, str) for s in sides)
            return {(p, "part") for s in sides for p, k in self.trace(s, env)} if joined else set()
        if isinstance(node, ast.Subscript):
            return self._pick(node, env)
        if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return {(p, k if k in CUT else "each") for p, k in self.trace(node.elt, env)}
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return {(p, k if k in CUT else "each") for e in node.elts for p, k in self.trace(e, env)}
        if isinstance(node, ast.DictComp):
            source = node.generators[0].iter
            whole = isinstance(source, ast.Call) and _bare_name(source.func) == "items" and isinstance(source.func, ast.Attribute)
            return {(p, "copy") for p, k in self.trace(source.func.value, env) if k not in CUT} if whole else set()
        if isinstance(node, ast.Dict):
            return {(p, "copy") for key, value in zip(node.keys, node.values, strict=True) if key is None for p, k in self.trace(value, env)}
        return self._called(node, env) if isinstance(node, ast.Call) else set()

    def _pick(self, node, env):
        found = self.trace(node.value, env)
        if isinstance(node.slice, ast.Slice):
            return {(p, k if k != "it" else "copy") for p, k in found}
        key = node.slice.value if isinstance(node.slice, ast.Constant) else None
        if isinstance(key, int) and key and self._split(node.value):
            found = {(p, "cut" if k == "part" else k) for p, k in found}
        return self._note({(f"{p}[{key!r}]", "it") if isinstance(key, str) and k not in CUT else next(iter(self._items({(p, k)}))) for p, k in found})

    def _note(self, found):
        self.paths.update(dict.fromkeys(p for p, k in sorted(found) if k == "it"))
        return found

    def _called(self, node, env):
        func, name = node.func, _bare_name(node.func)
        first = node.args[0] if node.args else None
        if helper := self._helper(node):
            return self.back.get(helper, set())  # 小函数之间会互相调用，这里不往里追，每遍看完它再记下来
        if isinstance(func, ast.Name):
            if name in {"max", "min"} and len(node.args) > 1:
                return set().union(*(self.trace(a, env) for a in node.args))
            if name in {"str", "next", "max", "min"} | SAME and first is not None and name not in env:
                found = self.trace(first, env)
                return {(p, "part") for p, _ in found} if name == "str" else {(p, k if k != "it" else "copy") for p, k in found} if name in SAME else self._items(found)
            built = name[:1].isupper() and name not in self.known
            return {(f"{p}(…)" if built and (node.args or node.keywords) else f"{p}()", "it") for p, k in self.trace(func, env) if k == "it"}
        if not isinstance(func, ast.Attribute):
            return set()
        home = _bare_name(func.value) if isinstance(func.value, ast.Name) and func.value.id not in env else ""
        if home == "json" and name == "loads" and first is not None:
            made = {f"json.loads({p})": p for p, _ in self.trace(first, env)}
            self.parsed.update(made)
            return {(p, "it") for p in made}
        if (text := self._searched(node, env)) is not None:
            return {(p, "cut") for p, _ in self.trace(text, env)}
        if home == "asyncio":
            return self.trace(first, env) if name in WAITERS and first is not None else set()
        found, out = self.trace(func.value, env), set()
        for p, k in found:
            kind = self.reading(node, p, env) if k == "it" else "text" if k in CUT else ""
            if kind == "text":
                out.add((p, k if k in CUT else "part"))
            elif name in {"copy", "values"} and kind != "object":
                out.add((p, "copy"))
            elif name in {"get", "pop", "setdefault"} and kind != "object" and first is not None and looks_like_dict(node):
                out.add((f"{p}[{first.value!r}]" if isinstance(first, ast.Constant) else f"{p}[*]", "it"))
            elif k == "it" and (kind == "object" or name in {"get", "pop"}):
                out.add((f"{p}.{name}()", "it"))
        return self._note(out)

    def _searched(self, call, env):
        """用正则去查的那段文字。re.search(规则, 文字)和事先编译好的PATTERN.search(文字)都算。"""
        func = call.func
        if not isinstance(func, ast.Attribute) or func.attr not in MATCHERS:
            return None
        whole = isinstance(func.value, ast.Name) and func.value.id == "re" and "re" not in env
        at = whole + (func.attr == "sub")
        return call.args[at] if (whole or ast.unparse(func.value) in self.patterns) and len(call.args) > at else None

    # ---- 对它做了什么 ----

    def reading(self, call, path, env) -> str:
        """对着path调用这个方法，说明它是什么。拿不准的返回空，留给运行时看。"""
        name, owner = call.func.attr, _leaf(path)
        fits = [label for label, kinds in KINDS.items() if any(_takes(kind, call) for kind in kinds)]
        if name not in OWN or id(call) in self.awaited or not fits:
            return "object"
        fixed = all(isinstance(a, ast.Constant) for a in (*call.args, *(k.value for k in call.keywords)))
        word = _bare_name(call.args[0]) if call.args else ""
        if name in VERBS and not fixed or name in {"count", "index"}:
            if name == "encode" and not CODEC.search(word):
                return "object"  # 文字的encode只收编码名
            if path in self.foreign or _does(owner, name) or isinstance(call.args[0] if call.args else None, (ast.Dict, ast.List)):
                return "object"
            if name == "split" and owner.lower().endswith(("er", "or")) and not SEPARATOR.search(word):
                return "object"  # 切东西的人，拿到的是要切的内容；文字的split拿到的是分隔符
            if name == "find" and not self._counted(call, env):
                return "object"  # 文字的find给回一个位置，只会拿来比大小和切片
        return "text" if fits == ["text"] else "dict" if name in TELLING else "list" if name in LIST_METHODS else ""

    def _counted(self, call, env) -> bool:
        """这个结果有没有当成数来用。"""
        names = {t.id for fn in self.order for n in ast.walk(fn) if isinstance(n, ast.Assign) and n.value is call for t in n.targets if isinstance(t, ast.Name)}

        def here(node):
            return node is call or isinstance(node, ast.Name) and node.id in names

        for fn in self.order:
            for n in ast.walk(fn):
                parts = [n.left, *n.comparators] if isinstance(n, ast.Compare) and not isinstance(n.ops[0], (ast.Is, ast.IsNot, ast.In, ast.NotIn)) else \
                    [n.left, n.right] if isinstance(n, ast.BinOp) else [n.lower, n.upper] if isinstance(n, ast.Slice) else ()
                if any(here(p) for p in parts):
                    return True
        return False

    def _vote(self, node, env, kind, deep=""):
        for p, k in self.trace(node, env):
            if k == "it" or k == "copy" and kind == "text":  # text[:20] + "..."，切下来的是文字，原来的也是
                self.votes.setdefault(p + deep, set()).add(kind)

    def _look(self, fn):
        env = self.env[fn]
        called = {id(n.func) for n in ast.walk(fn) if isinstance(n, ast.Call)}
        handed = {id(a) for n in ast.walk(fn) if isinstance(n, ast.Call) for a in (*n.args, *(k.value for k in n.keywords))}
        checked = {(ast.unparse(n.left), ast.unparse(n.comparators[0])) for n in ast.walk(fn) if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn))}
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                self._look_call(node, env)
            elif isinstance(node, ast.Attribute) and id(node) not in called and not (id(node) in handed and node.attr in OWN):
                self._vote(node.value, env, "object")  # key=scores.get这样把方法交出去的不算
            elif isinstance(node, ast.Subscript):
                self._vote(node.value, env, "box")
                if (ast.unparse(node.slice), ast.unparse(node.value)) in checked:  # if k in titles: titles[k]，先问有没有再取，是字典
                    self._vote(node.value, env, "dict")
                self._key(node.value, node.slice, env)
            elif isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
                self._vote(node.comparators[0], env, "box")
                self._key(node.comparators[0], node.left, env)
                self.within.append((node.left, node.comparators[0], env))
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                self._vote(node.iter, env, "box")
                self._vote(node.iter, env, "each")
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if key is None:
                        self._vote(value, env, "dict")
                        self._vote(value, env, "each")
            elif isinstance(node, ast.BinOp) and joins_path(node):
                self._vote(node.right, env, "text")
            elif isinstance(node, ast.BinOp):
                for one, other in ((node.left, node.right), (node.right, node.left)):
                    if isinstance(node.op, ast.Add) and (isinstance(other, ast.JoinedStr) or isinstance(other, ast.Constant) and isinstance(other.value, str)):
                        self._vote(one, env, "text")
                    elif not isinstance(node.op, (ast.Add, ast.Mod, ast.BitOr)):
                        self._vote(one, env, "number")
            if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                for one, other in ((node.left, node.comparators[0]), (node.comparators[0], node.left)):
                    if not (isinstance(other, ast.Constant) and isinstance(other.value, str)):
                        self._vote(one, env, "number")
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    self._vote(item.context_expr, env, "object")
            elif isinstance(node, ast.Try) and any(h.type and REMOTE.search(ast.unparse(h.type)) for h in node.handlers):
                for call in (c for s in node.body for c in ast.walk(s) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)):
                    self._vote(call.func.value, env, "remote")

    def _look_call(self, node, env) -> None:
        func, name = node.func, _bare_name(node.func)
        first = node.args[0] if node.args else None
        for k in (k for k in node.keywords if k.arg is None):  # Turn(**row)，照着要填的那几项给
            self._vote(k.value, env, "dict")
            self._vote(k.value, env, "each")
            for p, kind in self.trace(k.value, env):
                if kind == "it" and self.classes.get(name):
                    self.keys.setdefault(p, []).extend(f for f in self.classes[name] if f not in self.keys[p])
        if isinstance(func, ast.Name):
            if name in READERS and first is not None:
                for arg in node.args:
                    self._vote(arg, env, "dict" if name == "dict" else "box")
                    if name != "len":
                        self._vote(arg, env, "each")
            elif name in {"int", "float", "Decimal"} and first is not None:
                self.digits |= {p for p, k in self.trace(first, env) if k != "cut"}
            elif name == "isinstance" and first is not None:
                self._vote(first, env, "typed")
            return
        if not isinstance(func, ast.Attribute):
            return
        if name == "join" and first is not None and len(node.args) == 1:
            for p, k in self.trace(first, env):
                if k in {"it", "copy"} and "(" not in p:
                    self.votes.setdefault(f"{p}[*]", set()).add("text")
                elif k == "each":
                    self.votes.setdefault(p, set()).add("text")
        if (text := first if name in PARSERS and _bare_name(func.value) in {"json", "datetime", "date"} else self._searched(node, env)) is not None:
            return self._vote(text, env, "text")
        if name == "update" and len(node.args) == 1 and ast.unparse(func.value) in self.dicts:  # 并进字典里的也是字典，而且要有内容才看得出并了什么
            self._vote(first, env, "dict")
            self._vote(first, env, "each")
        for p, k in self.trace(func.value, env):
            if self.reading(node, p, env) == "text" and _asks_text(name):
                for arg in node.args[:2 if name == "replace" else 1]:
                    self._vote(arg, env, "text")
            if k == "copy" and self.reading(node, p, env) == "text":
                self.votes.setdefault(p, set()).add("text")
            if k == "it":
                kind = self.reading(node, p, env)
                self.votes.setdefault(p, set()).add(kind)
                if name in OWN and name not in LIST_METHODS:
                    self.verbs.add(p)
                if name in {"items", "values", "keys"} and kind == "dict":
                    self.votes[p].add("each")
        if name in {"get", "pop", "setdefault"} and first is not None:
            self._key(func.value, first, env)
            if looks_like_dict(node):
                self._vote(func.value, env, "keyed")

    def _key(self, box, key, env):
        """从它复制出来的字典里读过哪些写死的键。原来那个字典里就该有。"""
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            for p, k in self.trace(box, env):
                if k == "copy" and key.value not in self.keys.setdefault(p, []):
                    self.keys[p].append(key.value)
                if k == "it" and key.value not in self.reads.setdefault(p, []):
                    self.reads[p].append(key.value)

    # ---- 结论 ----

    def verdict(self, path) -> str:
        """service是外部对象，方法都算对外调用；拿不准的返回空，由运行时按实际用到的操作决定。"""
        votes = self.votes.get(path, set())
        named = is_service(_leaf(path)) or "remote" in votes
        if "object" in votes or named and path in self.verbs and not votes & {"box", "text"}:
            return "service"
        kinds = votes & {"text", "dict", "list"}
        if len(kinds) != 1 or "typed" in votes and path.isidentifier():  # 既当文字又当字典，或者代码自己会先判断类型，就都试一试
            return ""
        return "str" if "text" in kinds else "list" if "list" in kinds and path.isidentifier() else "entries" if "dict" in kinds and "each" in votes else "dict" if "dict" in kinds else ""

    def sample(self, path):
        """照着代码会读的那几项，写出一个像样的值。给要按JSON解析的文字用。"""
        inside = dict.fromkeys(m[1] for p in (*self.paths, *self.votes) if p.startswith(path) and (m := re.match(r"(\['[^']+'\]|\[\*\])", p[len(path):])))
        votes, name = self.votes.get(path, set()), (re.findall(r"\['([^']+)'\]", path) or ["value"])[-1]
        if keys := [k for k in inside if k != "[*]"]:
            return {k[2:-2]: self.sample(path + k) for k in keys}
        if votes & {"dict", "keyed"}:
            return {"key1": "value1"}
        if inside or "each" in votes:
            return [self.sample(path + "[*]")]
        return 2 if "number" in votes or path in self.digits else True if FLAG.search(name.strip("_").lower()) else f"{name[:12]}1"

    def objects(self, names) -> set[str]:
        return {n for n in names if self.verdict(n) == "service"}
