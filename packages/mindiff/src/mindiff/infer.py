"""根据几次押注，推断提问对象心里的代码更像哪一版。

假设空间包括：和原代码一致、目录里的各种误解、以及“都不是”。每次押注按贝叶斯规则更新，允许手滑。
下一题选能最大程度区分剩余假设的场景。没有足够证据时如实说不确定。
"""

import ast
import hashlib
import math
import re
from dataclasses import dataclass, field

from mindiff.deck import Deck
from mindiff.messages import Explained
from mindiff.render import conditions, contrast, outcome_view, sentence, signature, words

SELF, OTHER = "@same", "@other"
PRIOR_SELF, PRIOR_OTHER = 0.5, 0.06
SLIP = {"sure": 0.07, "guess": 0.3}
MAX_QUESTIONS = 7
MIN_QUESTIONS = 3
MAX_OPTIONS = 4
WORDY = 200  # 一个选项超过这么多字，一眼看不完
ENDS = r"(?:start\w*|begin\w*|low|lo|left)", r"(?:end\w*|finish\w*|stop|high|hi|right)"
UNSURE, NONE = "unsure", "none"


@dataclass
class Diagnosis:
    """answers里只存选择，后验每次重新计算，便于恢复和复核。"""

    answers: list[dict] = field(default_factory=list)
    focus: str = ""
    """只想再验某一类误解时填类别，例如隔天换个函数再问一次。"""


def priors(deck: Deck) -> dict[str, float]:
    total = sum(v["weight"] for v in deck.variants) or 1.0
    share = 1 - PRIOR_SELF - PRIOR_OTHER
    out = {SELF: PRIOR_SELF, OTHER: PRIOR_OTHER}
    for v in deck.variants:
        out[v["id"]] = share * v["weight"] / total
    return out


def _outcome_of(deck: Deck, scenario: int, hypothesis: str) -> int | None:
    if hypothesis == OTHER:
        return None
    row = deck.scenarios[scenario]
    return row["base"] if hypothesis == SELF else row["cells"].get(hypothesis, row["base"])


def expected_choice(deck: Deck, scenario: int, mind: str, options: list[int]):
    """心里是这一版代码的人，面对这几个选项会怎么选。"""
    outcome = _outcome_of(deck, scenario, mind)
    return outcome if outcome in options else NONE


def posterior(deck: Deck, answers: list[dict]) -> dict[str, float]:
    belief = priors(deck)
    for item in answers:
        if item["choice"] == UNSURE:
            continue
        slip = SLIP["sure" if item.get("sure", True) else "guess"]
        options = item["options"]
        size = len(options) + 1
        for name in belief:
            if name == OTHER:
                belief[name] *= 1 / size
                continue
            outcome = _outcome_of(deck, item["scenario"], name)
            expected = outcome if outcome in options else NONE
            belief[name] *= (1 - slip) if expected == item["choice"] else slip / (size - 1)
        total = sum(belief.values()) or 1.0
        belief = {k: v / total for k, v in belief.items()}
    return belief


def _heat(p: float) -> float:
    return p * math.log2(p) if p > 0 else 0.0


def _once(deck: Deck, make, scenario: int):
    """情形怎么说、读起来多费劲，同一副牌里只算一次。"""
    memo = vars(deck).setdefault("_memo", {})
    if (make, scenario) not in memo:
        memo[make, scenario] = make(deck, scenario)
    return memo[make, scenario]


def _told(deck: Deck, scenario: int) -> tuple[str, ...]:
    return tuple(conditions(deck, scenario))


def _classes(deck: Deck, scenario: int, belief: dict[str, float]) -> dict[int, float]:
    mass: dict[int, float] = {}
    for name, p in belief.items():
        outcome = _outcome_of(deck, scenario, name)
        if outcome is not None:
            mass[outcome] = mass.get(outcome, 0.0) + p
    return mass


def _gain(deck: Deck, scenario: int, belief: dict[str, float], heat: dict[str, float], known: tuple[float, float]) -> float:
    """问完这一题，不确定性预计减少多少。会选同一个结果的几种理解并在一起算，不必逐种过一遍。

    heat是每种理解的p·log2(p)，known是除“都不是”之外全部理解的概率之和与heat之和。
    """
    row = deck.scenarios[scenario]
    base = row["base"]
    mass, warm = {base: known[0]}, {base: known[1]}
    for name, outcome in row["cells"].items():
        if outcome != base:
            mass[outcome], warm[outcome] = mass.get(outcome, 0.0) + belief[name], warm.get(outcome, 0.0) + heat[name]
            mass[base], warm[base] = mass[base] - belief[name], warm[base] - heat[name]
    if len(mass) < 2:
        return 0.0
    size = len(mass) + 1
    hit, miss, blind = 1 - SLIP["sure"], SLIP["sure"] / (size - 1), 1 / size
    lost = belief[OTHER] * blind
    after = 0.0
    for outcome, inside in mass.items():
        outside, total = known[0] - inside, inside * hit + (known[0] - inside) * miss + lost
        spread = hit * warm[outcome] + inside * _heat(hit) + miss * (known[1] - warm[outcome]) + outside * _heat(miss) + _heat(lost)
        after += _heat(total) - spread
    return -known[1] - heat[OTHER] - after


def _long(deck: Deck, scenario: int) -> float:
    """要读的字有多少：条件多长，动作有几步，选项有多宽。"""
    row = deck.scenarios[scenario]
    outcome = deck.outcomes[row["base"]]
    length = len(outcome["e"]) + (len(outcome["again"]["e"]) if outcome.get("again") else 0)
    options = {row["base"], *row["cells"].values()}
    wide = max((sum(len(e[2]) for e in deck.outcomes[o]["e"][:8]) + len(deck.outcomes[o].get("v", "")) for o in options), default=0)
    told = sum(map(len, _once(deck, _told, scenario)))
    return 0.02 * max(0, length - 3) + 0.0004 * min(wide, 900) + 0.002 * max(0, min(told, 160) - 45)


def _readable(deck: Deck, scenario: int, asked: int = 0) -> float:
    """惩罚读起来费劲的场景。开头几题尤其要简单，先易后难。"""
    return (0.2, 0.13, 0.09)[min(asked, 2)] * deck.scenarios[scenario]["cost"] + _once(deck, _long, scenario)


def _figures(deck: Deck, scenario: int) -> tuple[str, list[str]]:
    """条件里去掉数以后的样子，和去掉的那些数。"""
    text = "\n".join(_once(deck, _told, scenario))
    return re.sub(r"-?\d+(?:\.\d+)?", "#", text), re.findall(r"-?\d+(?:\.\d+)?", text)


def _echoes(deck: Deck, scenario: int, asked: set[int]) -> int:
    """问过的情形里，有几个和它只差一两个数。读起来像同一题又出了一遍。"""
    shape, figures = _once(deck, _figures, scenario)
    past = [_once(deck, _figures, i) for i in asked]
    return sum(shape == s and sum(a != b for a, b in zip(figures, f, strict=True)) <= 2 for s, f in past)


def _wordy(deck: Deck, scenario: int) -> bool:
    row = deck.scenarios[scenario]
    views = [outcome_view(deck.outcomes[o], deck.lang, names=row["names"]) for o in dict.fromkeys([row["base"], *row["cells"].values()])]
    if len({signature(v) for v in views}) < len(views):
        views = [outcome_view(deck.outcomes[o], deck.lang, verbose=True, names=row["names"]) for o in dict.fromkeys([row["base"], *row["cells"].values()])]
    return any(len(sentence(v, deck.lang)) > WORDY for v in views)


def _backwards(deck: Deck, scenario: int) -> bool:
    """一段的结尾排在开头前面。代码里写着start、end这样的名字时才看。"""
    text = "\n".join(_once(deck, _told, scenario))
    first, last = ENDS
    pairs = re.findall(rf"\b{first}['`]?\W{{1,4}}(-?\d+(?:\.\d+)?)\b.{{0,40}}?\b{last}['`]?\W{{1,4}}(-?\d+(?:\.\d+)?)", text, re.S)
    if re.search(rf"\b{first}\s*,\s*{last}\b", deck.text):
        pairs += re.findall(r"[\[(](-?\d+(?:\.\d+)?), (-?\d+(?:\.\d+)?)[\])]", text)
    return any(float(a) > float(b) for a, b in pairs)


def _suspects(deck: Deck, family: str) -> list[str]:
    return [v["id"] for v in deck.variants if family == v["family"] or any(family == m["family"] for m in v["same"])]


def _tempting(deck: Deck, scenario: int, suspects: list[str]) -> set[int]:
    """在这个场景里，抱着这类误解的人会选的结果。"""
    cells = deck.scenarios[scenario]["cells"]
    return {cells[v] for v in suspects if v in cells}


def recheck(deck: Deck, answers: list[dict], family: str) -> bool | None:
    """只看一类误解。选了误解版的结果就是又错了，两次避开才算过关，问完仍没碰到就不下结论。"""
    suspects = _suspects(deck, family)
    asked = {a["scenario"] for a in answers}
    hits = 0
    for item in answers:
        trap = _tempting(deck, item["scenario"], suspects)
        if not trap or item["choice"] == UNSURE:
            continue
        if item["choice"] in trap:
            return False
        hits += item["choice"] == deck.scenarios[item["scenario"]]["base"]
    if hits >= 2:
        return True
    left = any(_tempting(deck, i, suspects) for i in range(len(deck.scenarios)) if i not in asked)
    return True if hits and not left else None


def pick(deck: Deck, answers: list[dict], strategy: str = "informative", rng=None, focus: str = "", belief: dict[str, float] | None = None) -> int | None:
    """下一题问哪个情形。belief是posterior(deck, answers)，已经算过就传进来。"""
    belief = belief or posterior(deck, answers)
    asked = {a["scenario"] for a in answers}
    asked_text = {_once(deck, _told, i) for i in asked}
    pool = [i for i in range(len(deck.scenarios)) if i not in asked]
    if focus:
        suspects = _suspects(deck, focus)
        pool = [i for i in pool if _tempting(deck, i, suspects)]
    if strategy == "random":
        pool = [i for i in pool if len(_classes(deck, i, belief)) > 1]
        return rng.choice(pool) if pool else None
    heat = {name: _heat(p) for name, p in belief.items()}
    known = sum(p for name, p in belief.items() if name != OTHER), sum(h for name, h in heat.items() if name != OTHER)
    scored = []
    for i in pool:
        gain = _gain(deck, i, belief, heat, known)
        if gain > 0.004 or focus:
            scored.append((gain - _readable(deck, i, len(answers)), gain, i))
    scored.sort(reverse=True)
    spare = []
    for score, gain, i in scored:
        if spare and gain < max(0.02, spare[0][2] * 0.3):
            continue  # 剩下的问了也分不出多少，不如问那道读着差一点的
        if _once(deck, _told, i) in asked_text:
            continue
        echoes = _echoes(deck, i, asked)
        if echoes > 1 and not focus:
            continue  # 只换了数，已经问过两遍。没有别的可问就到此为止
        flaws = bool(echoes) + _once(deck, _backwards, i) + _once(deck, _wordy, i)
        if not flaws:
            return i
        spare.append((flaws, -score, gain, i))
    return min(spare)[3] if spare else None


def options_for(deck: Deck, scenario: int, belief: dict[str, float], must: set[int] = frozenset()) -> list[int]:
    """选项全部来自真实执行。原代码的结果必定在内，次序固定但与对错无关。"""
    mass = _classes(deck, scenario, belief)
    base = deck.scenarios[scenario]["base"]
    ranked = sorted(mass, key=lambda o: (o != base, o not in must, -mass[o]))[:MAX_OPTIONS]
    return sorted(ranked, key=lambda o: (hash_text(f"{deck.source_hash}{scenario}{o}")))


def hash_text(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:12], 16)


def question(deck: Deck, scenario: int, answers: list[dict], focus: str = "") -> dict:
    must = _tempting(deck, scenario, _suspects(deck, focus)) if focus else frozenset()
    options = options_for(deck, scenario, posterior(deck, answers), must)
    names = deck.scenarios[scenario]["names"]
    views = [outcome_view(deck.outcomes[o], deck.lang, names=names) for o in options]
    if len({signature(v) for v in views}) < len(views):
        views = [outcome_view(deck.outcomes[o], deck.lang, verbose=True, names=names) for o in options]
    contrast(views, [deck.outcomes[o] for o in options], deck.lang, names)
    return {
        "scenario": scenario, "number": len(answers) + 1, "conditions": conditions(deck, scenario),
        "options": [{"id": o, **v} for o, v in zip(options, views, strict=True)],
    }


def next_question(deck: Deck, state: Diagnosis) -> dict | None:
    if state.focus:
        if recheck(deck, state.answers, state.focus) is not None or len(state.answers) >= MAX_QUESTIONS:
            return None
    elif verdict(deck, state.answers, final=False) is not None:
        return None
    scenario = pick(deck, state.answers, focus=state.focus)
    return None if scenario is None else question(deck, scenario, state.answers, state.focus)


def submit(deck: Deck, state: Diagnosis, scenario: int, choice, sure: bool = True) -> None:
    shown = question(deck, scenario, state.answers, state.focus)
    ids = [o["id"] for o in shown["options"]]
    if choice not in (*ids, UNSURE, NONE):
        raise Explained("bad_choice")
    if any(a["scenario"] == scenario for a in state.answers):
        raise Explained("asked")
    state.answers.append({"scenario": scenario, "options": ids, "choice": choice, "sure": bool(sure)})


def _support(deck: Deck, answers: list[dict], vid: str) -> tuple[list[int], list[int]]:
    """哪些押注偏离真实结果又符合这版理解，哪些押注与它矛盾。"""
    agree, clash = [], []
    for n, item in enumerate(answers):
        if item["choice"] == UNSURE:
            continue
        real = deck.scenarios[item["scenario"]]["base"]
        expected = _outcome_of(deck, item["scenario"], vid)
        expected = expected if expected in item["options"] else NONE
        if item["choice"] == expected and expected != real:
            agree.append(n)
        elif item["choice"] != expected:
            clash.append(n)
    return agree, clash


def verdict(deck: Deck, answers: list[dict], *, final: bool = True) -> dict | None:
    """返回None表示还需要继续问。"""
    belief = posterior(deck, answers)
    return judge(deck, answers, belief, final or len(answers) >= MAX_QUESTIONS or pick(deck, answers, belief=belief) is None)


def judge(deck: Deck, answers: list[dict], belief: dict[str, float], ended: bool) -> dict | None:
    """belief是到目前为止的判断，ended表示没有题可问了。"""
    decided = [a for a in answers if a["choice"] != UNSURE]
    ranked = sorted((k for k in belief if k not in {SELF, OTHER}), key=lambda k: -belief[k])
    best = ranked[0] if ranked else None
    wrong = [n for n, a in enumerate(answers) if a["choice"] not in (UNSURE, deck.scenarios[a["scenario"]]["base"])]
    if best is not None:
        agree, clash = _support(deck, answers, best)
        strong = belief[best] >= 0.72 and len(agree) >= 2
        if strong or (ended and agree and belief[best] >= 0.42 and belief[best] > belief[SELF] and len(agree) > len(clash)):
            return {"kind": "gap", "variant": best, "confidence": round(belief[best], 3), "evidence": agree, "against": clash,
                    "firm": len(agree) >= 2 and belief[best] >= 0.72,
                    "rivals": [k for k in ranked[1:4] if belief[k] >= 0.08]}
    if belief[SELF] >= 0.9 and len(decided) >= MIN_QUESTIONS and not (wrong and len(answers) < 5):
        return {"kind": "aligned", "confidence": round(belief[SELF], 3), "slips": wrong}
    if not ended:
        return None
    if belief[SELF] >= 0.6 and len(decided) >= 2:
        return {"kind": "aligned", "confidence": round(belief[SELF], 3), "slips": wrong}
    return {"kind": "unclear", "confidence": round(max(belief.values()), 3), "slips": wrong, "rivals": [k for k in ranked[:3] if belief[k] >= 0.05]}


def statement_lines(deck: Deck) -> list[int]:
    """按语句的起始行列出函数体，跳过定义、注释和说明文字。"""
    return sorted({
        deck.origin_line + node.lineno - deck.first_line
        for node in ast.walk(ast.parse(deck.text))
        if isinstance(node, (ast.stmt, ast.ExceptHandler)) and deck.first_line <= node.lineno <= deck.last_line
        and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
    })


def coverage(deck: Deck, answers: list[dict]) -> dict:
    """按代码行汇总。答对过能把某种误解区分开的题，才算排除了它。没把握的、说不准的都不算。"""
    after = posterior(deck, answers)
    rows = []
    for v in deck.variants:
        proof, tempted = [], False
        for n, item in enumerate(answers):
            if item["choice"] == UNSURE:
                continue
            real = deck.scenarios[item["scenario"]]["base"]
            trap = expected_choice(deck, item["scenario"], v["id"], item["options"])
            if trap == real:
                continue  # 抱着这种误解的人也会选对，这一题说明不了什么
            if item["choice"] == trap:
                tempted = True
            elif item["choice"] == real and item.get("sure", True):
                proof.append(n)
        state = "suspected" if tempted and after[v["id"]] > 0.15 else "ruled_out" if proof and not tempted else "open"
        rows.append({
            "id": v["id"], "line": v["line"], "family": v["family"], "belief": v["belief"], "fact": v["fact"], "state": state, "proof": proof,
        })
    # 这一行改了，题目的答案也会变，才算问到了。没有对应误解的语句也要列出来。
    touched = {vid for a in answers for vid in deck.scenarios[a["scenario"]]["cells"]}
    asked = {deck.origin_line + v["line"] - 1 for v in deck.variants if v["id"] in touched}
    return {"total": len(rows), "ruled_out": sum(r["state"] == "ruled_out" for r in rows), "rows": rows,
            "unasked": [n for n in statement_lines(deck) if n not in asked]}


def history(deck: Deck, answers: list[dict]) -> list[dict]:
    """押注与真实结果的逐题对照，结束后才能展示。"""
    out = []
    for item in answers:
        row = deck.scenarios[item["scenario"]]
        real = outcome_view(deck.outcomes[row["base"]], deck.lang, names=row["names"])
        said = None if item["choice"] in (UNSURE, NONE) else outcome_view(deck.outcomes[item["choice"]], deck.lang, names=row["names"])
        out.append({
            "conditions": conditions(deck, item["scenario"]), "scenario": item["scenario"], "sure": item.get("sure", True),
            "choice": item["choice"], "said": said, "real": real, "matched": item["choice"] == row["base"],
            "said_text": sentence(said, deck.lang) if said else words(deck.lang)[item["choice"]], "real_text": sentence(real, deck.lang),
        })
    return out
