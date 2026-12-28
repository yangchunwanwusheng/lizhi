"""节奏：快一点还是慢一点、难一点还是浅一点，以及环节之间怎么挪时间。

全部由已保存的轮次推出来，不另存状态。撤回、更正、断线重发之后重算一遍就是对的。
讲得清不清楚由面试官在同一次调用里给出，只用来调节奏，不进复盘，也不算成绩。
"""

from __future__ import annotations

from dataclasses import dataclass

from proofpilot.domain import guide
from proofpilot.domain.interview_timeline import answer_positions

SLOW, STEADY, DEEP = "slow", "steady", "deep"
GEARS = (SLOW, STEADY, DEEP)
SHIFT = {SLOW: -1, STEADY: 0, DEEP: 1}
# 前面场次学到的难度，决定这一场从哪一档起步。之后照样随他的回答变。
START = {1: (SLOW, "照前面场次学到的，从简单具体的问起"), 3: (DEEP, "照前面场次学到的，从深一点的问起")}
CLARITY = {"讲得具体": "clear", "只说了大概": "half", "几乎没说": "stuck"}
_ASKED = {"slower": (SLOW, "你说想慢一点"), "easier": (SLOW, "你说想简单一点"), "harder": (DEEP, "你说想难一点")}
_SPOKE = 20  # 讲出这么多字，就不是说不出来
_UP, _DOWN = 2, 1.5  # 连着讲清两次往深走；吃力累计到一次半就放慢，早一点比晚一点好
_KEPT = 6  # 重排记录留最近几次，页面用不到更早的


@dataclass(frozen=True)
class Tempo:
    gear: str = STEADY
    why: str = ""
    changed: bool = False
    turns: tuple[str, ...] = ()  # 换档依据的是哪几次回答

    def view(self):
        return {"gear": self.gear, "why": self.why}

    def record(self):
        return {**self.view(), "changed": self.changed, **({"turns": list(self.turns)} if self.changed and self.turns else {})}


def signal(turn) -> float:
    """这一次说清了没有：1是讲清了，负的是吃力，0说明不了什么。讲了一段再来要提示、问一般怎么做，只算半次。"""
    decision = turn.get("decision") or {}
    said = turn.get("answer") or ""
    new_to_him = guide.lost(said or turn.get("control_text") or "")
    help_ = decision.get("help") or {}
    if help_.get("level") or help_.get("told") or help_.get("let_go"):
        return -0.5 if help_.get("asked") and not new_to_him else -1
    if (decision.get("explain") or {}).get("kind") == "method" and guide.read(said or turn.get("control_text") or "").help:
        return -0.5  # 聊经历的题没有答案可提示，告诉他怎么讲的那一次，也是他来要的
    if turn.get("asked_only") or turn.get("control") or not said.strip():
        return 0
    clarity, read = decision.get("clarity"), decision.get("answer_signal")
    if (clarity == "clear" or read == "settled") and (guide.only_asking(said, turn.get("question") or "") or guide.before_identity(said) == ""):
        return 0  # 旧轮次也可能把一句反问记成讲得具体
    if new_to_him and clarity != "clear":
        return -1  # 一开口就说没接触过，后面讲的多半是猜
    if (decision.get("explain") or {}).get("kind") == "usual":
        return -0.5
    admits = guide.admits(said)
    if clarity == "stuck" and guide.size(said) >= _SPOKE:
        return -0.5 if admits else 0  # 讲了一段，只是没讲到点上，不能说他卡住了。自己说了不会的算半次
    if clarity == "stuck" or not clarity and read == "unknown":
        return -1
    if clarity == "clear" or not clarity and read == "settled":
        # 靠提示才说出来的，或者讲完又说自己没细想过的，不当成他已经游刃有余。一开口就说当时没注意、没碰过的，后面多半是现想的，算半次吃力。
        # “没用那种，我是分别取前二十条再融合”是在说另一种做法，不算。
        return -0.5 if guide.opens_short(said) and not guide.did_another_way(said) else 0 if turn.get("assisted") or guide.wavers(said) else 1
    return -0.5 if admits else 0


def _counts(turn):
    """换题、更正分工、问公司这些不说明他答得怎么样，既不算进来也不打断。讲完问一句“这样对不对”的也一样。"""
    kind, mark = (turn.get("decision") or {}).get("explain", {}).get("kind"), signal(turn)
    if kind == "check" or kind in {"term", *guide.ABOUT_ASKING} and mark >= 0:
        return False  # 还在弄清题目问什么，说得再清楚也不是答得好。他自己说不会的照算
    return mark != 0 or (
        not turn.get("control") and turn.get("next_action") != "wait"
        and (turn.get("decision") or {}).get("intent") != "rephrase" and bool((turn.get("answer") or "").strip()))


def state(turns, session_id, level=2) -> Tempo:
    """一次说明不了什么，连着同向才换一档；往深里问他没接上，或者本人开口，立即换。开场的自我介绍是准备好的，不拿来判断。"""
    rows = [t for t in turns if t.get("session_id") == session_id]
    numbers = answer_positions(rows)
    replaced = {t["correction_of"] for t in rows if t.get("correction_of") and not t.get("retracted")}
    now, clear, hard, opened = Tempo(*START.get(level, ())), [], [], False
    weights, helped = {}, False  # helped是刚给过提示、他还没答上来
    for turn in rows:
        if turn.get("retracted") or turn.get("turn_id") in replaced:
            continue
        now = Tempo(now.gear, now.why, False, now.turns)
        if turn.get("stage_id") == "questions":
            continue  # 反问时不谈快慢，也不留着上一段的提示
        if asked := _ASKED.get((turn.get("decision") or {}).get("pace")):
            gear, why = asked
            now, clear, hard = Tempo(gear, why, gear != now.gear, (turn.get("turn_id", ""),)), [], []
            continue
        if not _counts(turn):
            continue
        mark = signal(turn)
        if mark < 0 and helped and (turn.get("decision") or {}).get("clarity") != "clear":
            mark = -1  # 提示过还是接不上，是真吃力，不再算半次
        weights[turn.get("turn_id")] = mark
        helped = bool(mark < 0 and guide.read(turn.get("answer") or turn.get("control_text") or "").help)
        if not opened and turn.get("stage_id") == "intro" and mark >= 0:
            opened = True
            continue
        opened = True
        if mark > 0 and (turn.get("stage_id") == "match" or turn.get("stage_id") == "intro" and not guide.reasons(turn.get("answer"))):
            continue  # 聊动机、聊合作讲得顺，说明不了技术题该问多深。自我介绍里只把做过的事顺着说一遍，没说为什么，也一样
        # 只说了个大概，连着讲清就断了；连着吃力不因此就算缓过来。
        clear, hard = ([*clear, turn], []) if mark > 0 else ([], [*hard, turn]) if mark < 0 else ([], hard)
        streak = clear if sum(map(signal, clear)) >= _UP else hard if -sum(weights[t.get("turn_id")] for t in hard) >= _DOWN else []
        if mark <= -1 and now.gear == DEEP:
            streak = hard  # 往深里问，他一次没接上，就先回到平常的难度，不等他连着卡第二次
        if not streak:
            continue
        gear = GEARS[max(0, min(2, GEARS.index(now.gear) + (1 if mark > 0 else -1)))]
        if gear != now.gear:
            now = Tempo(gear, _why(streak[-2:], numbers, mark), True, tuple(t.get("turn_id", "") for t in streak[-2:]))
        clear, hard = [], []
    return now


def left_because(turns, session_id, stage_id) -> str:
    """为什么提前离开这个环节。本人自己要往下走的，不能说成他讲得好。"""
    rows = [t for t in turns if t.get("session_id") == session_id and t.get("stage_id") == stage_id and not t.get("retracted")]
    if not rows:
        return ""
    if rows[-1].get("control") or not rows[-1].get("move_to"):
        return "你想往下聊，这块提前收了"
    return "这一块你讲得具体" if "具体" in state(rows, session_id).why else ""


def after(gear, asked) -> str:
    """本人这一句就要求换快慢时，当场生效。"""
    return _ASKED[asked][0] if asked in _ASKED else gear


def _why(pair, numbers, mark):
    # 现场只看讲得具不具体，答没答到点上由复盘判，两处不能用同一个词。
    said = "都讲得很具体" if mark > 0 else "都卡了一下"
    at = sorted({numbers[t["turn_id"]] for t in pair if t.get("turn_id") in numbers})
    if len(pair) == 1:
        return "刚才那一问卡了一下"
    # 卡住要提示的那一次还没有题号，只说最近两次。
    return f"第{at[0]}问和第{at[1]}问{said}" if len(at) == 2 else f"最近两次{said}"


def guidance(gear) -> str:
    if gear == SLOW:
        return ("他这会儿有些吃力，放慢一点。先用一句话摆一个具体情形，再问其中最开头的一步，不叠条件。"
                "用平时说话的整句问，别为了短把字省掉。同一件事最多追一层，答不全也往下走。不出要心算的题。")
    if gear == DEEP:
        return "他答得稳，往深处走。不再确认他已经讲清的事，直接问反例、代价，或者规模变大、出故障以后怎么办。讲透了就提前收住。"
    return ""


def constrain(gear, depth, routes):
    """放慢时同一件事不追第二层，也不拿反例压他；加深时不再要求还原已经讲过的过程。"""
    if gear == SLOW and "pivot" in routes:
        for name in ("counterexample", "tradeoff", *(("observe", "restore", "repair", "reconcile") if depth >= 1 else ())):
            routes.pop(name, None)
    elif gear == DEEP and len(routes.keys() - {"pivot", "observe", "new_evidence"}) > 0:
        routes.pop("observe", None)


# ---------------------------------------------------------------- 环节之间挪时间

TECHNICAL = ("project", "design", "knowledge", "resume", "industry")
PRACTICAL = ("code", "vibe")
FIXED = "questions"


def _floor(stage):
    return max(2, -(-stage["minutes"] * 3 // 5)) if stage["id"] not in PRACTICAL else stage["minutes"]


def least(stage) -> float:
    """后面这个环节起码要留几分钟。反问是答应留给他的，最多匀出四分之一。"""
    return stage["minutes"] * 0.75 if stage["id"] == FIXED else _floor(stage)


def _give(minutes, spare, ranked, most):
    """把多出来的时间分给最值得聊的一两个环节。"""
    for index, stage in enumerate(ranked[:2]):
        share = spare if index or len(ranked) == 1 else min(spare, most)
        minutes[stage["id"]] += share
        spare -= share
        if not spare:
            break
    return spare


def _take(minutes, short, ranked, floors):
    while short > 0:
        room = [s for s in ranked if minutes[s["id"]] > floors[s["id"]]]
        if not room:
            break
        minutes[max(room, key=lambda s: minutes[s["id"]])["id"]] -= 1
        short -= 1
    return short


def replan(plan, clock, elapsed, *, why="", favour=(), less=()):
    """刚离开一个环节，按真实剩下的时间重新分给还没开始的环节。反问的时间不动，总时长不变。

    返回新的分钟数和一条记录；差不到一分钟，或没有能动的环节时返回空。
    """
    index = clock["stage_index"]
    left = plan["stages"][index]
    later = [s for s in plan["stages"][index + 1:]]
    movable = [s for s in later if s["id"] != FIXED]
    if not movable:
        return {}, None
    reserved = sum(s["minutes"] for s in later if s["id"] == FIXED)
    planned = sum(s["minutes"] for s in movable)
    delta = int((clock["duration_minutes"] * 60 - elapsed) / 60 - reserved - planned)
    if not delta:
        return {}, None
    minutes = {s["id"]: s["minutes"] for s in movable}
    if delta > 0:
        wanted = [s for s in movable if s["id"] in favour and s["id"] not in less]
        wanted += [s for s in movable if s["id"] in TECHNICAL and s["id"] not in less and s not in wanted]
        if not wanted:
            return {}, None
        # 先给本人想多聊的，再给分量重的技术环节。
        wanted.sort(key=lambda s: (s["id"] not in favour, -s["minutes"]))
        _give(minutes, delta, wanted, max(4, wanted[0]["minutes"]))
        why = why or "刚才这块提前聊完了"
    else:
        ranked = [s for s in movable if s["id"] not in favour] or movable
        floors = {s["id"]: _floor(s) for s in movable}
        short = _take(minutes, -delta, ranked, floors)
        _take(minutes, short, movable, floors)
        why = "刚才这块多聊了一会儿"
    changes = [{"id": s["id"], "title": s["title"], "from": s["minutes"], "to": minutes[s["id"]]}
               for s in movable if minutes[s["id"]] != s["minutes"]]
    if not changes:
        return {}, None
    return minutes, {"at": int(elapsed), "stage_id": left["id"], "why": why, "changes": changes}


def rearranged(plan, clock, state_after, elapsed, why, *, favour=(), less=()):
    """换环节时一并写进场次快照。撤回到上一环节时，这两项跟着退回。"""
    minutes, event = replan(plan, {**clock, "duration_minutes": state_after["duration_minutes"]}, elapsed,
                            why=why, favour=favour, less=less)
    if not event:
        return state_after
    return {**state_after, "minutes": {**(clock.get("minutes") or {}), **minutes},
            "replans": [*(clock.get("replans") or []), event][-_KEPT:]}


def gave_up(state, elapsed, stage_id, gone):
    """时间不够，让给反问的几个环节记成0分钟，之后的安排里不再出现。"""
    event = {"at": int(elapsed), "stage_id": stage_id, "why": "时间不多了，先留给你反问",
             "changes": [{"id": s["id"], "title": s["title"], "from": s["minutes"], "to": 0} for s in gone]}
    return {**state, "minutes": {**(state.get("minutes") or {}), **{s["id"]: 0 for s in gone}}, "replans": [*(state.get("replans") or []), event][-_KEPT:]}


def adjust(stages, wanted):
    """开场前按面法加减各环节的分钟数。总时长不变，反问不动，差额由别的环节里最长的补上。"""
    if not isinstance(wanted, dict) or not wanted:
        return stages
    minutes = {s["id"]: s["minutes"] for s in stages}
    total = sum(minutes.values())
    touched = {key for key, value in wanted.items()
               if key in minutes and key != FIXED and isinstance(value, int) and not isinstance(value, bool)}
    others = [s for s in stages if s["id"] not in touched and s["id"] != FIXED]
    if not touched or not others:
        return stages
    for key in touched:
        minutes[key] = max(2 if minutes[key] >= 2 else 1, minutes[key] + max(-10, min(10, wanted[key])))
    extra = sum(minutes.values()) - total
    if extra < 0:
        minutes[max(others, key=lambda s: s["minutes"])["id"]] -= extra
    elif extra > 0:
        floors = {s["id"]: min(s["minutes"], 2) for s in others}
        extra = _take(minutes, extra, others, floors)
        # 别处匀不出来，就少加一点，不能把总时长撑长。
        for key in sorted(touched, key=lambda k: -minutes[k]):
            back = min(extra, max(0, minutes[key] - next(s["minutes"] for s in stages if s["id"] == key)))
            minutes[key] -= back
            extra -= back
        if extra:
            return stages
    return [{**s, "minutes": minutes[s["id"]]} for s in stages]
