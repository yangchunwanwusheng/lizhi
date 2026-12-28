"""没有真跑过的代码题：讲评不说跑过，也不判结果对错，只看他推演讲没讲清。"""

from __future__ import annotations

import re

from proofpilot.domain.reporting import questions

LINE = "这句没有跑过，先按推演来看"
TOLD = "你按自己的推演给出了结论。"
_TRIED = "没能用代码核对"  # 拿去跑了、没跑出结论的，已经写了这一句

# 讲评说有结果为证：“与代码运行结果吻合”“实测确实如此”。
_RAN = re.compile(r"实测|跑出来|(?:运行|执行|跑)(?:代码)?(?:后|之后)?(?:的|出来的?)?结果|(?:实际|真)(?:去)?(?:运行|执行|跑)|(?:跑|运行|执行)(?:过|了)?一[遍下次]|(?:当场|已经?)(?:跑|运行)过")
_MATCH = re.compile(r"吻合|一致|相[符反]|符合|不符|矛盾|对得上|对不上|出入|证[实明]|验证|印证|确实|表明|显示|(?:结果|实测|跑出来|实际(?:运行|执行|跑)?)[^，。；]{0,6}(?:是|会|为)")
# 讲评判他说的结果对或不对。
_JUDGED = re.compile(r"(?:结论|结果|判断|推演|推断|推理|描述|说法|预测|理解|分析)[^，。；]{0,14}(?:吻合|一致|相符|符合|成立|正确|准确|对得上|没错|无误|不符|矛盾|相反|有误|错误)")
_LACKING = re.compile(r"(?:没(?:有)?|未)(?:能|再|直接|具体)?(?:说|讲|提|回|答|分析|给|指|解释|交代|覆盖|展开)|是否")
# 题目问的是代码会怎么样，不是问他打算怎么做。
_ASKS_RESULT = re.compile(r"会怎(?:么|样)|代码.{0,8}怎么|表现|结果|会发生|会不会|不一样|返回什么|输出|抛什么|报什么错|传(?:什么|几|多少)|执行几次|(?:一次都)?不执行")
_ASKS_PLAN = re.compile(r"你(?:会|打算|准备|要|想|该|是)?(?:怎么|如何|怎样)|为什么")
_OUTCOME = re.compile(r"不?会(?:一直|直接|再|被|变|返回|抛|报|停|进|漏|丢|少|多|重试|执行)|返回|抛(?:出|了|异常|错)|才抛|报错|停不下来|一直(?:重试|循环)|死循环|变成|得到|输出|[跟和]原来一样|不影响|没(?:有)?(?:影响|变化)|一次都|重试.{0,2}[次遍]")


def on_code(group):
    """屏幕上摆着源码问的那道题。只有题号、没有源码的环节不算。"""
    return any(row.get("probe_id") and not row["probe_id"].startswith("stage-") for row in group)


def guess(group):
    """他说了代码会得到什么的那一句。设计题、经历题和问他打算怎么做的，都不算。"""
    if not on_code(group):
        return ""
    asked = questions.of(group[0])["question"]
    if _ASKS_PLAN.search(asked) or not _ASKS_RESULT.search(asked):
        return ""
    for row in group:
        for sentence in re.split(r"[。！？!?；;\n]", row.get("answer") or ""):
            if found := next((c for c in sentence.split("，") if _OUTCOME.search(c)), ""):
                return (sentence if len(sentence) <= 45 else found).strip(" ，")
    return ""


def proven(item):
    """存下来的讲评里，这道题有没有跑出过结论。早先的写法是“跑出来不是这样”。"""
    return bool(item.get("ran_against")) or bool(re.search(r"”，(?:当场跑过，|跑出来)", item.get("note") or ""))


_ELSEWHERE = re.compile(r"你说的“([^”]+)”，(?:当场跑过，|跑出来)[^。]*。")


def at_home(item, group):
    """早先存下的讲评把说错的那句也挂在请他找原因的那一问上。不是这道题里说的，就从这里拿掉。"""
    from proofpilot.domain import live_check, turn_rules

    found = _ELSEWHERE.search(item.get("note") or "")
    if not item.get("ran_against") or not found:
        return item
    if home := next((row for row in group if turn_rules.quoted(found[1], [row.get("answer") or ""])), None):
        if found[1] not in item.get("checked_quotes", ()) and live_check.premises(home, found[1]):
            # 旧讲评没留下前提核对依据，不能沿用靠这次试跑得出的批评。
            note = f"你说的“{found[1]}”，这句没能用代码核对。"
            return {**item, "note": note, "ran_against": False, "unrun": True}
        return item
    return {**item, "note": item["note"].replace(found[0], ""), "ran_against": False}


def _own(group):
    """他自己讲过实测的，讲评照着说不算冒充。"""
    return any(_RAN.search(row.get("answer") or "") for row in group)


def _clean(text, group, said):
    from proofpilot.domain.reporting.interview_notes import _DENIED, _clauses, _joined

    head, mark, tail = (text or "").partition("你说的“")  # 后面是核对那一步写的，不动
    mine, code = _own(group), on_code(group)

    def loose(part):
        if _LACKING.search(part):
            return False
        ran = _RAN.search(part) and _MATCH.search(part) and (not mine or code)
        return bool(ran or said and (_JUDGED.search(part) or _DENIED.search(part)))
    parts = _clauses(head)
    kept = [p for p in parts if not loose(p)]
    return text if len(kept) == len(parts) else _joined(kept) + mark + tail


def tidy(item, points, group):
    """一道没有跑出过结论的题：去掉说跑过、判对错的话。返回留下的要点。只因为“说错了”才扣的分不算数。"""
    if item["grade"] == "void" or item.get("amended_by"):
        return points
    said = guess(group) if item["grade"] != "unsure" else ""
    left = []
    for point in points:
        if point["kind"] == "keep" and said:
            continue
        if note := _clean(point["note"], group, said):
            left.append({**point, "note": note})
    note = _clean(item["note"], group, said)
    if said:
        if not note and item["grade"] in {"partial", "missing"} and not any(p["kind"] == "gap" for p in left):
            item["grade"] = "clear"
        if note in {"", "这道题你讲清了。"}:
            note = TOLD if item["grade"] == "clear" else ""
        if LINE not in note and _TRIED not in note:
            note += f"你说的“{said}”，{LINE}。"
        item["unrun"] = True
    item["note"] = note or {"clear": "这道题你讲清了。", "partial": "你讲到了一部分，题目点名要的还差一步。"}.get(item["grade"], "题目问的这一点，你还没有说到。")
    return left
