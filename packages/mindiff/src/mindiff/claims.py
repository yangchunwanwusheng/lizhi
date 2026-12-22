"""核验一句技术主张。

主张先写成性质：when说明在什么情形下，expect说明应当看到什么。引擎在探查到的全部场景里找反例，
再到各种改动过的版本上重跑。改动分三类：违反性质的、行为变了但性质仍成立的、与性质无关的。
至少有一种改动会让性质失败，它才算真正看着这件事。恒真的检查和前提从未满足的检查都不算证据。
前两类各带一个见证场景，可以交给另一位独立标注，防止检查写偏。
"""

import ast
import json
from dataclasses import dataclass, field

from mindiff.analysis import cut, failures_for, hints_for
from mindiff.deck import expect_ok, run_isolated
from mindiff.messages import Explained, explain
from mindiff.render import condition, describe, outcome_view, pretty, sentence
from mindiff.rules import apply_rules
from mindiff.variants import build_variants


class BadProperty(Explained):
    """性质写法有误。信息会反馈给写检查的一方，用于改写。"""


GUIDE = """性质由两个Python表达式组成，只能使用下面的名字：
raised            抛出的异常类名，没有抛出时为 ""
returned          返回值的文本写法，例如 "None"、"'A'"、"client.post()"
outcome           "return" "raise" "yield" "loop"（停不下来） "hang"（一直等）
count("a.b")      对外调用 a.b 的总次数，重复调用时两轮合计
calls             按先后排列的对外调用名列表
before("a","b")   a 的第一次调用早于 b 的第一次调用，且两者都发生
waits             每次等待的秒数列表
changed("x")      传入的 x 是否被函数改动
repeated          本情形是否用同样参数调用了两次
second.raised 等  第二次调用的结果，只在 repeated 为真时可用
given("x")        本情形里 x 的取值。数字、文本、True/False、None，或 "present" "absent"，列表给出元素个数
fails("a.b")      本情形是否让 a.b 失败，返回异常名或 ""
hangs("a.b")      本情形是否让 a.b 一直没有响应"""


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

    def facts(self, limit: int = 12) -> list[str]:
        """挑几种代表性行为，帮助写检查的一方了解有哪些名字可用。"""
        out, seen = [], set()
        for row in self.scenarios:
            if row["base"] in seen:
                continue
            seen.add(row["base"])
            outcome = self.outcomes[row["base"]]
            out.append("；".join(describe(row, outcome, self.lang, 4)) + " → " + sentence(outcome_view(outcome, self.lang), self.lang))
            if len(out) >= limit:
                break
        return out

    def names(self) -> dict:
        """性质里可以引用的外部调用和输入。"""
        calls, knobs = [], []
        for outcome in self.outcomes:
            for kind, path, _ in outcome["e"]:
                if kind == "call" and pretty(path) not in calls:
                    calls.append(pretty(path))
        for row in self.scenarios:
            for path in [*row["knobs"], *row["assumed"]]:
                name = pretty(path)
                if not path.startswith(("!", "@")) and name not in knobs:
                    knobs.append(name)
        return {"calls": calls[:20], "inputs": knobs[:30]}


async def build_bench(source: str, entry: str, lang: str = "zh", rules=()) -> Bench:
    piece = cut(source, entry)
    variants = [*build_variants(piece, lang), *apply_rules(rules, piece, lang)]
    task = {
        "source": piece.text, "entry": entry, "hints": hints_for(piece), "handled": failures_for(piece), "keep_all": True, "lang": lang,
        "variants": [{"id": v.id, "source": v.text, "memo": v.memo} for v in variants],
    }
    result = await run_isolated(task)
    expect_ok(result)
    rows = [
        {"id": v.id, "family": v.family, "line": v.line, "belief": v.belief, "fact": v.fact, "text": v.text} for v in variants
        if any(v.id in s["cells"] for s in result["scenarios"])
    ]
    return Bench(entry, piece.function_text, piece.origin_line, result["scenarios"], result["outcomes"], rows, lang, result["skipped"])


class _View:
    """表达式能看到的一次观察。"""

    def __init__(self, outcome: dict, row: dict, *, whole: bool = True):
        self.outcome, self.row, self.whole = outcome, row, whole
        again = outcome.get("again")
        events = [*outcome["e"], *(again["e"] if whole and again else [])]
        self.calls = [pretty(p) for k, p, _ in events if k == "call"]
        self.waits = [_number(d) for k, _, d in events if k == "sleep"]
        self.raised = outcome["v"] if outcome["o"] == "raise" else ""
        self.returned = pretty(outcome["v"]) if outcome["o"] in {"return", "yield"} else ""
        self.repeated = again is not None or not whole

    @property
    def second(self):
        again = self.outcome.get("again")
        if again is None:
            raise BadProperty("prop_second")
        return _View(again, self.row, whole=False)

    def count(self, name):
        return sum(c == name or c.endswith("." + name) for c in self.calls)

    def before(self, a, b):
        first = [next((i for i, c in enumerate(self.calls) if c == n or c.endswith("." + n)), None) for n in (a, b)]
        return None not in first and first[0] < first[1]

    def changed(self, name):
        return name in (self.outcome.get("changed") or {})

    def _spec(self, name):
        for source in (self.row["knobs"], self.row["assumed"]):
            for path, spec in source.items():
                if not path.startswith(("!", "@")) and "#" not in path and pretty(path) == name:
                    return spec
        return None

    def given(self, name):
        spec = self._spec(name) or self._spec(name + "()")
        if spec is None:
            return None
        if "v" in spec:
            return spec["v"]
        if "n" in spec:
            return spec["n"]
        return "present" if "o" in spec or "d" in spec else "absent"

    def fails(self, name):
        for path, spec in self.row["knobs"].items():
            if path.startswith("!") and "raise" in spec and (pretty(path[1:]) == name or pretty(path[1:]).endswith("." + name)):
                return spec["raise"].rsplit(".", 1)[-1]
        return ""

    def hangs(self, name):
        return any(p.startswith("!") and "hang" in s and (pretty(p[1:]) == name or pretty(p[1:]).endswith("." + name)) for p, s in self.row["knobs"].items())


def _number(text):
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return text


_FIELDS = {"raised", "returned", "calls", "waits", "repeated", "second", "outcome"}
_METHODS = {"count", "before", "changed", "given", "fails", "hangs"}
_COMPARE = {
    ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
    ast.Is: lambda a, b: a is b, ast.IsNot: lambda a, b: a is not b,
}


def compile_rule(text: str, label: str) -> ast.expr:
    text = (text or "").strip()
    if not text:
        raise BadProperty("prop_empty", label=label)
    if len(text) > 600:
        raise BadProperty("prop_long", label=label)
    try:
        tree = ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError, RecursionError) as error:
        raise BadProperty("prop_syntax", label=label, text=text[:80]) from error
    allowed = (ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.Compare, ast.Call, ast.Name, ast.Load, ast.Constant, ast.Attribute,
               ast.List, ast.Tuple, ast.Set, ast.Subscript, ast.Slice, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.IfExp, *_COMPARE)
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise BadProperty("prop_node", label=label, name=type(node).__name__)
        if isinstance(node, ast.Name) and node.id not in _FIELDS | _METHODS | {"len", "sum", "max", "min"}:
            raise BadProperty("prop_name", label=label, name=node.id)
    return tree


def evaluate(node: ast.expr, view: _View):
    def read(part):
        return evaluate(part, view)

    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == "outcome":
            return view.outcome["o"]
        return getattr(view, node.id)
    if isinstance(node, ast.Attribute):
        target = read(node.value)
        if not isinstance(target, _View) or node.attr not in _FIELDS | _METHODS:
            raise BadProperty("prop_read", name=node.attr)
        return target.outcome["o"] if node.attr == "outcome" else getattr(target, node.attr)
    if isinstance(node, ast.BoolOp):
        result = None
        for part in node.values:
            result = read(part)
            if bool(result) == isinstance(node.op, ast.Or):
                return result
        return result
    if isinstance(node, ast.UnaryOp):
        return (not read(node.operand)) if isinstance(node.op, ast.Not) else -read(node.operand)
    if isinstance(node, ast.IfExp):
        return read(node.body if read(node.test) else node.orelse)
    if isinstance(node, ast.Compare):
        left = read(node.left)
        for op, part in zip(node.ops, node.comparators, strict=True):
            right = read(part)
            if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) and (left is None or right is None or isinstance(left, str) != isinstance(right, str)):
                return False
            if not _COMPARE[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BinOp):
        a, b = read(node.left), read(node.right)
        return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(node.op, ast.Sub) else a * b
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [read(e) for e in node.elts]
    if isinstance(node, ast.Subscript):
        box = read(node.value)
        if isinstance(node.slice, ast.Slice):
            a, b = (read(p) if p is not None else None for p in (node.slice.lower, node.slice.upper))
            return box[a:b]
        index = read(node.slice)
        return box[index] if isinstance(index, int) and -len(box) <= index < len(box) else None
    if isinstance(node, ast.Call):
        args = [read(a) for a in node.args]
        if isinstance(node.func, ast.Name) and node.func.id in {"len", "sum", "max", "min"}:
            return {"len": len, "sum": sum, "max": max, "min": min}[node.func.id](*args)
        function = read(node.func)
        if callable(function):
            return function(*args)
    raise BadProperty("prop_form")


def _holds(rule, outcome, row):
    try:
        return bool(evaluate(rule, _View(outcome, row)))
    except BadProperty:
        raise
    except (TypeError, ValueError, IndexError, KeyError, AttributeError) as error:
        raise BadProperty("prop_eval", detail=str(error)[:120]) from error


def check(bench: Bench, when: str, expect: str) -> dict:
    """在全部场景里核对性质，并用改坏的版本检验它是否真的在看这件事。"""
    premise, rule = compile_rule(when, "when"), compile_rule(expect, "expect")
    matched, broken = [], []
    for i, row in enumerate(bench.scenarios):
        outcome = bench.outcomes[row["base"]]
        if not _holds(premise, outcome, row):
            continue
        matched.append(i)
        if not _holds(rule, outcome, row):
            broken.append(i)
    result = {"when": when, "expect": expect, "matched": len(matched), "total": len(bench.scenarios), "broken": len(broken)}
    if not matched:
        return {**result, "status": "vacuous", "message": explain("vacuous", bench.lang)}
    if broken:
        broken.sort(key=lambda i: bench.scenarios[i]["cost"])
        return {**result, "status": "refuted", "examples": [example(bench, i) for i in broken[:3]], "premises": _premises(bench, matched, broken)}
    killed, survived = contrast(bench, rule, matched)
    if not killed:
        return {**result, "status": "insensitive",
                "message": explain("insensitive", bench.lang, matched=len(matched), variants=len(bench.variants))}
    return {**result, "status": "supported", "killed": killed, "survived": survived, "variants": len(bench.variants)}


def contrast(bench: Bench, rule: ast.expr, matched: list[int]) -> tuple[list[dict], list[dict]]:
    """在前提成立的情形里比较每一种改动。返回让性质失败的，以及行为变了而性质仍成立的。"""
    killed, survived = [], []
    order = sorted(matched, key=lambda i: bench.scenarios[i]["cost"])
    for v in bench.variants:
        witness, broke = None, None
        for i in order:
            row = bench.scenarios[i]
            cell = row["cells"].get(v["id"])
            if cell is None:
                continue
            if not _holds(rule, bench.outcomes[cell], row):
                broke = example(bench, i, cell)
                break
            witness = witness or example(bench, i, cell)
        plain = {k: v[k] for k in ("id", "family", "line", "belief", "fact")}
        if broke is not None:
            killed.append({**plain, "example": broke})
        elif witness is not None:
            survived.append({**plain, "example": witness})
    return killed, survived


def example(bench: Bench, index: int, cell: int | None = None) -> dict:
    row = bench.scenarios[index]
    outcome = bench.outcomes[row["base"] if cell is None else cell]
    view = outcome_view(outcome, bench.lang)
    return {"scenario": index, "conditions": describe(row, bench.outcomes[row["base"]], bench.lang), "view": view, "text": sentence(view, bench.lang),
            "knobs": row["knobs"]}


def _premises(bench: Bench, matched: list[int], broken: list[int]) -> list[dict]:
    """找出最少几个例外条件：排除它们之后主张就能成立。这就是这句话没说出口的前提。"""

    def facts(i):
        row = bench.scenarios[i]
        merged = {**row["assumed"], **row["knobs"]}
        return {json.dumps([p, {k: v for k, v in s.items() if k != "default"}], ensure_ascii=False, sort_keys=True): (p, s) for p, s in merged.items() if p != "@repeat"}

    bad = {i: facts(i) for i in broken}
    good = {i: facts(i) for i in set(matched) - set(broken)}
    chosen = []
    while bad and len(chosen) < 3:
        scores = {}
        for keys in bad.values():
            for key in keys:
                scores[key] = scores.get(key, 0) + 1
        ranked = sorted(scores, key=lambda k: (sum(k in g for g in good.values()) - scores[k], k))
        best = ranked[0]
        kept = {i: g for i, g in good.items() if best not in g}
        if len(kept) < 2 or scores[best] <= len(good) - len(kept):
            return []
        path, spec = next(b[best] for b in bad.values() if best in b)
        chosen.append({"path": pretty(path.lstrip("!")), "without": condition(path, spec, bench.lang), "covers": scores[best]})
        good, bad = kept, {i: b for i, b in bad.items() if best not in b}
    return [] if bad else chosen
