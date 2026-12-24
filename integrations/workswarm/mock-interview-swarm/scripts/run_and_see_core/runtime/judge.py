"""把分析代码给出的结果变成站得住的结论。

原则：宁可说“说不准”，也不把对的说成错。
- 不成立：必须拿得出一个再跑一次仍然对不上的情形，而且不是因为我们塞了不合适的输入，也不是撞上了自己设的上限。
- 成立：除了分析代码安排的情形，再多试一批取值；有一个对不上就改成“说不准”，并把它摆出来。
- 简单函数另外绕开分析代码直接跑一遍，两边不一样就不下结论。
"""

import ast
import itertools
import json
import time
from dataclasses import replace

from mindiff import claims, deck, safe
from mindiff.render import arrange

CRASHES = {"TypeError", "AttributeError"}
ABOUT_ERRORS = {"raised", "message", "outcome", "fails", "recovers", "hangs", "normal", "logged"}
PLAIN_RULE = {"result", "raised", "outcome", "arg"}
WIDE, DIRECT, MORE = 120, 40, 8
NUMBERS = (0, 1, -1, 2, 3, 7, 10, 50, 1000, -1000)
TEXTS = ("", "a", "A", "Ab c", " a ", "1", "中文", "a" * 60)


def functions(source: str) -> dict[str, ast.AST]:
    """顶层函数和类里的方法，按出现的次序。"""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {}  # 分析代码会给出具体是哪一行
    found = {}
    for node in tree.body:
        owner = node.name + "." if isinstance(node, ast.ClassDef) else ""
        for item in node.body if owner else [node]:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found[owner + item.name] = item
    return found


def parameters(source: str, entry: str) -> dict[str, bool]:
    """参数名 → 是不是必填。"""
    node = functions(source)[entry]
    plain = [*node.args.posonlyargs, *node.args.args]
    needed = {a.arg: i < len(plain) - len(node.args.defaults) for i, a in enumerate(plain)}
    needed |= {a.arg: d is None for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)}
    return {name: must for name, must in needed.items() if not (name in {"self", "cls"} and "." in entry)}


def _defaults(bench: claims.Bench) -> dict:
    """写成普通数据的默认值。没传这个参数时，它就是这个数。"""
    node, out = functions(bench.text)[bench.entry], {}
    every = [*node.args.posonlyargs, *node.args.args]
    pairs = [*zip(every[len(every) - len(node.args.defaults):], node.args.defaults, strict=True), *zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)]
    for arg, default in pairs:
        try:
            out[arg.arg] = ast.literal_eval(default)
        except (ValueError, TypeError, SyntaxError):
            continue
    return {name: value for name, value in out.items() if _written_out(value)}


def _written_out(value) -> bool:
    """写得出来的普通数据，里面没有外部对象。"""
    if isinstance(value, dict):
        return not any(str(k).startswith("~") for k in value) and all(map(_written_out, value.values()))
    return all(map(_written_out, value)) if isinstance(value, list) else value is None or isinstance(value, (str, int, float))


def given(bench: claims.Bench, row: dict) -> dict | None:
    """这个情形里明着给的参数。有写不出来的、碰了外面东西的、连着调用几次的，都给None。"""
    node, outcome = functions(bench.text).get(bench.entry), bench.outcomes[row["base"]]
    if node is None or "." in bench.entry or isinstance(node, ast.AsyncFunctionDef) or node.args.posonlyargs or any(kind == "call" for kind, *_ in outcome["e"]):
        return None
    needed, out = parameters(bench.text, bench.entry), {}
    for name, spec in {**row["assumed"], **row["knobs"]}.items():
        if name not in needed or not isinstance(spec, dict) or "v" not in spec or not _written_out(spec["v"]):
            return None
        if not spec.get("default"):
            out[name] = spec["v"]
    return None if any(must and name not in out for name, must in needed.items()) else out


def spelled(bench: claims.Bench, args: dict) -> str:
    """能直接粘进Python的一行调用。"""
    return f"{bench.entry}({', '.join(f'{n}={args[n]!r}' for n in parameters(bench.text, bench.entry) if n in args)})"


def _kind(value) -> str:
    if isinstance(value, bool) or value is None:
        return type(value).__name__
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "list" + (f" of {_kind(value[0])}" if value else "")
    return type(value).__name__


def _fits(a: str, b: str) -> bool:
    return a == b or a.startswith("list") and b.startswith("list") and "list" in {a, b}  # 空列表和哪种列表都算一类


def _expects_none(bench: claims.Bench, name: str) -> bool:
    """标注、默认值或者代码里写明了这个参数可以是None。"""
    node = functions(bench.text)[bench.entry]
    every = [*node.args.posonlyargs, *node.args.args]
    args = {a.arg: a.annotation for a in (*every, *node.args.kwonlyargs)}
    defaults = dict(zip([a.arg for a in every][len(every) - len(node.args.defaults):], node.args.defaults, strict=True)) | {a.arg: d for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True) if d}
    if args.get(name) is not None and any(word in ast.unparse(args[name]) for word in ("None", "Optional")):
        return True
    if isinstance(defaults.get(name), ast.Constant) and defaults[name].value is None:
        return True
    return any(isinstance(n, ast.Compare) and ast.unparse(n.left) == name and any(isinstance(c, ast.Constant) and c.value is None for c in n.comparators) for n in ast.walk(node))


def _misplaced(bench: claims.Bench, row: dict, kinds: dict, about_errors: bool) -> str:
    """这个情形为什么不能拿来评判这句话。空的就是可以。"""
    outcome = bench.outcomes[row["base"]]
    if row.get("mine"):
        return "memory" if outcome["o"] == "raise" and outcome["v"] == "MemoryError" and "MemoryError" not in bench.text else "steps" if outcome["o"] == "loop" else ""
    if outcome["o"] == "loop":
        return "steps"
    raised = outcome["v"] if outcome["o"] == "raise" else ""
    if raised == "MemoryError" and "MemoryError" not in bench.text:
        return "memory"
    needed = parameters(bench.text, bench.entry)
    facts = {n: s for n, s in {**row["assumed"], **row["knobs"]}.items() if n in needed and isinstance(s, dict)}
    for name, kind in kinds.items():
        spec = facts.get(name)
        if spec and not spec.get("default") and not ("v" in spec and _fits(_kind(spec["v"]), kind)):
            return "types"
    if raised in CRASHES and raised not in bench.text and not about_errors:
        if _stuffed(bench, row):
            return "none"
    return ""


def _stuffed(bench: claims.Bench, row: dict) -> bool:
    """是不是我们硬塞了None，而代码没说过这个参数可以是None。"""
    needed = parameters(bench.text, bench.entry)
    return any(n in needed and isinstance(s, dict) and "v" in s and s["v"] is None and not s.get("default") and not _expects_none(bench, n) for n, s in {**row["assumed"], **row["knobs"]}.items())


def sift(bench: claims.Bench, examples: list[dict], about_errors: bool, premise=None, rule=None) -> tuple[claims.Bench, dict[str, int], bool]:
    """拿掉不能用来评判的情形，说清各拿掉几种。最后一项表示有没有哪种本来该看、却没能跑完。"""
    kinds = {}
    for wish in examples:
        args = wish.get("args") if isinstance(wish.get("args"), dict) else {}
        for name, value in args.items():
            if name in parameters(bench.text, bench.entry) and value is not None and _written_out(value):
                kinds[name] = _kind(value) if name not in kinds or kinds[name] == "list" else kinds[name]
    why = [_misplaced(bench, row, kinds, about_errors) for row in bench.scenarios]
    if premise is not None and rule is not None:
        why = [reason or ("none" if not row.get("mine") and _stuffed(bench, row) and not _computes(bench, row, premise, rule) else "") for row, reason in zip(bench.scenarios, why, strict=True)]
    dropped = {reason: why.count(reason) for reason in dict.fromkeys(why) if reason}
    unfinished = premise is not None and any(_applies(premise, bench.outcomes[row["base"]], row) for row, reason in zip(bench.scenarios, why, strict=True) if reason in {"memory", "steps"})
    return replace(bench, scenarios=[row for row, reason in zip(bench.scenarios, why, strict=True) if not reason]), dropped, unfinished


def _computes(bench: claims.Bench, row: dict, premise, rule) -> bool:
    """这句话对这个情形算不算得出来。"""
    outcome = bench.outcomes[row["base"]]
    try:
        if claims._truth(premise, outcome, row) is not False:
            claims._truth(rule, outcome, row)
    except (claims.BadProperty, *claims._ERRORS):
        return False
    return True


def _applies(premise, outcome: dict, row: dict) -> bool:
    try:
        return claims._truth(premise, outcome, row) is not False
    except (claims.BadProperty, *claims._ERRORS):
        return True


def _seen(bench: claims.Bench) -> dict[str, list]:
    """每个参数在跑过的情形里用过的取值。"""
    found: dict[str, list] = {name: [] for name in parameters(bench.text, bench.entry)}
    for row in bench.scenarios:
        for name, spec in {**row["assumed"], **row["knobs"]}.items():
            if name in found and isinstance(spec, dict) and "v" in spec and _written_out(spec["v"]):
                _note(found[name], spec["v"])
    return found


def _note(values: list, value) -> None:
    if not any(type(v) is type(value) and v == value for v in values):
        values.append(value)


def values(bench: claims.Bench, *trees, wide: bool = False) -> dict[str, list]:
    """每个参数值得试的取值：跑过的情形里出现过的，加上说法里写到的数和文字，以及它们的左邻右舍。wide再添一批常见取值。"""
    found = _seen(bench)
    said = [n.value for t in trees for n in ast.walk(t) if isinstance(n, ast.Constant)]
    numbers = [v for v in said if type(v) in (int, float) and abs(v) < 10**9]
    for kept in found.values():
        kinds = {type(v) for v in kept} - {type(None)}
        extra: list = []
        if bool in kinds:
            extra = [True, False]
        elif kinds & {int, float}:
            extra = [w for v in numbers for w in (v, v - 1, v + 1, *((v - 0.01, v + 0.01) if float in kinds else ()))] + (list(NUMBERS) if wide else [])
            extra = extra if float in kinds else [int(v) for v in extra if v == int(v)]
        elif str in kinds:
            extra = [w for v in said if isinstance(v, str) for w in (v, v.upper(), v.lower(), f" {v}", f"{v}x", "")] + ["a" * n for v in numbers if 0 < v <= 200 for n in (int(v) - 1, int(v), int(v) + 1)]
            extra += list(TEXTS) if wide else []
        elif list in kinds:
            unit = next((v[0] for v in kept if isinstance(v, list) and v), None)
            if type(unit) in (int, float) or unit is None:
                extra = [list(range(1, n + 1)) for v in numbers if 0 < v <= 50 for n in (int(v) - 1, int(v), int(v) + 1)]
            if wide and type(unit) in (int, float):
                extra += [[5], [2, 2], [3, 1, 2], [-1, 0, 4], list(range(12))]
            elif wide and isinstance(unit, str):
                extra += [["b"], ["b", "b"], ["c", "a", "B"], ["", " "], [f"n{i}" for i in range(12)]]
        for value in extra:
            _note(kept, value)
    return found


def _pools(bench: claims.Bench, trees: list) -> tuple[dict[str, list], bool]:
    """多试一批时每个参数用哪些取值，以及其中有没有类型是猜的。

    分析时没看清装的是什么的列表，换成数和文字各试几份。必填的参数猜不出来就都不试，选填的（比如要传一个函数）用默认值。
    """
    if "." in bench.entry or isinstance(functions(bench.text)[bench.entry], ast.AsyncFunctionDef):
        return {}, False
    known, out, guessed = values(bench, *trees, wide=True), {}, False
    for name, must in parameters(bench.text, bench.entry).items():
        specs = [s for row in bench.scenarios for s in ({**row["assumed"], **row["knobs"]}.get(name),) if isinstance(s, dict)]
        if any(v is not None for v in known[name]):
            out[name] = known[name]
        elif any("n" in s for s in specs):
            out[name], guessed = [list(range(12, 0, -1)), [3, 1, 2], [5], [2, 2], [-1, 0, 4], [], ["c", "a", "b", "d", "a"], ["b"]], True
        elif must:
            return {}, False
    return out, guessed


def _mix(pools: dict[str, list], base: dict, most: int) -> list[dict]:
    """先一次只动一个参数，再几个一起动。"""
    out = [{**base, name: v} for name, pool in pools.items() for v in pool]
    total = 1
    for pool in pools.values():
        total *= max(1, len(pool))
    step = max(1, total // max(1, most)) | 1
    out += [{**base, **dict(zip(pools, row, strict=True))} for row in itertools.islice(itertools.product(*pools.values()), 0, None, step)] if total <= 200_000 else []
    kept, told = [], set()
    for row in out:
        if (key := json.dumps(row, sort_keys=True)) not in told:
            told.add(key)
            kept.append(row)
    if len(kept) <= most:
        return kept
    return [kept[i * len(kept) // most] for i in range(most)]


async def closer(bench: claims.Bench, trees: list) -> claims.Bench:
    """这句话里写到的数和文字，代码里未必有。照着它们再安排几种情形，和别的情形一视同仁。"""
    base = next((args for row in bench.scenarios if (args := given(bench, row)) is not None), None)
    known = [args for row in bench.scenarios if (args := given(bench, row)) is not None]
    named = {n.args[0].value for t in trees for n in ast.walk(t) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "arg" and n.args and isinstance(n.args[0], ast.Constant)}
    if base is None:
        return bench
    old, new = _seen(bench), values(bench, *trees)
    pools = {n: [v for v in new[n] if v not in old[n]] or old[n][:2] for n in new if n in named and new[n]}
    if not any(v not in old[n] for n, pool in pools.items() for v in pool):
        return bench
    rows = [r for r in _mix(pools, base, MORE + len(known)) if r not in known][:MORE]
    for at in range(0, len(rows), claims.LAB_LIMIT):
        found = await claims.perform(bench, [claims.plan(bench, {"args": args}) for args in rows[at:at + claims.LAB_LIMIT]])
        found["scenarios"] = [{k: v for k, v in s.items() if k != "mine"} for s in found["scenarios"]]
        bench = replace(claims.extend(bench, found), scenarios=[*bench.scenarios, *claims.extend(bench, found).scenarios[len(bench.scenarios):]])
    return bench


async def rerun(bench: claims.Bench, row: dict) -> claims.Bench | None:
    """把用了默认值的参数也写明，单独再跑一次。跑不起来给None。"""
    facts = {k: {n: x for n, x in s.items() if n != "default"} if isinstance(s, dict) else s for k, s in {**row["assumed"], **row["knobs"]}.items()}
    task = {"source": bench.text, "entry": bench.entry, "hints": bench.hints, "handled": bench.handled, "lang": bench.lang, "values": True, "scenarios": [facts], "variants": []}
    result = await deck.run_isolated(task)
    if not result.get("ok") or not result["scenarios"]:
        return None
    fresh = {**arrange(result["scenarios"][0], result["outcomes"]), **({"mine": row["mine"]} if row.get("mine") else {})}
    outcome = result["outcomes"][fresh["base"]]
    return None if outcome["o"] == "unsupported" or "unsupported" in outcome else replace(bench, scenarios=[fresh], outcomes=result["outcomes"])


def _coded(value):
    """换成分析代码记返回值的写法。"""
    if isinstance(value, dict):
        return {"~d": [[k, _coded(v)] for k, v in value.items()]}
    return [_coded(v) for v in value] if isinstance(value, list) else value


def _read(got: dict):
    """直接跑出来的结果还原成值。还原不了给ANY。"""
    try:
        return ast.literal_eval(got["v"])
    except (ValueError, SyntaxError, RecursionError, MemoryError):
        return safe.ANY


def _simple(value) -> bool:
    if type(value) is dict:
        return all(map(_simple, value)) and all(map(_simple, value.values()))
    return all(map(_simple, value)) if type(value) in (list, tuple, set) else value is None or type(value) in (str, int, float, bool)


async def directly(bench: claims.Bench, calls: list[dict], launch) -> list[dict]:
    """绕开分析代码直接跑。认不准的代码不跑，给空列表。"""
    if not calls:
        return []
    return await launch({"source": bench.text, "entry": bench.entry, "calls": json.dumps(calls)}) or []


def audit(bench: claims.Bench, rows: list[dict], calls: list[dict], results: list[dict]) -> str:
    """两边对账，返回第一处不一样的调用。都一样或没法比给空。"""
    for row, args, got in zip(rows, calls, results, strict=True):
        outcome = bench.outcomes[row["base"]]
        if got["o"] == "long" or outcome["o"] not in {"return", "raise"}:
            continue
        if got["o"] != outcome["o"] or got["o"] == "raise" and got["v"] != outcome["v"]:
            return spelled(bench, args)
        if got["o"] == "return":
            mine, theirs = _read(got), claims._View(outcome, row).result
            if _simple(mine) and _simple(theirs) and not (safe.same(mine, theirs) or mine == theirs):
                return spelled(bench, args)
    return ""


def _wide(bench: claims.Bench, rules: tuple, calls: list[dict], results: list[dict]) -> tuple[int, list, list]:
    """多试的这批取值里，前提成立的有几个，对不上的是哪些，抛了异常的是哪些。"""
    premise, rule = rules
    hit, odd, crashed, defaults = 0, [], [], _defaults(bench)
    for args, got in zip(calls, results, strict=True):
        if got["o"] == "long" or got["o"] == "return" and not _simple(_read(got)):
            continue
        outcome = {"o": got["o"], "v": got["v"], "e": [], **({"r": _coded(_read(got))} if got["o"] == "return" else {})}
        row = {"setup": [{"k": "arg", "p": n, "v": v} for n, v in {**defaults, **args}.items()], "assumed": {}, "knobs": {}}
        try:
            if claims._truth(premise, outcome, row) is not True:
                continue
        except (claims.BadProperty, *claims._ERRORS):
            continue
        if got["o"] == "raise" and not (premise.used | rule.used) & ABOUT_ERRORS:
            crashed.append((args, got["v"]))
            continue
        try:
            held = claims._truth(rule, outcome, row)
        except (claims.BadProperty, *claims._ERRORS):
            continue  # 这句话本身对这种取值算不出来，不能怪代码
        hit += 1
        if held is False:
            odd.append((args, got["o"], got["v"]))
    return hit, odd, crashed


def _signed(bench: claims.Bench, trees: list) -> bool:
    """代码或者这句话有没有说到正负。说到了，负数就是该看的输入。"""
    for tree in (functions(bench.text)[bench.entry], *trees):
        for n in ast.walk(tree):
            if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub) and isinstance(n.operand, ast.Constant) and not _index(tree, n):
                return True
            if isinstance(n, ast.Compare) and any(isinstance(c, ast.Constant) and type(c.value) in (int, float) and c.value <= 0 for c in (n.left, *n.comparators)):
                return True
    return False


def _index(tree, node) -> bool:
    return any(isinstance(n, (ast.Subscript, ast.Slice)) and any(node is x for x in ast.walk(n)) for n in ast.walk(tree))


def _negative(bench: claims.Bench, row: dict) -> bool:
    if row.get("mine"):
        return False
    needed = parameters(bench.text, bench.entry)
    return any(n in needed and isinstance(s, dict) and type(s.get("v")) in (int, float) and s["v"] < 0 and not s.get("default") for n, s in {**row["assumed"], **row["knobs"]}.items())


def _beside(bench: claims.Bench, premise, rule) -> tuple[str, list[int]]:
    """对不上的那几种，是不是这句话根本没说到的事：抛了异常，或者外部调用出了故障。是的话不判“不成立”，摆出来由人判断。"""
    if (premise.used | rule.used) & ABOUT_ERRORS or "mine" in premise.used:
        return "", []
    about, bad, fine, faults, clumsy = claims._about(premise.used | rule.used), [], 0, 0, 0
    for i, row in enumerate(bench.scenarios):
        outcome = bench.outcomes[row["base"]]
        try:
            if not about(row) or claims._truth(premise, outcome, row) is False:
                continue
        except (claims.BadProperty, *claims._ERRORS):
            continue
        if claims._quiet(rule, outcome, row):
            fine += 1
            continue
        called = any(kind == "call" for kind, *_ in outcome["e"])
        if claims._troubled(row):
            faults += 1
        elif outcome["o"] != "raise" or called:
            return "", []
        else:
            clumsy += outcome["v"] in CRASHES and outcome["v"] not in bench.text
        bad.append(i)
    if bad and fine:
        return "faults" if faults else "crashes", bad
    return ("bad_types", []) if bad and clumsy == len(bad) else ("", [])


async def judge(bench: claims.Bench, when: str, expect: str, examples: list[dict], launch) -> dict:
    """返回verdict、why（用哪句话说明）和说明里要填的内容。"""
    params, _, fields = claims._written(bench.text, bench.entry)
    premise, rule = claims.compile_rule(when, "when", params, fields), claims.compile_rule(expect, "expect", params, fields)
    used = premise.used | rule.used
    if "mine" not in used:
        bench = await closer(bench, [premise, rule])
    ran = len(bench.scenarios)
    bench, dropped, unfinished = sift(bench, examples, bool(used & ABOUT_ERRORS), premise, rule)
    out = {"bench": bench, "ran": ran, "dropped": dropped, "replayed": 0, "examples": [], "odd": [], "crashed": []}
    if not bench.scenarios:
        return {**out, "verdict": "unclear", "why": "nothing_left", "result": {"matched": 0, "broken": 0}}
    result = claims.check(bench, when, expect)
    out["result"] = result
    rows = [(row, args) for row in bench.scenarios if row["knobs"].keys().isdisjoint({"@repeat", "@before", "@together", "@call"}) and (args := given(bench, row)) is not None][:DIRECT]
    same = [args for _, args in rows]
    more, guessed = [], False
    if result["status"] == "supported" and used <= PLAIN_RULE:
        pools, guessed = _pools(bench, [premise, rule])
        if pools:
            more = [r for r in _mix(pools, {n: pool[0] for n, pool in pools.items()} | (same[0] if same and not guessed else {}), WIDE) if r not in same]
    results = await directly(bench, same + more, launch)
    if results:
        if differs := audit(bench, [row for row, _ in rows], same, results[: len(same)]):
            return {**out, "verdict": "unclear", "why": "differs", "call": differs}
        out["replayed"] = len(same)
    if result["status"] == "refuted":
        why, bad = _beside(bench, premise, rule)
        if why:
            bad.sort(key=lambda i: claims._ease(bench, i))
            return {**out, "verdict": "unclear", "why": why, "examples": [claims.example(bench, i) for i in bad[:3]]}
        if not _signed(bench, [premise, rule]):
            usual = replace(bench, scenarios=[row for row in bench.scenarios if not _negative(bench, row)])
            if len(usual.scenarios) < len(bench.scenarios) and claims.check(usual, when, expect)["matched"] and claims.check(usual, when, expect)["status"] != "refuted":
                return {**out, "verdict": "unclear", "why": "negative", "examples": result["examples"]}
        kept = []
        for item in result["examples"]:
            again = await rerun(bench, bench.scenarios[item["scenario"]])
            if again is not None and claims.check(again, when, expect)["status"] == "refuted":
                kept.append(item)
        return {**out, "verdict": "fails" if kept else "unclear", "why": "broken" if kept else "shaky", "examples": kept}
    if result["status"] != "supported":
        return {**out, "verdict": "unclear", "why": "message"}
    if results:
        hit, odd, crashed = _wide(bench, (premise, rule), more, results[len(same):])
        out |= {"wide": hit, "odd": odd[:3], "crashed": crashed[:2] if not guessed else []}  # 类型是猜的时候，抛异常多半是猜错了
        if odd:
            return {**out, "verdict": "unclear", "why": "odd"}
    if not result["killed"] and not out.get("wide") and not out["replayed"]:
        return {**out, "verdict": "unclear", "why": "thin"}  # 没有哪种改动会让它露馅，也没有别的跑法作证
    if unfinished:
        return {**out, "verdict": "unclear", "why": "unfinished"}
    return {**out, "verdict": "holds", "why": "held"}


def only_default(bench: claims.Bench) -> list[str]:
    """始终只用了默认值的参数。结论没有覆盖它的别的取值。"""
    out = []
    for name, must in parameters(bench.text, bench.entry).items():
        specs = [s for row in bench.scenarios for s in ({**row["assumed"], **row["knobs"]}.get(name),) if isinstance(s, dict)]
        if not must and specs and all(s.get("default") for s in specs):
            out.append(name)
    return out


def deadline(seconds: float) -> float:
    """外面快等不及了，就先把跑完的交回来。"""
    return time.time() + seconds - 3
