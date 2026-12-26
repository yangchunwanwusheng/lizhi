"""把场景和行为写成人能读的话。代码片段用反引号标出，由界面负责排版。"""

import difflib
import json
import re

from mindiff.runner import TIMES, brief, tells_time

ZH = {
    "bare": "只看函数本身，不算外面套的{by}", "worn": "用{by}装饰{on}，再调用装饰好的函数", "handed": "调用{by}，再调用它返回的{x}",
    "repeat": "用同样的参数连续调用两次", "edited": "拿到返回值以后往里加一项`'added'`，再用同样的参数调用一次", "hang": "{x}一直没有响应", "first_fault": "第1次调用{x}抛出{e}，之后恢复正常", "nth_fault": "第{n}次调用{x}抛出{e}",
    "fault": "{x}抛出{e}", "always_fault": "{x}每次都抛出{e}", "in": "{a}在{b}里", "not_in": "{a}不在{b}里",
    "is_type": "{a}是{t}类型", "not_type": "{a}不是{t}类型", "nth": "第{n}次", "result": "{o}{c}的返回值", "result_of": "{o}{c}返回的{r}",
    "found_none": "{o}{c}查不到，返回{none}", "gave_none": "{o}{c}返回{none}", "found": "{o}{c}正常返回了结果", "is_none": "{s}是{none}", "has": "{s}有内容",
    "empty": "{s}为空", "items": "{s}有{n}项", "gone": "{s}不存在", "is": "{s}是{v}", "born": "创建对象时传入的{s}", "back": "{s}倒回{v}", "runs": "{s}从{v}开始，等几秒就走几秒", "about": "约", "no_key": "{b}里还没有{k}", "has_key": "{b}里已经有{k}",
    "passed": "传入了{s}", "present": "{s}不为空", "through": "{a}到{b}", "each_of": "{s}都", "true": "{s}为真", "list_empty": "{s}是空的", "list_items": "{s}有{n}个元素", "omitted": "没有传{s}", "zone": "本机时区是UTC+{n}", "same": "{x}就是创建它时传进去的那个", "join": "{x}接出来的是{v}",
    "call": "调用{x}", "wait": "等待{n}秒", "set": "把{x}设为{v}", "together": "同时发起{n}件事", "busy": "{x}同时有{n}次在跑", "alone": "{x}一次跑完再跑下一次", "side": "{x}同时在跑", "apart": "{x}一个跑完再跑下一个", "del": "删除{x}", "enter": "进入{x}", "exit": "离开{x}", "print": "打印{v}",
    "return": "返回{v}", "raise": "抛出{v}", "yield": "依次产出{v}", "loop": "一直循环，停不下来", "stuck": "一直卡在{v}，不会返回", "failed": "没能运行",
    "changed": "传入的{k}变成{v}", "became": "{k}变成{v}", "still": "{k}没有变化", "stays": "{k}还是{v}", "long": "（共{n}个字）", "cut": "（中间省略）", "parsed": "{s}按JSON解析出来是{v}", "garbled": "{s}不是合法的JSON", "sound": "{s}是合法的JSON", "matched": "{x}能匹配上", "unmatched": "{x}匹配不上", "logged": "记了一条{k}日志{v}", "unlogged": "没有记日志", "then": "，然后", "and": "、", "comma": "，", "more": "……共{n}步", "row": "{s}（连续{n}次）", "cycle": "{s}（这样重复{n}轮）", "round": "第一次{a}。第二次{b}",
    "never_found": "每次{c}都查不到，返回{none}", "never_gave": "每次{c}都返回{none}",
    "usually": "一切正常时", "blank": "空串", "no_items": "空列表", "no_keys": "空字典", "reached": "走到{x}这一步时", "default": "{s}用默认值{v}", "only_first": "{x}只有第1次抛出{e}、之后恢复正常", "when": "{c}时", "any_fault": "{x}出错", "once": "{x}也只会执行一次", "never": "不会调用{x}", "does": "会调用{x}",
    "times": "一共会调用{x} {n}次", "throws": "会抛出{e}", "quiet": "不会抛出异常", "gives": "会返回{v}", "pauses": "会依次等待{n}秒", "order": "先调用{a}，再调用{b}",
    "claim": "{c}，{e}", "race": "例如两个请求几乎同时到达，后一个查询时前一个还没写进去",
    "luck_uuid": "UUID依次记作`uuid-1`、`uuid-2`，去掉横线就是`uuid1`", "luck_random": "`random.random()`每次都给出`0.5`", "luck_uniform": "`random.uniform`给出两头的正中间", "luck_randint": "`random.randint`给出最小的那个数", "luck_choice": "`random.choice`选中第一个", "luck_choices": "`random.choices`每次都选第一个", "luck_shuffle": "`random.shuffle`把先后次序整个倒过来", "luck_sample": "`random.sample`选中最前面的几个",
    "unsure": "说不准", "none": "都不是", "differ": "{a}和{b}不相等", "beyond": "后面还有，没有记下来",
    "kept": "{x}读到刚写进去的那份",
    "turn": "第{n}次{t}", "from": "第{n}次起每次都{t}", "each": "{x}每次都{t}", "alike": "，之后每次都像这样返回新的一份", "lacks": "，里面没有{k}",
    "t_back": "返回{v}", "t_none": "查不到，返回{v}", "t_throw": "抛出{e}", "t_silent": "没有响应", "t_kept": "读到刚写进去的那份", "whole": "{x}，内容是{v}",
    "starts": "{s}一开始是{v}", "s_first": "先", "s_again": "再", "s_many": "连续调用{n}次", "s_one": "调用1次", "s_each": "依次调用{n}次", "s_list": "{p}分别是{v}", "s_other": "调用{x}", "s_others": "调用{n}次{x}", "s_every": "每隔{v}秒调用1次，一共{n}次", "s_others_every": "每隔{v}秒调用1次{x}，一共{n}次",
    "s_wait": "过{n}秒", "s_last": "最后调用1次", "s_only": "这是第1次调用", "s_end": "最后调用{x}", "s_only_end": "第1次就调用{x}", "s_crowd": "最后同时来{n}个一样的调用", "s_only_crowd": "一上来就同时来{n}个一样的调用", "apiece": "这{n}个依次得到{v}", "by_then": "这时{x}是{v}", "s_fresh": "{x}每次返回一份新的，依次叫{v}……",
    "b_one": "第{n}次{t}", "b_all": "前{n}次都{t}", "b_range": "第{a}到{b}次都{t}", "past": "{a}。最后一次{b}", "waits": "一直在等，不会返回",
}
EN = {
    "bare": "only the function itself is checked, without {by} around it", "worn": "{on} is decorated with {by}, then the decorated function is called", "handed": "{by} is called, then the {x} it returned is called",
    "repeat": "it is called twice with the same arguments", "edited": "the caller adds `'added'` to what it got back, then calls again with the same arguments", "hang": "{x} never answers", "first_fault": "the first call to {x} raises {e}, later calls work", "nth_fault": "call {n} to {x} raises {e}",
    "fault": "{x} raises {e}", "always_fault": "every call to {x} raises {e}", "in": "{a} is in {b}", "not_in": "{a} is not in {b}",
    "is_type": "{a} is a {t}", "not_type": "{a} is not a {t}", "nth": "call {n}: ", "result": "{o}the result of {c}", "result_of": "{o}{r} from {c}",
    "found_none": "{o}{c} finds nothing and returns {none}", "gave_none": "{o}{c} returns {none}", "found": "{o}{c} returns a result", "is_none": "{s} is {none}", "has": "{s} is present",
    "empty": "{s} is empty", "items": "{s} has {n} item(s)", "gone": "{s} is missing", "is": "{s} is {v}", "born": "the {s} passed to the constructor", "back": "{s} goes back to {v}", "runs": "{s} starts at {v} and moves on only by the time spent waiting", "about": "about ", "no_key": "{b} has no {k} yet", "has_key": "{b} already has {k}",
    "passed": "{s} is given", "present": "{s} is not empty", "through": "{a} to {b}", "each_of": "each of {s}", "true": "{s} is true", "list_empty": "{s} is empty", "list_items": "{s} has {n} item(s)", "omitted": "{s} is not given", "zone": "the local time zone is UTC+{n}", "same": "{x} is what was passed in when it was created", "join": "{x} is {v}",
    "call": "calls {x}", "wait": "waits {n}s", "set": "sets {x} to {v}", "together": "starts {n} at the same time", "busy": "{n} calls to {x} run at the same time", "alone": "calls to {x} run one after another", "side": "{x} run at the same time", "apart": "{x} run one after another", "del": "deletes {x}", "enter": "enters {x}", "exit": "leaves {x}", "print": "prints {v}",
    "return": "returns {v}", "raise": "raises {v}", "yield": "yields {v}", "loop": "loops forever", "stuck": "hangs on {v}", "failed": "could not run",
    "changed": "the {k} you passed becomes {v}", "became": "{k} becomes {v}", "still": "{k} stays as it was", "stays": "{k} is still {v}", "long": " ({n} characters)", "cut": " (shortened)", "parsed": "{s} parses as the JSON {v}", "garbled": "{s} is not valid JSON", "sound": "{s} is valid JSON", "matched": "{x} finds a match", "unmatched": "{x} finds no match", "logged": "logs {k} {v}", "unlogged": "nothing is logged", "then": ", then ", "and": ", ", "comma": ", ", "more": "... {n} steps", "row": "{s} ({n} times in a row)", "cycle": "{s} (repeated {n} times)", "round": "First: {a}. Second: {b}",
    "never_found": "every {c} finds nothing and returns {none}", "never_gave": "every {c} returns {none}",
    "usually": "when nothing goes wrong", "blank": "an empty string", "no_items": "an empty list", "no_keys": "an empty dict", "reached": "once it reaches {x}", "default": "{s} keeps its default {v}", "only_first": "only the first call to {x} raises {e}", "when": "when {c}", "any_fault": "{x} fails", "once": "{x} still runs only once", "never": "{x} is not called", "does": "{x} is called",
    "times": "{x} is called {n} times in total", "throws": "{e} is raised", "quiet": "no exception is raised", "gives": "the result is {v}", "pauses": "it waits {n} seconds in turn",
    "order": "{a} is called before {b}", "claim": "{c}, {e}", "race": "for example two requests arrive at almost the same time and the second one looks before the first has written",
    "luck_uuid": "UUIDs are written `uuid-1`, `uuid-2`, or `uuid1` without the dash", "luck_random": "`random.random()` always gives `0.5`", "luck_uniform": "`random.uniform` gives the midpoint", "luck_randint": "`random.randint` gives the lowest number", "luck_choice": "`random.choice` picks the first item", "luck_choices": "`random.choices` picks the first item every time", "luck_shuffle": "`random.shuffle` reverses the order", "luck_sample": "`random.sample` picks the first few items",
    "unsure": "not sure", "none": "none of these", "differ": "{a} is not equal to {b}", "beyond": "more steps follow, not recorded",
    "kept": "{x} reads back what was just written",
    "turn": "call {n} {t}", "from": "from call {n} on it {t}", "each": "every call to {x} {t}", "alike": ", and each later call returns a fresh one like it", "lacks": ", without {k}",
    "t_back": "returns {v}", "t_none": "finds nothing and returns {v}", "t_throw": "raises {e}", "t_silent": "never answers", "t_kept": "reads back what was just written", "whole": "{x}, which is {v}",
    "starts": "{s} starts as {v}", "s_first": "first ", "s_again": "then ", "s_many": "call it {n} times in a row", "s_one": "call it once", "s_each": "call it {n} times", "s_list": "with {p} = {v} in turn", "s_other": "call {x}", "s_others": "call {x} {n} times", "s_every": "call it every {v}s, {n} times in all", "s_others_every": "call {x} every {v}s, {n} times in all",
    "s_wait": "wait {n}s", "s_last": "finally call it once more", "s_only": "this is the very first call", "s_end": "finally call {x}", "s_only_end": "the very first call is {x}", "s_crowd": "finally {n} identical calls arrive at the same time", "s_only_crowd": "{n} identical calls arrive at the same time", "apiece": "the {n} calls get {v}", "by_then": "by then {x} is {v}", "s_fresh": "{x} returns a new one every time, named {v}...",
    "b_one": "call {n} {t}", "b_all": "the first {n} calls {t}", "b_range": "calls {a} to {b} {t}", "past": "{a}. The last call {b}", "waits": "waits forever",
}


CLOCK = {"now", "time", "monotonic", "perf_counter", "timestamp", "clock", "utcnow", "now_fn", "time_fn", "get_time", "current_time", "get_now", "timer"}
READS = ("get", "find", "fetch", "query", "load", "lookup", "select", "search", "read", "scalar", "first", "one")


def words(lang: str) -> dict:
    return ZH if lang == "zh" else EN


def code(text) -> str:
    return f"`{text}`"


def pretty(path: str) -> str:
    """路径里的内部记号还原成代码写法。"""
    path = re.sub(r"(['\"])‹([^‹›]*)›\1", r"\2", path)  # 整个就是一个外部对象的，不是一段文字
    out = re.sub(r"§\d+|(?<=\.joinpath)_[a-p]{8}(?=\(\))", "", path.replace("‹", "").replace("›", ""))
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


VERB = re.compile(r"^a?(?:get|fetch|load|list|read|find|query|select|create|insert|add|save|update|upsert|register|submit|reserve|resolve|prepare|build|make|search|lookup|retrieve|compute|generate|parse|acquire|pull|poll|open|new)_(?=\w)")
BARE = {"get", "fetch", "load", "read", "find", "query", "call", "run", "execute", "invoke", "ainvoke", "post", "put", "patch", "request", "send", "create", "search", "first", "one", "all", "scalar", "chat", "complete"}
KIN = (("cache", "cached"), ("redis", "cached"), ("client", "response"), ("session", "response"), ("http", "response"), ("request", "response"), ("cursor", "row"), ("db", "row"),
       ("conn", "row"), ("repo", "record"), ("store", "record"), ("queue", "message"), ("model", "answer"), ("llm", "answer"))


def bare(path: str) -> str:
    """去掉标签记号，保留第几次。"""
    return path.replace("‹", "").replace("›", "")


def _opening(text: str, pair: str) -> int:
    """从末尾往前找与最后一个括号配对的那一个。"""
    depth = 0
    for i in range(len(text) - 1, -1, -1):
        depth += (text[i] == pair[1]) - (text[i] == pair[0])
        if depth == 0:
            return i
    return 0


def _one(word: str) -> str:
    """名单里的一个叫什么：items → item，losses → loss，queries → query。不像复数时返回空。"""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "shes", "tches", "uses")):
        return word[:-2]
    return word[:-1] if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 2 else ""


def nickname(path: str) -> str:
    """没有具体内容的外部对象叫什么：db.fetch_user() → user，page['items'][0] → item。"""
    text = pretty(path)
    if text.endswith("]"):
        at = _opening(text, "[]")
        box, key = nickname(text[:at]) if at else "value", text[at + 1: -1]
        word = key.strip("'\"")
        if key.lstrip("-").isdigit() or word[-1:].isdigit():  # 第几个，或者键本身是随手编的key1
            return _one(box) or f"{box}_item"
        return word if word.isidentifier() else f"{box}_value"
    if text.endswith(")"):
        func = text[: _opening(text, "()")]
        owner, _, leaf = func.rpartition(".")
        if leaf[:1].isupper():
            return leaf.lower()
        if leaf in {"json", "loads"}:
            return "data"
        if leaf.partition("_")[0] == "joinpath":
            return "joined"
        rest = VERB.sub("", leaf)
        if rest != leaf:
            return rest
        if func == "open":
            return "file"
        if leaf in {"clock", "time", "now", "monotonic", "perf_counter", "utcnow"}:
            return "now"
        kin = next((name for stem, name in KIN if stem in owner.lower()), "")
        return kin if leaf in BARE and kin else f"{leaf or 'call'}_result"
    leaf = text.rpartition(".")[2]
    return leaf if leaf.isidentifier() else "value"


def _labels(text: str):
    """文字里最外层的标签，依次给出起止位置。"""
    depth = start = 0
    for i, ch in enumerate(text):
        if ch == "‹":
            start = i if depth == 0 else start
            depth += 1
        elif ch == "›" and depth:
            depth -= 1
            if depth == 0:
                yield start, i + 1


def _inside(node):
    """布置清单里出现的外部对象和字典，按先后给出路径和内容。"""
    if isinstance(node, dict):
        if path := node.get("~") or node.get("~at"):
            yield bare(path), node
        for key, inner in node.items():
            if key in {"f", "~d", "~s", "~t"} or not key.startswith("~"):
                yield from _inside(inner)
    elif isinstance(node, list):
        for inner in node:
            yield from _inside(inner)


DUMPED = "‹json.dumps("


def _spoken(outcome: dict):
    """一种结果里提到的外部对象。"""
    for past in outcome.get("earlier") or ():
        yield from _spoken(past)
    texts = [outcome.get("v", ""), outcome.get("m", ""), *(e[2] for e in outcome["e"]), *(outcome.get("changed") or {}).values()]
    while texts:
        if isinstance(text := texts.pop(0), str):
            for a, b in _labels(text):
                if text.startswith(DUMPED, a):
                    texts.append(text[a + 1: b - 1])
                else:
                    yield bare(text[a:b])
    if outcome.get("again"):
        yield from _spoken(outcome["again"])


def arrange(row: dict, outcomes: list[dict]) -> dict:
    """整理一个情形的布置清单：给外部对象起好名字，去掉给回来之后没人用的结果。"""
    said = {p for o in {row["base"], *row["cells"].values()} for p in _spoken(outcomes[o])}
    order, whole, kept, chain = [], {}, [], "@before" in row["knobs"]
    endless = outcomes[row["base"]]["o"] == "loop"  # 停不下来，正是因为每次都给回了东西

    for item in row["setup"]:
        if item["k"] == "step":
            kept.append(item)
            order += [path for a in item["a"] for path, _ in _inside(a["v"])]
            continue
        if item["k"] == "call" and all(isinstance(a, dict) and set(a) == {"~"} and (chain or bare(a["~"]) not in said) for a in item["a"]) and not (endless and len(item["a"]) > 1):
            if chain or not any(i["p"].startswith((item["p"] + "().", item["p"] + "()#")) for i in row["setup"] if "p" in i):
                continue
        kept.append(item)
        for path, node in _inside(item.get("v", item.get("a"))):
            order.append(path)
            if "~at" in node:
                whole[path] = node
    for index in (row["base"], *sorted(row["cells"].values())):
        order.extend(_spoken(outcomes[index]))
    # 参数里的字典按位置说（rows[0]）；外部调用给回的字典起名字并写明内容；更里层的字典直接写内容
    names = {p: p for p in order if p.isidentifier()}
    names.update({p: pretty(p) for p in whole if "(" not in p})
    deeper = [p for p in whole if p not in names and not re.search(r"\(\)(#\d+)?$", p)]
    groups: dict[str, list[str]] = {}
    for path in dict.fromkeys(order):
        if path not in names and path not in deeper and (path not in whole or path in said):
            name = nickname(path)
            groups.setdefault(f"{name}_result" if name in names or name in row.get("params", ()) else name, []).append(path)
    for name, paths in groups.items():
        marks = [re.findall(r"[#§](\d+)", p)[-1:] for p in paths]
        if chain and all(marks) and len({m[0] for m in marks}) == len(paths):  # 一连串调用里，第几次给回来的就叫几号
            names.update({p: name + m[0] for p, m in zip(paths, marks, strict=True)})
            continue
        names.update({p: name if len(paths) == 1 else f"{name}{i}" for i, p in enumerate(paths, 1)})
    kept = [i for i in kept if i["k"] != "full" or not i["p"].endswith(")") and "()#" not in i["p"][-6:] or re.search(r"_result\d*$", names.get(bare(i["p"]), "_result"))]  # “返回user”已经是有这个人，不用再说
    for path in deeper:
        text = literal(whole[path], names)
        names[path] = text if len(text) <= 90 else nickname(path)
    for path, node in whole.items():
        if path in said and path in names and "(" in path and path not in deeper:
            node["~as"] = names[path]
    return {**row, "setup": kept, "names": names}


def named(text: str, names: dict | None) -> str:
    """把文字里的标签换成短名字。没有名单时沿用路径写法。"""
    if names is None:
        return pretty(text)
    out, last = [], 0
    for a, b in _labels(text):
        if text.startswith(DUMPED, a):  # 整段就是一次json.dumps写出来的，不加引号
            whole = a and text[a - 1] in "'\"" and text[b:b + 1] == text[a - 1]
            out += [text[last:a - 1 if whole else a], named(text[a + 1: b - 1], names)]
            last = b + 1 if whole else b
            continue
        path = re.sub(r"\\+(['\"])", r"\1", bare(text[a:b]))  # 名字夹在带引号的文字里时，它自己的引号前面多了反斜杠
        out += [text[last:a], names.get(path) or nickname(path)]
        last = b
    rest = text[last:]
    if "‹" in rest:  # 长文字截断时把标签切成了两半
        rest = rest[: rest.index("‹")] + "…"
    return "".join([*out, rest])


def called(path: str, names: dict | None) -> str:
    """调用的写法。在某次结果上再调用时，用那个结果的名字：client.get().json → response.json"""
    text = bare(path)
    for end in range(len(text) - 1, 0, -1) if names else ():
        if text[end] in ".[" and names.get(text[:end], "").isidentifier():
            return names[text[:end]] + pretty(text[end:])
    return pretty(text)


def literal(node, names: dict | None, lang: str = "zh") -> str:
    """布置清单里的取值写成代码。"""
    def inner(x):
        return literal(x, names, lang)

    if isinstance(node, str):
        return brief(node, 120, words(lang)["long"], words(lang)["cut"])
    if isinstance(node, list):
        rows = [inner(x) for x in node]
        return "[" + ", ".join(rows if len(rows) <= 8 else [*rows[:6], f"…{len(rows) - 6}"]) + "]"
    if not isinstance(node, dict):
        return repr(node)
    if "~" in node:
        name = (names or {}).get(bare(node["~"])) or nickname(node["~"])  # 只写名字，读过的属性跟在括号里
        return name + ("(" + ", ".join(f"{k}={inner(v)}" for k, v in node["f"].items()) + ")" if node.get("f") else "")
    if "~t" in node:
        rows = [inner(x) for x in node["~t"]]
        return f"({rows[0]},)" if len(rows) == 1 else "(" + ", ".join(rows) + ")"
    if "~s" in node:
        return "{" + ", ".join(inner(x) for x in node["~s"]) + "}" if node["~s"] else "set()"
    if "~d" in node:
        return "{" + ", ".join(f"{inner(k)}: {inner(v)}" for k, v in node["~d"]) + "}"
    if "~cut" in node:
        return "…"
    if "~o" in node:
        return named(node["~o"], names)
    return "{" + ", ".join(f"{k!r}: {inner(v)}" for k, v in node.items() if not k.startswith("~")) + "}"


def _answer(node, path: str, names: dict | None, lang: str) -> str:
    """一次调用给回什么，写成“返回…”“抛出…”。"""
    w = words(lang)
    if isinstance(node, dict):
        if "~raise" in node:
            return w["t_throw"].format(e=code(node["~raise"]))
        if "~hang" in node:
            return w["t_silent"]
    looks_up = path.rsplit(".", 1)[-1].lower().startswith(READS)
    if isinstance(node, dict) and "~kept" in node:
        if looks_up:
            return w["t_kept"]
        node = node["~kept"]  # 计数、占位也由前面的动作决定，但它们不是“读”，直接说给回了什么
    shown = code(literal(node, names, lang))
    if isinstance(node, dict) and "~as" in node:
        shown = w["whole"].format(x=code(node["~as"]), v=shown)
    text = w["t_none" if node is None and looks_up else "t_back"].format(v=shown)
    if isinstance(node, dict) and node.get("~gone"):
        text += w["lacks"].format(k=w["and"].join(code(named(k, names)) for k in node["~gone"]))
    return text


def _alike(a, b) -> bool:
    """只看结构，不看是第几份。改动版只读了其中几项时，也算同一个样子。"""
    if isinstance(a, dict) and isinstance(b, dict):
        if "~" in a or "~" in b:
            mine, other = a.get("f") or {}, b.get("f") or {}
            return re.sub(r"#\d+", "", a.get("~", "")) == re.sub(r"#\d+", "", b.get("~", "")) and all(_alike(mine[k], other[k]) for k in mine.keys() & other.keys())
        marks = {"~at", "~as", "~gone"}
        mine, other = a.keys() - marks, b.keys() - marks
        lost = {repr(k) for k in mine} & {*b.get("~gone", ())} or {repr(k) for k in other} & {*a.get("~gone", ())}  # 一次有这个键，另一次明确没有
        lost |= (mine ^ other) & {"~raise", "~hang", "~kept"}  # 一次出错，另一次给回了东西
        return not lost and (mine <= other or other <= mine) and all(_alike(a[k], b[k]) for k in mine & other)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_alike, a, b))
    return type(a) is type(b) and a == b


def _calls_text(item: dict, names: dict | None, lang: str) -> str:
    """同一个外部调用依次给回什么。连着几次一个样子就合起来说。"""
    w, path, answers = words(lang), item["p"], item["a"]
    x = code(called(path, names))
    texts = [_answer(a, path, names, lang) for a in answers]
    if len(answers) == 1:
        return x + (texts[0] if lang == "zh" else " " + texts[0])
    runs: list[list] = []
    for text, node in zip(texts, answers, strict=True):
        if runs and _alike(runs[-1][0], node):
            runs[-1][2] += 1
            runs[-1][3] = text
        else:
            runs.append([node, text, 1, text])
    if len(runs) == 1:
        first, last = runs[0][1], runs[0][3]
        if first == last:
            return w["each"].format(x=x, t=first)
        return x + ("" if lang == "zh" else " ") + w["turn"].format(n=1, t=first) + w["alike"]
    parts, n = [], 1
    for i, (_, text, times, last) in enumerate(runs):
        if times > 1 and text == last:
            parts.append(w["from"].format(n=n, t=text) if i == len(runs) - 1 else w["b_all" if n == 1 else "b_range"].format(a=n, b=n + times - 1, n=times, t=text))
        else:
            parts.append(w["turn"].format(n=n, t=text) + (w["alike"] if times > 1 else ""))
        n += times
    return x + ("" if lang == "zh" else " ") + w["comma"].join(parts)


def _parsed(item: dict, names: dict | None, lang: str) -> str:
    """收到的一段文字按JSON解析出来是什么。"""
    s = code(called(item["p"], names))
    if item.get("ok"):
        return words(lang)["sound"].format(s=s)
    return words(lang)["garbled"].format(s=s) if item.get("bad") else words(lang)["parsed"].format(s=s, v=code(literal(item["v"], names, lang)))


def _filled(setup: list[dict], names: dict | None, lang: str, told: list[str]) -> list[str]:
    """只有一个名字的外部对象，代码又直接拿它判断真假。好几个的合成一句，next1到next6不逐个念。前面没提过的调用结果不说，看的人不知道那是什么。"""
    w, kinds, before = words(lang), {}, " ".join(told)
    for item in setup:
        if item["k"] == "full":
            kinds.setdefault("true" if _is_flag(pretty(item["p"])) else "present", {})[literal(item["v"], names, lang)] = "()" in item["p"]
    out = []
    for key, given in kinds.items():
        listed = list(given)
        if all(given.values()) and not any(re.search(rf"\b{re.escape(name)}\b", before) for name in listed):
            continue
        stem = listed[0].rstrip("0123456789")
        run = len(listed) > 3 and listed == [f"{stem}{i}" for i in range(1, len(listed) + 1)]
        text = w["through"].format(a=code(listed[0]), b=code(listed[-1])) if run else w["and"].join(map(code, listed))
        out.append(w[key].format(s=w["each_of"].format(s=text) if len(listed) > 1 else text))
    return out


def _is(item: dict, names: dict | None, lang: str, key: str = "is") -> str:
    if isinstance(item["v"], dict) and "t" in item["v"]:
        return condition(item["p"], {"o": 1, "t": 1}, lang)
    return words(lang)["runs" if item.get("run") else key].format(s=_subject(item, lang), v=code(literal(item["v"], names, lang)))


def _subject(item: dict, lang: str) -> str:
    """只在创建对象时传进来、对象里没有同名属性的，不能说成self.什么。"""
    name = pretty(item["p"])
    return words(lang)["born"].format(s=code(name.removeprefix("self."))) if item.get("init") else code(name)


def _behind(steps: list[dict], final: list[dict]) -> set[tuple[int, str]]:
    """哪一步写明的时间比前面还早。时间一般只往前走，安排成倒着走的要明说，看的人才知道平时遇不到。"""
    clock, out = {}, set()
    for i, told in enumerate([*([*((a["p"], a["v"]) for a in s["a"]), *((k, v.get("v")) for k, v in s["f"])] for s in steps), [(a["p"], a["v"]) for a in final]]):
        for path, value in told:
            if type(value) in (int, float) and (path in TIMES or tells_time(path, {"v": value})):
                if value < clock.get(path, value):
                    out.add((i, path))
                clock[path] = value
    return out


def _steps(setup: list[dict], names: dict | None, lang: str, last: str = "", count: int = 1) -> list[str]:
    """前面几步和最后一次依次怎么调用。只有参数不同的几次合成一句，隔了多久单独说。last是最后改叫哪个方法，count是最后同时来几个。"""
    w, out, i = words(lang), [], 0
    steps = [s for s in setup if s["k"] == "step"]

    def say(text):
        out.append(w["s_again" if out else "s_first"] + text)

    final = [a for a in setup if a["k"] == "arg" and a.get("last")]
    behind = _behind(steps, final)
    turned = {step for step, _ in behind}

    def dated(step, path, value, usual):
        return _is({"p": path, "v": value}, names, lang, "back") if (step, path) in behind else usual

    while i < len(steps):
        s = steps[i]
        if s.get("w"):
            say(w["s_wait"].format(n=s["w"]))
        if not s["n"]:
            i += 1
            continue
        told = [dated(i, a["p"], a["v"], _is(a, names, lang)) for a in s["a"]] + [dated(i, k, v.get("v"), condition(k, v, lang, s["n"] == 1)) for k, v in s["f"]]
        run, plain = [s], s["n"] == 1 and s["a"] and not s["f"] and not s.get("c") and i not in turned
        while plain and i + len(run) < len(steps) and i + len(run) not in turned:
            t = steps[i + len(run)]
            if t["n"] != 1 or t.get("w") or t["f"] or t.get("c") or [a["p"] for a in t["a"]] != [a["p"] for a in s["a"]]:
                break
            run.append(t)
        i += len(run)
        if len(run) > 1:
            lists = [w["s_list"].format(p=code(pretty(a["p"])), v=w["and"].join(code(literal(t["a"][k]["v"], names, lang)) for t in run)) for k, a in enumerate(s["a"])]
            say(w["comma"].join([w["s_each"].format(n=len(run)), *lists]))
            continue
        name = code(s["c"] + "()") if s.get("c") else ""
        kind = ("s_other" if s["n"] == 1 else "s_others") if name else ("s_one" if s["n"] == 1 else "s_many")
        if s.get("v") and s["n"] > 1:
            kind = "s_others_every" if name else "s_every"
        what = w[kind].format(x=name, n=s["n"], v=s.get("v"))
        say(w["comma"].join([what, *told]))
    told = [dated(len(steps), a["p"], a["v"], _is(a, names, lang)) for a in final] + [_calls_text(c, names, lang) for c in setup if c["k"] == "call" and (c.get("last") or _faulty(c))]
    key = ("s_last" if any(s["n"] for s in steps) else "s_only") if count < 2 and not last else ("s_" if any(s["n"] for s in steps) else "s_only_") + ("crowd" if count > 1 else "end")
    return [*out, w["comma"].join([w[key].format(x=code(last + "()"), n=count), *told])]


def _worn(item: dict, lang: str) -> str:
    """要核对的是装饰器或闭包时，说清楚跑的是套好、返回来的那个函数。"""
    w = words(lang)
    return w["worn"].format(by=code(item["by"]), on=code(item["on"])) if item["on"] else w["handed"].format(by=code(item["by"]), x=code(item["p"]))


def _faulty(item: dict) -> bool:
    return any(isinstance(a, dict) and a.keys() & {"~raise", "~hang"} for a in item["a"])


def _series(setup: list[dict], names: dict | None, lang: str, last: str = "", count: int = 1) -> list[str]:
    """一连串调用：先说一开始是什么样，再说依次怎么调用。"""
    w, out = words(lang), []
    for item in setup:
        if item["k"] == "arg" and not item.get("last"):
            out.append(_is(item, names, lang, "starts" if item.get("m") else "is"))
        elif item["k"] == "flag":
            out.append(condition(item["p"], {"v": item["v"]}, lang))
        elif item["k"] == "parsed":
            out.append(_parsed(item, names, lang))
        elif item["k"] == "also":
            out.append(condition(item["p"], item["v"], lang))
        elif item["k"] == "apart":
            out.append(w["differ"].format(a=code(pretty(item["p"])), b=code(pretty(item["with"]))))
        elif item["k"] == "join":
            out.append(w["join"].format(x=code(named(item["by"], names)), v=code(named(f"‹{item['p']}›", names))))
        elif item["k"] == "zone":
            out.append(w["zone"].format(n=item["v"]))
        elif item["k"] == "luck":
            out.append(w["luck_" + item["p"]])
        elif item["k"] == "same":
            out.append(w["same"].format(x=code(pretty(item["p"]))))
        elif item["k"] == "wrap":
            out.append(_worn(item, lang))
        elif item["k"] == "bare":
            out.append(w["bare"].format(by=code(item["p"])))
        elif item["k"] == "call" and not item.get("last") and not _faulty(item):
            out.append(_calls_text(item, names, lang))
    out += _filled(setup, names, lang, out)
    fresh: dict[str, list[str]] = {}
    for path, name in (names or {}).items():
        if re.search(r"\(\)#\d+$", path) and name.isidentifier():
            fresh.setdefault(path[: path.rindex("()#")], []).append(name)
    for path, given in fresh.items():
        if len(given) > 1:
            stem = given[0].rstrip("0123456789")
            out.append(w["s_fresh"].format(x=code(pretty(path)), v=w["and"].join(code(f"{stem}{n}") for n in (1, 2))))
    return [*dict.fromkeys(out), *_steps(setup, names, lang, last, count)]  # 步骤不去重，连着两次“再过2秒”是两回事


def describe(row: dict, lang: str = "zh") -> list[str]:
    """像单元测试的准备部分那样，把一个情形逐条写出来。会影响结果的都写，不省略。"""
    w, names, out = words(lang), row.get("names"), []
    if "@before" in row["knobs"]:
        return _series(row["setup"], names, lang, row["knobs"].get("@call", ""), row["knobs"].get("@together", 1))
    for item in row["setup"]:
        if item["k"] == "call":
            out.append(_calls_text(item, names, lang))
        elif item["k"] == "parsed":
            out.append(_parsed(item, names, lang))
        elif item["k"] == "also":
            out.append(condition(item["p"], item["v"], lang))
        elif item["k"] == "apart":
            out.append(w["differ"].format(a=code(pretty(item["p"])), b=code(pretty(item["with"]))))
        elif item["k"] == "flag":
            out.append(condition(item["p"], {"v": item["v"]}, lang))
        elif item["k"] == "join":
            out.append(w["join"].format(x=code(named(item["by"], names)), v=code(named(f"‹{item['p']}›", names))))
        elif item["k"] == "zone":
            out.append(w["zone"].format(n=item["v"]))
        elif item["k"] == "luck":
            out.append(w["luck_" + item["p"]])
        elif item["k"] == "same":
            out.append(w["same"].format(x=code(pretty(item["p"]))))
        elif item["k"] == "wrap":
            out.append(_worn(item, lang))
        elif item["k"] == "bare":
            out.append(w["bare"].format(by=code(item["p"])))
        elif item["k"] != "full":
            out.append(_is(item, names, lang))
    return [*dict.fromkeys(out), *_filled(row["setup"], names, lang, out), *([condition("@repeat", row["knobs"]["@repeat"], lang)] if "@repeat" in row["knobs"] else [])]


def tell_apart(rows: list[dict], lang: str = "zh") -> list[dict]:
    """布置写出来一模一样、结果却不同的几个情形，把差在哪补上，看的人才知道为什么不一样。"""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(json.dumps(describe(row, lang), ensure_ascii=False), []).append(row)
    for same in groups.values():
        if len({row["base"] for row in same}) < 2:
            continue
        full = [{**row["assumed"], **{k: v for k, v in row["knobs"].items() if not k.startswith("@")}} for row in same]
        for key in dict.fromkeys(k for told in full for k in told):
            if len({json.dumps(told.get(key), sort_keys=True) for told in full}) > 1:
                for row, told in zip(same, full, strict=True):
                    if key in told and "tick" not in told[key] and not (key[0] == "!" and key in row.get("idle", ())):  # 安排了却没走到的故障，不是结果不同的原因
                        row["setup"] = [*row["setup"], {"k": "also", "p": key, "v": told[key]}]
    return rows


def value(spec: dict) -> str:
    v = spec.get("v")
    text = repr(v) if not isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return text if len(text) <= 200 else text[:199] + "…"


def _split_call(path: str):
    """client.post().status_code → (client.post, status_code)"""
    clean, depth, at = pretty(path), 0, -1
    for i, c in enumerate(clean):  # json.loads(open().read())里面的那一对括号，不是最后一次调用
        if c in "([":
            if not depth and clean.startswith("()", i):
                at = i
            depth += 1
        elif c in ")]":
            depth -= 1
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
        return w["edited" if spec == "edit" else "repeat"]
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
    if path.startswith("re.") and ("o" in spec or spec.get("v", 0) is None or isinstance(spec.get("v"), bool)):
        return w["matched" if spec.get("v", 1) else "unmatched"].format(x=code(pretty(path)))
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
    if "x" in spec:
        return w["is"].format(s=code(name), v=code(spec["x"]))
    if "absent" in spec or ("o" in spec and name.endswith("]")):
        box = name[: name.rindex("[")] if name.endswith("]") else name.rpartition(".")[0]
        key = name[name.rindex("[") + 1: -1] if name.endswith("]") else name.rpartition(".")[2]
        return w["no_key" if "absent" in spec else "has_key"].format(b=code(box), k=code(key))
    s = code(name)
    if "o" in spec:
        return w["passed" if "." not in name and "t" not in spec else "true" if _is_flag(name) else "present"].format(s=s)
    if "n" in spec:
        return w["list_empty"].format(s=s) if spec["n"] == 0 else w["list_items"].format(s=s, n=spec["n"])
    if "d" in spec:
        return w["items"].format(s=s, n=spec["size"]) if spec.get("size") else w["list_empty"].format(s=s)
    if spec.get("v", 0) is None:
        return w["omitted"].format(s=s) if spec.get("default") else w["is_none"].format(s=s, none=none)
    return w["is"].format(s=s, v=code(value(spec)))


def usual(path: str, spec: dict, lang: str = "zh") -> str:
    """没有传、用了默认值的参数。"""
    return words(lang)["default"].format(s=_subject({"p": path, **spec}, lang), v=code(value(spec)))


def conditions(deck, index: int) -> list[str]:
    return describe(deck.scenarios[index], deck.lang)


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


def _step(event: list, lang: str, verbose: bool, names: dict | None = None) -> str:
    w = words(lang)
    kind, path, detail = event
    name = called(path, names)
    detail = named(detail, names)
    if kind == "call":
        return w["call"].format(x=code(f"{name}({detail if len(detail) <= 90 else detail[:89] + '…'})") if verbose else code(name))
    if kind in {"sleep", "together"}:
        return w["wait" if kind == "sleep" else kind].format(n=detail)
    if kind == "set":
        return w["set"].format(x=code(name), v=code(detail))
    if kind == "print":
        return w["print"].format(v=code(detail))
    return w[kind].format(x=code(name)) if kind in w else name


ROUNDED = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|(?<![\w.])(-?\d+\.\d{6})(?![\w.])")  # 小数只写到第6位，写满了的多半后面还有


def head(outcome: dict, lang: str = "zh", names: dict | None = None) -> str:
    w = words(lang)
    text = outcome.get("v", "")
    shown = called(text, names) if outcome["o"] == "hang" else named(text, names)
    kind, v = outcome["o"], code(shown)
    if kind == "return" and any(m[1] for m in ROUNDED.finditer(shown)):
        v = w["about"] + v if re.fullmatch(r"-?\d+\.\d{6}", shown) else code(ROUNDED.sub(lambda m: w["about"] + m[1] if m[1] else m[0], shown))
    if kind == "raise" and outcome.get("d"):
        v = code(f"{shown}({named(outcome['d'], names)})")
    if outcome.get("many") and kind == "return":
        return w["apiece"].format(n=outcome["many"], v=v)
    key = {"return": "return", "raise": "raise", "yield": "yield", "loop": "loop", "hang": "stuck"}.get(kind, "failed")
    return w["waits" if key == "stuck" and not text else key].format(v=v)


def _merged(steps: list[str], lang: str) -> list[str]:
    """连着几步一模一样，或者两三步反复出现时，合成一条。"""
    w, out, i = words(lang), [], 0
    while i < len(steps):
        size, times = 1, 1
        for width in (1, 2, 3):
            n = 1
            while steps[i: i + width] == steps[i + width * n: i + width * (n + 1)]:
                n += 1
            if n > 1 and (width == 1 or n > 2) and width * n > size * times:
                size, times = width, n
        part = steps[i: i + size]
        out.append(w["row"].format(s=part[0], n=times) if size == 1 and times > 1 else w["cycle"].format(s=w["and"].join(part), n=times) if times > 1 else part[0])
        i += size * times
    return out


def outcome_view(outcome: dict, lang: str = "zh", verbose: bool = False, logs: bool = False, names: dict | None = None, kept=()) -> dict:
    """names来自情形的布置清单，条件和结果因此用同一套名字。kept是要特意写明没有变化的状态，知道内容的写成{名字: 内容}。"""
    w = words(lang)
    busy = outcome.get("p") or {}
    chain = "earlier" in outcome or "s" in outcome  # 一连串调用里，看几点了不算一步
    steps = [_step(e, lang, verbose, names) for e in outcome["e"] if not (busy and e[0] == "together") and not (chain and e[0] == "call" and pretty(e[1]).rpartition(".")[2].strip("_") in CLOCK)]
    view = {"head": head(outcome, lang, names), "kind": outcome["o"], "steps": [*_merged(steps, lang), *([w["beyond"]] if outcome.get("cut") else [])]}
    if outcome.get("changed"):
        view["changed"] = [w["became" if k.startswith("self.") or k in outcome.get("own", ()) else "changed"].format(k=code(k), v=code(named(v, names))) for k, v in outcome["changed"].items()]
    if kept:
        known = kept if isinstance(kept, dict) else {}
        view["changed"] = [*view.get("changed", []), *(w["stays"].format(k=code(k), v=code(known[k])) if known.get(k) else w["still"].format(k=code(k)) for k in kept)]
    crowd = [*(w["busy"].format(x=code(called(k, names)), n=n) for k, n in busy.items())]
    if side := {n for pair in outcome.get("t", ()) for n in pair}:
        order = [*dict.fromkeys(pretty(e[1]) for e in outcome["e"] if e[0] == "call")]
        shown = [code(called(n, names)) for n in sorted(side, key=lambda n: order.index(n) if n in order else len(order))]
        crowd.append(w["side"].format(x=w["and"].join(shown)))
    if crowd:
        view["changed"] = [*crowd, *view.get("changed", [])]
    if logs:
        view["changed"] = view.get("changed", []) + ([w["logged"].format(k=k, v=code(named(v, names))) for k, v in outcome.get("l", ())] or [w["unlogged"]])
    if outcome.get("again"):
        view["again"] = outcome_view(outcome["again"], lang, verbose, names=names)
    if outcome.get("earlier"):
        view["before"] = _past(outcome["earlier"], lang, names, verbose)
        for name in outcome.get("then", ())[:3]:  # 前几次留下了什么，读的人不用自己推
            text = literal(outcome["prior"][name], names, lang)
            view["before"].append(w["by_then"].format(x=code(name), v=code(text if len(text) <= 160 else text[:159] + "…")))
    return view


def _past(rows: list[dict], lang: str, names: dict | None, verbose: bool = False, limit: int = 8) -> list[str]:
    """前面几次各是什么表现。连着几次一样就合起来说。"""
    w, merged, out, at = words(lang), [], [], 1
    for row in rows:
        text = sentence(outcome_view(row, lang, verbose, names=names), lang)
        if row.get("c"):  # 中间调用的是别的方法，不占第几次的号
            if row["e"] or row["v"] != "None":
                merged.append([code(row["c"] + "()") + ("" if lang == "zh" else " ") + text, 0])
        elif merged and merged[-1][0] == text:
            merged[-1][1] += row["n"]
        else:
            merged.append([text, row["n"]])
    for text, n in merged:
        out.append(text if not n else w["b_one"].format(n=at, t=text) if n == 1 else w["b_all" if at == 1 else "b_range"].format(a=at, b=at + n - 1, n=n, t=text))
        at += n
    return out if len(out) <= limit else [*out[: limit - 2], "……" if lang == "zh" else "...", out[-1]]


def contrast(views: list[dict], outcomes: list[dict], lang: str = "zh", names: dict | None = None) -> list[dict]:
    """几种结果里只要有一种是同时在跑的，其余的也说明白是一次一次来，不让读的人去猜没写的是什么意思。"""
    w = words(lang)
    crowded = [*dict.fromkeys(k for o in outcomes for k in (o.get("p") or {}))]
    beside = {n for o in outcomes for pair in o.get("t", ()) for n in pair}
    for view, outcome in zip(views, outcomes, strict=True):
        made = [pretty(e[1]) for e in outcome["e"] if e[0] == "call"]
        alone = [w["alone"].format(x=code(called(k, names))) for k in crowded if k not in (outcome.get("p") or {}) and made.count(pretty(k)) > 1]
        near = [n for n in dict.fromkeys(made) if n in {pretty(b) for b in beside}]
        if not outcome.get("t") and len(near) > 1:
            alone.append(w["apart"].format(x=w["and"].join(code(called(n, names)) for n in near)))
        if alone:
            view["changed"] = [*alone, *view.get("changed", [])]
    return views


def signature(view: dict) -> str:
    return json.dumps(view, ensure_ascii=False, sort_keys=True)


def sentence(view: dict, lang: str = "zh") -> str:
    """单行文字，用于记录与导出。"""
    w = words(lang)
    steps = view["steps"]
    text = view["head"]
    if steps:
        shown = steps if len(steps) <= 6 else [*steps[:5], w["more"].format(n=len(steps))]
        text = w["and"].join(shown) + w["then"] + text  # 不写成“再调用”，会被听成又调用了一次
    text += "".join(w["comma"] + c for c in view.get("changed", []))
    if view.get("again"):
        return w["round"].format(a=text, b=sentence(view["again"], lang))
    if view.get("before"):
        return w["past"].format(a=w["comma"].join(view["before"]), b=text)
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
