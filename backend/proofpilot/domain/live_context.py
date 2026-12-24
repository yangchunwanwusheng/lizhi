"""在服务端已授权的本场记录中取材，历史背景与可引用原话共用12个位置。"""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field

from proofpilot.domain.interview_modules import TITLES

CONTEXT_VERSION = "live-11"
HISTORY_LIMIT = 12


@dataclass
class LiveContext:
    """短编号只在本次调用中有效，落库时解析为真实轮次。"""

    history: list[str]
    evidence: list[dict]
    sources: dict[str, str]
    # 本场全部有效发言：完整原话、一句大意、是不是必须带上。交给智能体服务按预算归档和找回。
    transcript: list[dict] = field(default_factory=list)


def spoken_question(question, playbacks, prior_chars=None):
    """回放多次时取最长已播完前缀。没有分句进度的旧记录保持原状。"""
    lengths = [prior_chars] if type(prior_chars) is int and prior_chars >= 0 else []
    for item in playbacks:
        length = item.get("completed_chars") if isinstance(item, dict) else getattr(item, "completed_chars", None)
        if type(length) is int and length >= 0:
            lengths.append(length)
    return question[: max(lengths, default=len(question))]


def continued_question(question, turns, session_id, stage_id, playbacks):
    """只继承紧邻的同场同题等待记录。原始播报事件留在首次产生它的发言。"""
    known = None
    for turn in reversed(turns):
        if turn.get("session_id") != session_id:
            continue
        if (
            turn.get("stage_id") != stage_id
            or turn.get("question") != question
            or turn.get("next_action") != "wait"
            or turn.get("retracted")
            or turn.get("correction_of")
        ):
            break
        if "heard_chars" in turn:
            known = turn["heard_chars"]
            break
        prior = turn.get("voice_playbacks", ())
        if prior:
            known = len(spoken_question(question, prior))
            break
    return spoken_question(question, playbacks, known)


def select_context(rows, *, question="", answer="", slots=0, prefix=(), handoff=(), anchor=None):
    """只允许本场有效原答进入召回。父场前文与经确认的交接只作背景。"""
    refusals = [t for t in rows if _usable(t) and _refusal(t)]
    previous = [t for t in prefix if _usable(t) and not _refusal(t)]
    current = [t for t in rows if _usable(t) and not _refusal(t)]
    transfers = [{"question": t["question"], "answer": t["answer"], "stage_title": "上轮交接"}
                 for t in handoff if not _refusal(t)][:3]
    limit = HISTORY_LIMIT - bool(refusals)
    # 连续追问容易把最早的判断挤出窗口。将它从背景提升为可引用原答，仍占一个位置。
    evidence, sources = [], {}
    if anchor and slots > 0:
        first = next((r for r in current if r.get("turn_id") == anchor), None)
        if first:
            item = _excerpt("h1", first)
            item["path"] = "本段追问起点，" + item["path"]
            evidence.append(item)
            sources["h1"] = anchor
            current = [r for r in current if r["turn_id"] != anchor]
    records = [*transfers, *previous, *current]
    start = len(transfers) + len(previous)
    end = len(records)
    heads, ends, important = {}, {}, []
    for i, record in enumerate(records):
        stage = record.get("stage_id")
        heads.setdefault(stage, i)
        ends[stage] = i
        if any(record.get(k) for k in ("correction_of", "challenge_receipt", "source_check", "return_receipt_id")):
            important.append(i)

    # 时间线的末端、有效更正和实际回场优先，开场最后一次分工不能被中间环节挤走。
    # 拒谈提醒占一个位置时，先保留本人显式授权的交接，避免为提醒挤掉交接。
    pinned = [*range(len(transfers))] if refusals else []
    pinned.extend([*range(end - 1, max(-1, end - 6), -1), *reversed(important)])
    if "intro" in heads:
        pinned.extend([heads["intro"], ends["intro"]])
    elif current:
        pinned.append(start)
    pinned.extend(range(len(transfers)))
    if previous:
        pinned.append(start - 1)
    # 留住最近两处转向前的原问和原答。只占用空余背景位，不挤掉更正、回执或授权交接。
    closed = [i for i in range(start, end) if _closed(records[i])]
    pinned.extend(reversed(closed[-2:]))
    selected = list(dict.fromkeys(pinned))[: limit - len(evidence)]
    capacity = min(slots, 3, limit - len(selected)) - len(evidence)
    if capacity > 0:
        pool = {i: records[i] for i in range(start, end) if i not in selected}
        query = [question, answer]
        if current:
            query.extend(_dialogue(current[-1]))
        for index in _rank(pool, query)[:capacity]:
            record = records[index]
            key = f"h{len(evidence) + 1}"
            evidence.append(_excerpt(key, record))
            sources[key] = record["turn_id"]

    # 剩余位置优先各段结尾。只在这里选一次，渲染时不再挑选或截去整条历史。
    order = [*selected, *reversed(ends.values()), *reversed(heads.values()), *reversed(range(end))]
    recalled = set(sources.values())
    available = [i for i in dict.fromkeys(order) if i < start or records[i]["turn_id"] not in recalled]
    indices = sorted(available[: limit - len(evidence)])
    history = [_render(records[i], recent=i >= end - 4) for i in indices]
    if refusals:
        stages = list(dict.fromkeys(TITLES.get(t.get("stage_id"), "本场其他环节") for t in refusals))
        history.insert(0, "本场控制提醒：本人曾在" + "、".join(stages) +
                       "拒谈；具体范围未记录。不要主动猜测或索取拒谈细节，其他话题可继续；本人主动重新开放时按当前意愿交流。"
                       "只问公开现象与验证方法，不问身份、客户标识或内部参数。")
    transcript = [_row(r, i, keep=i < start or i in important, background=i < start) for i, r in enumerate(records)
                  if r.get("turn_id") not in recalled]
    if refusals:
        transcript.insert(0, {"id": "refusals", "text": history[0], "brief": "", "keep": True})
    return LiveContext(history, evidence, sources, transcript)


def _row(record, index, *, keep, background):
    """背景和更正必须带上；其余的按这一问需要不需要决定带原话还是带大意。"""
    return {"id": record.get("turn_id") if not background else f"before{index}", "keep": bool(keep),
            "text": _render(record, recent=True, full=True), "brief": dialogue_excerpt(_dialogue(record)[0], 26)}


def _refusal(record):
    """只接受同一轮由明确拒谈触发、实际转向的结构化控制标记。"""
    decision = record.get("decision") or {}
    return decision.get("refusal_closed") is True and decision.get("intent") == "ask"


def _usable(record):
    """候选人反问、撤回、等待、请求重述与现场按钮操作不作为可回读的经历。"""
    return (
        not record.get("retracted")
        and not record.get("muted")
        and not record.get("control")
        and record.get("stage_id") != "questions"
        and record.get("next_action") not in {"wait", "control"}
        and (record.get("decision") or {}).get("intent") not in {"rephrase", "thinking", "withdraw", "wait"}
    )


def _dialogue(record):
    """取能够确认播完的题面与候选人原答，保留答话的完整性。"""
    spoken = spoken_question(record["question"], record.get("voice_playbacks", ()), record.get("heard_chars"))
    return spoken, record["answer"]


def _terms(parts):
    """中英文统一按相邻字符对检索，不依赖人工词表。"""
    terms = Counter()
    for part in parts:
        for token in re.findall(r"\w+", part.casefold()):
            terms.update(token[i : i + 2] for i in range(len(token) - 1))
    return terms


def _rank(pool, query):
    """BM25仅排列旧片段，不决定事实、动作或结束时机。"""
    return [i for i, _ in rank_texts({i: _dialogue(row) for i, row in pool.items()}, query)]


def rank_texts(pool, query):
    """按相关程度从高到低排，一个字对都没对上的不列。同分时后出现的在前。"""
    if not pool:
        return []
    terms = _terms(query).keys()
    documents = {i: _terms(parts) for i, parts in pool.items()}
    frequency = Counter()
    for doc in documents.values():
        frequency.update(doc.keys())
    count = len(documents)
    average = sum(doc.total() for doc in documents.values()) / count or 1
    scores = {}
    for i, doc in documents.items():
        matches = terms & doc.keys()
        if not matches:
            continue
        length = 1.2 * (0.25 + 0.75 * doc.total() / average)
        scores[i] = sum(
            math.log((count + 1) / (frequency[t] + 0.5)) * 2.2 * doc[t] / (doc[t] + length) for t in sorted(matches)
        )
    return sorted(scores.items(), key=lambda pair: (pair[1], pair[0]), reverse=True)


def dialogue_excerpt(text: str, limit: int) -> str:
    """对话末尾可能更正前文，保留首尾并标明省略，不能将两端拼成一条新陈述。"""
    if len(text) <= limit:
        return text
    omission = "…〔中段省略〕…"
    remaining = limit - len(omission)
    if remaining < 2:
        raise ValueError("对话节选需容纳两端内容和省略标记")
    start = remaining // 2
    return text[:start] + omission + text[-(remaining - start) :]


def _excerpt(key, record):
    """裁剪字段再序列化，转义字符也计入工作流的3000字符限额。"""
    question, answer = _dialogue(record)
    data = {"环节": record.get("stage_title", "面试")[:40]}
    question_limit, answer_limit = 300, 1000
    if question != record["question"]:
        data["播报"] = "仅含已播完部分，可能看过完整题面"
    while True:
        data["问题"] = dialogue_excerpt(question, question_limit)
        data["本人回答"] = dialogue_excerpt(answer, answer_limit)
        value = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(value) <= 3000:
            break
        question_limit //= 2
        answer_limit //= 2
    if len(question) > len(data["问题"]) or len(answer) > len(data["本人回答"]):
        label = "本场较早问答节选，部分文字省略，未经独立核实"
    else:
        label = "本场较早问答，未经独立核实"
    return {"id": key, "path": label, "excerpt": value, "source_type": "self_declared"}


def _closed(record):
    """转向结束的是本次已答的缺口，下一问尚未作答。"""
    decision = record.get("decision") or {}
    return (
        decision.get("intent") == "ask" and decision.get("probe") == "pivot" and decision.get("wording") == "generated"
    )


def _render(record, *, recent, full=False, limits=None):
    """按原始发生顺序呈现历史，回执保留其实际验证范围。"""
    question, answer = _dialogue(record)
    label = "更正" if record.get("correction_of") else record.get("stage_title", "面试")
    if question != record["question"]:
        label += "（仅含已播完部分，可能看过完整题面）"
    if _closed(record):
        label += "（该问已收住，除非本人主动补证或要求重开）"
    asked, limit = limits or ((200, 1000) if full else (115, 280 if recent else 155))
    note = f"{label}｜{dialogue_excerpt(question, asked)} → {dialogue_excerpt(answer, limit)}"
    if receipt := record.get("challenge_receipt"):
        note += f"；运行记录：{receipt['question'][:130]}"
    if record.get("source_check"):
        note += "；原函数验证：" + record.get("summary", "")[:132]
    return note
