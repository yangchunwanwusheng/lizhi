"""把一句技术主张写成检查，放到真实执行里核对；也负责安排新的情形去跑。

主张写成两个表达式：when说明在什么情形下，expect说明应当看到什么。引擎在探查到的全部场景里找反例，再到各种
改动过的版本上重跑，至少有一种改动会让它失败，才算真正看着这件事。恒真的检查和前提从未满足的检查都不算证据。

探查到的场景不够用时，可以自己写明输入、外部调用给回什么、前后几次的先后次序，引擎把它们拿到全部版本上真实执行，
再并入场景。
"""

import ast
import builtins
import contextlib
import functools
import itertools
import json
import re
import sys
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256

from mindiff import safe
from mindiff.analysis import NotAskable, Slice, cut, failures_for, hints_for
from mindiff.assertions import invariants, invented, narrower, situations, tag
from mindiff.deck import VERSION, compact, expect_ok, run_isolated
from mindiff.messages import Explained, explain
from mindiff.render import arrange, describe, literal, outcome_view, pretty, remark, sentence, tell_apart, usual, words
from mindiff.rules import apply_rules
from mindiff.runner import COUNTS, TICKS, TIMES, assigned, blind
from mindiff.safe import ANY, NOTHING, Box, Ref
from mindiff.variants import build_variants


class BadProperty(Explained):
    """性质写法有误。信息会反馈给写检查的一方，用于改写。"""


LAB_LIMIT, LAB_SIZE = 4, 6000
CHAIN_STEPS, CHAIN_CALLS, CROWD_LIMIT = 12, 110, 12

GUIDE = """when和expect各是一个Python表达式，可以用这些名字：
result            真实的返回值，按普通Python值用，例如 result is None、len(result) <= 3、result["status"] == "ok"。抛异常时没有返回值
raised            抛出的异常类名，没有抛出时为 ""。message 是异常里的文字
outcome           "return" "raise" "yield" "loop"（停不下来） "hang"（一直等）
count("a.b")      对外调用 a.b 的总次数。calls 是全部对外调用名，按先后排列
before("a","b")   a 的第一次调用早于 b 的第一次调用，且两者都发生
sent("a.b")       每次调用 a.b 时传了什么，文本列表，例如 "timeout=5" in sent("client.post")[0]
got("a.b")        a.b 给回来的值，got("a.b", 2) 是第二次的。没调用到、抛了异常时没有值
waits             每次等待的秒数列表
parallel("a.b")   a.b 最多有几次同时在进行。一次接一次地做是 1，没调用是 0。parallel("a.b", "c.d") 看这几个调用最多有几个同时在进行
logged            写了哪些日志，列表，每条形如 "warning 文字"
arg("x")          调用时传入的 x，直接写参数名 x 也行。也可以写 arg("user.role")、arg("order['id']")。对象自己的字段写 arg("self.limit")
after("x")        函数跑完后的 x。changed("x") 说明它有没有被改动
fails("a.b")      a.b 失败时抛的异常名，没失败或没调用到时为 ""。recovers("a.b") 只有第一次失败，hangs("a.b") 一直没响应
normal            本情形里没有任何调用失败或没有响应
repeated          用同样的参数把整个函数调用了两次。second.result、second.raised、second.count("a.b") 是第二次的结果
edited            拿到返回值以后往里加了一项'added'，再用同样的参数调用一次。这时second是加过之后的那一次，例如 "added" not in second.result
earlier           这次之前依次做过的调用，列表，从没调用过时是空的。每一次都能用上面这些名字：earlier[-1].raised、earlier[0].result、earlier[-1].arg("key")、sum(e.count("a.b") for e in earlier)。e.ago是那一次离现在过了几秒，例如 sum(e.ago < 60 for e in earlier)。没写earlier的名字说的都是最后这一次
total("a.b")      连同之前各次，一共调用了多少次 a.b
waited            离上一次调用过了几秒
now               最后这次调用开始的时刻，和代码里读到的时间是同一个钟
methods           上一次调用之后，还调用过这个对象的哪些别的方法，例如 "reset" in methods
at_once           最后同时来了几个一样的调用，平时是1。大于1时count是这几个加起来的次数，result是各自结果的列表，抛了异常的写作 "抛出异常名"，一直没等到的写作 "一直没等到"
mine              是不是你自己在examples里安排的那几组。when写 mine 就只核对它们，这时expect里可以写具体的名字和数值，例如 "b" not in after("cache")
还可以用 len sum min max any all sorted set range isinstance、推导式、切片、四则运算和字符串方法
is 在这里和 == 一样，看不出内容相同的两个字典或列表是不是同一个对象。要说返回的是不是一份新的，用edited"""


@dataclass
class Bench:
    """一个函数的全部已探查场景，连同改坏版本的行为。"""

    entry: str
    function_text: str
    origin_line: int
    scenarios: list[dict]
    outcomes: list[dict]
    variants: list[dict]
    lang: str = "zh"
    skipped: list[str] = field(default_factory=list)
    text: str = ""
    first_line: int = 1
    last_line: int = 1
    hints: dict = field(default_factory=dict)
    handled: list[str] = field(default_factory=list)
    source_hash: str = ""
    version: str = VERSION
    inner: str = ""
    live: bool = False

    def dump(self) -> dict:
        return asdict(self)

    def names(self) -> dict:
        """性质里可以引用的外部调用，和每个输入在各种情形里出现过的取值。"""
        calls, inputs = [], {}
        for outcome in (o for whole in self.outcomes for o in (whole, *whole.get("earlier", ()))):
            for kind, path, _ in outcome["e"]:
                if kind == "call" and pretty(path) not in calls:
                    calls.append(pretty(path))

        def note(name, text):
            seen = inputs.setdefault(name, [])
            if text not in seen and len(seen) < 6:
                seen.append(text)

        for row in self.scenarios:
            for path, spec in row["assumed"].items():
                if spec.get("default"):
                    note(path, repr(spec.get("v")))
            for item in row["setup"]:
                for given in item["a"] if item["k"] == "step" else [item] if item["k"] == "arg" else ():
                    note(given["p"], literal(given["v"], row["names"], self.lang))
                if item["k"] == "step":
                    for path, spec in item["f"]:
                        note(pretty(path.lstrip("!")).removesuffix("()"), spec.get("raise") or ("没有响应" if "hang" in spec else repr(spec.get("v"))))
                elif item["k"] == "call":
                    first = item["a"][0] if item["a"] else None
                    fault = first.get("~raise") or "没有响应" if isinstance(first, dict) and first.keys() & {"~raise", "~hang"} else ""
                    note(pretty(item["p"]), fault or literal(first, row["names"], self.lang))
        return {"calls": calls[:20], "inputs": dict(list(inputs.items())[:30])}

    def piece(self) -> Slice:
        return Slice(self.text, self.entry, self.first_line, self.origin_line, self.last_line, inner=self.inner)


@functools.lru_cache(maxsize=64)
def _written(text: str, entry: str) -> tuple[frozenset, frozenset, frozenset]:
    """代码里写到的参数名、外部调用名和对象自己的字段名。有的调用在探查到的情形里都没走到，但仍然可以拿来说。"""
    names, calls, fields = set(), set(), set()
    owner, _, leaf = entry.rpartition(".")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == leaf:
            names |= {a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
        elif isinstance(node, ast.Call):
            calls.add(_spell(node.func))
    for node in ast.walk(next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), ast.Module([], []))):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
            fields.add(node.attr)
    return frozenset(names), frozenset(calls - {""}), frozenset(fields - {n.removeprefix("self.") for n in calls})


def _homed(name: str, params, fields) -> str:
    """对象自己的字段常被漏写self，或者写成self_limit。认得出来的补全。"""
    root = re.split(r"[.\[]", name)[0]
    bare = root.removeprefix("self_")
    return f"self.{bare}{name[len(root):]}" if root not in {*params, "self"} and bare in fields else name


def _spell(node: ast.expr) -> str:
    """调用写成记录里的样子：db.query(X).first → db.query().first"""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (base := _spell(node.value)):
        return f"{base}.{node.attr}"
    if isinstance(node, ast.Call) and (base := _spell(node.func)):
        return base + "()"
    return ""


_DICT = frozenset(n for n in dir(dict) if not n.startswith("_"))
_TEXTUAL = frozenset(n for kind in (str, bytes, int, float) for n in dir(kind) if not n.startswith("_"))
_SORTS = {"isinstance", "hasattr", "getattr", "callable", "type", "int", "float"}


def _traced(fn):
    """给出一个函数：一个变量、一次调用在这个函数里是从哪个外部调用来的，写成 requests.get() 的样子。说不准的是空文字。"""
    kept, held = {}, {a.arg: [fn] for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign):
            kept.update({id(t): n.value for t in n.targets})
        elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)):
            kept[id(n.target)] = n.value
        elif isinstance(n, ast.withitem):
            kept[id(n.optional_vars)] = n.context_expr
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            value = kept.get(id(n))
            if not (isinstance(value, ast.Constant) and value.value is None):
                held.setdefault(n.id, []).append(value)

    def path(node, past=()):
        if isinstance(node, ast.Await):
            return path(node.value, past)
        if isinstance(node, ast.Name):
            if node.id not in held or held[node.id] == [fn]:  # 参数，或者函数外面的东西
                return node.id
            found = {path(v, (*past, node.id)) if v not in (None, fn) and node.id not in past else "" for v in held[node.id]}
            return found.pop() if len(found) == 1 else ""
        if isinstance(node, ast.Attribute):
            return f"{base}.{node.attr}" if (base := path(node.value, past)) else ""
        return base + "()" if isinstance(node, ast.Call) and (base := path(node.func, past)) else ""

    return path


@functools.lru_cache(maxsize=64)
def _handled(text: str) -> tuple[dict[str, frozenset], frozenset]:
    """各个外部调用给回的东西，代码读了它哪些属性、调了哪些方法；以及哪几个也当文字、当数用过，或者先看过类型。
    按名字取里面的一项记作"[]"，拆成几份记作","，文字和数同样做不到。

    先存进变量再用的也认。一个变量名装过不止一样东西时说不准，不算。"""
    used, loose = {}, set()
    for fn in (n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
        path = _traced(fn)
        for n in ast.walk(fn):
            if isinstance(n, ast.Attribute) and (base := path(n.value)).endswith("()"):
                used.setdefault(base[:-2], set()).add(n.attr)
            elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str) and "TypeError" not in text and (base := path(n.value)).endswith("()"):
                used.setdefault(base[:-2], set()).add("[]")
            elif isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Tuple) and len(n.targets[0].elts) > 1 and "ValueError" not in text and (base := path(n.value)).endswith("()"):
                used.setdefault(base[:-2], set()).add(",")
            elif isinstance(n, ast.Compare):
                sides = [n.left, *n.comparators]
                if any(isinstance(s, ast.Constant) and type(s.value) in (str, bytes, int, float) for s in sides):
                    loose.update(map(path, sides))
            elif isinstance(n, ast.BinOp) and not isinstance(n.op, ast.Div):
                loose.update(map(path, (n.left, n.right)))
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _SORTS and n.args:
                loose.add(path(n.args[0]))
    return {k: frozenset(v) for k, v in used.items()}, frozenset(p.removesuffix("()") for p in loose if p.endswith("()"))


def _things(bench: Bench, calls, seen: dict) -> dict[str, frozenset]:
    """给回的一定不是文字和数的外部调用，和代码怎么用它。随手填一段文字、一个数，代码一碰就报错。"""
    if "AttributeError" in bench.text:  # 代码自己接得住，填什么都可能是有意的
        return {}
    used, loose = _handled(bench.text)
    found = {k: set(v) for k, v in used.items()}
    for path in (*calls, *seen):  # 经过别的函数才用到的，跑过的情形里看得见
        for m in re.finditer(r"\(\)\.(\w+)", path):
            found.setdefault(path[: m.start()], set()).add(m[1])
    return {k: frozenset(v) for k, v in found.items() if k not in loose and not v & _TEXTUAL}


def _worded(text: str, entry: str) -> set[str]:
    """写着bytes(s, "utf-8")的，s一定是一段文字。"""
    return {n.args[0].id for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Call) and _spell(n.func) == "bytes" and len(n.args) + len(n.keywords) > 1 and isinstance(n.args[0], ast.Name)} & _written(text, entry)[0]


async def build_bench(source: str, entry: str, lang: str = "zh", rules=(), live: bool = False) -> Bench:
    """live是当场核对用的：想办法多跑起来一些，替代码补上的都写进情形。脑内代码那边不开，题面和说法不变。"""
    piece = cut(source, entry)
    variants = [*build_variants(piece, lang), *apply_rules(rules, piece, lang, wide=True)]
    task = {
        "source": piece.text, "entry": entry, "hints": hints_for(piece), "handled": failures_for(piece), "keep_all": True, "lang": lang, "values": True,
        "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in variants], **({"live": True} if live else {}),
    }
    if live:
        task["hints"] = {**{name: "str" for name in _worded(piece.text, entry)}, **task["hints"]}
    result = await run_isolated(task)
    expect_ok(result)
    if result.get("opaque"):  # 有的情形交回的看不出行为，剩下的不能代表全部，对“总是”“从来不”这样的话会核错
        raise NotAskable("opaque")
    rows = [
        {"id": v.id, "family": v.family, "line": v.line, "belief": v.belief, "fact": v.fact, "text": v.text} for v in variants
        if any(v.id in s["cells"] for s in result["scenarios"])
    ]
    scenarios = _tidy(result)
    if not scenarios:  # 每个情形都没能跑起来，没有记录可看，说明原因比交回一份空的好
        raise NotAskable("too_slow" if result.get("truncated") else "no_scenario")
    return Bench(entry, piece.function_text, piece.origin_line, scenarios, compact(scenarios, result["outcomes"]), rows, lang, result["skipped"], piece.text,
                 piece.first_line, piece.last_line, task["hints"], task["handled"], sha256(source.encode()).hexdigest(), inner=piece.inner, live=live)


def _tidy(result: dict) -> list[dict]:
    """给每个情形整理好布置清单。布置和表现都一样的只留一个，不让同一件事数两遍。"""
    rows, seen = [], set()
    for row in result["scenarios"]:
        if result["outcomes"][row["base"]]["o"] == "unsupported":
            continue  # 引擎没能跑起来，不当成代码的表现
        told = json.dumps([row["setup"], row["knobs"].get("@repeat"), "@before" in row["knobs"], row["base"], row["cells"]], sort_keys=True, ensure_ascii=False)
        if told not in seen:
            seen.add(told)
            rows.append(arrange(row, result["outcomes"]))
    return tell_apart(rows)


def _given(spec: dict):
    if "v" in spec:
        return spec["v"]
    if "n" in spec:
        return spec["n"]
    if "x" in spec:
        return spec["x"]
    return "present" if "o" in spec or "d" in spec else "absent"


def _decode(value, view, loose=False):
    """把执行器记下的真实取值还原成Python值。外部对象按来路去布置清单里找它的内容。"""
    def inner(x, free=loose):
        return _decode(x, view, free)

    if isinstance(value, list):
        return [inner(v) for v in value]
    if not isinstance(value, dict):
        return value
    if "~" in value:
        path = value["~"]
        node = view.nodes.get(path, value)
        if "~at" in node:
            return _decode(node, view, True)
        if node is value and (known := view.known(path)) is not ANY:
            return known
        return Ref(path, {k: inner(v, True) for k, v in node.get("f", {}).items()}, loose, "t" in node, tuple(dict.fromkeys([pretty(path), view.alias(path)])))
    if "~cut" in value:
        return ANY
    if "~kept" in value:
        return inner(value["~kept"])
    if value.keys() & {"~raise", "~hang"}:
        return NOTHING
    if "~t" in value:
        return tuple(inner(v) for v in value["~t"])
    if "~s" in value:
        rows = [inner(v) for v in value["~s"]]
        try:
            return set(rows)
        except TypeError:
            return rows
    if "~o" in value:
        return {k: inner(v) for k, v in value["f"].items()} if "f" in value else Ref(pretty(value["~o"]))
    pairs = [(_hashable(inner(k)), inner(v)) for k, v in value["~d"]] if "~d" in value else [(k, inner(v)) for k, v in value.items() if not k.startswith("~")]
    return Box(pairs, value["~at"], [_name(k) for k in value.get("~gone", ())]) if "~at" in value else dict(pairs)


PART = r"\.(\w+)|\['([^']*)'\]|\[(-?\d+)\]"


def _piece(value, rest: str):
    """在布置清单的写法里顺着.name、['key']、[0]往里取。取不到返回None。"""
    for attr, key, index in re.findall(PART, rest):
        if index:
            rows = value.get("~t") if isinstance(value, dict) else value
            value = rows[int(index)] if isinstance(rows, list) and int(index) < len(rows) else None
        else:
            rows = dict((k, v) for k, v in value["~d"] if isinstance(k, str)) if isinstance(value, dict) and "~d" in value else value
            value = rows.get("f", rows).get(attr or key) if isinstance(rows, dict) else None
    return value


def _name(text: str):
    """布置清单里的键还原成值。键也可以是一个外部对象。"""
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return Ref(text.strip("‹›"))


_NODES: dict[int, tuple] = {}


def _nodes(row: dict) -> dict:
    """布置清单里每个外部对象的路径和内容。同一个情形会被反复查看，算一次就够。"""
    known = _NODES.get(id(row))
    if known is None or known[0] is not row:
        if len(_NODES) > 4000:
            _NODES.clear()
        found: dict[str, dict] = {}

        def walk(node):
            if isinstance(node, list):
                for part in node:
                    walk(part)
            elif isinstance(node, dict):
                if path := node.get("~at") or (node.get("~") if node.keys() & {"f", "t"} else None):
                    found.setdefault(path, node)
                for part in node.values():
                    if isinstance(part, (dict, list)):
                        walk(part)

        for item in row["setup"]:
            walk(item.get("v", item.get("a")))
        known = _NODES[id(row)] = (row, found)
    return known[1]


def _hashable(value):
    return tuple(value) if isinstance(value, list) else value


class _View:
    """检查能看到的一次观察。公开的名字就是检查里能用的名字。"""

    def __init__(self, outcome: dict, row: dict, earlier: list[str] | None = None):
        self._outcome, self._row, self._earlier = outcome, row, earlier or []
        again = outcome.get("again")
        self._events = [*outcome["e"], *(again["e"] if again else [])]
        self._made = [(pretty(p), d) for k, p, d in self._events if k == "call"]
        self.calls = [name for name, _ in self._made]
        self.waits = [_number(d) for k, _, d in self._events if k == "sleep"]
        self.logged = [f"{a} {pretty(b)}" for a, b in outcome.get("l", ())]
        self.outcome = outcome["o"]
        self.raised = outcome["v"] if outcome["o"] == "raise" else ""
        self.message = pretty(outcome.get("m", "")).strip("'\"")
        self.returned = pretty(outcome["v"]) if outcome["o"] in {"return", "yield"} else ""
        self.edited = again is not None and row["knobs"].get("@repeat") == "edit"
        self.repeated = again is not None and not self.edited or earlier is not None
        self.normal = not _troubled(row)
        self.waited, self.ago = outcome.get("w", 0), 0
        self.mine, self.at_once = row.get("mine") == 1, outcome.get("many", 1)

    @property
    def now(self):
        """这一次开始时是几点。情形里写明了现在几点，就是那个数。"""
        told = [s["v"] for p, s in self._script() if p.endswith("()") and _ticking(p[:-2]) and type(s.get("v")) in (int, float)]
        return told[0] if told else self._outcome.get("at", 1000.0) - self.ago

    @property
    def earlier(self) -> list:
        """这次之前依次做过的调用。连着几次一模一样的，在记录里只存了一份。"""
        out, ago = [], self.waited
        for seen in reversed(self._outcome.get("earlier", ())):
            for _ in range(seen["n"]):
                if not seen.get("c"):
                    out.append(_Past({**seen, "at": self.now}, self._row, ago))
                ago += seen.get("w", 0)
        return out[::-1]

    @property
    def methods(self) -> list:
        """上一次调用之后，还调用过同一个对象的哪些别的方法。"""
        out = []
        for seen in self._outcome.get("earlier", ()):
            out = [*out, *[seen["c"]] * seen["n"]] if seen.get("c") else []
        return out

    def total(self, name):
        return self.count(name) + sum(past.count(name) for past in self.earlier)

    @property
    def nodes(self) -> dict:
        return _nodes(self._row)

    def alias(self, path: str) -> str:
        """题面里用的短名字。"""
        return self._row.get("names", {}).get(path, path)

    @property
    def result(self):
        if self.outcome not in {"return", "yield"}:
            return NOTHING
        return _decode(self._outcome["r"], self)

    @property
    def second(self):
        again = self._outcome.get("again")
        return _Once() if again is None else _View(again, self._row, [pretty(p) for k, p, _ in self._outcome["e"] if k == "call"])

    def _full(self, name: str) -> str:
        """只写了末尾几节时补全。"""
        name = name.removesuffix("()")
        return name if name in self.calls else next((c for c in self.calls if c.endswith("." + name)), name)

    def count(self, name):
        name = name.removesuffix("()")
        return sum(c == name or c.endswith("." + name) for c in self.calls)

    def parallel(self, *names):
        made = [n for n in ([self._full(n) for n in names] or dict.fromkeys(self.calls)) if n in self.calls][:6]
        if not made:
            return 0
        best = 1
        for o in (self._outcome, self._outcome.get("again") or {}):
            busy, pairs = o.get("p", {}), {tuple(p) for p in o.get("t", ())}
            best = max(best, *(busy.get(n, 1) for n in made))
            for size in range(2, len(made) + 1):
                for some in itertools.combinations(sorted(made), size):
                    if all(pair in pairs for pair in itertools.combinations(some, 2)):
                        best = max(best, sum(busy.get(n, 1) for n in some))
        return best

    def before(self, a, b):
        first = [next((i for i, c in enumerate(self.calls) if c == n or c.endswith("." + n)), None) for n in (a, b)]
        return None not in first and first[0] < first[1]

    def sent(self, name):
        name = self._full(name)
        return [pretty(d) for c, d in self._made if c == name]

    def changed(self, name):
        return name in (self._outcome.get("changed") or {})

    def after(self, name):
        moved = self._outcome.get("after") or {}
        return _decode(moved[name], self, True) if name in moved else self.arg(name)

    def _input(self, path: str):
        """布置清单里写明的一个输入。没写就是代码没读过它，返回ANY。前面几次改动过的容器和对象，以最后这次开始时为准。"""
        if path in (prior := self._outcome.get("prior") or {}):
            return _decode(prior[path], self, True)
        rows = {item["p"]: item["v"] for item in self._row["setup"] if item["k"] == "arg"}
        if path in rows:
            return _decode(rows[path], self, True)
        if inner := {p[len(path) + 1:].split(".")[0] for p in rows if p.startswith(path + ".")}:
            return Ref(path, {name: self._input(f"{path}.{name}") for name in inner}, True, True)
        spec = {**self._row["assumed"], **self._row["knobs"]}.get(path, {})
        if "absent" in spec:
            return NOTHING
        if spec.get("default") and "v" in spec:
            return _decode(spec["v"], self, True)
        return _decode({"~": path}, self, True) if path in self._row.get("names", {}) else ANY  # 只被当作键或者原样传出去的参数：内容不知道，但始终是同一个

    def known(self, path: str):
        """这一次只是原样交出去、没看过内容的东西，布置清单里写明了是什么就用那份，例如name是2、返回name。"""
        for item in self._row["setup"]:
            top, nth = item.get("p", ""), 1
            if item["k"] == "call":
                top += "()"
                found = re.match(r"#(\d+)", path[len(top):])
                nth, top = (int(found[1]), top + found[0]) if found else (1, top)
            rest = path[len(top):]
            if not path.startswith(top) or rest[:1] not in {"", ".", "["}:
                continue
            value = _piece(item["a"][nth - 1] if item["k"] == "call" and nth <= len(item["a"]) else item.get("v") if item["k"] == "arg" else None, rest)
            if value is not None and not (isinstance(value, dict) and value.keys() & {"~", "~raise", "~hang", "~kept", "~cut", "~given"}):
                return _decode(value, self, True)
        return ANY

    def arg(self, name):
        path = str(name).replace('"', "'")
        for at in (len(path), *sorted({m.start() for m in re.finditer(r"[.\[]", path)}, reverse=True)):
            value = self._input(path[:at])
            if value is ANY:
                continue
            for attr, key, index in re.findall(PART, path[at:]):
                try:
                    value = value[int(index) if index else attr or key]
                except (KeyError, IndexError, TypeError):
                    return NOTHING
            return value
        return self.now if name in TIMES else ANY

    def got(self, name, nth=1):
        name = self._full(name)
        made = self.calls.count(name)
        nth = made + nth + 1 if nth < 0 else nth
        if not 1 <= nth <= made:
            return NOTHING
        if str(nth) in (known := (self._outcome.get("g") or {}).get(name, {})):
            return _decode(known[str(nth)], self, True)
        nth += self._earlier.count(name)
        answers = self._answers(name)
        return _decode(answers[nth - 1], self, True) if nth <= len(answers) else ANY

    def _answers(self, name):
        return next((item["a"] for item in self._row["setup"] if item["k"] == "call" and pretty(item["p"]) == name), [])

    def _script(self):
        """这一次安排了哪些故障。"""
        return self._row["knobs"].items()

    def given(self, name):
        """某个输入在这个情形里是什么样，供归纳说法时分组用。"""
        name, seen, idle = name.removesuffix("()"), [], self._row.get("idle", ())
        for path, spec in {**self._row["assumed"], **self._row["knobs"]}.items():
            if not path.startswith(("!", "@")) and path not in idle and pretty(path).removesuffix("()") == name and _given(spec) not in seen:
                seen.append(_given(spec))
        return "unused" if not seen else seen[0] if len(seen) == 1 else "mixed"

    def exact(self, name):
        """和given一样，只是0、空列表和False分得开。传进来的值没用到也算数：说“data是None时”，听的人不会先去想它有没有被读到。"""
        name, idle = name.removesuffix("()"), self._row.get("idle", ())
        seen = {tag(s) for p, s in {**self._row["assumed"], **self._row["knobs"]}.items() if not p.startswith(("!", "@")) and (p not in idle or "(" not in p) and pretty(p).removesuffix("()") == name}
        return "unused" if not seen else seen.pop() if len(seen) == 1 else "mixed"

    def _faults(self, name):
        """场景里安排的故障只有真的走到那次调用才算发生。"""
        return [(path, spec) for path, spec in self._script()
                if path.startswith("!") and ((called := pretty(path[1:])) == name or called.endswith("." + name)) and self.calls.count(called) >= int((re.search(r"#(\d+)$", path) or "01")[1])]

    def _fault(self, name):
        return next(iter(self._faults(name)), ("", {}))

    def fails(self, name):
        return self._fault(name)[1].get("raise", "").rsplit(".", 1)[-1]

    def recovers(self, name):
        return [path.endswith("#1") for path, _ in self._faults(name)] == [True]

    def persists(self, name):
        """每次都失败。只有头几次失败、后来又好了的不算。"""
        return any("#" not in path and "raise" in spec for path, spec in self._faults(name))

    def hangs(self, name):
        return "hang" in self._fault(name)[1]


class _Past(_View):
    """之前的某一次调用。参数和故障看它自己那一步的。"""

    def __init__(self, seen: dict, row: dict, ago: float = 0):
        super().__init__(seen, row)
        self.ago = ago
        self._told = row["knobs"]["@before"][seen["s"] - 1].get("facts") or {}
        self._own = {a["p"]: a["v"] for a in [i for i in row["setup"] if i["k"] == "step"][seen["s"] - 1]["a"]}
        self.normal = not any(k.startswith("!") for k in self._told)

    def _input(self, path):
        if path in self._own:
            return _decode(self._own[path], self, True)
        if inner := {p[len(path) + 1:].split(".")[0] for p in self._own if p.startswith(path + ".")}:
            return Ref(path, {name: self._input(f"{path}.{name}") for name in inner}, True, True)
        if any(i["k"] == "arg" and i["p"] == path and (i.get("last") or i.get("m")) for i in self._row["setup"]):
            return ANY  # 这一步没有写明，或者是一路在变的容器，当时是什么样没有记
        return super()._input(path)

    def _answers(self, name):
        return [{"~raise": 1}] if self._fault(name)[1] else []

    def _script(self):
        return self._told.items()


class _Once:
    """只调用了一次，没有第二次可看。真的去读时才报错。"""

    def __getattr__(self, name):
        raise BadProperty("prop_second")


def _number(text):
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return text


_TWICE, _CHAIN = {"repeated", "edited", "second"}, {"earlier", "total", "waited", "methods"}
_FIELDS = {"raised", "message", "returned", "result", "calls", "waits", "logged", "outcome", "normal", "earlier", "waited", "methods", "mine", "at_once"} | _TWICE
_ASKS = {"count", "before", "sent", "got", "parallel", "fails", "recovers", "persists", "hangs", "total"}
_LOOKS = {"arg", "after", "changed", "given", "exact"}
_TALLY = {"calls", "waits", "count", "before", "sent", "got", "total", "parallel"}  # 要数步骤的
_NAMES = _FIELDS | _ASKS | _LOOKS
_READS = _NAMES | {"ago", "now"}  # ago只能写在earlier的某一次后面
_INPUT = {"normal", "repeated", "edited", "given", "exact", "arg", "got", "fails", "recovers", "persists", "hangs", "waited", "methods", "now", "mine", "at_once"}
_ERRORS = (TypeError, ValueError, IndexError, KeyError, AttributeError, ZeroDivisionError, RecursionError, safe.Overrun)


def _ticking(path: str) -> bool:
    """self.clock、time.time、now_fn：读一下就知道几点。"""
    return path.rpartition(".")[2].strip("_") in TICKS


class _Plain(ast.NodeTransformer):
    """写检查的一方常按Python的习惯来写，看得出本意的都认：len(text) 当作 len(arg("text"))，raised == TimeoutError 当作和名字比较，
    self.clock() 当作 now，earlier.count("load") 当作之前各次一共调用了几次，arg("limit") 说的是对象字段时当作 arg("self.limit")。"""

    def __init__(self, tree, params, fields=()):
        own = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        own |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.Lambda) for a in (*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs)}
        self.params = (set(params) | {"self"}) - own - _FIELDS - set(safe.FUNCTIONS)  # 参数恰好叫total时，后面不带括号的total就是那个参数
        self.fields = set(fields) - own - _NAMES - set(safe.FUNCTIONS) - set(params)
        self.named, self.stated, self.own = set(params), set(fields), own

    @staticmethod
    def _asked(path):
        return ast.Call(func=ast.Name(id="arg", ctx=ast.Load()), args=[ast.Constant(value=path)], keywords=[])

    def visit_Name(self, node):
        if node.id in self.params:
            return self._asked(node.id)
        if node.id in self.fields:
            return self._asked("self." + node.id)
        kind = getattr(builtins, node.id, None)
        if node.id not in self.own and isinstance(kind, type) and issubclass(kind, BaseException):
            return ast.Constant(value=node.id)
        return node

    def visit_Attribute(self, node):
        path = ast.unparse(node)
        if path.split(".")[0] in self.params and re.fullmatch(r"\w+(\.\w+)+", path):
            return self._asked(path)
        return self.generic_visit(node)

    @staticmethod
    def _clock(node) -> bool:
        """问的是不是现在几点：self.clock()、time.time()、arg("self.clock")()、got("clock")。"""
        if isinstance(node.func, ast.Name) and node.func.id == "got":
            asked = node
        elif node.args or node.keywords:
            return False
        elif isinstance(node.func, ast.Call):
            asked = node.func
        else:
            return _ticking(ast.unparse(node.func))
        return isinstance(asked.func, ast.Name) and asked.func.id in {"arg", "got"} and bool(asked.args) and isinstance(asked.args[0], ast.Constant) \
            and _ticking(str(asked.args[0].value).removesuffix("()"))

    def visit_Call(self, node):
        if self._clock(node):
            return ast.Name(id="now", ctx=ast.Load())
        asked = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if asked in _LOOKS and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            node.args[0] = ast.Constant(value=_homed(node.args[0].value, self.named, self.stated))
        if asked == "count" and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "earlier" and node.args:
            return ast.parse(f"sum(each_.count({ast.unparse(node.args[0])}) for each_ in earlier)", mode="eval").body
        if isinstance(node.func, ast.Attribute):
            node.func.value = self.visit(node.func.value)  # 最后一节是方法名，留着
            node.args = [self.visit(a) for a in node.args]
            node.keywords = [self.generic_visit(k) for k in node.keywords]
            return node
        if isinstance(node.func, ast.Name):
            node.args, node.keywords = [self.visit(a) for a in node.args], [self.generic_visit(k) for k in node.keywords]
            return node
        return self.generic_visit(node)


def compile_rule(text: str, label: str, params=(), fields=()) -> ast.expr:
    text = (text or "").strip()
    if not text:
        raise BadProperty("prop_empty", label=label)
    if len(text) > 600:
        raise BadProperty("prop_long", label=label)
    try:
        tree = ast.parse(text, mode="eval").body
        for node in ast.walk(tree):
            if isinstance(node, ast.BoolOp) and any(isinstance(v, ast.Constant) and v.value is isinstance(node.op, ast.Or) for v in node.values):
                raise BadProperty("prop_always", label=label, text=ast.unparse(node)[-40:])  # or True永远成立，and False永远不成立
        return safe.read(ast.unparse(_Plain(tree, params, fields).visit(tree)), _NAMES | {"now"}, _READS)
    except BadProperty:
        raise
    except safe.Refused as error:
        why, detail = error.args
        raise BadProperty({"node": "prop_node", "name": "prop_name", "read": "prop_read"}.get(why, "prop_form"), label=label, name=detail) from error
    except (SyntaxError, ValueError, RecursionError) as error:
        raise BadProperty("prop_syntax", label=label, text=text[:80]) from error


def _truth(rule, outcome, row):
    """True、False或ANY。算不出来时抛出_ERRORS里的一种。"""
    view = _View(outcome, row)
    got = safe.run(rule, lambda name: getattr(view, name))
    return ANY if safe.vague(got) else bool(got)


def _valueless(rule, outcome) -> bool:
    """这次执行没有返回值，而检查问的正是返回值。算不出来不是写法有误，按不成立处理。"""
    return outcome["o"] != "return" and bool(rule.used & {"result", "returned"})


def _quiet(rule, outcome, row) -> bool:
    """算不出来就当作不成立。"""
    try:
        return bool(_truth(rule, outcome, row))
    except (BadProperty, *_ERRORS):
        return False


def _calls_to(tree: ast.expr, kinds: set) -> list[tuple[str, ast.expr]]:
    """检查里点名的输入和外部调用。got的第二个参数是第几次，可以是算出来的数。写在earlier某一次后面的也算，写在文本和列表后面的count不算。"""
    each = {t.id for c in ast.walk(tree) if isinstance(c, ast.comprehension) and any(getattr(n, "id", "") == "earlier" for n in ast.walk(c.iter)) for t in ast.walk(c.target) if isinstance(t, ast.Name)}

    def once(node):
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        return isinstance(node, ast.Name) and node.id in {"second", "earlier", *each}

    asks = [(n.func.id if isinstance(n.func, ast.Name) else n.func.attr, n.args) for n in ast.walk(tree) if isinstance(n, ast.Call) and (isinstance(n.func, ast.Name) or once(n.func.value))]
    return [(kind, a) for kind, args in asks if kind in kinds for a in (args if kind in {"before", "parallel"} else args[:1])]


def _known(bench: Bench, *trees: ast.expr) -> None:
    """名字写错时要指出来。否则不存在的调用次数永远是0，会凭空得出“不成立”。"""
    names = bench.names()
    params, calls, _ = _written(bench.text, bench.entry)
    inputs = {*names["inputs"], *params}
    roots = {n.split("[")[0].split(".")[0] for n in inputs}
    listed = [(k, a) for t in trees for k, a in _calls_to(t, _ASKS | _LOOKS)]
    if loose := next((k for k, a in listed if not isinstance(a, ast.Constant)), ""):
        # 名字来自推导式里的变量时，核对写在列表里的那几个
        listed += [(loose, n) for t in trees for box in ast.walk(t) if isinstance(box, (ast.List, ast.Tuple, ast.Set)) for n in box.elts
                   if isinstance(n, ast.Constant) and isinstance(n.value, str) and "." in n.value]
    for kind, arg in listed:
        if not isinstance(arg, ast.Constant):
            continue
        if not isinstance(arg.value, str):
            raise BadProperty("prop_literal", name=kind)
        name = arg.value.removesuffix("()")
        if kind in _LOOKS:
            fits = name in inputs or name.split("[")[0].split(".")[0] in roots | {"self"} or kind in {"given", "exact"} and name in names["calls"]
        else:
            fits = any(c == name or c.endswith("." + name) for c in (*names["calls"], *calls))
        if not fits:
            raise BadProperty("prop_unknown", name=arg.value, kind=kind, options="、".join(inputs if kind in _LOOKS else names["calls"]))


def check(bench: Bench, when: str, expect: str) -> dict:
    """在when说的全部情形里核对expect，并用改坏的版本检验它是否真的在看这件事。"""
    params, _, fields = _written(bench.text, bench.entry)
    premise, rule = compile_rule(when, "when", params, fields), compile_rule(expect, "expect", params, fields)
    _known(bench, premise, rule)
    if not rule.used - _INPUT:
        raise BadProperty("prop_inert")
    uses = premise.used | rule.used
    if uses & _TWICE and uses & _CHAIN:
        raise BadProperty("prop_mixed")
    return {"when": when, "expect": expect, **_survey(bench, premise, rule, _about(uses))}


def _about(uses: set):
    """检查说的是哪一类情形：前后几次调用、同样的参数调用两次，还是单看一次。单看一次时，一连串调用里的最后一次也算。

    同时来几个、最后改叫别的方法，和平常的一次调用不是一回事，检查写明了要看才算进来。
    """
    def plain(knobs):
        return ("@together" not in knobs or bool(uses & {"at_once", "mine"})) and ("@call" not in knobs or "mine" in uses)

    if uses & _CHAIN:
        return lambda row: "@before" in row["knobs"] and plain(row["knobs"])
    if uses & _TWICE:
        return lambda row: "@before" not in row["knobs"]
    return lambda row: "@repeat" not in row["knobs"] and plain(row["knobs"])


def _troubled(row: dict) -> bool:
    """情形里有没有安排故障，连同前面几次的。"""
    past = (k for s in row["knobs"].get("@before") or () for k in s.get("facts") or {})
    return any(k.startswith("!") for k in past) or any(k.startswith("!") and k not in row.get("idle", ()) for k in row["knobs"])


def _ease(bench: Bench, i: int):
    """先拿检查员自己设计的情形来说，再看哪个最简单。"""
    row = bench.scenarios[i]
    return not row.get("mine"), row["cost"], i


def _partial(outcome: dict) -> bool:
    """步骤太多没有记全。问调用了几次、谁先谁后的，答不准，这个情形就不拿来核对。"""
    return any(o.get("cut") for o in (outcome, outcome.get("again") or {}, *outcome.get("earlier", ())))


def _survey(bench: Bench, premise: ast.expr, rule: ast.expr, about) -> dict:
    matched, broken, left_out, unknown, errors, failed, total = [], [], [], [], [], 0, 0
    steps = bool((premise.used | rule.used) & _TALLY)
    for i, row in enumerate(bench.scenarios):
        if not about(row) or steps and _partial(bench.outcomes[row["base"]]):
            continue
        total += 1
        try:
            held = _truth(premise, bench.outcomes[row["base"]], row)
        except BadProperty:
            raise
        except _ERRORS as error:
            held = False
            errors += [error] if not _valueless(premise, bench.outcomes[row["base"]]) else []
        (unknown if held is ANY else matched if held else left_out).append(i)
    for i in matched:
        row = bench.scenarios[i]
        try:
            fine = _truth(rule, bench.outcomes[row["base"]], row)
        except BadProperty:
            raise
        except _ERRORS as error:
            fine = False
            if not _valueless(rule, bench.outcomes[row["base"]]):
                failed += 1
                errors.append(error)
        if fine is ANY:
            unknown.append(i)
        elif not fine:
            broken.append(i)
    result = {"total": total, "matched": len(matched), "broken": len(broken)}
    if errors and (len(errors) == result["total"] if not matched else failed == len(matched)):
        raise BadProperty("prop_eval", detail=str(errors[-1])[:120] or type(errors[-1]).__name__)
    if not matched and unknown:
        return {**result, "status": "insensitive", "message": explain("unknown_scenario", bench.lang)}
    if not matched:
        known = bench.names()["inputs"]
        seen = "；".join(f"{n}出现过的取值：{'、'.join(known.get(n, ['没有用到']))}" for n in sorted({a.value.removesuffix("()") for t in (premise, rule) for k, a in _calls_to(t, _LOOKS | {"got"})
                                                                             if isinstance(a, ast.Constant) and isinstance(a.value, str)}))
        return {**result, "status": "vacuous", "message": explain("vacuous_series" if (premise.used | rule.used) & _CHAIN else "vacuous", bench.lang) + seen}
    if broken:
        return {**result, "status": "refuted", "examples": [example(bench, i, logs="logged" in rule.used) for i in sorted(broken, key=lambda i: _ease(bench, i))[:3]]}
    if unknown:
        return {**result, "status": "insensitive", "message": explain("unknown_scenario", bench.lang)}
    killed = contrast(bench, premise, rule, matched)
    own = "mine" in premise.used  # 只看自己安排的那几组时，别的情形不能拿来说明检查有分辨力
    if not killed and (own or all(_quiet(rule, bench.outcomes[bench.scenarios[i]["base"]], bench.scenarios[i]) for i in left_out)):
        return {**result, "status": "insensitive", "message": explain("insensitive", bench.lang, matched=len(matched), variants=len(bench.variants))}
    return {**result, "status": "supported", "killed": killed, "variants": len(bench.variants)}


def story(e: dict) -> str:
    """一种表现写成一句话：在什么情形下，依次发生了什么。"""
    return "；".join([*e["conditions"], *e["defaults"]]) + " → " + e["told"] + "".join(f"（{n}一共被调用{k}次）" for n, k in e["tally"].items())


def contrast(bench: Bench, premise: ast.expr, rule: ast.expr, matched: list[int]) -> list[dict]:
    """在前提成立的情形里，哪些改动会让检查失败，各举一个例子。

    direct表示改动之后前提仍然发生、只有结论变了，这样的例子最能说明检查看对了地方，排在前面。
    """
    killed, order = [], sorted(matched, key=lambda i: _ease(bench, i))
    for v in bench.variants:
        broke, apart = None, None
        for i in order:
            row = bench.scenarios[i]
            cell = row["cells"].get(v["id"])
            if cell is None or premise.used & _TALLY | rule.used & _TALLY and _partial(bench.outcomes[cell]) or _quiet(rule, bench.outcomes[cell], row):
                continue
            if _quiet(premise, bench.outcomes[cell], row):
                broke = i, cell
                break
            apart = (i, cell) if apart is None else apart  # 改了之后连前提都没发生，说服力差一些
        if at := broke or apart:
            killed.append({**{k: v[k] for k in ("id", "family", "line", "belief", "fact")}, "example": example(bench, *at, logs="logged" in rule.used), "direct": broke is not None})
    return sorted(killed, key=lambda v: not v["direct"])


def _held(row: dict, outcome: dict, name: str, lang: str) -> str:
    """最后这次调用开始时，这个字段里是什么。太长就不写。"""
    prior = outcome.get("prior") or {}
    value = prior[name] if name in prior else next((i["v"] for i in row["setup"] if i["k"] == "arg" and i["p"] == name), None)
    text = "" if value is None and name not in prior else literal(value, row["names"], lang)
    return text if len(text) <= 60 else ""


def example(bench: Bench, index: int, cell: int | None = None, logs: bool = False, kept=()) -> dict:
    row = bench.scenarios[index]
    outcome = bench.outcomes[row["base"] if cell is None else cell]
    moved = outcome.get("changed") or {}  # 对象自己的字段，有的版本改了、这一版没改，就把它还是什么写出来，不然看不出差在哪
    touched = [k for c in {row["base"]: 0, **dict.fromkeys(row["cells"].values())} for k in bench.outcomes[c].get("changed") or () if k.startswith("self.")]
    kept = {k: _held(row, outcome, k, bench.lang) for k in (*kept, *touched) if k not in moved} if outcome["o"] not in {"loop", "hang"} else ()
    view, full = (outcome_view(outcome, bench.lang, verbose, logs=logs, names=row["names"], kept=kept) for verbose in (False, True))  # 复核的人看不到代码，传了什么要写出来
    made = [pretty(p) for o in (outcome, outcome.get("again") or {"e": []}) for k, p, _ in o["e"] if k == "call"]
    past = {pretty(p) for o in outcome.get("earlier", ()) for k, p, _ in o["e"] if k == "call"}
    used = {**row, "setup": [s for s in row["setup"] if s["k"] != "call" or pretty(s["p"]) in {*made, *past}]}  # 没走到的调用本来会怎样，说了只会误导
    return {"scenario": index, "tally": {n: made.count(n) for n in dict.fromkeys(made) if made.count(n) > 1}, "conditions": describe(used, bench.lang), "view": view, "text": sentence(view, bench.lang), "told": sentence(full, bench.lang),
            "remark": remark(row, outcome, bench.lang), "knobs": row["knobs"],
            "defaults": [usual(p, s, bench.lang) for p, s in row["assumed"].items() if s.get("default") and "v" in s and "(" not in p]}


def _worked(value):
    """很长的输入可以写成算式，例如 "='ab' * 300"。"""
    if isinstance(value, dict):
        return {k: _worked(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_worked(v) for v in value]
    if isinstance(value, str) and len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]  # 照着记录里的样子，连引号一起抄了过来
    if isinstance(value, str) and re.fullmatch(r"""[bB](?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""", value, re.S):
        with contextlib.suppress(ValueError, SyntaxError):  # 写的是字节串，要的是里面的内容。不是文字的那些字节，照原样留着
            return ast.literal_eval(value).decode()
    if not isinstance(value, str) or not value.startswith("="):
        return value
    try:
        got = safe.run(safe.read(value[1:], ()), {}.get)
    except safe.Overrun as error:
        raise BadProperty("lab_big") from error
    except (safe.Refused, SyntaxError, *_ERRORS):
        return value  # 本来就是以等号开头的文字
    return got if isinstance(got, (str, int, float, bool, list, dict)) else list(got) if isinstance(got, (tuple, set, range)) else value


def _bare(path: str) -> str:
    """不分第几次、不分第几项的路径。"""
    return re.sub(r"\[\d+\]", "[*]", re.sub(r"#\d+", "", path))


def _which(name, calls) -> tuple[str | None, str]:
    """说的是哪个外部调用、第几次。只写了后半截也认。"""
    name, _, nth = str(name).partition("#")
    name = name.removesuffix("()")
    return name if name in calls else next((c for c in sorted(calls, key=len) if c.endswith("." + name)), None), nth


def plan(bench: Bench, wish: dict, left: list | None = None) -> dict:
    """把写检查的一方设计的一次调用翻成场景。

    wish形如 {"args": {"text": "abc"}, "returns": {"store.get": None}, "raises": {"client.post": "TimeoutError"}, "twice": False}。
    第2次调用的结果写成 "store.get#2"。before是在它之前依次做的几步，每步同样写args、returns、raises，另可写times连做几次、every每两次之间隔几秒、
    wait做这一步之前先等几秒、call调用同一个对象的哪个方法。写在外面的wait是最后这次之前等几秒。没写的参数和最后一次相同。
    """
    if not isinstance(wish, dict) or len(json.dumps(wish, ensure_ascii=False, default=str)) > LAB_SIZE:
        raise BadProperty("lab_big")
    params, written, fields = _written(bench.text, bench.entry)
    names = bench.names()
    calls = {*names["calls"], *written}
    final = str(wish.get("call") or "").removeprefix("self.").removesuffix("()").rpartition(".")[2]
    plain = frozenset(p for r in bench.scenarios for p, spec in {**r["assumed"], **r["knobs"]}.items() if isinstance(spec, dict) and "v" in spec)
    seen: dict[str, list] = {}
    for r in bench.scenarios:
        for p, spec in {**r["assumed"], **r["knobs"]}.items():
            seen.setdefault(_bare(p), []).append(spec)
    things = _things(bench, calls, seen)
    if bench.live:
        plain |= _around(bench.text, bench.entry).kept
        wish = _legible(bench, _arranged(bench, wish, _methods(bench.text, bench.entry).get(final, params), calls, left), seen, calls, left)
    wish = _worked(_settled(wish, _methods(bench.text, bench.entry).get(final, params), calls, plain, _order(bench.text, bench.entry, final), things, seen))
    if len(json.dumps(wish, ensure_ascii=False, default=str)) > LAB_SIZE:
        raise BadProperty("lab_big")
    shapes, solid = set(seen), {f"{name}()" for name, attrs in things.items() if not attrs & {*dir(dict), "[]", ","}}

    def place(knobs, path, value):
        """代码按属性或按下标逐项读取的输入拆开放，其余原样给出。"""
        base = _bare(path)
        if bench.live:
            value = _likeness(bench, base, value, shapes, calls)
            if value is NOTHING:
                if left is not None:
                    left.append(path)
                return
            if isinstance(value, dict) and path.isidentifier():
                for leaf in _optional(bench.text).get(path, ()):
                    if leaf not in value:
                        knobs[f"{path}.{leaf}"] = {"absent": 1}  # 写了这样东西有什么，没写的那一项就是没有
        if bench.live and isinstance(value, dict) and value and value not in ({"~absent": 1}, {"~thing": 1}) and path.isidentifier() and path in _around(bench.text, bench.entry).kept:
            for key, inner in value.items():  # 模块里的字典按里面的每一项摆
                knobs[f"{path}[{key!r}]"] = {"v": inner}
        elif isinstance(value, dict) and value not in ({"~absent": 1}, {"~thing": 1}) and (base in solid or any(s.startswith(base + ".") for s in shapes) or bench.live and _attributes(base, shapes, calls) - _DICT):
            knobs[path] = {"o": 1}
            for key, inner in value.items():
                place(knobs, f"{path}.{key}()" if bench.live and _bare(f"{path}.{key}") in {_bare(c) for c in calls} and not (isinstance(inner, dict) and "~absent" in inner) else f"{path}.{key}", inner)  # {"set_title": None}说的是这个方法给回None
        elif isinstance(value, list) and all(isinstance(v, dict) for v in value) and (
                any(s.startswith(base + "[*].") for s in shapes) or bench.live and value and _attributes(base + "[*]", shapes, calls) - _DICT):
            knobs[path] = {"n": len(value)}
            for i, inner in enumerate(value):
                place(knobs, f"{path}[{i}]", inner)
        else:
            knobs[path] = {"absent": 1} if value == {"~absent": 1} and bench.live else {"o": 1} if value == {"~thing": 1} and bench.live else {"v": value}

    def called(name):
        full, nth = _which(name, calls)
        if full is None:
            raise BadProperty("prop_unknown", name=name, kind="examples", options="、".join(names["calls"]) or "无")
        return full, f"#{int(nth)}" if nth.isdigit() and int(nth) > 1 else ""

    def once(one, known=params):
        knobs: dict[str, dict] = {}
        for part in ("args", "returns", "raises"):
            if not isinstance(one.get(part) or {}, dict):
                raise BadProperty("lab_form", name=part)
        for name, value in (one.get("args") or {}).items():
            name = _homed(str(name).replace('"', "'"), known, fields)
            if not bench.live and re.split(r"[.\[]", name)[0] not in known | {"self"}:
                raise BadProperty("prop_unknown", name=name, kind="examples", options="、".join(sorted(known)) or "无")
            place(knobs, name, value)
        for name, value in (one.get("returns") or {}).items():
            full, nth = called(name)
            place(knobs, full if value == {"~absent": 1} else f"{full}(){nth}", value)
        for name, kind in (one.get("raises") or {}).items():
            full, nth = called(name)
            plain = isinstance(kind, str) and re.fullmatch(r"[A-Za-z_][\w.]*", kind)
            if not nth and str(name).endswith("#1") and any(p.startswith(f"{full}()#") for p in knobs):
                nth = "#1"  # 只说第1次失败，后面几次给回什么另外写了
            knobs[f"!{full}{nth}"] = {"hang": 1} if kind == "hang" else {"raise": kind if plain else "RuntimeError"}
        return knobs

    others = _methods(bench.text, bench.entry)

    def method(one):
        """这一步调用的是同一个对象的哪个方法。就是要核对的函数本身时不用说。"""
        name = str(one.get("call") or "").removeprefix("self.").removesuffix("()").rpartition(".")[2]
        if name and name != bench.entry.rpartition(".")[2] and name not in others:
            raise BadProperty("no_method", name=name, options="、".join(others) or "无")
        return name if name in others else ""

    last, many = method(wish), int(min(_figure(wish.get("at_once"), 1), CROWD_LIMIT))
    if many > 1 and not _awaited(bench.text, bench.entry, last):
        raise BadProperty("no_crowd")
    knobs, steps = once(wish, others[last]) if last else once(wish), []
    for one in _listed(wish.get("before")):
        name = method(one)
        if bench.live:
            one = _legible(bench, _arranged(bench, one, others[name] if name else params, calls, left), seen, calls, left)
        one = _settled(one, others[name] if name else params, calls, plain, _order(bench.text, bench.entry, name or last), things, seen)
        times, spans = int(_figure(one.get("times"), 1)), {k: _figure(one.get(k), 0) for k in ("wait", "every")}
        steps.append({"facts": once(one, others[name] if name else params), "times": times, **{k: v for k, v in spans.items() if v > 0 and (k == "wait" or times > 1)}, **({"call": name} if name else {})})
    for facts in (knobs, *(s["facts"] for s in steps)) if steps else ():  # 计数由存储自己累加，写死了前后就对不上
        for path in [p for p in facts if "()" in p and not p.startswith("!") and pretty(p).removesuffix("()").rpartition(".")[2] in COUNTS]:
            del facts[path]
    steps = _joined(steps)
    wait = _figure(wish.get("wait"), 0)
    if many == 1 and (times := int(_figure(wish.get("times"), 1))) > 1:  # 最后这次连着做几次：前几次算作前面的一步
        every = _figure(wish.get("every"), 0)
        steps.append({"facts": {k: v for k, v in knobs.items() if k.startswith("!") or "#" in k}, "times": times - 1, **{k: v for k, v in (("wait", wait), ("every", every)) if v > 0}, **({"call": last} if last else {})})
        wait = every
    if wait > 0:
        steps.append({"facts": {}, "times": 0, "wait": wait})
    if len(steps) > CHAIN_STEPS or sum(s["times"] for s in steps) > CHAIN_CALLS:
        raise BadProperty("lab_long", steps=CHAIN_STEPS, calls=CHAIN_CALLS)
    if steps or last or many > 1:
        knobs["@before"] = steps
        knobs.update({k: v for k, v in (("@call", last), ("@together", many if many > 1 else 0)) if v})
    elif wish.get("twice") is True:
        knobs["@repeat"] = 2
    elif wish.get("twice") == "edit":
        knobs["@repeat"] = "edit"
    return knobs


def _attributes(base: str, shapes, calls) -> set[str]:
    """代码在这样东西上读过哪些属性、调过哪些方法。"""
    plain = {re.sub(r"\[\d+\]", "[*]", c) for c in calls}
    return {n for s in (*shapes, *plain) for n in re.findall(rf"(?<![\w.]){re.escape(base)}\.(\w+)", s)}


def _likeness(bench: Bench, base: str, value, shapes, calls):
    """写成文字的对象照它的意思摆：pd.DataFrame({...})是有这几列的表，item(name='a')是有name的对象，代码要当对象用、却只给了个名字的，由引擎自己摆一个。"""
    if isinstance(value, str) and value.replace(" ", "") == "=None":
        return None
    if isinstance(value, list) and any(isinstance(v, str) for v in value) and (used := _attributes(base + "[*]", shapes, calls)) and not used & _TEXTUAL:
        return [_pictured(v.lstrip("/=")) or {"~thing": 1} if isinstance(v, str) else v for v in value]
    if not isinstance(value, str) or not (used := _attributes(base, shapes, calls) or base.isidentifier() and {*re.findall(rf"\b{base}(?:\[[^\]\n]*\])?\.(\w+)", bench.text)}) or used & _TEXTUAL:
        return value
    if table := re.search(r"DataFrame", value):
        with contextlib.suppress(SyntaxError, ValueError, MemoryError, RecursionError):
            for n in ast.walk(ast.parse(value[table.start():].strip(), mode="eval")):
                if isinstance(n, ast.Dict) and n.keys and all(isinstance(k, ast.Constant) for k in n.keys):
                    return {"columns": [k.value for k in n.keys]}
    return _pictured(value.lstrip("/=")) or NOTHING


def _legible(bench: Bench, one: dict, shapes, calls, left: list | None) -> dict:
    """args里写成文字的对象先认一遍，认不出的当没摆，并且说出来。"""
    if not isinstance(one.get("args"), dict):
        return one
    read = {k: _likeness(bench, _bare(str(k)), v, shapes, calls) if isinstance(v, str) else v for k, v in one["args"].items()}
    if left is not None:
        left.extend(str(k) for k, v in read.items() if v is NOTHING and not re.fullmatch(r"[A-Za-z_]\w*", one["args"][k], re.A))
    args, said = {}, {}
    for name, value in read.items():
        if name in calls and isinstance(value, str) and not value.isidentifier() and not re.search(r"[<>()=]", value) and _acted(value)[0] == "":
            said[name] = value  # 写在args里的外部调用，给的是一句完整的话，就是它给回的内容
        elif value is NOTHING and re.fullmatch(r"[A-Za-z_]\w*|.*\w\(.*", one["args"][name], re.A | re.S):
            args[name] = {"~thing": 1}  # 只起了个名字，或者写成Path("a.txt")读不出里面是什么，至少说了是有这样东西的
        elif isinstance(value, dict) and isinstance(one["args"][name], str):
            args.update({f"{name}.{k}": v for k, v in value.items()})  # 逐项摆，读到别的属性仍由引擎给
        elif value is not NOTHING:
            args[name] = value
    if not said:
        return {**one, "args": args}
    key = "mock_returns" if isinstance(one.get("mock_returns"), dict) else "returns"
    return {**one, "args": args, key: {**said, **(one.get(key) or {})}}


@functools.lru_cache(maxsize=64)
def _optional(text: str) -> dict[str, frozenset]:
    """用getattr(x, "名字", 后备)读的那几项，可能本来就没有。"""
    found: dict[str, set] = {}
    for n in ast.walk(ast.parse(text)):
        if isinstance(n, ast.Call) and _spell(n.func) == "getattr" and len(n.args) == 3 and (base := _spell(n.args[0])) and isinstance(n.args[1], ast.Constant):
            found.setdefault(base, set()).add(n.args[1].value)
    return {k: frozenset(v) for k, v in found.items()}


def _joined(steps: list[dict]) -> list[dict]:
    """一模一样的几步合成一步，读起来是“连续调用几次”。"""
    out = []
    for step in steps:
        if out and not any(s.get(k) for s in (out[-1], step) for k in ("wait", "every") if s is step or k == "every") and all(out[-1].get(k) == step.get(k) for k in ("facts", "call")):
            out[-1] = {**out[-1], "times": out[-1]["times"] + step["times"]}
        else:
            out.append(step)
    return out


_WISH = {"args", "returns", "raises", "before", "wait", "twice", "times", "every", "call", "at_once"}
_CASTS = {"int", "float", "str", "bool"}
_BOXES = {"dict", "list", "set", "deque", "OrderedDict", "defaultdict", "WeakValueDictionary"}


@dataclass(frozen=True)
class _Around:
    """函数外面、函数中间的名字各是怎么来的。安排情形的人常拿它们来说。"""

    env: dict  # 环境变量名 → 记录里的写法
    made: dict  # 只由一个环境变量算出来的常量 → 那个环境变量的写法
    stuck: dict  # 代码里写死的常量 → 写的是什么，说不出来的是None
    free: frozenset  # 值没读到的、会被代码改来改去的，可以另外安排
    given: dict  # 函数里的变量 → 从哪个外部调用来的
    parts: dict  # 函数里的变量 → 它是由哪些输入算出来的
    kept: frozenset  # 模块里会被代码改来改去的
    outside: tuple  # 函数里对外部东西的调用，探查时没走到的也算


@functools.lru_cache(maxsize=64)
def _around(text: str, entry: str) -> _Around:
    tree = ast.parse(text)
    owner, _, leaf = entry.rpartition(".")
    body = next((n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), tree.body)
    fn = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == leaf), None)

    def asked(node):
        """读的是哪个环境变量。"""
        name, key = (_spell(node.func), node.args[:1]) if isinstance(node, ast.Call) else (_spell(node.value) + ".get", [node.slice]) if isinstance(node, ast.Subscript) else ("", [])
        box = {"get": name[:-4], "getenv": f"{name[:-7]}.environ".lstrip(".")}.get(name.rpartition(".")[2], "")
        return (key[0].value, f"{box}['{key[0].value}']") if box.rpartition(".")[2] == "environ" and key and isinstance(key[0], ast.Constant) and isinstance(key[0].value, str) else None

    env = dict(filter(None, map(asked, ast.walk(tree))))
    known, made, stuck, free, asides = set(), {}, {}, set(), {n for g in ast.walk(tree) if isinstance(g, ast.Global) for n in g.names}
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            home = "" if isinstance(node, ast.ImportFrom) and node.level else None
            for a in node.names:
                whole = home if home is not None else (node.module or "" if isinstance(node, ast.ImportFrom) else a.name)
                if whole.split(".")[0] not in sys.stdlib_module_names:
                    free.add((a.asname or a.name).split(".")[0])
        for name, value in assigned(node) if isinstance(node, (ast.Assign, ast.AnnAssign)) else ():
            whole = name.id
            reads = list(filter(None, map(asked, ast.walk(value))))
            inner = value.args[0] if isinstance(value, ast.Call) and _spell(value.func) in _CASTS and len(value.args) == 1 else value
            if asked(inner):
                made[whole] = asked(inner)[1]
            elif reads:
                stuck[whole] = "由环境变量" + "、".join(dict.fromkeys(r[1] for r in reads)) + "算出来的，改摆环境变量"
            elif isinstance(value, ast.Constant) and value.value is None or isinstance(value, (ast.Dict, ast.List)) and not (getattr(value, "elts", None) or getattr(value, "keys", None)) or isinstance(value, ast.Call) and _spell(value.func).rpartition(".")[2] in _BOXES or whole in asides:
                free.add(whole)
            elif isinstance(value, ast.Call) and _spell(value.func).split(".")[0] in free:
                free.add(whole)
            else:
                stuck[whole] = ast.unparse(value) if len(ast.unparse(value)) <= 60 else ""
            known.add(whole)
    called = {_spell(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    given, parts, outside = {}, {}, {}
    if fn is not None:
        takes = {a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}
        origin = _traced(fn)
        thrown = {id(n.exc) for n in ast.walk(fn) if isinstance(n, ast.Raise)}
        for n in (x for line in fn.body for x in ast.walk(line)):
            if isinstance(n, ast.Call) and id(n) not in thrown and (name := origin(n.func)) and re.split(r"[.(]", name)[0] in free and name in called:
                outside[name] = 1
        for n in ast.walk(fn):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id not in takes and n.id not in asides:
                came = origin(ast.copy_location(ast.Name(n.id, ast.Load()), n))
                if came.endswith("()") and came[:-2] in called:
                    given[n.id] = came
                uses = parts.setdefault(n.id, [])
                line = next((s for s in ast.walk(fn) if isinstance(s, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For, ast.comprehension, ast.NamedExpr, ast.withitem)) and any(x is n for x in ast.walk(s))), None)
                source = getattr(line, "value", None) or getattr(line, "iter", None) or getattr(line, "context_expr", None)
                for x in ast.walk(source) if source is not None else ():
                    said = _spell(x.func) if isinstance(x, ast.Call) else _spell(x) if isinstance(x, (ast.Name, ast.Attribute)) else ""
                    if said and said not in uses and said != n.id and not hasattr(builtins, said) and (isinstance(x, ast.Call) or said in takes or said.startswith("self.") and said not in called):
                        uses.append(said)
    return _Around(env, made, stuck, frozenset(free - called), given, parts, frozenset(free & known), tuple(outside))


def _reach(bench: Bench) -> tuple[list[str], list[str]]:
    """能安排的输入和外部调用。探查时没走到、代码里写着的也算。"""
    around, names, (params, written, _) = _around(bench.text, bench.entry), bench.names(), _written(bench.text, bench.entry)
    tree = ast.parse(bench.text)
    owner, _, leaf = bench.entry.rpartition(".")
    body = next((n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), tree.body)
    lines = [n for f in body if getattr(f, "name", "") == leaf for line in f.body for n in ast.walk(line)]
    inner = {id(n.value) for n in lines if isinstance(n, ast.Attribute)} | {id(n.func) for n in lines if isinstance(n, ast.Call)} | {id(n.exc) for n in lines if isinstance(n, ast.Raise)}
    used = {said for n in lines if isinstance(n, (ast.Name, ast.Attribute)) and id(n) not in inner and (said := _spell(n)) and said.split(".")[0] in around.free and not hasattr(builtins, said)}
    calls = list(dict.fromkeys((*names["calls"], *around.outside)))
    fields = [n for n in names["inputs"] if n.startswith("self.") and n not in {*calls, *written}][:6]
    return list(dict.fromkeys([*sorted(params - {"self", "cls"}), *fields, *sorted(used), *around.env.values()])), calls


def single(bench: Bench) -> bool:
    """没有参数，也不读外面的东西：怎么跑都是同一个结果。"""
    return bench.live and not any(_reach(bench)) and not any(k[:1] != "@" for s in bench.scenarios for k in s["knobs"])


def rooms(bench: Bench) -> str:
    """能摆哪些东西，说全。"""
    if single(bench):
        return "没有。它没有参数，也不读外面的东西，只有一种结果，examples写成[{}]就能看到"
    inputs, calls = _reach(bench)
    return "；".join([*([f"args里可以写{'、'.join(inputs)}"] if inputs else []), *([f"mock_returns和mock_raises里可以写{'、'.join(calls[:12])}"] if calls else [])]) or "没有"


def _alike(a, b) -> bool:
    """给的是JSON，分不出元组和列表、集合。"""
    return type(a)(b) == a if isinstance(a, (tuple, set, frozenset)) and isinstance(b, list) else a == b


def _arranged(bench: Bench, one: dict, params, calls, left: list | None = None) -> dict:
    """把写在别处的名字换成程序认得的：环境变量的几种写法、由它算出来的常量、函数中间接住外部结果的变量。写错栏的挪过去。换不了的，说清是怎么来的、改摆什么。"""
    around, one = _around(bench.text, bench.entry), dict(one)
    parts = {k: one.pop(k) for k in ("args", "returns", "raises", "mock_returns", "mock_raises") if isinstance(one.get(k), dict)}
    args, returns, raises = dict(parts.get("args") or {}), {**(parts.get("returns") or {}), **(parts.get("mock_returns") or {})}, {**(parts.get("raises") or {}), **(parts.get("mock_raises") or {})}

    def setting(name):
        """说的是哪个环境变量。"""
        found = re.search(r"""(?:environ(?:\.get)?|getenv)\s*[\[(]\s*['"](\w+)['"]""", name)
        return around.env.get(found[1] if found else name) or around.made.get(name)

    def refuse(name, why):
        raise BadProperty("lab_name", name=name, why=why, options=rooms(bench))

    def known_call(name):
        return _which(name, calls)[0] is not None

    past, spare = {}, []
    for row in bench.scenarios:  # 跑过的记录里给外部结果起的名字，照着写的也认
        for path, shown in row.get("names", {}).items():
            if path.endswith("()") and shown not in around.parts and shown not in params:
                past.setdefault(shown, _bare(path)[:-2])
    for _ in range(4):  # 前面说connect给回c，后面就写c.execute，说的是connect().execute。c.execute给回r，再下一轮才认得r.fetchall
        named = [(k, v, "") for part in (returns, args) for k, v in part.items()]
        named += [(k, one, f"[{i}]") for k, v, _ in named if isinstance(v, list) for i, one in enumerate(v)]  # 给回一列东西，每样各起了名字
        spots = {one: spot for k, one, spot in named if isinstance(one, str) and spot}
        held = {**past, **{v: k for k, v, _ in named if isinstance(v, str) and v.isidentifier() and (known_call(k) or k in calls)}}
        moved = False
        for part in (args, returns, raises):
            for name in list(part):
                root, dot, rest = str(name).partition(".")
                if dot and root in held and root not in params | around.free | {"self"}:
                    full, value = f"{_which(held[root], calls)[0] or held[root].partition('#')[0]}(){spots.get(root, '')}.{rest}", part.pop(name)
                    if full in part or held[root].partition("#")[2] not in {"", "1"}:
                        spare.append(name)  # 第二个连接给回的东西和第一个摆在同一处，不能互相盖掉
                    else:
                        part[full] = value
                    moved = True
        if not moved:
            break
    for name in [n for n in (*returns, *raises) if not known_call(n)]:  # 写在returns里的参数、常量、环境变量，挪到args去
        plain = str(name).removesuffix("()")
        root = re.split(r"[.\[]", plain)[0]
        if name in returns and (setting(name) or root in params | around.free | {"self"} or plain in around.stuck or root in around.parts):
            args.setdefault(plain, returns.pop(name))
    out, inputs = {}, _reach(bench)[0]
    for name, value in args.items():
        said = str(name).replace('"', "'")
        if "." not in said and said not in params and len(near := [n for n in inputs if n.endswith("." + said)]) == 1 and not near[0].startswith("self."):
            name = said = near[0]  # constants.LIMIT只写了LIMIT
        root = re.split(r"[.\[]", said)[0]
        if spot := setting(said):
            out[spot] = {"~absent": 1} if value is None else str(value) if not isinstance(value, (dict, list)) else value
        elif root in params or root == "self" or said in calls or said in _WISH:
            out[name] = value
        elif said in ("os.environ", "environ") and isinstance(value, dict):
            for key, inner in value.items():
                if key in around.env:
                    out[around.env[key]] = {"~absent": 1} if inner is None else str(inner)
        elif said in around.stuck:
            fixed = around.stuck[said]
            try:
                same = _alike(ast.literal_eval(fixed), value)
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                same = False
            if not same:
                refuse(said, fixed if fixed.startswith("由环境变量") else f"它在代码里写死了{f'是{fixed}' if fixed else ''}，换不了")
        elif root in around.given:
            came, rest = around.given[root], said[len(root):]
            if not rest:
                returns.setdefault(came[:-2], value)
            elif re.fullmatch(r"\.\w+(?:\(\))?", rest):
                full = came + rest.removesuffix("()")
                if full in calls:
                    returns.setdefault(full, value)
                elif isinstance(held := returns.setdefault(came[:-2], {}), dict):
                    held.setdefault(rest[1:], value)
            else:
                refuse(said, f"它是{came[:-2]}给回来的，在mock_returns里写{came[:-2]}")
        elif root in around.parts:
            refuse(said, "它是函数中间算出来的" + (f"，用到了{'、'.join(around.parts[root][:4])}，改摆这些" if around.parts[root] else ""))
        elif known_call(said):
            kind, told = _acted(value)
            (raises if kind == "raises" else returns).setdefault(said, told)
        elif root in around.free or _homed(said, params, _written(bench.text, bench.entry)[2]) != said:
            out[name] = value
        else:
            spare.append(said)
    if spare and (left is None or not (out or returns or raises)):
        refuse(spare[0], "代码里没有用到这个名字")
    if spare:
        left.extend(spare)  # 另外几样摆得上就照样跑，没摆上的要告诉检查员，不能让它以为摆了
    for name in [n for n in returns if returns[n] is None]:  # getattr(loop, "aclose", None)，写aclose给回None，说的是没有这个方法
        base, _, leaf = str(name).removesuffix("()").rpartition(".")
        if leaf in _optional(bench.text).get(base, ()):
            out[f"{base}.{leaf}"] = {"~absent": 1}
            del returns[name]
    for name in raises:
        if not known_call(name):
            refuse(name, "它不是外部调用，没法让它失败")
    for name in returns:
        if not known_call(name):
            refuse(name, "代码里没有调用它")
    return {**one, **({"args": out} if out or "args" in parts else {"args": one["args"]} if "args" in one else {}), "returns": returns, "raises": raises}


def _settled(one: dict, params, calls, plain=frozenset(), order=(), things=None, seen=None) -> dict:
    """写检查的一方常把字段放错层：before塞进args里，参数写在args外面，给外部对象和函数随便填一个文本，args写成按次序排的列表。看得出本意的先归位。

    plain是本来就传数据的参数。代码里写着text.strip()，也不能把传给text的文字当成外部对象丢掉。"""
    one, args = dict(one), one.get("args")
    if isinstance(args, list) and len(args) <= len(order):
        args = dict(zip(order, args, strict=False))
    for key in ("returns", "raises"):  # 给检查员看的名字是mock_returns、mock_raises。写成returns: False的，说的是它以为函数会返回什么
        given = [one.pop(k) for k in (key, "mock_" + key) if k in one]
        one[key] = {k: v for g in given if isinstance(g, dict) for k, v in g.items()}
    if args is not None and not isinstance(args, dict):
        return one
    args, returns, raises = dict(args or {}), dict(one.get("returns") or {}), dict(one.get("raises") or {})
    for key in [k for k in args if k in _WISH and k not in params]:
        one.setdefault(key, args.pop(key))
    for key in [k for k in one if k not in _WISH and re.split(r"[.\[]", str(k))[0] in {*params, "self"}]:
        args.setdefault(key, one.pop(key))
    for name, value in list(args.items()):
        if name in calls:  # 传进来的是一个函数，真正要说的是它给回什么、会不会失败
            del args[name]
            kind, told = _acted(value)
            {"raises": raises, "returns": returns}.get(kind, {}).setdefault(name, told)
        elif name not in plain and any(c.startswith(f"{name}.") for c in calls):
            if isinstance(value, str) or value is None and any(str(k).startswith(f"{name}.") for k in (*returns, *raises)):
                del args[name]
            elif isinstance(value, dict):
                returns.update({f"{name}.{k}": v for k, v in value.items() if f"{name}.{k}" in calls})
                args[name] = {k: v for k, v in value.items() if f"{name}.{k}" not in calls}
                if not args[name]:
                    del args[name]
    returns = {**returns, **one["returns"]}
    for name, value in list(returns.items()):
        full, _ = _which(name, calls)
        if full in (things or {}) and type(value) in (str, int, float, bool):  # 代码要拿它取属性、调方法，这里却只填了一段文字、一个数
            del returns[name]
            if isinstance(value, str) and (re.fullmatch(r"[A-Za-z_][\w.]*(?:Error|Exception|Timeout|Failure)", value) or value == "hang"):
                raises.setdefault(name, value)
                continue
            fields = {}
            for key, told in _pictured(value).items():
                past = [s["v"] for s in (seen or {}).get(f"{full}().{key}", ()) if s.get("v") is not None]
                if f"{full}().{key}" in calls:
                    if "#" not in name:
                        returns.setdefault(f"{full}().{key}", told)
                elif key in things[full] and not (isinstance(told, str) and past and all(type(v) in (int, float, bool) for v in past)):  # 代码当数用的，填的却是文字
                    fields[key] = told
            if fields:
                returns[name] = fields
    return {**one, "args": args, "raises": raises, "returns": returns}


def _pictured(text) -> dict:
    """popen(returncode=1)说的是给回一个对象，它的returncode是1。值没有写死的，读不准，当没说。"""
    try:
        node = ast.parse(text.strip(), mode="eval").body if isinstance(text, str) else None
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return {}
    out = {}
    for item in node.keywords if isinstance(node, ast.Call) and not node.args else ():
        with contextlib.suppress(ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            value = ast.literal_eval(item.value)
            value = value.decode() if isinstance(value, bytes) else value
            json.dumps(value)
            if item.arg:
                out[item.arg] = value
    return out


def _acted(value) -> tuple[str, object]:
    """把写成文字的函数读懂：lambda: 1 是给回1，<raise TimeoutError> 是抛异常，<hang> 是一直不响应。只是个名字时什么也没说。"""
    if not isinstance(value, str):
        return "returns", value
    if found := re.search(r"\b[A-Z]\w*(?:Error|Exception|Timeout|Failure)\b", value):
        return "raises", found.group()
    if re.search(r"\bhang\b|没有?响应|卡住", value):
        return "raises", "hang"
    try:
        body = ast.parse(value.strip().strip("<>"), mode="eval").body
        return ("returns", ast.literal_eval(body.body)) if isinstance(body, ast.Lambda) else ("", None)
    except (SyntaxError, ValueError):
        return "", None


@functools.lru_cache(maxsize=256)
def _order(text: str, entry: str, name: str = "") -> tuple[str, ...]:
    """参数按什么次序写，用来读懂按位置给出的取值。"""
    owner, _, leaf = entry.rpartition(".")
    tree = ast.parse(text)
    body = next((n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), tree.body)
    found = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == (name or leaf)), None)
    return tuple(a.arg for a in (*found.args.posonlyargs, *found.args.args, *found.args.kwonlyargs) if a.arg not in {"self", "cls"}) if found else ()


def _listed(rows) -> list[dict]:
    rows = [rows] if isinstance(rows, dict) else rows or []
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise BadProperty("lab_form", name="before")
    return rows


def _figure(value, usual):
    return max(0, value) if type(value) in (int, float) and value == value and value < 1e9 else usual


@functools.lru_cache(maxsize=64)
def _methods(text: str, entry: str) -> dict[str, frozenset]:
    """同一个对象还有哪些公开的方法，各要什么参数。"""
    owner = entry.rpartition(".")[0]
    body = next((n.body for n in ast.parse(text).body if isinstance(n, ast.ClassDef) and n.name == owner), ())
    return {n.name: frozenset(a.arg for a in (*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs)) - {"self", "cls"} for n in body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_") and n.name != entry.rpartition(".")[2]}


@functools.lru_cache(maxsize=64)
def _awaited(text: str, entry: str, name: str = "") -> bool:
    """这个函数，或者同一个对象的另一个方法，是不是async的。"""
    owner, _, leaf = entry.rpartition(".")
    tree = ast.parse(text)
    body = next((n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), tree.body)
    return any(isinstance(n, ast.AsyncFunctionDef) and n.name == (name or leaf) for n in body)


def _others(bench: Bench, rows: list[dict]) -> list:
    """情形里还调用了同一个对象的别的方法时，那几个方法的改动版也要一起跑，才看得出检查有没有盯住它们。"""
    owner = bench.entry.rpartition(".")[0]
    names = dict.fromkeys(n for r in rows for n in (r.get("@call"), *(s.get("call") for s in r.get("@before") or ())) if n)
    return [replace(v, id=f"{name}~{v.id}") for name in names for v in build_variants(cut(bench.text, f"{owner}.{name}"), bench.lang)]


async def perform(bench: Bench, rows: list[dict]) -> dict:
    """把几组输入拿到原代码和全部改动版上真实执行。返回可以并入场景的记录。"""
    if len(rows) > LAB_LIMIT or len(json.dumps(rows, ensure_ascii=False, default=str)) > LAB_SIZE * LAB_LIMIT:
        raise BadProperty("lab_big")
    known = {v["id"] for v in bench.variants}
    variants = [*build_variants(bench.piece(), bench.lang), *_others(bench, rows)]
    task = {"source": bench.text, "entry": bench.entry, "hints": bench.hints, "handled": bench.handled, "keep_all": True, "lang": bench.lang, "values": True, **({"live": True} if bench.live else {}),
            "scenarios": rows, "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in variants]
            + [{"id": v["id"], "source": v["text"]} for v in bench.variants if v["id"] not in {x.id for x in variants}]}
    result = await run_isolated(task)
    expect_ok(result)
    kept, why = [], ""
    for row in _tidy(result):
        real = result["outcomes"][row["base"]]
        clumsy = "" if row.pop("none", 0) else next((o["v"] for o in (*real.get("earlier", ()), real) if o["o"] == "raise" and o["v"] in {"TypeError", "AttributeError"} and o["v"] not in bench.text
                                                             and not (bench.live and f'{{"raise": "{o["v"]}"}}' in json.dumps(row["knobs"]))), "")  # 多半是输入的类型给错了。点名要它抛这种错的不算
        if real["o"] == "unsupported" or "unsupported" in real or blind(real) or clumsy:
            why = f"代码直接抛出了{clumsy}，看看参数的类型对不对" if clumsy else "交回的是函数、类或生成器，看不出会做什么" if blind(real) else "这组输入走不通"
        else:
            kept.append({**row, "mine": True})
    if bench.live and not kept and not why:
        why = "这组输入走不通，换成更简单、更接近平常的取值"
    fresh = [{"id": v.id, "family": v.family, "line": v.line, "belief": v.belief, "fact": v.fact, "text": v.text} for v in variants
             if v.id not in known and any(v.id in s["cells"] for s in kept)]
    return {"scenarios": kept, "outcomes": compact(kept, result["outcomes"]), "variants": fresh, "why": why}


def extend(bench: Bench, found: dict) -> Bench:
    """并入新做的实验，原有场景的编号不变。各次实验都对着最初的版本做，同一个改动版只收一次。"""
    base, known = len(bench.outcomes), {v["id"] for v in bench.variants}
    past = [{**s, "mine": int(s["mine"]) + 1} if s.get("mine") else s for s in bench.scenarios]  # 1是最近这一批，检查里的mine只认最近的
    rows = [{**s, "base": s["base"] + base, "cells": {k: c + base for k, c in s["cells"].items()}} for s in found["scenarios"]]
    return replace(bench, scenarios=[*past, *rows], outcomes=[*bench.outcomes, *found["outcomes"]], variants=[*bench.variants, *(v for v in found["variants"] if v["id"] not in known)])


def _shown(bench: Bench, row: dict) -> dict:
    """这个情形里用到的输入各是什么。随手编的文字、没说清有几项的字典不左右结果，记作空文字。"""
    out = {}
    for path, spec in {**row["assumed"], **row["knobs"]}.items():
        if not path.startswith(("!", "@")) and path not in row.get("idle", ()):
            vague = "d" in spec and "size" not in spec or invented(spec.get("v"), bench)
            out.setdefault(pretty(path).removesuffix("()"), set()).add("" if vague else tag(spec))
    return {name: seen.pop() if len(seen) == 1 else "mixed" for name, seen in out.items()}


def _unsaid(bench: Bench, when: str, rows: list[int], shown: list[dict]) -> list[str]:
    """话里没提、却恰好每个情形里都取同一个值的输入。结果可能正是它决定的，只听这一句话的人不知道。

    换掉它这个前提就不成立的不算，话里已经说到了。用默认值的不算，默认值写在代码里。从来没换过的也不算，它不左右什么。
    """
    inside = set(rows)
    steady = {name: value for name, value in shown[rows[0]].items() if value and repr(name) not in when and all(shown[i].get(name) == value for i in rows)}

    def others(row, name):
        return {p: s for p, s in row["knobs"].items() if pretty(p.lstrip("!")).removesuffix("()") != name}

    def usual_one(name):
        return all("default" in s for i in rows for p, s in bench.scenarios[i]["assumed"].items() if pretty(p) == name) and all(name not in map(pretty, bench.scenarios[i]["knobs"]) for i in rows)

    out, told = [], re.findall(r"\((?:'([^']*)'|\"([^\"]*)\")\)", when)
    for name, value in steady.items():
        if any(max(pair).startswith((name + ".", name + "[")) for pair in told):
            continue  # 说到了x.run，x自然是有的
        changed = [i for i, seen in enumerate(shown) if seen.get(name, value) != value]
        if changed and not usual_one(name) and not any(i not in inside and others(bench.scenarios[i], name) == others(bench.scenarios[k], name) for i in changed for k in rows):
            out.append(name)
    return out


def _strange(expect: str, when: str, text: str) -> bool:
    """说会返回什么，里头却有编情形时随手写的数和文字，比如[1, 1]、'Wrote 0 chars to path1'。听的人对不上号。"""
    try:
        value = ast.literal_eval(ast.literal_eval(expect.removeprefix("returned == "))) if expect.startswith("returned == ") else None
    except (SyntaxError, ValueError):
        return False
    if isinstance(value, str) and any(t not in text and t not in when for t in re.findall(r"[A-Za-z_]+\d\b", value)):
        return True
    inner = [n.value for n in ast.walk(ast.parse(repr(value))) if isinstance(n, ast.Constant)] if isinstance(value, (list, tuple, dict, set)) else []
    return any(v not in {None, 0, ""} and (repr(v) not in when if isinstance(v, (int, float)) and not isinstance(v, bool) else isinstance(v, str) and v not in text and v not in when) for v in inner)


def _claims(bench: Bench, shown: list[dict], names: list[str], when: str, lead: str, implied: str, least: int) -> list[dict]:
    """在when说的情形里能说的话：原代码的共同点是真话，改动过的版本的共同点是抱着那种误解的人会说的话。

    after是推翻它的几个情形，whole说明它是不是在每一种情形里都不成立。
    """
    # 改坏代码时冒出来的UnboundLocalError之类，没有人会当成这个函数的行为来说
    sensible = {""} | {o["v"] for o in (bench.outcomes[r["base"]] for r in bench.scenarios) if o["o"] == "raise"}
    sensible |= {s["raise"].rsplit(".", 1)[-1] for r in bench.scenarios for k, s in r["knobs"].items() if k.startswith("!") and "raise" in s}
    premise = compile_rule(when, "when")
    about, repeated = _about(premise.used), "repeated" in when
    rows = [i for i, r in enumerate(bench.scenarios) if about(r) and ("@repeat" in r["knobs"]) == repeated and _quiet(premise, bench.outcomes[r["base"]], r)]
    if len(rows) < least:
        return []
    real = invariants([bench.outcomes[bench.scenarios[i]["base"]] for i in rows], names, bench.lang, repeated)
    moot = {f"count({implied!r}) >= 1", f"count({implied!r}) == 0"}  # 情形本身已经说明调用过它
    beliefs: dict[str, list] = {}
    for v in bench.variants:
        mine = [(bench.outcomes[r["cells"].get(v["id"], r["base"])], r) for r in (bench.scenarios[i] for i in rows)]
        if not all(_quiet(premise, outcome, r) for outcome, r in mine):
            continue  # 在那一版里连前提都没发生，算不上这种误解
        held = invariants([outcome for outcome, _ in mine], names, bench.lang, repeated)
        strange = {f"raised == {o['v']!r}" for o, _ in mine if o["o"] == "raise" and o["v"] not in sensible}
        for expect, text in held.items():
            if expect not in real and expect not in moot | strange and not _strange(expect, when, bench.function_text):
                beliefs.setdefault(expect, [text]).append(v)

    def said(expect, text, truth, **more):
        return {"text": words(bench.lang)["claim"].format(c=lead, e=text), "when": when, "expect": expect, "truth": truth, **more}

    stuck = _unsaid(bench, when, rows, shown)
    out = [said(expect, text, True, whole=True, after=[], rows=len(rows), stuck=stuck) for expect, text in real.items() if expect not in moot and not _strange(expect, when, bench.function_text)]
    for expect, (text, *holders) in beliefs.items():
        holders.sort(key=lambda v: v["family"] == "negate")  # 有更像真人会误会的那一种，就说是那一种
        rule = compile_rule(expect, "expect")
        broken = [i for i in rows if not _quiet(rule, bench.outcomes[bench.scenarios[i]["base"]], bench.scenarios[i])]
        out.append(said(expect, text, False, **{k: holders[0][k] for k in ("family", "line", "belief")}, variant=holders[0]["id"],
                        whole=len(broken) == len(rows), after=sorted(broken, key=lambda i: _ease(bench, i))[:3], rows=len(rows), stuck=stuck))
    return out


def propose(bench: Bench) -> list[dict]:
    """关于这个函数的真话和像真话的假话。假话都是某种误解的人会说的，并附带推翻它的情形。

    真话在试过的每一种符合前提的情形里都成立，假话在每一种里都不成立。有的成立有的不成立的，正常人听着多半是真话，
    就从推翻它的情形里再取一个条件说进去。说全了还是两可的，就不拿来说。
    """
    whole = bench
    bench = replace(bench, scenarios=[r for r in bench.scenarios if "@before" not in r["knobs"]])  # 考人的话只说单独一次调用
    shown = [_shown(bench, r) for r in bench.scenarios]
    # 改动版才出现的调用可能只是把字典取值当成了外部调用，不能据此断言原代码从不调用它。
    seen = {pretty(p) for r in bench.scenarios for k, p, _ in bench.outcomes[r["base"]]["e"] if k == "call"}
    names = [n for n in bench.names()["calls"] if n in seen]
    first = [(when, lead, _claims(bench, shown, names, when, lead, implied, 2)) for when, lead, implied in situations(bench)]
    out = {(r["when"], r["expect"]): r for *_, rows in first for r in rows if r["whole"] and not r["stuck"]}
    usual = {(r["expect"], r["truth"]) for r in out.values() if r["when"] == "normal"}  # 平常就这样的，换个情形再说一遍没有意思
    tried = {}

    def finer(options, wanted):
        """每种说法挑最好的一句：符合的情形多的在前，话短的在前。"""
        best = {}
        for option in dict.fromkeys(options):
            if option not in tried:
                tried[option] = [r for r in _claims(bench, shown, names, *option, 1) if r["whole"] and not r["stuck"] and (r["expect"], r["truth"]) not in usual]
            for r in tried[option]:
                rank = r.get("family") == "negate", -r["rows"], len(r["text"])
                if not r["truth"] and wanted(r) and (r["expect"] not in best or rank < best[r["expect"]][0]):
                    best[r["expect"]] = rank, option
        return sorted(best.items(), key=lambda kv: kv[1][0])

    def add(chosen):
        for expect, (_, option) in chosen:
            for r in tried[option]:
                if r["truth"] or r["expect"] == expect:
                    out.setdefault((r["when"], r["expect"]), r)

    said = {r["expect"] for r in out.values() if not r["truth"]}
    doubtful = [(when, lead, r) for when, lead, rows in first for r in rows if not r["truth"] and (not r["whole"] or r["stuck"]) and r["expect"] not in said]
    open_ = {r["expect"] for *_, r in doubtful}
    add(finer([o for when, lead, r in doubtful for i in r["after"] for o in narrower(bench, when, lead, i)], lambda r: r["expect"] in open_))
    if not any(not r["truth"] and r["family"] != "negate" for r in out.values()):  # 一句像样的假话都没有，就从具体的情形说起
        lead = words(bench.lang)["usually"]
        singles = [(i, o) for i in sorted(range(len(bench.scenarios)), key=lambda i: _ease(bench, i))[:60] for o in narrower(bench, "normal", lead, i)]
        pairs = dict.fromkeys(o for i, one in singles for o in (one, *narrower(bench, *one[:2], i)))
        add(finer(list(pairs)[:200], lambda r: r["family"] != "negate")[:4])
    kept = []
    for row in out.values():
        try:
            result = check(bench, row["when"], row["expect"])
            every = check(whole, row["when"], row["expect"]) if whole.scenarios != bench.scenarios else result  # 连着叫几次的最后一次也得对得上
        except BadProperty:
            continue  # 安排了却从来没叫到的调用，核对时查无此名，这句就不说
        row = {k: v for k, v in row.items() if k not in {"whole", "after", "rows", "stuck"}}
        if row["truth"] and result["status"] == every["status"] == "supported" and result["killed"]:
            kept.append({**row, "line": result["killed"][0]["line"], "family": result["killed"][0]["family"], "swaps": len(result["killed"])})
        elif not row["truth"] and result["status"] == "refuted" and every["broken"] == every["matched"]:
            kept.append({**row, "example": result["examples"][0]})
    return kept


def propose_series(bench: Bench) -> list[dict]:
    """关于连着调用几次的真话和像真话的假话。情形是探查时找到的转折点，前面几步照实说出来，说的是最后这一次会怎样。

    真话是原代码的表现，而且代码改动之后会变；假话是改动过的版本在同一情形里的表现，抱着那种误解的人就会这么说。
    """
    names, out = bench.names()["calls"], []
    sensible = {""} | {o["v"] for o in (bench.outcomes[r["base"]] for r in bench.scenarios) if o["o"] == "raise"}
    for row in bench.scenarios:
        real = bench.outcomes[row["base"]]
        if not row["knobs"].get("@before") or real["o"] not in {"return", "raise"}:
            continue
        rows = [(v, bench.outcomes[row["cells"][v["id"]]]) for v in bench.variants if v["id"] in row["cells"]]
        rows = [(v, o) for v, o in rows if o["o"] == "return" or o["o"] == "raise" and o["v"] in sensible]
        lead, told, wrong = "，".join(describe(row, bench.lang)), invariants([real], names, bench.lang), {}
        for v, outcome in rows:
            for expect, text in invariants([outcome], names, bench.lang).items():
                if expect not in told and not _quiet(compile_rule(expect, "expect"), real, row):
                    wrong.setdefault(expect, (text, v))
        for expect, text in told.items():
            rule = compile_rule(expect, "expect")
            if broke := next((v for v, o in rows if not _quiet(rule, o, row)), None):
                out.append({"text": words(bench.lang)["claim"].format(c=lead, e=text), "when": lead, "expect": expect, "truth": True, "line": broke["line"], "family": broke["family"]})
        out += [{"text": words(bench.lang)["claim"].format(c=lead, e=text), "when": lead, "expect": expect, "truth": False, "line": v["line"], "family": v["family"], "belief": v["belief"]}
                for expect, (text, v) in wrong.items()]
    return out


def pick(rows: list[dict], count: int, seed: str, avoid=()) -> list[dict]:
    """挑几句拿来考人。真假大致对半，尽量不重复同一行和同一种情形，出错时怎么办的优先。"""
    def rank(row):
        spice = "fails(" in row["when"], "repeated" in row["when"], "raised" in row["expect"] or "returned" in row["expect"]
        return (row["text"] in avoid, row["family"] == "negate", -sum(spice), sha256((seed + row["text"]).encode()).hexdigest())

    pools = {truth: sorted((r for r in rows if r["truth"] is truth), key=rank) for truth in (False, True)}
    chosen: list[dict] = []
    for n in range(count):
        want = n % 2 == 1
        pool = pools[want] or pools[not want]
        if not pool:
            break
        seen = [(c["when"], c["line"], c["expect"]) for c in chosen]
        pool.sort(key=lambda r: sum((r["when"] == w) + (r["line"] == at) + 2 * (r["expect"] == e) for w, at, e in seen))
        chosen.append(pool.pop(0))
    chosen.sort(key=lambda r: sha256((seed + "次序" + r["text"]).encode()).hexdigest())
    return chosen
