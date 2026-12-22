"""核验一句技术主张。

主张先写成性质：when说明在什么情形下，expect说明应当看到什么。引擎在探查到的全部场景里找反例，
再到各种改动过的版本上重跑。改动分三类：违反性质的、行为变了但性质仍成立的、与性质无关的。
至少有一种改动会让性质失败，它才算真正看着这件事。恒真的检查和前提从未满足的检查都不算证据。
前两类各带一个见证场景，可以交给另一位独立标注，防止检查写偏。
"""

import ast
import json
from dataclasses import asdict, dataclass, field
from hashlib import sha256

from mindiff.analysis import cut, failures_for, hints_for
from mindiff.assertions import invariants, situations
from mindiff.deck import expect_ok, run_isolated
from mindiff.messages import Explained, explain
from mindiff.render import condition, describe, outcome_view, pretty, remark, sentence, words
from mindiff.rules import apply_rules
from mindiff.variants import build_variants


class BadProperty(Explained):
    """性质写法有误。信息会反馈给写检查的一方，用于改写。"""


REPEATS = ("重复提交", "重复请求", "重复调用", "重复下单", "重复执行", "调用两次", "提交两次", "多次调用", "多次提交", "幂等", "第二次调用", "called twice", "duplicate request", "idempoten")

GUIDE = """性质由两个Python表达式组成，只能使用下面的名字：
raised            抛出的异常类名，没有抛出时为 ""
returned          返回值的文本写法，例如 "None"、"'A'"、"client.post()"
outcome           "return" "raise" "yield" "loop"（停不下来） "hang"（一直等）
normal            本情形里没有任何调用失败或没有响应
count("a.b")      对外调用 a.b 的总次数，重复调用时两轮合计
calls             按先后排列的对外调用名列表
before("a","b")   a 的第一次调用早于 b 的第一次调用，且两者都发生
waits             每次等待的秒数列表
changed("x")      传入的 x 是否被函数改动
given("x")        本情形里 x 的取值。数字、文本、True/False、None，或 "present" "absent"，列表给出元素个数，没有用到时为 "unused"，
                  几次调用给出的结果不一样时为 "mixed"
fails("a.b")      a.b 被调用到并且失败了，返回异常名。没调用到或没失败时为 ""
recovers("a.b")   a.b 只有第一次失败，之后恢复正常
hangs("a.b")      a.b 被调用到并且一直没有响应
repeated          本情形是否用同样的参数把整个函数调用了两次。不写它时只检查单次调用
second.raised 等  第二次调用的结果，只在 repeated 为真时可用"""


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

    def dump(self) -> dict:
        return asdict(self)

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
        """性质里可以引用的外部调用，和每个输入在各种情形里出现过的取值。"""
        calls, knobs = [], {}
        for outcome in self.outcomes:
            for kind, path, _ in outcome["e"]:
                if kind == "call" and pretty(path) not in calls:
                    calls.append(pretty(path))
        for row in self.scenarios:
            for path, spec in {**row["assumed"], **row["knobs"]}.items():
                if not path.startswith(("!", "@")):
                    seen = knobs.setdefault(pretty(path).removesuffix("()"), [])
                    if _given(spec) not in seen and len(seen) < 6:
                        seen.append(_given(spec))
        return {"calls": calls[:20], "inputs": dict(list(knobs.items())[:30])}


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
    return Bench(entry, piece.function_text, piece.origin_line, result["scenarios"], result["outcomes"], rows, lang, result["skipped"], piece.text,
                 piece.first_line, piece.last_line, task["hints"], task["handled"], sha256(source.encode()).hexdigest())


def _given(spec: dict):
    if "v" in spec:
        return spec["v"]
    if "n" in spec:
        return spec["n"]
    return "present" if "o" in spec or "d" in spec else "absent"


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
        self.normal = not any(p.startswith("!") for p in row["knobs"])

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

    def given(self, name):
        name, seen = name.removesuffix("()"), []
        for path, spec in {**self.row["assumed"], **self.row["knobs"]}.items():
            if not path.startswith(("!", "@")) and pretty(path).removesuffix("()") == name and path not in self.row.get("idle", ()) and _given(spec) not in seen:
                seen.append(_given(spec))
        return "unused" if not seen else seen[0] if len(seen) == 1 else "mixed"

    def _fault(self, name):
        """场景里安排的故障只有真的走到那次调用才算发生。"""
        for path, spec in self.row["knobs"].items():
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


def _number(text):
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return text


_FIELDS = {"raised", "returned", "calls", "waits", "repeated", "second", "outcome", "normal"}
_METHODS = {"count", "before", "changed", "given", "fails", "recovers", "hangs"}


def _same(a, b) -> bool:
    """和True、False比较时看真假，给不出具体值的取值按有没有来算。"""
    if isinstance(a, bool) != isinstance(b, bool) and not (type(a) in (int, float) or type(b) in (int, float)):
        return (a not in _FALSY) == (b not in _FALSY)
    return a == b


def _figure(x):
    return x if isinstance(x, (int, float)) else _number(x) if isinstance(x, str) and x.lstrip("-").replace(".", "", 1).isdigit() else None


_PLAIN = {"len": len, "sum": sum, "max": max, "min": min, "abs": abs, "str": str, "int": _figure, "float": _figure}
_FALSY = (None, False, "", "absent", "unused")
_COMPARE = {
    ast.Eq: _same, ast.NotEq: lambda a, b: not _same(a, b), ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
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
        if isinstance(node, ast.Name) and node.id not in _FIELDS | _METHODS | _PLAIN.keys():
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
        if not all(isinstance(x, (int, float)) for x in (a, b)):
            return None  # 有一边没有具体数值，比较结果一律为假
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
        if isinstance(node.func, ast.Name) and node.func.id in _PLAIN:
            return _PLAIN[node.func.id](*args)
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


def _mentioned(*trees: ast.expr) -> tuple[set, set]:
    """用到了哪些名字，以及given里问了哪些输入。"""
    nodes = [n for t in trees for n in ast.walk(t)]
    asked = {n.args[0].value for n in nodes if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "given"
             and n.args and isinstance(n.args[0], ast.Constant)}
    return {n.id for n in nodes if isinstance(n, ast.Name)}, asked


def _known(bench: Bench, *trees: ast.expr) -> None:
    """名字写错时要指出来。否则不存在的调用次数永远是0，会凭空得出“不成立”。"""
    names = bench.names()
    params = {n.split("[")[0].split(".")[0] for n in names["inputs"]}
    for node in (n for t in trees for n in ast.walk(t) if isinstance(n, ast.Call)):
        kind = getattr(node.func, "id", getattr(node.func, "attr", ""))
        for arg in node.args if kind in _METHODS else ():
            if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
                raise BadProperty("prop_literal", name=kind)
            name = arg.value.removesuffix("()")
            if kind == "given":
                fits = name in names["inputs"] or name in names["calls"]
            elif kind == "changed":
                fits = name in params
            else:
                fits = any(c == name or c.endswith("." + name) for c in names["calls"])
            if not fits:
                options = names["inputs"] if kind == "given" else params if kind == "changed" else names["calls"]
                raise BadProperty("prop_unknown", name=arg.value, kind=kind, options="、".join(options))


def _quiet(rule, outcome, row) -> bool:
    try:
        return _holds(rule, outcome, row)
    except BadProperty:
        return False


def check(bench: Bench, when: str, expect: str, claim: str = "") -> dict:
    """在全部场景里核对性质，并用改坏的版本检验它是否真的在看这件事。"""
    premise, rule = compile_rule(when, "when"), compile_rule(expect, "expect")
    _known(bench, premise, rule)
    used, asked = _mentioned(premise, rule)
    single = not used & {"repeated", "second"}
    if single and any(w in claim.lower() for w in REPEATS) and any("@repeat" in r["knobs"] for r in bench.scenarios):
        return {"when": when, "expect": expect, "matched": 0, "total": 0, "broken": 0, "status": "unseen", "message": explain("unseen", bench.lang)}
    matched, broken, left_out = [], [], []
    for i, row in enumerate(bench.scenarios):
        if single and "@repeat" in row["knobs"]:
            continue
        outcome = bench.outcomes[row["base"]]
        if not _holds(premise, outcome, row):
            left_out.append(i)
            continue
        matched.append(i)
        if not _holds(rule, outcome, row):
            broken.append(i)
    result = {"when": when, "expect": expect, "matched": len(matched), "total": len(matched) + len(left_out), "broken": len(broken)}
    if not matched:
        known = bench.names()["inputs"]
        seen = "；".join(f"given({json.dumps(n, ensure_ascii=False)})只出现过{known.get(n.removesuffix('()'), ['unused'])}" for n in sorted(asked))
        return {**result, "status": "vacuous", "message": explain("vacuous", bench.lang) + seen}
    if broken:
        broken.sort(key=lambda i: bench.scenarios[i]["cost"])
        fine = min(set(matched) - set(broken), key=lambda i: bench.scenarios[i]["cost"], default=None)
        premises, kept = _premises(bench, matched, broken)
        killed = contrast(bench, rule, kept)[0] if premises else []
        return {**result, "status": "refuted", "examples": [example(bench, i) for i in broken[:3]], "premises": premises if killed else [],
                "kept": len(kept) if killed else 0, "killed": killed, "control": None if fine is None else example(bench, fine),
                "mends": _mends(bench, premise, rule, matched)}
    killed, survived = contrast(bench, rule, matched)
    if not killed and all(_quiet(rule, bench.outcomes[bench.scenarios[i]["base"]], bench.scenarios[i]) for i in left_out):
        return {**result, "status": "insensitive",
                "message": explain("insensitive", bench.lang, matched=len(matched), variants=len(bench.variants))}
    return {**result, "status": "supported", "killed": killed, "survived": survived, "variants": len(bench.variants), "outside": _outside(bench, premise, rule, left_out)}


def _mends(bench: Bench, premise: ast.expr, rule: ast.expr, matched: list[int]) -> list[dict]:
    """代码改成哪一版，这句话就对了。说错的人心里装的多半就是那一版。"""
    rows = [bench.scenarios[i] for i in matched]
    return [{k: v[k] for k in ("id", "family", "line", "belief", "fact")} for v in bench.variants
            if all(_quiet(premise, o, r) and _quiet(rule, o, r) for r in rows for o in [bench.outcomes[r["cells"].get(v["id"], r["base"])]])]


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
            found.append(example(bench, i))
    # 一直没有响应是另一回事，单独提醒，不拿来说这句话错了
    stuck = [e for e in found if e["view"]["kind"] == "hang"]
    return [e for e in found if e["view"]["kind"] != "hang"][:3] + stuck[:1]


def cases(result: dict) -> list[dict]:
    """挑出交给独立复核的几种实际表现。复核的人只看text，看不到检查怎么写，也看不到role。"""
    picked = []
    if result["status"] == "refuted":
        picked = [("counter", e) for e in result["examples"]] + [("fine", e) for e in [result["control"]] if e]
    elif result["status"] == "supported":
        near = [e for e in result["outside"] if e["view"]["kind"] != "hang"]
        lines, killed = set(), []
        for v in result["killed"]:
            if (v["family"], v["line"]) not in lines:
                lines.add((v["family"], v["line"]))
                killed.append(("caught", v["example"]))
        picked = killed[:3] + [("missed", v["example"]) for v in result["survived"][:2]] + [("outside", e) for e in near]
    rows, seen = [], set()
    for rank, (role, e) in enumerate(picked):
        text = "；".join(e["conditions"]) + " → " + e["text"] + "".join(f"（{n}一共被调用{k}次）" for n, k in e["tally"].items())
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
        return {"kind": "disputed", "why": "strict", "about": sorted((c for c in shown if c["role"] == "counter"), key=lambda c: c["rank"])}
    if result["status"] == "supported":
        if hidden := said("outside", "breaks"):
            return {"kind": "disputed", "why": "narrow", "about": hidden}
        if missed := said("missed", "breaks"):
            return {"kind": "disputed", "why": "loose", "about": missed}
        proof = said("caught", "breaks")
        if proof or not result["killed"]:
            return {"kind": "holds", "proof": proof, "unsaid": [c for c in shown if c["role"] == "outside"]}
        return {"kind": "disputed", "why": "beside", "about": [c for c in shown if c["role"] == "caught"]}
    return {"kind": "unusable", "message": result.get("message", "")}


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
    made = [pretty(p) for o in (outcome, outcome.get("again") or {"e": []}) for k, p, _ in o["e"] if k == "call"]
    return {"scenario": index, "tally": {n: made.count(n) for n in dict.fromkeys(made) if made.count(n) > 1}, "conditions": describe(row, bench.outcomes[row["base"]], bench.lang), "view": view, "text": sentence(view, bench.lang),
            "remark": remark(row, outcome, bench.lang), "knobs": row["knobs"]}


def _facts(row: dict, lang: str) -> dict[str, str]:
    """一个情形里可以当成例外说出来的条件，同一件事给出粗细两种说法。"""
    merged = {p: s for p, s in {**row["assumed"], **row["knobs"]}.items() if p != "@repeat" and p not in row.get("idle", ())}
    facts = {}
    for path, spec in merged.items():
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


def _premises(bench: Bench, matched: list[int], broken: list[int]) -> tuple[list[dict], list[int]]:
    """找出最少几个例外条件：排除它们之后主张就能成立。这就是这句话没说出口的前提。"""
    bad = {i: _facts(bench.scenarios[i], bench.lang) for i in broken}
    good = {i: _facts(bench.scenarios[i], bench.lang) for i in set(matched) - set(broken)}
    chosen, floor = [], max(2, len(matched) // 5)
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


def propose(bench: Bench) -> list[dict]:
    """关于这个函数的真话和像真话的假话。假话都是某种误解的人会说的，并附带推翻它的情形。"""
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
