"""从真实执行里归纳关于一个函数的说法。

对每种常见情形，看一个版本在其中的全部表现有什么共同点。原代码的共同点是真话，某种误解版的共同点
如果在原代码上被推翻，就是抱着那种误解的人会说的假话。真假都由执行得到，每句假话都附带一个反例。
"""

from mindiff.render import code, condition, pretty, words


def situations(bench) -> list[tuple[str, str, str]]:
    """值得单独说的情形：返回 (when表达式, 人话, 已经默认发生的调用)。"""
    w, out, faults, reached, stubborn = words(bench.lang), [("normal", words(bench.lang)["usually"], "")], {}, [], {}
    for row in bench.scenarios:
        idle, made = row.get("idle", ()), _calls(bench.outcomes[row["base"]])
        special = {k: s for k, s in row["knobs"].items() if k != "@repeat" and k not in idle}
        for path, spec in special.items():
            if path.startswith("!") and "raise" in spec and "#" not in path:
                name, kind = pretty(path[1:]), spec["raise"].rsplit(".", 1)[-1]
                faults.setdefault(name, {}).setdefault(kind, condition(path, spec, bench.lang))
                if "@repeat" not in row["knobs"] and made.count(name) > 1:
                    stubborn[name, kind] = spec["raise"]  # 出了这种错还会再试，要分清一直错和只错一次
        for name in made:
            if name not in reached:
                reached.append(name)
        if len(row["knobs"]) != 1 or len(special) != 1:
            continue
        path, spec = next(iter(special.items()))
        if any(mark in path for mark in "!#[ ") or path.count("()") > 1 or "d" in spec or "absent" in spec:
            continue
        value = spec["v"] if "v" in spec else spec["n"] if "n" in spec else "present"
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value != 0 or len(repr(value)) > 60:
            continue  # 几百字的长文本念出来没人听得懂，写进条件也会超长，换别的情形来说
        name = pretty(path).removesuffix("()")
        out.append((f"given({name!r}) == {value!r} and normal", w["when"].format(c=condition(path, spec, bench.lang)), name))
    out += [(f"count({name!r}) >= 1 and normal", w["reached"].format(x=code(name)), name) for name in reached[1:]]
    settings = _defaults(bench)
    for name, kinds in faults.items():
        for kind, text in kinds.items():
            if (name, kind) not in stubborn:
                out.append((f"fails({name!r}) == {kind!r}", w["when"].format(c=text), name))
                continue
            x, e = code(name), code(stubborn[name, kind])
            given = [f"given({k!r}) == {v!r}" for k, v in settings.items()]
            told = [w["default"].format(s=code(k), v=code(v)) for k, v in settings.items()]
            for rule, how in ((f"not recovers({name!r})", w["always_fault"]), (f"recovers({name!r})", w["only_first"])):
                out.append((" and ".join([f"fails({name!r}) == {kind!r}", rule, *given]), w["when"].format(c=w["and"].join([*told, how.format(x=x, e=e)])), name))
        if len(kinds) > 1:
            out.append((f"fails({name!r}) != ''", w["when"].format(c=w["any_fault"].format(x=code(name))), name))
    if any("@repeat" in row["knobs"] for row in bench.scenarios):
        out.append(("repeated and normal", w["when"].format(c=w["repeat"]), ""))
    return list(dict.fromkeys(out))


def _defaults(bench) -> dict[str, int]:
    """会影响次数的默认参数。说“一共几次”之前要先说清它们取多少。"""
    kept, moved = {}, set()
    for row in bench.scenarios:
        kept.update({p: s["v"] for p, s in row["assumed"].items() if s.get("default") and type(s.get("v")) in (int, float)})
        moved |= {p for p in row["knobs"] if "@" not in p and "!" not in p}
    return dict([(p, v) for p, v in kept.items() if p in moved][:2])


def _calls(outcome: dict) -> list[str]:
    return [pretty(p) for o in (outcome, outcome.get("again") or {"e": []}) for k, p, _ in o["e"] if k == "call"]


def invariants(outcomes: list[dict], names: list[str], lang: str, repeated: bool = False) -> dict[str, str]:
    """一批表现的共同点：expect表达式对应一句人话。"""
    w, out = words(lang), {}
    seqs = [_calls(o) for o in outcomes]
    names = [n for n in names if "[" not in n and "(" not in n]  # 对参数内容的取值操作不值得当成一次外部调用来说
    for name in names:
        counts = {s.count(name) for s in seqs}
        x = code(name)
        if repeated:
            if counts == {1}:
                out[f"count({name!r}) <= 1"] = w["once"].format(x=x)
            continue
        if counts == {0}:
            out[f"count({name!r}) == 0"] = w["never"].format(x=x)
        elif 0 not in counts:
            out[f"count({name!r}) >= 1"] = w["does"].format(x=x)
            if len(counts) == 1 and counts != {1}:
                out[f"count({name!r}) == {next(iter(counts))}"] = w["times"].format(x=x, n=next(iter(counts)))
    if repeated:
        return out
    raised = {o["v"] if o["o"] == "raise" else "" for o in outcomes}
    if len(raised) == 1:
        kind = next(iter(raised))
        out[f"raised == {kind!r}"] = w["throws"].format(e=code(kind)) if kind else w["quiet"]
    values = {pretty(o["v"]) if o["o"] == "return" else None for o in outcomes}
    if len(values) == 1 and None not in values and len(next(iter(values))) <= 40 and "()" not in next(iter(values)):
        out[f"returned == {next(iter(values))!r}"] = w["gives"].format(v=code(next(iter(values))))
    waits = {tuple(d for k, _, d in o["e"] if k == "sleep") for o in outcomes}
    if len(waits) == 1 and 0 < len(next(iter(waits))) <= 4 and all(d.replace(".", "", 1).isdigit() for d in next(iter(waits))):
        spent = next(iter(waits))
        out[f"waits == [{', '.join(spent)}]"] = w["pauses"].format(n=w["and"].join(spent))
    for a, b in zip(names, names[1:], strict=False):
        if all(a in s and b in s for s in seqs):
            for x, y in ((a, b), (b, a)):
                if all(s.index(x) < s.index(y) for s in seqs):
                    out[f"before({x!r}, {y!r})"] = w["order"].format(a=code(x), b=code(y))
    return out
