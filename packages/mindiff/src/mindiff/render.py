"""把场景和行为写成人能读的话。代码片段用反引号标出，由界面负责排版。"""

import difflib
import json

ZH = {
    "repeat": "用同样的参数连续调用两次", "hang": "{x}一直没有响应", "first_fault": "第1次调用{x}抛出{e}，之后恢复正常", "nth_fault": "第{n}次调用{x}抛出{e}",
    "fault": "{x}抛出{e}", "always_fault": "{x}每次都抛出{e}", "in": "{a}在{b}里", "not_in": "{a}不在{b}里",
    "is_type": "{a}是{t}类型", "not_type": "{a}不是{t}类型", "nth": "第{n}次", "result": "{o}{c}的返回值", "result_of": "{o}{c}返回的{r}",
    "found_none": "{o}{c}查不到，返回{none}", "gave_none": "{o}{c}返回{none}", "found": "{o}{c}正常返回了结果", "is_none": "{s}是{none}", "has": "{s}有内容",
    "empty": "{s}为空", "items": "{s}有{n}项", "gone": "{s}不存在", "is": "{s}是{v}", "no_key": "{b}里还没有{k}", "has_key": "{b}里已经有{k}",
    "passed": "传入了{s}", "present": "{s}不为空", "true": "{s}为真", "list_empty": "{s}是空的", "list_items": "{s}有{n}个元素", "omitted": "没有传{s}",
    "call": "调用{x}", "wait": "等待{n}秒", "set": "把{x}设为{v}", "del": "删除{x}", "enter": "进入{x}", "exit": "离开{x}", "print": "打印{v}",
    "return": "返回{v}", "raise": "抛出{v}", "yield": "依次产出{v}", "loop": "一直循环，停不下来", "stuck": "一直卡在{v}，不会返回", "failed": "没能运行",
    "changed": "传入的{k}变成{v}", "then": "，然后", "and": "、", "also": "，再", "comma": "，", "more": "……共{n}步", "round": "第一次{a}。第二次{b}",
    "never_found": "每次{c}都查不到，返回{none}", "never_gave": "每次{c}都返回{none}",
    "usually": "一切正常时", "reached": "走到{x}这一步时", "default": "{s}用默认值{v}", "only_first": "{x}只有第1次抛出{e}、之后恢复正常", "when": "{c}时", "any_fault": "{x}出错", "once": "{x}也只会执行一次", "never": "不会调用{x}", "does": "会调用{x}",
    "times": "一共会调用{x} {n}次", "throws": "会抛出{e}", "quiet": "不会抛出异常", "gives": "会返回{v}", "pauses": "会依次等待{n}秒", "order": "先调用{a}，再调用{b}",
    "claim": "{c}，{e}", "trouble": "{x}出错或没有响应", "race": "例如两个请求几乎同时到达，后一个查询时前一个还没写进去",
    "unsure": "说不准", "none": "都不是",
}
EN = {
    "repeat": "it is called twice with the same arguments", "hang": "{x} never answers", "first_fault": "the first call to {x} raises {e}, later calls work", "nth_fault": "call {n} to {x} raises {e}",
    "fault": "{x} raises {e}", "always_fault": "every call to {x} raises {e}", "in": "{a} is in {b}", "not_in": "{a} is not in {b}",
    "is_type": "{a} is a {t}", "not_type": "{a} is not a {t}", "nth": "call {n}: ", "result": "{o}the result of {c}", "result_of": "{o}{r} from {c}",
    "found_none": "{o}{c} finds nothing and returns {none}", "gave_none": "{o}{c} returns {none}", "found": "{o}{c} returns a result", "is_none": "{s} is {none}", "has": "{s} is present",
    "empty": "{s} is empty", "items": "{s} has {n} item(s)", "gone": "{s} is missing", "is": "{s} is {v}", "no_key": "{b} has no {k} yet", "has_key": "{b} already has {k}",
    "passed": "{s} is given", "present": "{s} is not empty", "true": "{s} is true", "list_empty": "{s} is empty", "list_items": "{s} has {n} item(s)", "omitted": "{s} is not given",
    "call": "calls {x}", "wait": "waits {n}s", "set": "sets {x} to {v}", "del": "deletes {x}", "enter": "enters {x}", "exit": "leaves {x}", "print": "prints {v}",
    "return": "returns {v}", "raise": "raises {v}", "yield": "yields {v}", "loop": "loops forever", "stuck": "hangs on {v}", "failed": "could not run",
    "changed": "the {k} you passed becomes {v}", "then": ", then ", "and": ", ", "also": ", then ", "comma": ", ", "more": "... {n} steps", "round": "First: {a}. Second: {b}",
    "never_found": "every {c} finds nothing and returns {none}", "never_gave": "every {c} returns {none}",
    "usually": "when nothing goes wrong", "reached": "once it reaches {x}", "default": "{s} keeps its default {v}", "only_first": "only the first call to {x} raises {e}", "when": "when {c}", "any_fault": "{x} fails", "once": "{x} still runs only once", "never": "{x} is not called", "does": "{x} is called",
    "times": "{x} is called {n} times in total", "throws": "{e} is raised", "quiet": "no exception is raised", "gives": "the result is {v}", "pauses": "it waits {n} seconds in turn",
    "order": "{a} is called before {b}", "claim": "{c}, {e}", "trouble": "{x} fails or never answers", "race": "for example two requests arrive at almost the same time and the second one looks before the first has written",
    "unsure": "not sure", "none": "none of these",
}


READS = ("get", "find", "fetch", "query", "load", "lookup", "select", "search", "read", "scalar", "first", "one")


def words(lang: str) -> dict:
    return ZH if lang == "zh" else EN


def code(text) -> str:
    return f"~{text}~".replace("~", chr(96))


def pretty(path: str) -> str:
    """路径里的内部记号还原成代码写法。"""
    out = path.replace("‹", "").replace("›", "")
    while "#" in out:
        at = out.index("#")
        end = at + 1
        while end < len(out) and out[end].isdigit():
            end += 1
        if end == at + 1:
            break
        out = out[:at] + out[end:]
    return out


def _nth(path: str) -> int:
    digits = ""
    for ch in path.partition("#")[2]:
        if not ch.isdigit():
            break
        digits += ch
    return int(digits or 1)


def value(spec: dict) -> str:
    v = spec.get("v")
    return repr(v) if not isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def _split_call(path: str):
    """client.post().status_code → (client.post, status_code)"""
    clean = pretty(path)
    at = clean.rfind("()")
    if at < 0:
        return None, clean
    return clean[:at], clean[at + 2:].lstrip(".")


def _is_flag(name: str) -> bool:
    """名字像形容词或开关时说“为真”，其余说“不为空”。"""
    leaf = name.rpartition(".")[2].strip("_").lower()
    return leaf.startswith(("is_", "has_", "can_", "should_", "allow", "enable", "need")) or leaf.endswith(
        ("ed", "ous", "able", "ible", "ive", "active", "ready", "ok", "done", "valid", "dry_run", "force", "strict"))


def condition(path: str, spec: dict, lang: str = "zh", single_call: bool = True) -> str:
    w = words(lang)
    if path == "@repeat":
        return w["repeat"]
    if path.startswith("!"):
        body = path[1:]
        name = code(pretty(body))
        if "hang" in spec:
            return w["hang"].format(x=name)
        kind = code(spec["raise"])
        key = "always_fault" if not single_call else "fault" if "#" not in body else "first_fault" if _nth(body) == 1 else "nth_fault"
        return w[key].format(x=name, e=kind, n=_nth(body))
    if " in " in path and set(spec) == {"v"} and isinstance(spec["v"], bool):
        left, right = path.split(" in ", 1)
        return w["in" if spec["v"] else "not_in"].format(a=code(pretty(left)), b=code(pretty(right)))
    if " 是 " in path:
        left, right = path.split(" 是 ", 1)
        return w["is_type" if spec.get("v") else "not_type"].format(a=code(pretty(left)), t=code(right))
    nth = _nth(path)
    call, rest = _split_call(path)
    order = w["nth"].format(n=nth) if nth > 1 else ""
    none = code("None")
    if call is not None:
        c = code(call)
        subject = w["result_of"].format(o=order, c=c, r=code(rest)) if rest else w["result"].format(o=order, c=c)
        if "v" in spec and spec["v"] is None:
            looks_up = call.rsplit(".", 1)[-1].lower().startswith(READS)
            if not rest and not single_call and nth == 1:
                return w["never_found" if looks_up else "never_gave"].format(c=c, none=none)
            return w["is_none"].format(s=subject, none=none) if rest else w["found_none" if looks_up else "gave_none"].format(o=order, c=c, none=none)
        if "o" in spec:
            return w["has"].format(s=subject) if rest else w["found"].format(o=order, c=c)
        if "n" in spec:
            return w["empty"].format(s=subject) if spec["n"] == 0 else w["items"].format(s=subject, n=spec["n"])
        if "d" in spec:
            return w["items"].format(s=subject, n=spec["size"]) if spec.get("size") else w["empty"].format(s=subject)
        if "absent" in spec:
            return w["gone"].format(s=subject)
        return w["is"].format(s=subject, v=code(value(spec)))
    name = pretty(path)
    if "absent" in spec or ("o" in spec and name.endswith("]")):
        box = name[: name.rindex("[")] if name.endswith("]") else name.rpartition(".")[0]
        key = name[name.rindex("[") + 1: -1] if name.endswith("]") else name.rpartition(".")[2]
        return w["no_key" if "absent" in spec else "has_key"].format(b=code(box), k=code(key))
    s = code(name)
    if "o" in spec:
        return w["passed" if "." not in name else "true" if _is_flag(name) else "present"].format(s=s)
    if "n" in spec:
        return w["list_empty"].format(s=s) if spec["n"] == 0 else w["list_items"].format(s=s, n=spec["n"])
    if "d" in spec:
        return w["items"].format(s=s, n=spec["size"]) if spec.get("size") else w["list_empty"].format(s=s)
    if spec.get("v", 0) is None:
        return w["omitted"].format(s=s) if spec.get("default") else w["is_none"].format(s=s, none=none)
    return w["is"].format(s=s, v=code(value(spec)))


def conditions(deck, index: int, limit: int = 6) -> list[str]:
    row = deck.scenarios[index]
    return describe(row, deck.outcomes[row["base"]], deck.lang, limit)


def describe(row: dict, outcome: dict, lang: str = "zh", limit: int = 6) -> list[str]:
    """先列本题特意设定的条件，再补上会影响结果的其他取值。"""
    calls: dict[str, int] = {}
    for kind, path, _ in [*outcome["e"], *(outcome.get("again") or {}).get("e", [])]:
        if kind == "call":
            calls[pretty(path)] = calls.get(pretty(path), 0) + 1
    asked, taken = set(row["asked"]), {**row["assumed"], **row["knobs"]}
    out, seen = [], set()

    def push(path, spec):
        name = pretty(path.lstrip("!")).removesuffix("()")
        later = any(k.startswith(path + "#") and s != spec for k, s in taken.items())
        text = condition(path, spec, lang, single_call=later or calls.get(name, 1) <= 1)
        if text not in seen:
            seen.add(text)
            out.append(text)

    special = [k for k in row["knobs"] if k != "@repeat"]
    for path in sorted(special, key=lambda k: (k.startswith("!"), k)):
        push(path, row["knobs"][path])
    extra = []
    shown = [k.lstrip("!") for k in row["knobs"]] + [k for k in row["assumed"] if k in asked]
    for path, spec in row["assumed"].items():
        if "#" in path and spec == taken.get(pretty(path)):
            continue  # 与第一次调用取值相同，不必重复说明
        if path not in asked or path.startswith("!") or path in row["knobs"]:
            continue
        if spec == {"o": 1} and any(k != path and k.startswith((f"{path}.", f"{path}[")) for k in shown):
            continue  # 后面说到了它的内容，不必再说它存在
        extra.append((path, spec))
    for path, spec in extra[: max(0, limit - len(out))]:
        push(path, spec)
    if "@repeat" in row["knobs"]:
        out.append(condition("@repeat", {}, lang))
    return out


def remark(row: dict, outcome: dict, lang: str = "zh") -> str:
    """重复调用时两次都查不到、于是都写了一遍，补一句现实里什么时候会这样。"""
    if not outcome.get("again"):
        return ""
    rounds = [[pretty(p) for k, p, _ in o["e"] if k == "call"] for o in (outcome, outcome["again"])]
    blind = [p for p, s in row["knobs"].items() if s == {"v": None} and p.endswith("()") and "#" not in p and p + "#2" not in row["knobs"]]
    for path in blind:
        name = pretty(path).removesuffix("()")
        looks_up = name.rsplit(".", 1)[-1].lower().startswith(READS)
        if looks_up and all(name in r and len(r) > r.index(name) + 1 for r in rounds):
            return words(lang)["race"]
    return ""


def _step(event: list, lang: str, verbose: bool) -> str:
    w = words(lang)
    kind, path, detail = event
    name = pretty(path)
    if kind == "call":
        return w["call"].format(x=code(f"{name}({pretty(detail)})") if verbose else code(name))
    if kind == "sleep":
        return w["wait"].format(n=detail)
    if kind == "set":
        return w["set"].format(x=code(name), v=code(pretty(detail)))
    if kind == "print":
        return w["print"].format(v=code(pretty(detail)))
    return w[kind].format(x=code(name)) if kind in w else name


def head(outcome: dict, lang: str = "zh") -> str:
    w = words(lang)
    kind, v = outcome["o"], code(pretty(outcome.get("v", "")))
    key = {"return": "return", "raise": "raise", "yield": "yield", "loop": "loop", "hang": "stuck"}.get(kind, "failed")
    return w[key].format(v=v)


def outcome_view(outcome: dict, lang: str = "zh", verbose: bool = False) -> dict:
    w = words(lang)
    view = {"head": head(outcome, lang), "kind": outcome["o"], "steps": [_step(e, lang, verbose) for e in outcome["e"]]}
    if outcome.get("changed"):
        view["changed"] = [w["changed"].format(k=code(k), v=code(pretty(v))) for k, v in outcome["changed"].items()]
    if outcome.get("again"):
        view["again"] = outcome_view(outcome["again"], lang, verbose)
    return view


def signature(view: dict) -> str:
    return json.dumps(view, ensure_ascii=False, sort_keys=True)


def sentence(view: dict, lang: str = "zh") -> str:
    """单行文字，用于记录与导出。"""
    w = words(lang)
    steps = view["steps"]
    text = view["head"]
    if steps:
        shown = steps if len(steps) <= 6 else [*steps[:5], w["more"].format(n=len(steps))]
        text = (w["also"] if len(shown) <= 2 else w["and"]).join(shown) + w["then"] + text
    text += "".join(w["comma"] + c for c in view.get("changed", []))
    if view.get("again"):
        return w["round"].format(a=text, b=sentence(view["again"], lang))
    return text


def difference(real: str, mine: str, context: int | None = None) -> list[dict]:
    """逐行对照。real是实际代码，mine是作答者心里的那一版。"""
    a, b = mine.split("\n"), real.split("\n")
    rows = []
    left = right = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            for text in b[j1:j2]:
                left, right = left + 1, right + 1
                rows.append({"kind": "same", "text": text, "mine": left, "real": right})
            continue
        for text in a[i1:i2]:
            left += 1
            rows.append({"kind": "mine", "text": text, "mine": left})
        for text in b[j1:j2]:
            right += 1
            rows.append({"kind": "real", "text": text, "real": right})
    if context is None:
        return rows
    near = {k for i, r in enumerate(rows) if r["kind"] != "same" for k in range(i - context, i + context + 1)}
    return [r for i, r in enumerate(rows) if i in near]
