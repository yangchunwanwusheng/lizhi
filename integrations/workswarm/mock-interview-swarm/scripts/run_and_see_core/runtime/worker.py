"""中间进程：看代码、安排情形、整理结论。它自己不执行被核验的代码，执行都交给guard.py。

分析不可信的源码也可能把解释器拖垮，所以连分析都不放在智能体的进程里做。
"""

import asyncio
import itertools
import json
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "engine")]

import child  # noqa: E402
import judge  # noqa: E402
import limits  # noqa: E402
from judge import functions, parameters  # noqa: E402
from mindiff import claims, deck, infer, safe, witness  # noqa: E402
from mindiff.analysis import NotAskable  # noqa: E402
from mindiff.messages import Explained  # noqa: E402
from mindiff.render import difference  # noqa: E402

MEMORY = 1024 * 1024 * 1024
SECONDS = 60
BLOCKED_EXIT, UNLIMITED_EXIT = 77, 78
LETTERS = "abcdefgh"

TEXT = {
    "zh": {
        "holds": "成立", "fails": "不成立", "unclear": "说不准",
        "held": "核对了{matched}种情形，全部对得上。", "broken": "核对了{matched}种情形，{broken}种对不上。",
        "sharp": "代码要是改成别的样子，这个检查看得出来，例如第{line}行：{belief}。",
        "wider": "另外多试了{n}组取值，也都对得上。", "odd": "常见的情形都对得上，但是{call}{actual}，对不上。要是这种输入也算在内，这句话就不成立；不算的话，把它从when里排除再核一次。",
        "crashes": "正常返回的情形都对得上，但有{broken}种情形会直接抛异常，这句话没提到。", "faults": "外部调用正常时都对得上，但有的情形是它出了故障才对不上，这句话没提到故障时怎样。", "bad_types": "自动安排的输入类型不合适，代码当场报错，看不出这句话对不对。用examples写明一两组你关心的输入，再核一次。",
        "thin": "核对了{matched}种情形，都对得上，但这几种分不出对错，不够下结论。用examples写明一两组你关心的输入，再核一次。",
        "negative": "传正数时都对得上，只有传负数时对不上。负数算不算在内，得看这句话本来的意思。", "shaky": "找到的反例再跑一次就对得上了，结果不稳定，不能下结论。",
        "differs": "{call}跑了两遍，两种跑法给出的结果不一样，不能下结论。", "unfinished": "跑完的都对得上，但有的情形没能跑完，不能说全都成立。",
        "nothing_left": "跑过的情形都不适合用来评判这句话。用examples写明一两组你关心的输入，再核一次。",
        "aside_none": "有{n}种情形是直接给参数传None，代码当场报错，或者这句话没法算。这句话没提None，没拿它们来评判。", "aside_memory": "有{n}种情形撞上了这里设的内存上限，不知道在平常的机器上会怎样。",
        "aside_steps": "有{n}种情形跑了很多步还没结束，被停下了，不知道最后会怎样。", "aside_types": "有{n}种情形的参数类型和你给的例子不一样，没拿它们来评判。",
        "crashed": "多试的取值里，{call}会抛出{name}，这句话没提到。", "only_default": "{names}只试过默认值，换成别的值会怎样不知道。",
        "replayed": "其中{n}种另外直接跑了一遍原函数，结果一致。", "steps_text": "跑了很多步还没结束，被停下了", "returns": "返回{name}",
        "stand_in": "函数本身是真跑的。它调用的{names}换成了替身，替身给什么结果写在情形里。",
        "undecorated": "装饰器{names}没有执行，和它有关的说法这里看不出来。",
        "lost": "有{n}组examples没跑成：{why}。", "no_why": "参数和代码对不上",
        "blocked": "代码想做隔离环境不许做的事（{event}），已经拦下，这次的结果不算数。",
        "choose": "没说看哪个函数。可以选：{names}。", "known": "里面有：{names}。", "nothing": "这段代码里没有可以运行的函数。",
        "next": "把这句话写成when和expect，再调用一次。写法见guide。", "limits": "这台机器上没能给隔离进程加上内存和时间上限，没有运行。",
        "answer": "第{n}个回答{given}看不懂。填选项字母，都不是填n，说不准填?，没把握就在字母后面加?，例如b?。",
        "extra": "题已经答完了，多出{n}个回答。", "stale": "代码变了，或者题目已经失效。去掉answers和quiz_id，从头开始。",
        "ask": "这个函数会怎样？", "none": "都不是", "unsure": "说不准",
        "gap": "你想的和代码差在第{line}行。", "maybe": "你想的可能和代码不一样，最可疑的是第{line}行。", "aligned": "你想的和代码对得上。",
        "vague": "这几次回答没有指向同一处，还说不清差在哪。",
        "rule": "{which}算不出来：{why}。说法要写成只用参数名就能算出返回值的表达式；说的是调用了几次、有没有报错的，改用check_code_claim核对其中一句。", "same_rule": "试了{tried}组输入，两种说法算出来都一样，分不开。",
        "split": "拿{call}去跑就能分清：甲说{a}，乙说{b}，实际{actual}。", "a": "甲对得上。", "b": "乙对得上。", "neither": "两种说法都对不上。",
        "mixed": "有的情形甲对，有的情形乙对。", "unread": "输入跑不起来，没有拿到实际结果。", "raises": "抛出{name}",
    },
    "en": {
        "holds": "holds", "fails": "does not hold", "unclear": "cannot tell",
        "held": "Checked {matched} cases; all of them agree.", "broken": "Checked {matched} cases; {broken} of them disagree.",
        "sharp": "The check would notice if the code were different, for example on line {line}: {belief}.",
        "wider": " {n} more inputs were tried and agree too.", "odd": "The usual cases agree, but {call} {actual}, which does not. If such input counts, the statement is false; if not, exclude it in when and check again.",
        "crashes": "Whenever it returns normally it agrees, but {broken} cases raise an exception the statement does not mention.", "faults": "It agrees whenever the outside calls work. It disagrees only in cases where one of them fails, which the statement does not mention.", "bad_types": "The inputs chosen automatically have the wrong types and the code fails at once, so nothing can be said. Give one or two inputs you care about in examples and check again.",
        "thin": "All {matched} cases agree, but they cannot tell a true statement from a false one. Give one or two inputs you care about in examples and check again.",
        "negative": "It agrees for non-negative numbers and disagrees only when a negative number is passed. Whether that counts depends on what the statement means.", "shaky": "The counterexample agreed when it was run again, so the result is unstable and there is no verdict.",
        "differs": "{call} was run in two ways and gave different results, so there is no verdict.", "unfinished": "Every finished case agrees, but some cases could not finish, so it cannot be said to always hold.",
        "nothing_left": "None of the cases is a fair test of this statement. Give one or two inputs you care about in examples and check again.",
        "aside_none": "{n} cases pass None directly and the code fails at once. The statement does not mention None, so they were not counted.", "aside_memory": "{n} cases hit the memory limit set here; what happens on an ordinary machine is unknown.",
        "aside_steps": "{n} cases were stopped after many steps without finishing; how they end is unknown.", "aside_types": "{n} cases use argument types different from your examples and were not counted.",
        "crashed": "Among the extra inputs, {call} raises {name}, which the statement does not mention.", "only_default": "{names}: only the default value was tried; other values are unknown.",
        "replayed": "{n} of them were also run directly on the original function, with the same result.", "steps_text": "stopped after many steps without finishing", "returns": "returns {name}",
        "stand_in": "The function itself really ran. {names} were replaced by stand-ins; what they returned is written in each case.",
        "undecorated": "The decorators {names} did not run, so nothing here speaks about them.",
        "lost": "{n} of the examples did not run: {why}.", "no_why": "the arguments do not fit the code",
        "blocked": "The code tried something the sandbox forbids ({event}). It was stopped, so this run does not count.",
        "choose": "Which function? Choose one of: {names}.", "known": " It has: {names}.", "nothing": "There is no function to run in this code.",
        "next": "Write the statement as when and expect, then call again. See guide.", "limits": "Memory and time limits could not be set on this machine, so nothing was run.",
        "answer": "Answer {n}, {given}, is not valid. Use an option letter, n for none of these, ? for not sure, or a letter with ? when guessing, such as b?.",
        "extra": "The questions are finished; {n} answers are left over.", "stale": "The code changed or the quiz expired. Drop answers and quiz_id and start again.",
        "ask": "What does this function do?", "none": "none of these", "unsure": "not sure",
        "gap": "Your picture and the code differ on line {line}.", "maybe": "Your picture may differ from the code. Line {line} is the most likely spot.", "aligned": "Your picture matches the code.",
        "vague": "The answers do not point to a single spot, so there is no verdict yet.",
        "rule": "{which} cannot be evaluated: {why}. A rule must be an expression over the parameter names that gives the return value. For how many calls are made or whether it raises, check one of the two statements with check_code_claim.", "same_rule": "Tried {tried} inputs; both rules give the same answer on all of them.",
        "split": "{call} tells them apart: A says {a}, B says {b}, the code {actual}.", "a": "A fits.", "b": "B fits.", "neither": "Neither rule fits.",
        "mixed": "A fits some cases and B fits others.", "unread": "The input could not be run, so there is no actual result.", "raises": "raises {name}",
    },
}


class Blocked(RuntimeError):
    """代码碰了不许碰的东西。"""


class Refused(ValueError):
    """参数不对，原话退回给调用方。"""


async def isolated(_source: str, task: dict, seconds: float) -> dict:
    """把一次执行交给加了锁的进程。"""
    job = child.Child(HERE / "guard.py", deck.RUNNER, seconds=seconds, most=deck.OUTPUT_LIMIT)
    task = {"by": judge.deadline(seconds), **task}
    try:
        code, raw = job.run(json.dumps(task, ensure_ascii=False).encode("utf-8"))
    except child.ChildFailed as error:
        raise NotAskable("too_slow" if error.why == "timeout" else "crashed") from error
    if code == BLOCKED_EXIT:
        raise Blocked(raw.rpartition(b"\n")[2].decode("utf-8", "replace"))
    if code == UNLIMITED_EXIT:
        raise limits.Unlimited()
    if code or not raw:
        raise NotAskable("crashed")
    return json.loads(raw)


async def straight(task: dict) -> list[dict]:
    """绕开分析代码直接跑几次，用来对账。跑不成就当没有这份对账，不影响别的。"""
    try:
        code, raw = child.Child(HERE / "guard.py", HERE / "direct.py", seconds=8, most=deck.OUTPUT_LIMIT).run(json.dumps(task).encode("ascii"))
    except child.ChildFailed:
        return []
    if code == UNLIMITED_EXIT:
        raise limits.Unlimited()
    return [] if code or not raw else json.loads(raw)


def entry_of(ask: dict, say: dict) -> str:
    """写成pay()、shop.pay的也认得。没写时，只有一个函数才替它选。"""
    known, name = functions(ask["source"]), ask["function"].strip().removesuffix("()")
    if not known or name in known:
        return name
    if name:
        near = [k for k in known if k.rpartition(".")[2] == name.rpartition(".")[2]]
        if len(near) == 1:
            return near[0]
        return name if not near else _choose(near, say)
    public = [k for k in known if not k.rpartition(".")[2].startswith("_")] or list(known)
    return public[0] if len(public) == 1 else _choose(public, say)


def _choose(names: list[str], say: dict) -> str:
    raise Refused(say["choose"].format(names="、".join(names[:20])) if names else say["nothing"])


def bench_text(bench: claims.Bench, key: str, **filled) -> str:
    return TEXT[bench.lang][key].format(**filled)


def case(bench: claims.Bench, item: dict) -> dict:
    """一个情形：给了什么、实际怎样、怎样再现。"""
    row = bench.scenarios[item["scenario"]]
    outcome, args = bench.outcomes[row["base"]], judge.given(bench, row)
    out = {"given": [*item["conditions"], *item["defaults"]], "actual": item["text"] if outcome["o"] != "loop" else bench_text(bench, "steps_text")}
    if item.get("remark"):
        out["note"] = item["remark"]
    if args is not None and len(call := judge.spelled(bench, args)) <= 400 and row["knobs"].keys().isdisjoint({"@repeat", "@before", "@call", "@together"}):
        out["call"] = call
    return {**out, "replay": item["knobs"]}


def notes(bench: claims.Bench, say: dict) -> list[str]:
    out = []
    if names := bench.names()["calls"]:
        out.append(say["stand_in"].format(names="、".join(names[:8])))
    if bench.skipped:
        out.append(say["undecorated"].format(names="、".join(bench.skipped[:4])))
    return out


async def prepared(ask: dict, say: dict) -> tuple[claims.Bench, list[str]]:
    """跑一遍常见的情形，再加上自己安排的几组。"""
    entry = entry_of(ask, say)
    bench = await claims.build_bench(ask["source"], entry, ask["lang"])
    remarks = notes(bench, say)
    if wishes := ask.get("examples") or []:
        rows = [w["replay"] if isinstance(w.get("replay"), dict) else claims.plan(bench, w) for w in wishes]
        found = await claims.perform(bench, rows)
        if lost := len(rows) - len(found["scenarios"]):
            remarks.append(say["lost"].format(n=lost, why=found["why"] or say["no_why"]))
        bench = claims.extend(bench, found)
    return bench, remarks


async def claim(ask: dict, say: dict) -> dict:
    """核验一句话。没写expect时，先把这个函数的样子摆出来。"""
    bench, remarks = await prepared(ask, say)
    out = {"function": bench.entry, "line": bench.origin_line}
    if not ask["expect"]:
        shown = [i for i, row in enumerate(bench.scenarios) if row.get("mine")]
        shown += [i for i in witness.landscape(bench, 10) if i not in shown]
        names = bench.names()
        return {**out, "parameters": list(parameters(ask["source"], bench.entry)), "outside_calls": names["calls"], "seen_values": names["inputs"],
                "behaviours": [case(bench, claims.example(bench, i)) for i in shown[:10]], "notes": remarks, "next": say["next"], "guide": claims.GUIDE}
    got = await judge.judge(bench, ask["when"], ask["expect"], ask.get("examples") or [], straight)
    return {**out, **_verdict(got, ask, say), "notes": [*remarks, *_set_aside(got, say)]}


def _verdict(got: dict, ask: dict, say: dict) -> dict:
    """结论写成给人看的话。"""
    result, bench, verdict = got["result"], got["bench"], got["verdict"]
    out = {"verdict": verdict, "verdict_text": say[verdict], "checked": {"when": ask["when"], "expect": ask["expect"]},
           "cases_run": got["ran"], "cases_checked": result["matched"], "cases_against": result["broken"]}
    if got["why"] == "held":
        first = result["killed"][0] if result["killed"] else None
        told = say["held"].format(**result) + (say["wider"].format(n=got["wide"]) if got.get("wide") else "")
        out["summary"] = told + (say["sharp"].format(line=bench.origin_line + first["line"] - 1, belief=first["belief"]) if first else "")
    elif got["why"] == "message":
        out["summary"] = result["message"]
    elif got["why"] == "odd":
        args, kind, value = got["odd"][0]
        out["summary"] = say["odd"].format(call=judge.spelled(bench, args), actual=say["returns" if kind == "return" else "raises"].format(name=value))
        out["odd_cases"] = [{"call": judge.spelled(bench, a), "actual": say["returns" if k == "return" else "raises"].format(name=v)} for a, k, v in got["odd"]]
    else:
        out["summary"] = say[got["why"]].format(**{**result, "call": got.get("call", "")})
    if got["examples"]:
        out["counterexamples" if verdict == "fails" else "look_at"] = [case(bench, e) for e in got["examples"]]
    return out


def _set_aside(got: dict, say: dict) -> list[str]:
    """哪些情形没拿来评判、为什么。"""
    out = [say["aside_" + reason].format(n=n) for reason, n in got["dropped"].items()]
    if got["crashed"]:
        args, name = got["crashed"][0]
        out.append(say["crashed"].format(call=judge.spelled(got["bench"], args), name=name))
    if got["bench"].scenarios and (names := judge.only_default(got["bench"])):
        out.append(say["only_default"].format(names="、".join(names)))
    if got["replayed"]:
        out.append(say["replayed"].format(n=got["replayed"]))
    return out


def _option(view: dict) -> str:
    steps = view["steps"]
    told = [" → ".join(steps if len(steps) <= 8 else [*steps[:7], f"…（{len(steps)}）"])] if steps else []
    told += [view["head"], *view.get("changed", [])]
    return "；".join(told) + (" ／ " + _option(view["again"]) if view.get("again") else "")


async def predict(ask: dict, say: dict) -> dict:
    """先猜再跑。每次从头重放已有的回答，不在这里存状态。标准答案在deck里，由调用方保管，不给智能体看。"""
    pack = deck.Deck.load(ask["deck"]) if ask.get("deck") else await deck.build_deck(ask["source"], entry_of(ask, say), ask["lang"])
    quiz = sha256(json.dumps({**pack.dump(), "ms": 0}, sort_keys=True).encode()).hexdigest()[:16]
    if ask["quiz_id"] != quiz and (ask["quiz_id"] or ask["answers"]):
        raise Refused(say["stale"])
    state = infer.Diagnosis()
    for n, given in enumerate(ask["answers"], 1):
        question = infer.next_question(pack, state)
        if question is None:
            raise Refused(say["extra"].format(n=len(ask["answers"]) - n + 1))
        text = str(given).strip().lower().replace("？", "?")
        letter, ids = text.rstrip("?"), [o["id"] for o in question["options"]]
        if text == "?":
            choice = infer.UNSURE
        elif letter == "n":
            choice = infer.NONE
        elif len(letter) == 1 and letter in LETTERS[: len(ids)]:
            choice = ids[LETTERS.index(letter)]
        else:
            raise Refused(say["answer"].format(n=n, given=str(given)[:20]))
        infer.submit(pack, state, question["scenario"], choice, not text.endswith("?") or text == "?")
    out = {"deck": pack.dump(), "quiz_id": quiz, "function": pack.entry, "line": pack.origin_line, "answered": len(state.answers)}
    if question := infer.next_question(pack, state):
        options = {LETTERS[i]: _option(o) for i, o in enumerate(question["options"])}
        return {**out, "done": False, "number": question["number"], "given": question["conditions"], "question": say["ask"], "options": {**options, "n": say["none"], "?": say["unsure"]}}
    return {**out, "done": True, **_diagnosis(pack, state.answers, say)}


def _diagnosis(pack: deck.Deck, answers: list[dict], say: dict) -> dict:
    result, past, seen = infer.verdict(pack, answers), infer.history(pack, answers), infer.coverage(pack, answers)
    wrong = [{"given": h["conditions"], "said": h["said_text"], "actual": h["real_text"]} for h in past if not h["matched"] and h["choice"] != infer.UNSURE]
    out = {"wrong_answers": wrong, "misreadings_ruled_out": f"{seen['ruled_out']}/{seen['total']}"}
    if result["kind"] != "gap":
        return {"result": "matches" if result["kind"] == "aligned" else "unclear", "summary": say["aligned" if result["kind"] == "aligned" else "vague"], **out}
    v = pack.variant(result["variant"])
    line = pack.origin_line + v["line"] - 1
    marks = {"same": "  ", "mine": "- ", "real": "+ "}
    return {"result": "differs", "sure": result["firm"], "at_line": line, "summary": say["gap" if result["firm"] else "maybe"].format(line=line),
            "you_think": v["belief"], "code_does": v["fact"], "diff": [marks[r["kind"]] + r["text"] for r in difference(pack.body(), pack.body(v["id"]), 2)], **out}


def _told(value, say: dict) -> str:
    return say["raises"].format(name=value[1]) if isinstance(value, tuple) and len(value) == 2 and value[0] == "raises" else repr(value)


async def decide(ask: dict, say: dict) -> dict:
    """找一组让两种说法给出不同答案的输入，再拿它去跑，看谁对得上。"""
    entry = entry_of(ask, say)
    bench = await claims.build_bench(ask["source"], entry, ask["lang"])
    needed, trees = parameters(bench.text, entry), {}
    for which in ("rule_a", "rule_b"):
        try:
            trees[which] = safe.read(ask[which], frozenset(needed))
        except (safe.Refused, SyntaxError, ValueError, RecursionError) as error:
            raise Refused(say["rule"].format(which=which, why=getattr(error, "msg", "") or " ".join(map(str, error.args)))) from error
    used = [n for n in needed if any(n in t.used for t in trees.values())]
    values = judge.values(bench, *trees.values())
    base = {n: values[n][0] for n, must in needed.items() if values[n] and must}
    pools = [values[n][:24] for n in used]
    while len(pools) > 1 and _size(pools) > 4000:
        widest = max(range(len(pools)), key=lambda i: len(pools[i]))
        pools[widest] = pools[widest][:-1]
    tried, apart, why = 0, [], ""
    for picked in itertools.product(*pools):
        given = {**base, **dict(zip(used, picked, strict=True))}
        try:
            says = [safe.run(trees[w], given.get) for w in ("rule_a", "rule_b")]
        except (ArithmeticError, LookupError, TypeError, ValueError, AttributeError, RecursionError, safe.Overrun) as error:
            why = f"{type(error).__name__}: {error}"
            continue
        tried += 1
        if not any(s is safe.ANY for s in says) and not safe.same(*says):
            apart.append((sum(p != pool[0] for p, pool in zip(picked, pools, strict=True)), len(repr(picked)), len(apart), given, says))
    if not tried:
        raise Refused(say["rule"].format(which="rule_a / rule_b", why=why or "-"))
    out = {"function": entry, "line": bench.origin_line, "inputs_tried": tried}
    if not apart:
        return {**out, "fits": "unclear", "summary": say["same_rule"].format(tried=tried), "cases": [], "notes": notes(bench, say)}
    chosen = [(given, says) for *_, given, says in sorted(apart, key=lambda a: a[:3])[:3]]
    rows = []
    for given, says in chosen:
        found = await claims.perform(bench, [claims.plan(bench, {"args": given})])
        rows.append(_judged(bench, found, given, says, [ask["rule_a"], ask["rule_b"]], say))
    ran = {r["fits"] for r in rows} - {"unclear"}
    fits = ran.pop() if len(ran) == 1 else "mixed" if ran else "unclear"
    first = next((r for r in rows if r["fits"] != "unclear"), rows[0])
    told = say["split"].format(call=first["call"], a=first["a_says"], b=first["b_says"], actual=first["actual"]) if first["fits"] != "unclear" else say["unread"]
    return {**out, "fits": fits, "summary": told + (say[fits] if fits != "unclear" else ""), "cases": rows, "notes": notes(bench, say)}


def _size(pools: list[list]) -> int:
    total = 1
    for pool in pools:
        total *= len(pool)
    return total


def _judged(bench: claims.Bench, found: dict, given: dict, says: list, rules: list[str], say: dict) -> dict:
    row = {"call": f"{bench.entry}({', '.join(f'{k}={v!r}' for k, v in given.items())})", "a_says": _told(says[0], say), "b_says": _told(says[1], say)}
    if not found["scenarios"]:
        return {**row, "actual": "-", "fits": "unclear"}
    ran = replace(claims.extend(bench, found), scenarios=claims.extend(bench, found).scenarios[len(bench.scenarios):])
    right = []
    for said, rule in zip(says, rules, strict=True):
        expect = f'raised == "{said[1]}"' if isinstance(said, tuple) and said[:1] == ("raises",) else f"result == ({rule})"
        right.append(claims.check(ran, "mine", expect)["status"] != "refuted")
    return {**row, "actual": claims.example(ran, 0)["text"], "fits": {(True, False): "a", (False, True): "b", (False, False): "neither"}.get(tuple(right), "unclear")}


def answer(ask: dict) -> dict:
    say = TEXT[ask["lang"]]
    try:
        return asyncio.run({"claim": claim, "predict": predict, "decide": decide}[ask["action"]](ask, say))
    except NotAskable as error:
        if error.key in {"not_found", "syntax", "unparsable", "too_big"}:
            known = "、".join(list(functions(ask["source"]))[:20]) if error.key == "not_found" else ""
            return {"error": error.text(ask["lang"]) + (say["known"].format(names=known) if known else "")}
        return {"stuck": error.text(ask["lang"])}
    except Explained as error:
        return {"error": error.text(ask["lang"])}
    except Refused as error:
        return {"error": str(error)}
    except Blocked as error:
        return {"stuck": say["blocked"].format(event=error)}
    except limits.Unlimited:
        return {"error": say["limits"]}


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    ask = json.loads(sys.stdin.read())
    try:
        limits.apply(MEMORY, SECONDS, alone=False)
        deck.use_executor(isolated)
        out = answer(ask)
    except limits.Unlimited:
        out = {"error": TEXT[ask["lang"]]["limits"]}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False, default=str).encode("utf-8", "backslashreplace"))


if __name__ == "__main__":
    main()
