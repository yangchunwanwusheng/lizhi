"""核验一句技术主张。

主张先写成性质：when说明在什么情形下，expect说明应当看到什么。引擎在探查到的全部场景里找反例，
再到各种改动过的版本上重跑。改动分三类：违反性质的、行为变了但性质仍成立的、与性质无关的。
至少有一种改动会让性质失败，它才算真正看着这件事。恒真的检查和前提从未满足的检查都不算证据。
前两类各带一个见证场景，可以交给另一位独立标注，防止检查写偏。

没人提到出错时，平常的说法只在一切正常的情形里核对，出错的情形单独列出来。探查到的场景分不出对错时，
写检查的一方可以自己设计输入，引擎把它们拿到全部版本上真实执行，再并入场景一起核对。
"""

import ast
import builtins
import functools
import itertools
import json
import re
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256

from mindiff import safe
from mindiff.analysis import Slice, cut, failures_for, hints_for
from mindiff.assertions import invariants, situations
from mindiff.deck import VERSION, compact, expect_ok, run_isolated
from mindiff.messages import Explained, explain
from mindiff.render import arrange, condition, describe, literal, outcome_view, pretty, remark, sentence, usual, words
from mindiff.rules import apply_rules
from mindiff.runner import COUNTS
from mindiff.safe import ANY, NOTHING, Box, Ref
from mindiff.variants import build_variants


class BadProperty(Explained):
    """性质写法有误。信息会反馈给写检查的一方，用于改写。"""


REPEATS = ("重复提交", "重复请求", "重复调用", "重复下单", "重复执行", "调用两次", "提交两次", "多次调用", "多次提交", "幂等", "第二次调用", "called twice", "duplicate request", "idempoten")
TROUBLE = re.compile(r"失败|出错|报错|错误|异常|超时|挂|断开|断线|断网|断了|不可用|没响应|没有响应|不响应|没反应|不成功|没.{0,3}成|出问题|出岔子|抛|崩|重试|兜底|降级|回滚|宕|err|fail|except|timeout|timed out|down|retr|crash|raise|rollback|fallback", re.I)
NAMED = re.compile(r"(失败|出错|报错|错误|异常|超时|failed|error)的?(名单|列表|清单|的人|的用户|的渠道|的那几个|的那些| list| items| ones)", re.I)  # 说的是一份名单，不是在说出错这件事
CALM = re.compile(r"没事|照样|照常|照旧|不影响|不受影响|不耽误|不会卡|卡不住|不会挂|依然|仍然|还是能|兜得住|still|anyway|unaffected|keeps working", re.I)
SERIES = re.compile(r"淘汰|挤掉|挤出|腾位|最久没|最近用|最近使|先进先出|lru|fifo|限流|限额|超限|超过.{0,4}(上限|限额|次)|配额|每分钟|每秒|每小时|窗口|熔断|断路|跳闸|连续|连着|冷却|(过期|失效|到期|超时).{0,3}后.{0,8}[再又重才]|清零|累计|续期|往后[续延顺]|第[二三四五六七八九十\d]+次[来调请用查取]|下一?次|再来|再次|之前.{0,4}(调|用|来|取|加载)过|evict|breaker|consecutive|in a row|again|next time", re.I)
SWEEPING = re.compile(r"不管|无论|任何|任意|传什么都|都能|一定|绝对|肯定|永远|从不|从来|百分之百|100%|怎么都|什么情况|always|never|no matter|any case|guarantee", re.I)
LAB_LIMIT, LAB_SIZE = 4, 6000
CHAIN_STEPS, CHAIN_CALLS = 12, 110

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
earlier           这次之前依次做过的调用，列表，从没调用过时是空的。每一次都能用上面这些名字：earlier[-1].raised、earlier[0].result、earlier[-1].arg("key")、sum(e.count("a.b") for e in earlier)。e.ago是那一次离现在过了几秒，例如 sum(e.ago < 60 for e in earlier)。没写earlier的名字说的都是最后这一次
total("a.b")      连同之前各次，一共调用了多少次 a.b
waited            离上一次调用过了几秒
methods           上一次调用之后，还调用过这个对象的哪些别的方法，例如 "reset" in methods
还可以用 len sum min max any all sorted set range isinstance、推导式、切片、四则运算和字符串方法
is 在这里和 == 一样，看不出内容相同的两个字典或列表是不是同一个对象"""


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

    def dump(self) -> dict:
        return asdict(self)

    def facts(self, limit: int = 12) -> list[str]:
        """挑几种代表性行为，帮助写检查的一方了解有哪些名字可用。"""
        out, seen, series = [], set(), sum("@before" in r["knobs"] for r in self.scenarios)
        room = {True: min(series, limit // 3), False: limit - min(series, limit // 3)}  # 会留下状态的函数，连着调用的情形也要给几种
        for row in self.scenarios:
            chain = "@before" in row["knobs"]
            if row["base"] in seen or not room[chain]:
                continue
            room[chain] -= 1
            seen.add(row["base"])
            outcome = self.outcomes[row["base"]]
            out.append("；".join(describe(row, self.lang)) + " → " + sentence(outcome_view(outcome, self.lang, names=row["names"]), self.lang))
            if len(out) >= limit:
                break
        return out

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
                    note(given["p"], literal(given["v"], row["names"]))
                if item["k"] == "step":
                    for path, spec in item["f"]:
                        note(pretty(path.lstrip("!")).removesuffix("()"), spec.get("raise") or ("没有响应" if "hang" in spec else repr(spec.get("v"))))
                elif item["k"] == "call":
                    first = item["a"][0] if item["a"] else None
                    fault = first.get("~raise") or "没有响应" if isinstance(first, dict) and first.keys() & {"~raise", "~hang"} else ""
                    note(pretty(item["p"]), fault or literal(first, row["names"]))
        return {"calls": calls[:20], "inputs": dict(list(inputs.items())[:30])}

    def piece(self) -> Slice:
        return Slice(self.text, self.entry, self.first_line, self.origin_line, self.last_line)


@functools.lru_cache(maxsize=64)
def _written(text: str, entry: str) -> tuple[frozenset, frozenset]:
    """代码里写到的参数名和外部调用名。有的调用在探查到的情形里都没走到，但仍然可以拿来说。"""
    names, calls = set(), set()
    leaf = entry.rpartition(".")[2]
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == leaf:
            names |= {a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
        elif isinstance(node, ast.Call):
            calls.add(_spell(node.func))
    return frozenset(names), frozenset(calls - {""})


def _spell(node: ast.expr) -> str:
    """调用写成记录里的样子：db.query(X).first → db.query().first"""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (base := _spell(node.value)):
        return f"{base}.{node.attr}"
    if isinstance(node, ast.Call) and (base := _spell(node.func)):
        return base + "()"
    return ""


async def build_bench(source: str, entry: str, lang: str = "zh", rules=()) -> Bench:
    piece = cut(source, entry)
    variants = [*build_variants(piece, lang), *apply_rules(rules, piece, lang)]
    task = {
        "source": piece.text, "entry": entry, "hints": hints_for(piece), "handled": failures_for(piece), "keep_all": True, "lang": lang, "values": True,
        "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in variants],
    }
    result = await run_isolated(task)
    expect_ok(result)
    rows = [
        {"id": v.id, "family": v.family, "line": v.line, "belief": v.belief, "fact": v.fact, "text": v.text} for v in variants
        if any(v.id in s["cells"] for s in result["scenarios"])
    ]
    scenarios = _tidy(result)
    return Bench(entry, piece.function_text, piece.origin_line, scenarios, compact(scenarios, result["outcomes"]), rows, lang, result["skipped"], piece.text,
                 piece.first_line, piece.last_line, task["hints"], task["handled"], sha256(source.encode()).hexdigest())


def _tidy(result: dict) -> list[dict]:
    """给每个情形整理好布置清单。布置和表现都一样的只留一个，不让同一件事数两遍。"""
    rows, seen = [], set()
    for row in result["scenarios"]:
        told = json.dumps([row["setup"], "@repeat" in row["knobs"], "@before" in row["knobs"], row["base"], row["cells"]], sort_keys=True, ensure_ascii=False)
        if told not in seen:
            seen.add(told)
            rows.append(arrange(row, result["outcomes"]))
    return rows


def _given(spec: dict):
    if "v" in spec:
        return spec["v"]
    if "n" in spec:
        return spec["n"]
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
        self.repeated = again is not None or earlier is not None
        self.normal = not _troubled(row)
        self.waited, self.ago = outcome.get("w", 0), 0

    @property
    def earlier(self) -> list:
        """这次之前依次做过的调用。连着几次一模一样的，在记录里只存了一份。"""
        out, ago = [], self.waited
        for seen in reversed(self._outcome.get("earlier", ())):
            for _ in range(seen["n"]):
                if not seen.get("c"):
                    out.append(_Past(seen, self._row, ago))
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
        return NOTHING if "absent" in spec else _decode(spec["v"], self, True) if spec.get("default") and "v" in spec else ANY

    def arg(self, name):
        path = str(name).replace('"', "'")
        for at in (len(path), *sorted({m.start() for m in re.finditer(r"[.\[]", path)}, reverse=True)):
            value = self._input(path[:at])
            if value is ANY:
                continue
            for attr, key, index in re.findall(r"\.(\w+)|\['([^']*)'\]|\[(-?\d+)\]", path[at:]):
                try:
                    value = value[int(index) if index else attr or key]
                except (KeyError, IndexError, TypeError):
                    return NOTHING
            return value
        return ANY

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

    def _fault(self, name):
        """场景里安排的故障只有真的走到那次调用才算发生。"""
        for path, spec in self._script():
            called = pretty(path[1:])
            if path.startswith("!") and (called == name or called.endswith("." + name)) and called in self.calls:
                return path, spec
        return "", {}

    def fails(self, name):
        return self._fault(name)[1].get("raise", "").rsplit(".", 1)[-1]

    def recovers(self, name):
        return self._fault(name)[0].endswith("#1")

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


_TWICE, _CHAIN = {"repeated", "second"}, {"earlier", "total", "waited", "methods"}
_FIELDS = {"raised", "message", "returned", "result", "calls", "waits", "logged", "outcome", "normal", "earlier", "waited", "methods"} | _TWICE
_ASKS = {"count", "before", "sent", "got", "parallel", "fails", "recovers", "hangs", "total"}
_LOOKS = {"arg", "after", "changed", "given"}
_NAMES = _FIELDS | _ASKS | _LOOKS
_READS = _NAMES | {"ago"}  # 只能写在earlier的某一次后面
_INPUT = {"normal", "repeated", "given", "arg", "got", "fails", "recovers", "hangs", "waited", "methods"}
_ERRORS = (TypeError, ValueError, IndexError, KeyError, AttributeError, ZeroDivisionError, RecursionError, safe.Overrun)


class _Plain(ast.NodeTransformer):
    """允许直接写参数名和异常类名：len(text) 当作 len(arg("text"))，raised == TimeoutError 当作和名字比较。"""

    def __init__(self, tree, params):
        own = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        own |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.Lambda) for a in (*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs)}
        self.params = (set(params) | {"self"}) - own - _FIELDS - set(safe.FUNCTIONS)  # 参数恰好叫total时，后面不带括号的total就是那个参数
        self.own = own

    @staticmethod
    def _asked(path):
        return ast.Call(func=ast.Name(id="arg", ctx=ast.Load()), args=[ast.Constant(value=path)], keywords=[])

    def visit_Name(self, node):
        if node.id in self.params:
            return self._asked(node.id)
        kind = getattr(builtins, node.id, None)
        if node.id not in self.own and isinstance(kind, type) and issubclass(kind, BaseException):
            return ast.Constant(value=node.id)
        return node

    def visit_Attribute(self, node):
        path = ast.unparse(node)
        if path.split(".")[0] in self.params and re.fullmatch(r"\w+(\.\w+)+", path):
            return self._asked(path)
        return self.generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute):
            node.func.value = self.visit(node.func.value)  # 最后一节是方法名，留着
            node.args = [self.visit(a) for a in node.args]
            node.keywords = [self.generic_visit(k) for k in node.keywords]
            return node
        if isinstance(node.func, ast.Name):
            node.args, node.keywords = [self.visit(a) for a in node.args], [self.generic_visit(k) for k in node.keywords]
            return node
        return self.generic_visit(node)


def compile_rule(text: str, label: str, params=()) -> ast.expr:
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
        return safe.read(ast.unparse(_Plain(tree, params).visit(tree)), _NAMES, _READS)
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
    params, calls = _written(bench.text, bench.entry)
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
            fits = name in inputs or name.split("[")[0].split(".")[0] in roots | {"self"} or kind == "given" and name in names["calls"]
        else:
            fits = any(c == name or c.endswith("." + name) for c in (*names["calls"], *calls))
        if not fits:
            raise BadProperty("prop_unknown", name=arg.value, kind=kind, options="、".join(inputs if kind in _LOOKS else names["calls"]))


def check(bench: Bench, when: str, expect: str, claim: str = "", remind: bool = True, spare=()) -> dict:
    """在合适的情形里核对性质，并用改坏的版本检验它是否真的在看这件事。

    给出原话时，原话没提到出错、检查也没问到失败，就只看一切正常的情形，出错时不一样的另列在aside里。
    正常情形分不出真假，再放宽到全部情形。不给原话时始终看全部情形。remind为真时，原话说到重复调用而检查没看，会提醒一次。
    spare是说话的人声明不算在内的反例编号，连同和它同一类的情形一起排除，排除了什么写在spared里。
    """
    params = _written(bench.text, bench.entry)[0]
    premise, rule = compile_rule(when, "when", params), compile_rule(expect, "expect", params)
    _known(bench, premise, rule)
    if not rule.used - _INPUT:
        raise BadProperty("prop_inert")
    uses = premise.used | rule.used
    if uses & _TWICE and uses & _CHAIN:
        raise BadProperty("prop_mixed")
    chains = any("@before" in r["knobs"] for r in bench.scenarios)
    again = any(w in claim.lower() for w in REPEATS) and any("@repeat" in r["knobs"] for r in bench.scenarios)
    if remind and not uses & (_TWICE | _CHAIN) and (again or chains and SERIES.search(claim)):
        return {"when": when, "expect": expect, "matched": 0, "total": 0, "broken": 0, "status": "unseen", "message": explain("series" if chains else "unseen", bench.lang)}
    sweeping = bool(SWEEPING.search(claim))
    troubled = not claim or sweeping or bool(TROUBLE.search(NAMED.sub("", claim)))
    for wide in (True,) if troubled else (False, True):
        result = _survey(bench, premise, rule, _about(uses), wide, sweeping or not claim, spare)
        if result["status"] in {"supported", "refuted"}:
            break
    return {"when": when, "expect": expect, "calm": bool(CALM.search(claim)), **result}


def _about(uses: set):
    """检查说的是哪一类情形：前后几次调用、同样的参数调用两次，还是单看一次。单看一次时，一连串调用里的最后一次也算。"""
    if uses & _CHAIN:
        return lambda row: "@before" in row["knobs"]
    if uses & _TWICE:
        return lambda row: "@before" not in row["knobs"]
    return lambda row: "@repeat" not in row["knobs"]


def _faults(row: dict) -> list[tuple[str, dict]]:
    """情形里安排的故障，连同前面几次的。"""
    past = [(k, v) for s in row["knobs"].get("@before") or () for k, v in (s.get("facts") or {}).items() if k.startswith("!")]
    return past + [(k, v) for k, v in row["knobs"].items() if k.startswith("!") and k not in row.get("idle", ())]


def _troubled(row: dict) -> bool:
    return bool(_faults(row))


def _malformed(bench: Bench, i: int) -> bool:
    """外部给回来的数据缺了代码要读的那一项，代码因此报错。原话没提到这种事时，不拿它当反例。"""
    row = bench.scenarios[i]
    real = bench.outcomes[row["base"]]
    lacks = any("(" in p and s == {"absent": 1} for p, s in row["knobs"].items() if p not in row.get("idle", ()))
    return lacks and real["o"] == "raise" and real["v"] in {"KeyError", "AttributeError", "TypeError"}


def _ease(bench: Bench, i: int):
    """先拿检查员自己设计的情形来说，再看哪个最简单。"""
    row = bench.scenarios[i]
    return not row.get("mine"), row["cost"], i


def _spared(bench: Bench, matched: list[int], broken: list[int], spare) -> tuple[list[int], list[int], list[str]]:
    """去掉本人说不算在内的反例。同一类按最能把它和正常情形分开的那个条件来认，找不到就只去掉表现相同的。"""
    told = []
    for i in spare:
        if i not in broken:
            continue
        facts, fine = {j: _facts(bench.scenarios[j], bench.lang) for j in matched}, set(matched) - set(broken)
        own = [k for k in facts[i] if any(k not in facts[j] for j in matched)]
        key = min(own, key=lambda k: (sum(k in facts[j] for j in fine) - sum(k in facts[j] for j in broken), k), default=None)
        gone = {j for j in matched if key in facts[j]}
        if key is None or 2 * len(gone & fine) > len(fine):
            gone = {j for j in broken if bench.scenarios[j]["base"] == bench.scenarios[i]["base"]}
            told.append("，".join(describe(bench.scenarios[i], bench.lang)))
        else:
            told.append(facts[i][key])
        matched, broken = [j for j in matched if j not in gone], [j for j in broken if j not in gone]
    return matched, broken, told


def _survey(bench: Bench, premise: ast.expr, rule: ast.expr, about, wide: bool, strict: bool, spare=()) -> dict:
    matched, broken, left_out, aside, errors = [], [], [], [], []
    for i, row in enumerate(bench.scenarios):
        if not about(row):
            continue
        try:
            held = _truth(premise, bench.outcomes[row["base"]], row)
        except BadProperty:
            raise
        except _ERRORS as error:
            held = False
            errors += [error] if not _valueless(premise, bench.outcomes[row["base"]]) else []
        if held is not ANY and not held:
            left_out.append(i)
        elif not wide and _troubled(row) or held is ANY and not strict:
            aside.append(i)  # 出错的情形，或者前提里的输入这时根本没用到
        else:
            matched.append(i)
    if not matched:
        matched = [i for i in aside if not _troubled(bench.scenarios[i])]
        aside = [i for i in aside if i not in matched]
    if not wide and not strict:
        refused = [i for i in matched if bench.outcomes[bench.scenarios[i]["base"]]["o"] == "raise"]
        if len(refused) < len(matched):  # 原话没提报错，输入被拒绝的情形单独列出。全都报错时就是反例
            matched, aside = [i for i in matched if i not in refused], aside + refused
    if not strict:
        odd = [i for i in matched if _malformed(bench, i)]
        if len(odd) < len(matched):
            matched, aside = [i for i in matched if i not in odd], aside + odd
    failed = 0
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
        if not fine:
            broken.append(i)
    result = {"total": len(matched) + len(left_out) + len(aside)}
    if errors and (len(errors) == result["total"] if not matched else failed == len(matched)):
        raise BadProperty("prop_eval", detail=str(errors[-1])[:120] or type(errors[-1]).__name__)
    if spare:
        matched, broken, result["spared"] = _spared(bench, matched, broken, spare)
    result.update(matched=len(matched), broken=len(broken), designed=sum(bool(bench.scenarios[i].get("mine")) for i in matched))
    if not matched:
        known = bench.names()["inputs"]
        seen = "；".join(f"{n}出现过的取值：{'、'.join(known.get(n, ['没有用到']))}" for n in sorted({a.value.removesuffix("()") for t in (premise, rule) for k, a in _calls_to(t, _LOOKS | {"got"})
                                                                             if isinstance(a, ast.Constant) and isinstance(a.value, str)}))
        return {**result, "status": "vacuous", "message": explain("vacuous_series" if (premise.used | rule.used) & _CHAIN else "vacuous", bench.lang) + seen}
    show = functools.partial(example, bench, logs="logged" in rule.used)
    apart = [i for i in sorted(aside, key=lambda i: _ease(bench, i)) if not _quiet(rule, bench.outcomes[bench.scenarios[i]["base"]], bench.scenarios[i])]
    beside = _distinct([show(i) for i in apart])
    if broken:
        broken.sort(key=lambda i: _ease(bench, i))
        fine = min(set(matched) - set(broken), key=lambda i: _ease(bench, i), default=None)
        premises, kept = _premises(bench, matched, broken)
        killed = contrast(bench, premise, rule, kept)[0] if premises else []
        return {**result, "status": "refuted", "examples": [show(i) for i in broken[:3]], "premises": premises if killed else [],
                "kept": len(kept) if killed else 0, "killed": killed, "control": None if fine is None else show(fine),
                "mends": _mends(bench, premise, rule, matched), "aside": beside}
    killed, survived = contrast(bench, premise, rule, matched)
    if not killed and all(_quiet(rule, bench.outcomes[bench.scenarios[i]["base"]], bench.scenarios[i]) for i in left_out + aside):
        return {**result, "status": "insensitive", "message": explain("insensitive", bench.lang, matched=len(matched), variants=len(bench.variants))}
    return {**result, "status": "supported", "killed": killed, "survived": survived, "variants": len(bench.variants),
            "held": [show(i) for i in _varied(bench, matched)],
            "outside": _outside(bench, premise, rule, left_out), "aside": beside}


def _varied(bench: Bench, matched: list[int], limit: int = 2) -> list[int]:
    """原代码在这些情形里的表现，挑两种不一样的、最简单的。"""
    seen, out = set(), []
    for i in sorted(matched, key=lambda i: _ease(bench, i)):
        if (base := bench.scenarios[i]["base"]) not in seen:
            seen.add(base)
            out.append(i)
    return out[:limit]


def _distinct(rows: list[dict], limit: int = 3) -> list[dict]:
    """同一种表现只留最简单的一个，一直没响应的放最后。"""
    seen, out = set(), []
    for e in sorted(rows, key=lambda e: e["view"]["kind"] == "hang"):
        if e["text"] not in seen:
            seen.add(e["text"])
            out.append(e)
    return out[:limit]


def _mends(bench: Bench, premise: ast.expr, rule: ast.expr, matched: list[int]) -> list[dict]:
    """代码改成哪一版，这句话就对了。说错的人心里装的多半就是那一版。

    clean为真表示照这样改不会在别处新冒出异常或停不下来，才能当成改法推荐，排在前面。
    """
    rows, bad = [bench.scenarios[i] for i in matched], {"raise", "loop", "hang"}

    def spoils(vid):
        return any(bench.outcomes[r["cells"][vid]]["o"] in bad and bench.outcomes[r["base"]]["o"] not in bad for r in bench.scenarios if vid in r["cells"])

    found = [{**{k: v[k] for k in ("id", "family", "line", "belief", "fact")}, "clean": not spoils(v["id"])} for v in bench.variants
             if all(_quiet(premise, o, r) and _quiet(rule, o, r) for r in rows for o in [bench.outcomes[r["cells"].get(v["id"], r["base"])]])]
    # 说的是前后几次之间的事，先推荐改动容器、存储和共用范围的那种改法，别拿“什么都不返回”凑数
    across = {"evict", "scope", "drop"} if (premise.used | rule.used) & _CHAIN else set()
    return sorted(found, key=lambda m: (not m["clean"], bool(across) and m["family"] not in across))


def _outside(bench: Bench, premise: ast.expr, rule: ast.expr, left_out: list[int]) -> list[dict]:
    """差一点就满足when、又恰好不满足expect的情形。检查可能是靠缩小范围躲开了反例，要拿出来给人看。"""
    parts = premise.values if isinstance(premise, ast.BoolOp) and isinstance(premise.op, ast.And) else [premise]
    named = {n.value for n in ast.walk(premise) if isinstance(n, ast.Constant) and isinstance(n.value, str)}

    def far(i):
        row = bench.scenarios[i]
        met = sum(_quiet(p, bench.outcomes[row["base"]], row) for p in parts)
        near = any(pretty(k.lstrip("!")).removesuffix("()") in named for k in row["knobs"] if k not in row.get("idle", ()))
        return (-met, not near, row["cost"])

    seen, found = set(), []
    for i in sorted(left_out, key=far):
        row = bench.scenarios[i]
        if row["base"] not in seen and not _quiet(rule, bench.outcomes[row["base"]], row):
            seen.add(row["base"])
            e = example(bench, i)
            if e["text"] not in seen:  # 只差几件商品这种无关的地方，不当成两种情形
                seen.add(e["text"])
                found.append(e)
    # 一直没有响应是另一回事，单独提醒，不拿来说这句话错了
    stuck = [e for e in found if e["view"]["kind"] == "hang"]
    return [e for e in found if e["view"]["kind"] != "hang"][:3] + stuck[:1]


def cases(result: dict) -> list[dict]:
    """挑出交给独立复核的几种实际表现。复核的人只看text，看不到检查怎么写，也看不到role。"""
    picked = []
    if result["status"] == "refuted":
        picked = [("counter", e) for e in result["examples"]] + [("fine", e) for e in [result["control"]] if e]
    elif result["status"] == "supported":
        near = [e for e in result["outside"] if e["view"]["kind"] != "hang" or result.get("calm")]  # 说了“照样能用”，一直没响应的情形就在这句话里
        lines, killed = set(), []
        for v in result["killed"]:
            if (v["family"], v["line"]) not in lines:
                lines.add((v["family"], v["line"]))
                killed.append(("caught" if v["direct"] else "apart", v["example"]))
        picked = [("held", e) for e in result["held"]] + killed[:3] + [("missed", v["example"]) for v in result["survived"][:2]] + [("outside", e) for e in near]
    rows, seen = [], set()
    for rank, (role, e) in enumerate(picked):
        text = "；".join([*e["conditions"], *e["defaults"]]) + " → " + e["told"] + "".join(f"（{n}一共被调用{k}次）" for n, k in e["tally"].items())
        if text not in seen:
            seen.add(text)
            rows.append({"text": text, "role": role, "rank": rank, "conditions": e["conditions"], "shown": e["text"], "view": e["view"],
                         "remark": e["remark"], "scenario": e["scenario"]})
    # 次序由内容决定，不泄露哪些是反例
    rows.sort(key=lambda r: sha256(r["text"].encode()).hexdigest())
    return [{"id": f"c{i}", **r} for i, r in enumerate(rows, 1)]


def ruling(result: dict, shown: list[dict], labels: dict[str, str]) -> dict:
    """把执行结果和复核意见合成结论。labels的取值是breaks、fits、silent。

    检查写严了不影响“成立”，写松了会；判“不成立”时正好相反。所以两种结论要复核的方向不同：
    成立要求复核员没有在漏网的情形里看到违反，不成立要求复核员也认为那个反例违反了原话。
    检查还得分得出真假：要么代码改坏后它会失败，要么换个情形它就不成立。
    """
    def said(role, label):
        return sorted((c for c in shown if c["role"] == role and labels.get(c["id"]) == label), key=lambda c: c["rank"])

    if result["status"] == "refuted":
        if proof := said("counter", "breaks"):
            return {"kind": "partial" if result["premises"] else "fails", "proof": proof}
        if passed := said("fine", "breaks"):  # 检查放过的那种表现才违反原话，说明检查写偏了
            return {"kind": "disputed", "why": "loose", "about": passed}
        return {"kind": "disputed", "why": "strict", "about": sorted((c for c in shown if c["role"] == "counter"), key=lambda c: c["rank"])}
    if result["status"] == "supported":
        if hidden := said("outside", "breaks"):
            return {"kind": "disputed", "why": "narrow", "about": hidden}
        if missed := said("held", "breaks") + said("missed", "breaks"):
            return {"kind": "disputed", "why": "loose", "about": missed}
        proof, near = said("caught", "breaks"), said("held", "fits") + said("missed", "fits")
        if proof or near and not any(c["role"] == "caught" for c in shown):
            return {"kind": "holds", "proof": proof, "unsaid": [c for c in shown if c["role"] == "outside"]}
        return {"kind": "disputed", "why": "beside", "about": [c for c in shown if c["role"] == "caught"] or [c for c in shown if c["role"] in {"held", "missed"}]}
    return {"kind": "unusable", "message": result.get("message", "")}


def covers(bench: Bench, when: str, index: int) -> bool:
    """这种情形在不在一条检查的前提里。"""
    row = bench.scenarios[index]
    return _quiet(compile_rule(when, "when", _written(bench.text, bench.entry)[0]), bench.outcomes[row["base"]], row)


_NONE = {"None", "False", "0", "0.0", "''", "[]", "{}", "()", "set()"}


def _akin(a: dict, b: dict) -> bool:
    """做的事一样，只是把“没有”“不行”换了个写法，例如None和False。拿给复核的人看，会误以为改坏了什么。"""
    return a["o"] == b["o"] == "return" and a["e"] == b["e"] and a.get("again") == b.get("again") and {a.get("v"), b.get("v")} <= _NONE


def contrast(bench: Bench, premise: ast.expr, rule: ast.expr, matched: list[int]) -> tuple[list[dict], list[dict]]:
    """在前提成立的情形里比较每一种改动。返回让性质失败的，以及行为变了而性质仍成立的。

    direct表示改动之后前提仍然发生、只有结论变了，这样的例子最能说明检查看对了地方，排在前面。
    """
    killed, survived = [], []
    order, show = sorted(matched, key=lambda i: _ease(bench, i)), functools.partial(example, bench, logs="logged" in rule.used)
    for v in bench.variants:
        witness, broke, apart = None, None, None
        for i in order:
            row = bench.scenarios[i]
            cell = row["cells"].get(v["id"])
            if cell is None:
                continue
            if _quiet(rule, bench.outcomes[cell], row):
                witness = (i, cell) if witness is None and not _akin(bench.outcomes[cell], bench.outcomes[row["base"]]) else witness
            elif _quiet(premise, bench.outcomes[cell], row):
                broke = i, cell
                break
            else:
                apart = (i, cell) if apart is None else apart  # 改了之后连前提都没发生，说服力差一些
        plain = {k: v[k] for k in ("id", "family", "line", "belief", "fact")}
        if at := broke or apart:
            killed.append({**plain, "example": show(*at), "direct": broke is not None})
        elif witness is not None:
            survived.append({**plain, "example": show(*witness)})
    return sorted(killed, key=lambda v: not v["direct"]), survived


def example(bench: Bench, index: int, cell: int | None = None, logs: bool = False) -> dict:
    row = bench.scenarios[index]
    outcome = bench.outcomes[row["base"] if cell is None else cell]
    view, full = (outcome_view(outcome, bench.lang, verbose, logs=logs, names=row["names"]) for verbose in (False, True))  # 复核的人看不到代码，传了什么要写出来
    made = [pretty(p) for o in (outcome, outcome.get("again") or {"e": []}) for k, p, _ in o["e"] if k == "call"]
    used = {**row, "setup": [s for s in row["setup"] if s["k"] != "call" or pretty(s["p"]) in made]}  # 没走到的调用本来会怎样，说了只会误导
    return {"scenario": index, "tally": {n: made.count(n) for n in dict.fromkeys(made) if made.count(n) > 1}, "conditions": describe(used, bench.lang), "view": view, "text": sentence(view, bench.lang), "told": sentence(full, bench.lang),
            "remark": remark(row, outcome, bench.lang), "knobs": row["knobs"],
            "defaults": [usual(p, s, bench.lang) for p, s in row["assumed"].items() if s.get("default") and "v" in s and "(" not in p]}


def _facts(row: dict, lang: str) -> dict[str, str]:
    """一个情形里可以当成例外说出来的条件，同一件事给出粗细两种说法。"""
    merged = {p: s for p, s in {**row["assumed"], **row["knobs"]}.items() if not p.startswith("@") and p not in row.get("idle", ())}
    facts = _past_facts(row, lang)
    for path, spec in (*merged.items(), *_faults(row)):
        plain = {k: v for k, v in spec.items() if k != "default"}
        if path.startswith("!"):
            name = pretty(path[1:])
            facts[f"0 {name}"] = words(lang)["trouble"].format(x=f"~{name}~".replace("~", chr(96)))
            facts[f"1 {name} {plain}"] = condition(path.split("#")[0], spec, lang)
            facts[f"2 {path} {plain}"] = condition(path, spec, lang)
        elif "@repeat" in row["knobs"] and plain == {"v": None} and path.endswith("()") and "#" not in path and merged.get(path + "#2", spec) == spec:
            facts[f"0 {path}##"] = condition(path, plain, lang, False)  # 两次都查不到要当成一个整体来说
        else:
            facts[f"0 {path} {plain}"] = condition(path, spec, lang)
    return facts


def _past_facts(row: dict, lang: str) -> dict[str, str]:
    """之前几次调用里能当成例外说出来的事：调用过没有、中间好过没有、隔了多久、参数换没换。"""
    w, facts, faulty = words(lang), {}, False
    steps = [s for s in row["knobs"].get("@before") or ()]
    for step in steps:
        if step.get("wait"):
            facts["0 @wait"], facts[f"1 @wait {step['wait']}"] = w["later"], w["s_wait"].format(n=step["wait"])
        if step.get("times", 1):
            facts["0 @before"] = w["chained"]
            bad = any(k.startswith("!") for k in step.get("facts") or {})
            if faulty and not bad:
                facts["0 @mended"] = w["mended"]
            faulty = faulty or bad
    rows = [i for i in row["setup"] if i["k"] == "step" and i["n"] and not i.get("c")]
    for item in row["setup"] if rows else ():
        if item.get("last"):
            used = [a["v"] for s in rows for a in s["a"] if a["p"] == item["p"]]
            name = f"~{pretty(item['p'])}~".replace("~", chr(96))
            if item["v"] not in used:
                facts[f"0 @new {item['p']}"] = w["unused"].format(x=name)
            elif used[-1] != item["v"]:
                facts[f"0 @swap {item['p']}"] = w["swapped"].format(x=name)
    return facts


def _premises(bench: Bench, matched: list[int], broken: list[int]) -> tuple[list[dict], list[int]]:
    """找出最少几个例外条件：排除它们之后主张就能成立。这就是这句话没说出口的前提。

    单看一次就有反例时，例外也从单次调用的情形里找，一连串调用只作补充。
    """
    alone = [i for i in matched if "@before" not in bench.scenarios[i]["knobs"]]
    if set(alone) & set(broken):
        matched, broken = alone, [i for i in broken if i in set(alone)]
    bad = {i: _facts(bench.scenarios[i], bench.lang) for i in broken}
    good = {i: _facts(bench.scenarios[i], bench.lang) for i in set(matched) - set(broken)}
    chosen, floor = [], max(1, len(matched) // 5)
    while bad and len(chosen) < 3:
        scores = {}
        for facts in bad.values():
            for key in facts:
                scores[key] = scores.get(key, 0) + 1
        best = min(scores, key=lambda k: (sum(k in g for g in good.values()) - scores[k], k))
        kept = {i: g for i, g in good.items() if best not in g}
        if len(kept) < floor or scores[best] <= len(good) - len(kept):
            return [], []
        chosen.append({"without": next(f[best] for f in bad.values() if best in f), "covers": scores[best]})
        good, bad = kept, {i: f for i, f in bad.items() if best not in f}
    return ([], []) if bad else (chosen, sorted(good))


def _worked(value):
    """很长的输入可以写成算式，例如 "='ab' * 300"。"""
    if isinstance(value, dict):
        return {k: _worked(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_worked(v) for v in value]
    if not isinstance(value, str) or not value.startswith("="):
        return value
    try:
        got = safe.run(safe.read(value[1:], ()), {}.get)
    except safe.Overrun as error:
        raise BadProperty("lab_big") from error
    except (safe.Refused, SyntaxError, *_ERRORS):
        return value  # 本来就是以等号开头的文字
    return got if isinstance(got, (str, int, float, bool, list, dict)) else list(got) if isinstance(got, (tuple, set, range)) else value


def plan(bench: Bench, wish: dict) -> dict:
    """把写检查的一方设计的一次调用翻成场景。

    wish形如 {"args": {"text": "abc"}, "returns": {"store.get": None}, "raises": {"client.post": "TimeoutError"}, "twice": False}。
    第2次调用的结果写成 "store.get#2"。before是在它之前依次做的几步，每步同样写args、returns、raises，另可写times连做几次、
    wait先等几秒、call调用同一个对象的哪个方法。写在外面的wait是最后这次之前等几秒。没写的参数和最后一次相同。
    """
    if not isinstance(wish, dict) or len(json.dumps(wish, ensure_ascii=False, default=str)) > LAB_SIZE:
        raise BadProperty("lab_big")
    params, written = _written(bench.text, bench.entry)
    names = bench.names()
    calls = {*names["calls"], *written}
    wish = _worked(_settled(wish, params, calls))
    if len(json.dumps(wish, ensure_ascii=False, default=str)) > LAB_SIZE:
        raise BadProperty("lab_big")
    shapes = {re.sub(r"\[\d+\]", "[*]", re.sub(r"#\d+", "", p)) for r in bench.scenarios for p in {**r["assumed"], **r["knobs"]}}

    def place(knobs, path, value):
        """代码按属性或按下标逐项读取的输入拆开放，其余原样给出。"""
        base = re.sub(r"\[\d+\]", "[*]", re.sub(r"#\d+", "", path))
        if isinstance(value, dict) and any(s.startswith(base + ".") for s in shapes):
            knobs[path] = {"o": 1}
            for key, inner in value.items():
                place(knobs, f"{path}.{key}", inner)
        elif isinstance(value, list) and any(s.startswith(base + "[*].") for s in shapes) and all(isinstance(v, dict) for v in value):
            knobs[path] = {"n": len(value)}
            for i, inner in enumerate(value):
                place(knobs, f"{path}[{i}]", inner)
        else:
            knobs[path] = {"v": value}

    def called(name):
        name, _, nth = str(name).partition("#")
        name = name.removesuffix("()")
        full = name if name in calls else next((c for c in sorted(calls, key=len) if c.endswith("." + name)), None)
        if full is None:
            raise BadProperty("prop_unknown", name=name, kind="examples", options="、".join(names["calls"]) or "无")
        return full, f"#{int(nth)}" if nth.isdigit() and int(nth) > 1 else ""

    def once(one, known=params):
        knobs: dict[str, dict] = {}
        for part in ("args", "returns", "raises"):
            if not isinstance(one.get(part) or {}, dict):
                raise BadProperty("lab_form", name=part)
        for name, value in (one.get("args") or {}).items():
            name = str(name).replace('"', "'")
            if re.split(r"[.\[]", name)[0] not in known | {"self"}:
                raise BadProperty("prop_unknown", name=name, kind="examples", options="、".join(sorted(known)) or "无")
            place(knobs, name, value)
        for name, value in (one.get("returns") or {}).items():
            full, nth = called(name)
            place(knobs, f"{full}(){nth}", value)
        for name, kind in (one.get("raises") or {}).items():
            full, nth = called(name)
            plain = isinstance(kind, str) and re.fullmatch(r"[A-Za-z_][\w.]*", kind)
            knobs[f"!{full}{nth}"] = {"hang": 1} if kind == "hang" else {"raise": kind if plain else "RuntimeError"}
        return knobs

    knobs, steps = once(wish), []
    for one in _listed(wish.get("before")):
        others, name = _methods(bench.text, bench.entry), str(one.get("call") or "").removeprefix("self.").removesuffix("()")
        if name == bench.entry.rpartition(".")[2]:
            name = ""
        if name and name not in others:
            raise BadProperty("no_method", name=name, options="、".join(others) or "无")
        one = _settled(one, others[name] if name else params, calls)
        times, wait = _figure(one.get("times"), 1), _figure(one.get("wait"), 0)
        steps.append({"facts": once(one, others[name] if name else params), "times": int(times), **({"wait": wait} if wait > 0 else {}), **({"call": name} if name else {})})
    for facts in (knobs, *(s["facts"] for s in steps)) if steps else ():  # 计数由存储自己累加，写死了前后就对不上
        for path in [p for p in facts if "()" in p and not p.startswith("!") and pretty(p).removesuffix("()").rpartition(".")[2] in COUNTS]:
            del facts[path]
    steps = _joined(steps)
    if (wait := _figure(wish.get("wait"), 0)) > 0:
        steps.append({"facts": {}, "times": 0, "wait": wait})
    if len(steps) > CHAIN_STEPS or sum(s["times"] for s in steps) > CHAIN_CALLS:
        raise BadProperty("lab_long", steps=CHAIN_STEPS, calls=CHAIN_CALLS)
    if steps:
        knobs["@before"] = steps
    elif wish.get("twice") is True:
        knobs["@repeat"] = 2
    return knobs


def _joined(steps: list[dict]) -> list[dict]:
    """一模一样的几步合成一步，读起来是“连续调用几次”。"""
    out = []
    for step in steps:
        if out and not step.get("wait") and all(out[-1].get(k) == step.get(k) for k in ("facts", "call")):
            out[-1] = {**out[-1], "times": out[-1]["times"] + step["times"]}
        else:
            out.append(step)
    return out


_WISH = {"args", "returns", "raises", "before", "wait", "twice", "times", "call"}


def _settled(one: dict, params, calls) -> dict:
    """写检查的一方常把字段放错层：before塞进args里，参数写在args外面，给外部对象随便填一个文本。看得出本意的先归位。"""
    one, args = dict(one), one.get("args")
    if args is not None and not isinstance(args, dict) or any(not isinstance(one.get(k) or {}, dict) for k in ("returns", "raises")):
        return one
    args, returns = dict(args or {}), dict(one.get("returns") or {})
    for key in [k for k in args if k in _WISH and k not in params]:
        one.setdefault(key, args.pop(key))
    for key in [k for k in one if k not in _WISH and re.split(r"[.\[]", str(k))[0] in {*params, "self"}]:
        args.setdefault(key, one.pop(key))
    for name, value in list(args.items()):
        if any(c.startswith(f"{name}.") for c in calls):
            if isinstance(value, str):
                del args[name]
            elif isinstance(value, dict):
                returns.update({f"{name}.{k}": v for k, v in value.items() if f"{name}.{k}" in calls})
                args[name] = {k: v for k, v in value.items() if f"{name}.{k}" not in calls}
                if not args[name]:
                    del args[name]
    return {**one, "args": args, "returns": {**returns, **(one["returns"] if isinstance(one.get("returns"), dict) else {})}}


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


async def perform(bench: Bench, rows: list[dict]) -> dict:
    """把几组输入拿到原代码和全部改动版上真实执行。返回可以并入场景的记录。"""
    if len(rows) > LAB_LIMIT or len(json.dumps(rows, ensure_ascii=False, default=str)) > LAB_SIZE * LAB_LIMIT:
        raise BadProperty("lab_big")
    known = {v["id"] for v in bench.variants}
    variants = build_variants(bench.piece(), bench.lang)
    task = {"source": bench.text, "entry": bench.entry, "hints": bench.hints, "handled": bench.handled, "keep_all": True, "lang": bench.lang, "values": True,
            "scenarios": rows, "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in variants]
            + [{"id": v["id"], "source": v["text"]} for v in bench.variants if v["id"] not in {x.id for x in variants}]}
    result = await run_isolated(task)
    expect_ok(result)
    kept, why = [], ""
    for row in _tidy(result):
        real = result["outcomes"][row["base"]]
        clumsy = next((o["v"] for o in (*real.get("earlier", ()), real) if o["o"] == "raise" and o["v"] in {"TypeError", "AttributeError"} and o["v"] not in bench.text), "")  # 多半是输入的类型给错了
        if real["o"] == "unsupported" or "unsupported" in real or clumsy:
            why = f"代码直接抛出了{clumsy}，看看参数的类型对不对" if clumsy else "这组输入走不通"
        else:
            kept.append({**row, "mine": True})
    fresh = [{"id": v.id, "family": v.family, "line": v.line, "belief": v.belief, "fact": v.fact, "text": v.text} for v in variants
             if v.id not in known and any(v.id in s["cells"] for s in kept)]
    return {"scenarios": kept, "outcomes": compact(kept, result["outcomes"]), "variants": fresh, "why": why}


def extend(bench: Bench, found: dict) -> Bench:
    """并入新做的实验，原有场景的编号不变。各次实验都对着最初的版本做，同一个改动版只收一次。"""
    base, known = len(bench.outcomes), {v["id"] for v in bench.variants}
    rows = [{**s, "base": s["base"] + base, "cells": {k: c + base for k, c in s["cells"].items()}} for s in found["scenarios"]]
    return replace(bench, scenarios=[*bench.scenarios, *rows], outcomes=[*bench.outcomes, *found["outcomes"]], variants=[*bench.variants, *(v for v in found["variants"] if v["id"] not in known)])


def propose(bench: Bench) -> list[dict]:
    """关于这个函数的真话和像真话的假话。假话都是某种误解的人会说的，并附带推翻它的情形。"""
    bench = replace(bench, scenarios=[r for r in bench.scenarios if "@before" not in r["knobs"]])  # 考人的话只说单独一次调用
    names, out = bench.names()["calls"], {}
    # 改坏代码时冒出来的UnboundLocalError之类，没有人会当成这个函数的行为来说
    sensible = {""} | {o["v"] for o in (bench.outcomes[r["base"]] for r in bench.scenarios) if o["o"] == "raise"}
    sensible |= {s["raise"].rsplit(".", 1)[-1] for r in bench.scenarios for k, s in r["knobs"].items() if k.startswith("!") and "raise" in s}
    for when, lead, implied in situations(bench):
        premise, repeated = compile_rule(when, "when"), "repeated" in when
        rows = [i for i, r in enumerate(bench.scenarios) if ("@repeat" in r["knobs"]) == repeated and _quiet(premise, bench.outcomes[r["base"]], r)]
        if len(rows) < 2:
            continue
        real = invariants([bench.outcomes[bench.scenarios[i]["base"]] for i in rows], names, bench.lang, repeated)
        moot = {f"count({implied!r}) >= 1", f"count({implied!r}) == 0"}  # 情形本身已经说明调用过它
        beliefs: dict[str, list[dict]] = {}
        for v in bench.variants:
            mine = [(bench.outcomes[r["cells"].get(v["id"], r["base"])], r) for r in (bench.scenarios[i] for i in rows)]
            if not all(_quiet(premise, outcome, r) for outcome, r in mine):
                continue  # 在那一版里连前提都没发生，算不上这种误解
            held = invariants([outcome for outcome, _ in mine], names, bench.lang, repeated)
            strange = {f"raised == {o['v']!r}" for o, _ in mine if o["o"] == "raise" and o["v"] not in sensible}
            for expect, text in held.items():
                if expect not in real and expect not in moot | strange:
                    beliefs.setdefault(expect, [text]).append(v)
        for expect, text in real.items():
            if expect in moot:
                continue
            out[when, expect] = {"text": words(bench.lang)["claim"].format(c=lead, e=text), "when": when, "expect": expect, "truth": True}
        for expect, (text, *holders) in beliefs.items():
            out[when, expect] = {"text": words(bench.lang)["claim"].format(c=lead, e=text), "when": when, "expect": expect, "truth": False,
                                 "variant": holders[0]["id"], "family": holders[0]["family"], "line": holders[0]["line"], "belief": holders[0]["belief"]}
    kept = []
    for row in out.values():
        result = check(bench, row["when"], row["expect"])
        if row["truth"] and result["status"] == "supported" and result["killed"]:
            kept.append({**row, "line": result["killed"][0]["line"], "family": result["killed"][0]["family"], "swaps": len(result["killed"])})
        elif not row["truth"] and result["status"] == "refuted" and result["broken"] * 2 >= result["matched"]:
            kept.append({**row, "example": result["examples"][0]})  # 只在个别角落里不成立的不算明显的假话
    return kept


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
