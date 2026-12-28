"""面试后的重点反馈与重答对照，不阻塞现场对话。"""

from __future__ import annotations

import asyncio
import json
import re
from collections import defaultdict
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from proofpilot.domain import guide, interview_control, turn_rules, withheld
from proofpilot.domain.bora.engine import SKILL_LABELS
from proofpilot.domain.candidate_materials import shared_exclusions
from proofpilot.domain.interview_objectives import OBJECTIVES
from proofpilot.domain.interview_timeline import answer_positions
from proofpilot.domain.interview_topics import TOPICS
from proofpilot.domain.live_dialogue import LENSES, active_records
from proofpilot.domain.reporting import gap_check, grounds, owed, questions, unrun
from proofpilot.domain.reporting.code_words import invented, keep_real
from proofpilot.domain.reporting.episode_review import MAX_BLOCKS, pack_episode, review_episode

SOURCE_REVIEW_VERSION = "episode-source-v22"


class EpisodeInsight(BaseModel):
    """工作流提出的调整及用于定位的原文，不接收模型提供的内部记录ID。"""

    kind: Literal["advance", "distinguish", "amend", "clarify", "boundary", "retain", "correct"]
    focus_quote: str = Field(min_length=1, max_length=3000)
    example: str | None = Field(min_length=1, max_length=3000)
    effect: str = Field(min_length=2, max_length=200)


def _checked_source(row):
    """只在用户明确勾选、并由原函数核对入口执行时采信预测。"""
    return (
        row.get("stage_id") == "project"
        and (row.get("decision") or {}).get("intent") == "source_check"
        and (row.get("source_check") or {}).get("prediction") in ("pass", "fail")
        and not row.get("challenge_receipt")
    )


def _older(entry, turn) -> bool:
    """这条讲评是不是在他改口之前写的。"""
    from proofpilot.domain import casefile

    return bool(turn.get("revised_at")) and turn["revised_at"] > casefile.stamped(entry.created_at)


def _old_words(turns, changed) -> withheld.Veil:
    """改口以前的说法。别的讲评引着它下过结论的，那句也不作数。"""
    said = [(t.get("first_said") or "", t.get("question") or "") for t in turns if t["turn_id"] in changed]
    return withheld.veil(said, [t.get("answer") or "" for t in turns if not t.get("muted")]) if any(text for text, _ in said) else withheld.Veil()


def _says(item) -> list[str]:
    """一条讲评里评语说的话。题面和作答原话不算。"""
    return [v for k, v in item.items() if isinstance(v, str) and k not in {"question", "answer", "quote", "excerpt"}]


def reviewable_notes(records, turns, kind, *, historical=None):
    """只回读仍能定位到同一场全部有效来源的反馈，不改写历史记录。"""
    sessions = defaultdict(list)
    for turn in turns:
        sessions[turn.get("session_id")].append(turn)
    valid, last_answer = {}, {}
    for sid, rows in sessions.items():
        selected = select_answers(rows, sid)
        if selected:
            last_answer[sid] = selected[-1]["turn_id"]
        valid.update({t["turn_id"]: t for t in selected})
    for entry in records:
        if entry.kind != kind:
            continue
        note = entry.data
        if any(_older(entry, t) for key, t in valid.items() if key in (note.get("reviewed_turns") or ())):
            continue  # 他后来改过口，这条建议是照旧说法写的
        if (old := _old_words(turns, {t["turn_id"] for t in turns if _older(entry, t)})) and any(map(old.quotes, _says(note))):
            continue
        refs = set(note.get("reviewed_turns", [])) | set(note.get("related_turns", []))
        refs.update(note[key] for key in ("strength_turn", "priority_turn") if note.get(key))
        if not refs or not refs.issubset(valid):
            continue
        if not _current_strength(note, valid):
            continue
        if "insight" in note and not _current_quotes(note, valid):
            continue
        if kind == "session_notes":
            # 更新生成缓存键不能阻止报告列表直接读取旧建议。保留原记录，未核实的结论不再展示。
            primary = valid.get(note.get("priority_turn"), {})
            if _checked_source(primary):
                insight = note.get("insight") or {}
                if insight.get("source_receipt_version") != SOURCE_REVIEW_VERSION or insight.get("source_receipt_bound") is not True:
                    continue
            if _checked_source(valid.get(note.get("strength_turn"), {})):
                continue
        sources = {valid[key].get("session_id") for key in refs}
        if len(sources) != 1 or ("session_id" in note and note["session_id"] not in sources):
            continue
        if (
            kind == "session_notes"
            and (note.get("insight") or {}).get("kind") == "retain"
            and note.get("schema_version") not in {"episode_review-v11", "episode_review-v12"}
            and note.get("priority_turn") != last_answer.get(next(iter(sources)))
        ):
            # 旧版单点“保留”无法区分后来补充与推翻。仅作为旧稿回看，避免替代当前建议。
            if historical is not None:
                historical.append(note)
            continue
        yield entry


def _current_strength(note, valid):
    """亮点评语和原话各自保存。重读时核对同一原答中的精确位置，包括重复句。"""
    ref = note.get("strength_turn")
    quote, offset = note.get("strength_quote"), note.get("strength_offset")
    if quote is None and offset is None:
        return not (note.get("schema_version") == "episode_review-v12" and (ref or note.get("strength")))
    return (
        ref in valid and bool(note.get("strength"))
        and isinstance(quote, str) and bool(quote.strip())
        and type(offset) is int and offset >= 0
        and valid[ref]["answer"].startswith(quote, offset)
    )


def _current_quotes(note, valid):
    """回显时重核主答和补充，旧原文不得借独立嵌套引用留在报告中。"""

    insight = note["insight"]
    priority = note.get("priority_turn")
    if not isinstance(insight, dict) or priority not in valid:
        return False
    if insight.get("kind") == "correct" and not valid[priority].get("correction_of"):
        # 旧工作流可把被改口的那条旧答误标为最后版本，缺少后文时不能确认。
        return False
    focus = insight.get("focus_quote")
    if not isinstance(focus, str) or not focus or focus not in valid[priority]["answer"]:
        return False

    support = insight.get("support_turn")
    quote = insight.get("support_quote")
    related = note.get("related_turns") or []
    if insight.get("kind") == "amend" and note.get("priority") != _amendment_priority(quote):
        return False
    if insight.get("kind") not in {"advance", "distinguish", "amend"}:
        return support is None and quote is None and not related
    return (
        related == [support]
        and support != priority
        and support in valid
        and isinstance(quote, str)
        and bool(quote)
        and quote in valid[support]["answer"]
        and (note.get("example") is None if insight["kind"] in {"distinguish", "amend"} else note.get("example", quote) == quote)
    )


def select_answers(turns, session_id):
    """按本场顺序保留全部有效原答。材料块预算在送审时处理。"""
    positions = answer_positions(turns)
    # 前提是面试官故意说错的那一问不当普通回答评，免得把跟着错话说的内容算成本人的错误。
    # 手动转场的按钮也能挂回执。先把回执交给回场那一答，按钮本身不计作答。
    rows = [t for t in active_records(turns, session_id) if not t.get("muted") and
            (t["turn_id"] in positions and not t.get("premise_slip") and not t.get("asked_only")
             or t.get("control") and t.get("challenge_receipt"))]
    return _with_supplements([t for t in _with_handback_receipts(rows) if not t.get("control")], turns)


def _with_supplements(rows, turns):
    """后面几问里回头补的话算在它补的那一问上。讲评取材和引文核对都用补全后的回答，原记录不改。"""
    newer = {t["correction_of"]: t["turn_id"] for t in turns if t.get("correction_of")}
    added = {}
    for turn in turns:
        owner = (turn.get("decision") or {}).get("supplement_of")
        while owner in newer:
            owner = newer[owner]
        if owner and turn.get("control_text") and not turn.get("retracted") and not turn.get("muted"):
            added.setdefault(owner, []).append(turn["control_text"])
    return [{**r, "answer": "\n".join([r["answer"], *added[r["turn_id"]]])} if r["turn_id"] in added else r for r in rows]


def _with_handback_receipts(rows):
    """按同场、邀请题、提交编号定位回场回答；对照和整场复盘共享这份视图，不改原记录。"""
    shown = [dict(t) for t in rows]
    handbacks = {}
    for target in shown:
        parent, attempt = target.get("parent_turn_id"), target.get("return_receipt_id")
        if parent and attempt:
            handbacks.setdefault((target["session_id"], parent, attempt), target)
    for origin in rows:
        receipt = origin.get("challenge_receipt")
        if not receipt:
            continue
        sid = origin["session_id"]
        if receipt.get("session_id", sid) != sid:
            raise HTTPException(409, "执行回执与当前场次不符，未生成反馈。")
        target = handbacks.get((sid, origin["turn_id"], receipt.get("attempt_id")))
        if target is None or target["turn_id"] == origin["turn_id"]:
            continue
        if target.get("challenge_receipt") or target.get("source_check"):
            raise HTTPException(409, "同一回答有多条执行回执，请核对原始提交。")
        owner = next(row for row in shown if row["turn_id"] == origin["turn_id"])
        owner.pop("challenge_receipt")
        target["challenge_receipt"] = receipt
    return shown


def _excerpt(facts):
    """对长文本分配预算，保留完整的JSON边界、短问题及回执。"""
    parts = dict(facts)
    while True:
        payload = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
        if len(payload) <= 3000:
            return payload
        candidates = [k for k in ("本人回答", "本人重答", "面试官问题", "复练问题") if len(parts.get(k, "")) > 48]
        if not candidates:
            raise HTTPException(422, "单条执行记录过长，未生成评语。")
        key = max(candidates, key=lambda k: len(parts[k]))
        size = max(48, int(len(parts[key]) * 0.8))
        # 保留结尾的更正和复练题末尾的条件，防止把前半句当成最终回答。
        marker = "…（中间省略）…"
        head = (size - len(marker)) // 2
        parts[key] = facts[key][:head] + marker + facts[key][-(size - head - len(marker)) :]


def _display_text(value, labels):
    """将反馈里的内部材料号映射回可点开的原对话编号。"""

    def label(match):
        return labels.get(match[1].lower(), match[0])

    # 依据的编号也不能露给本人看。只换夹在中文里的，status code这类原样留着。
    text_of = {"code": "源码", "diff": "改动", "ran": "跑出来的结果"}
    # 模型常把编号和名字连着写，比如“diff改动”，换完就成了“改动改动”，所以跟在后面的同一个词一起换掉。
    value = re.sub(r"(?<![A-Za-z0-9_.`'\" ])(?:(code)(?:源码|代码)?|(diff)(?:改动)?|(ran)(?:跑出来的结果|的?结果)?)(?![A-Za-z0-9_.(`'\" ])", lambda m: text_of[m[1] or m[2] or m[3]], value)
    return re.sub(r"(?<![a-zA-Z0-9_])(?:\[)?([rRtTcC]\d+(?:[vV]\d+)?(?:[pP]\d+)?)(?:[sS]\d+)?(?:\])?(?![a-zA-Z0-9_])", label, value)


def evidence_for(answers, retry=None):
    """同题对照先保留完整原文，再按序列化后的实际长度限额。"""
    evidence = []
    for i, t in enumerate(answers, 1):
        facts = {"面试官问题": t["question"], "本人回答": t["answer"]}
        if receipt := t.get("challenge_receipt"):
            facts["本题执行回执"] = {
                k: receipt.get(k) for k in ("verdict", "passed_count", "total_count", "hinted", "question")
            }
        if t.get("source_check"):
            facts["原函数样例运行，仅限本题"] = t["summary"]
        if retry:
            facts["复练问题"] = retry["question"]
            facts["本人重答"] = retry["answer"]
        evidence.append({"id": f"r{i}", "path": t.get("stage_title") or "面试回答", "excerpt": _excerpt(facts)})
    return evidence


# 一问一次调用、同时发出：总耗时取决于最慢的一问，一问出错也只缺那一问。
FEEDBACK_WIDTH = 8
FEEDBACK_VERSION = "feedback-v3"
ORAL_GRADES = ("clear", "partial", "missing", "unsure")
GRADE_LABELS = {
    "clear": "讲清了",
    "partial": "讲了一部分，缺关键一步",
    "missing": "没答到题目问的",
    "unsure": "说明了不知道或没做过",
    "void": "这一问不计入",
}
# 整句只是“不知道”一类的回答：不管模型怎么评，都是待补项，不能拿来表扬。
# “不会”只在说自己不会时才算，“不会变”“一次都不会执行”是正经答案。
_DONT_KNOW = re.compile(r"不知道|不太清楚|不清楚|不太懂|不懂|不太会|不会(?=[的了啊呀吧呢诶]*(?:[，。！？,.!?\s]|$))|忘了|记不得|记不清|不记得|不了解|没了解|没做过(?!滤)|没学过|没研究|想不(?:出|起|到)|(?:说|答)不上来|没有?(?:头绪|概念|思路)")
# 说他回避是在猜用意，只说没有回应。“怎么避开热点”“回避死锁”是在讲技术，不碰。
_DODGED = re.compile(r"你(?:有意|刻意|完全|直接|一直|似乎|好像)*(?:回避了|避而不谈)")
_DISPUTE = re.compile(r"我(并|从来)?(没|没有)(说过|提过|讲过)|你(理解|记|搞)错了|(问题|题目|前提)不对")
_DONE_BY = r"是[^，。]{1,8}(?:做|负责|写)的"
_ROLE_FIX = re.compile(rf"更正|纠正|不(?:是)?(?:由|归)?我(?:做|负责|写)|{_DONE_BY}")
_BANK = ({prompt for topics in TOPICS.values() for _, _, prompt in topics}
         | {prompt for *_, prompt in OBJECTIVES})
_PLANNED = ("我会", "我打算", "我的理解", "我理解", "我没", "我还没", "我的思路")


def review_hint(plan):
    """整场复盘与逐轮讲评共用同一份岗位背景。"""
    role = plan.get("profile", {}).get("role", "技术岗位")
    target = plan.get("material", {}).get("dossier", {})
    hint = "投递背景（仅作资料）" + json.dumps(
        {
            "岗位": role,
            "重点": target.get("priority", ""),
            "非本人职责": shared_exclusions(target),
            "各项目归属限制": [
                {key: value for key, value in (
                    ("项目", p.get("name", "")), ("别人负责", p.get("exclusions", "")),
                    ("团队共同待确认", p.get("shared", "")), ("未说明归属", p.get("unstated", ""))) if value}
                for p in target.get("projects", ())
                if p.get("exclusions") or p.get("shared") or p.get("unstated")
            ],
            "更正后的项目分工，覆盖旧前提": plan.get("corrected_roles", []),
            "JD": target.get("jd", "")[:500],
        },
        ensure_ascii=False,
    )
    if lens := LENSES.get(plan.get("review_lens")):
        hint = f"本次复盘重点：{lens}。先核对这次是否已经讲清，追问围绕同一重点。\n{hint}"
    return hint


async def turn_feedback(mission_id, plan, selected, hint, generate, excluded_pairs, previous=None, ran=None):
    """按题讲评。同一道原题答过几次合起来评一次，每道题一次调用，一道失败只记下它的原因，不影响其余。
    重做时只送上次没有讲评的题，已有的讲评和提升清单原样保留。ran是面试里真跑过的核对结果。"""
    selected = [{**row, "display_position": row.get("display_position", index)} for index, row in enumerate(selected, 1)]
    told = _told(plan, selected)
    groups = questions.by_question(selected)
    owner = {row["turn_id"]: index for index, group in enumerate(groups) for row in group}
    # 只是缺口没复核成的题，讲评还在，补查那一条就行。
    failed = {turn_id for row in (previous or {}).get("failures", ()) if not row.get("check") for turn_id in row["turns"]}
    redo = [group for group in groups if failed.intersection(row["turn_id"] for row in group)] if failed or previous else list(groups)
    before = dict(zip([row["turn_id"] for row in selected[1:]], selected, strict=False))
    again = {row["turn_id"] for group in redo for row in group}
    kept = [dict(item) for item in (previous or {}).get("turns", []) if item["turn_id"] not in again]
    points = [dict(item) for item in (previous or {}).get("points", []) if item["turn_id"] not in again]
    failures = []
    usage = {key: (previous or {}).get("usage", {}).get(key, 0) for key in ("calls", "input_tokens", "output_tokens")}

    def spend(part):
        for key in usage:
            usage[key] += part.get(key) or 0

    cursor = 0
    connection_failures = 0
    busy = None
    while cursor < len(redo):
        batch = redo[cursor:cursor + FEEDBACK_WIDTH]
        results = await asyncio.gather(*(
            _feedback_one(mission_id, plan, group, selected, _with_previous(hint, before.get(group[0]["turn_id"])),
                          generate, excluded_pairs, told, ran)
            for group in batch
        ), return_exceptions=True)
        cursor += len(batch)
        for group, part in zip(batch, results, strict=True):
            if isinstance(part, HTTPException):
                failures.append({"turns": [row["turn_id"] for row in group], "reason": part.detail, "status": part.status_code})
                # 单个新连接失败不等于额度不足。保留失败的那一题，其他题独立生成。
                # 同一请求不自动重试。连续两次建连失败或明确限流时关闭剩余队列。
                if (part.headers or {}).get("X-Workflow-Failure") == "connect":
                    connection_failures += 1
                    if connection_failures >= 2:
                        busy = part
                elif part.status_code in {429, 503}:
                    busy = part
                continue
            if isinstance(part, BaseException):
                raise part
            connection_failures = 0
            kept.extend(part["turns"])
            points.extend(part["points"])
            failures.extend(part["failures"])
            spend(part["usage"])
        if busy:
            failures.extend(
                {"turns": [row["turn_id"] for row in group], "reason": busy.detail, "status": busy.status_code}
                for group in redo[cursor:]
            )
            break
    if not busy:
        points, missed, spent = await gap_check.recheck(
            mission_id, plan, kept, points, groups, selected, hint, generate, excluded=excluded_pairs, ran=ran)
        spend(spent)
        failures.extend({"turns": [turn_id], "reason": reason, "check": True} for turn_id, reason in missed)
    points = _against_run(kept, points, groups, ran)
    return {
        "session_id": plan["session_id"],
        "version": FEEDBACK_VERSION,
        "turns": sorted(kept, key=lambda item: owner[item["turn_id"]]),
        "points": points,
        "failures": failures,
        "usage": usage,
    }


# 讲评里判他说错的说法。
_DENIED = re.compile(r"(?:说|答|讲|判断|理解|推断|推演|结论|结果|搞|弄|记)(?:得|成|是)?(?:错|反)|(?<![对])不对(?!外|称|齐|应)|不(?:正确|准确|成立|符合)|有误|误以为|错误地?(?:认为|以为|判断|理解)|(?:是|属于|存在)错误|与.{0,12}(?:不符|不一致|矛盾|相反)|并非如此|恰恰相反|其实不是")


def _clauses(text):
    return [part for part in re.findall(r"[^，。；]+[，。；]?", text) if part.strip("，。； ")]


def _joined(parts):
    """去掉几个分句以后重新连成一句话。剩不成一句对他说的话就返回空。"""
    text = re.sub(r"^(?:但是?|不过|只是|却|而且?|并且?|也|还)", "", "".join(parts)).rstrip("，；。 ")
    return f"{text}。" if text.startswith(("你", "这道题", "这一问", "题目")) else ""


def _unsaid(text, found):
    """讲评里和跑出来的结果相反的分句去掉。跑出来对的，不说他错；跑出来错的，不照着说一遍当成他讲对了。"""
    held, wrong = [r for r in found if r.kind == "holds"], [r for r in found if r.wrong]
    if not held and not wrong or not text:
        return text
    if wrong and text in {_PLAIN_NOTE["clear"], gap_check.CLEAR}:
        return ""
    kept, lost, before = [], False, ""
    for part in _clauses(text):
        denied = bool(_DENIED.search(part))
        topic = _DENIED.sub("", part)
        if denied and before and len(grounds.marks(topic)) < 3:
            topic = before  # 光说一句“这里说反了”，指的是前面那半句
        if (denied and any(r.about(topic) for r in held) and not any(r.about(topic) for r in wrong)
                or not denied and any(r.about(topic) for r in wrong)):
            lost = True
        else:
            kept.append(part)
        before = part
    return _joined(kept) if lost else text


def _by_run(result, group, ran):
    """一道题的讲评先和跑出来的结果对一遍。因为说他错才列的缺口，跑出来他是对的就撤下。"""
    found = grounds.remarks(group, ran)
    if not found:
        return
    points = []
    for point in result["points"]:
        note = _unsaid(point["note"], found) if point["kind"] == "gap" else point["note"]
        if note:
            points.append({**point, "note": note})
    dropped = len(points) < len(result["points"])
    result["points"] = points
    for item in result["turns"]:
        if item["grade"] == "void":
            continue
        note = _unsaid(item["note"], found)
        # 扣他分的理由只有“说错了”，跑出来他没说错，也没有别的缺口，就按讲清了算。
        if not note and item["grade"] in {"partial", "missing"} and not any(r.wrong for r in found) and not any(p["kind"] == "gap" for p in points):
            item.update(grade="clear", note=_PLAIN_NOTE["clear"], **({"withdrawn": True} if dropped else {}))
        elif note != item["note"]:
            item["note"] = note or ("" if any(r.wrong for r in found) else _PLAIN_NOTE[item["grade"]])


_FOUND_IT = "原因你说对了。"


def _against_run(turns, points, groups, ran):
    """当场跑过的，以跑出来的为准：每一句都写明结果；和他说的不一样，这道题不再夸，列进要补的。"""
    for group in groups:
        found, ids = grounds.remarks(group, ran), {row["turn_id"] for row in group}
        item = next((x for x in turns if x["turn_id"] in ids and x["grade"] != "void"), None)
        if item and grounds.explained(group, ran) and not item["note"].startswith(_FOUND_IT):
            # 问的就是哪一步出的错，他指对了，这一问就是答到了。说错的那句记在前面那一问上。
            more = item["note"] if item["grade"] == "clear" and item["note"] != gap_check.CLEAR and not _DENIED.search(item["note"]) else ""
            item.update(grade="clear", note=_FOUND_IT + more)
            points = [p for p in points if p["kind"] != "gap" or p["turn_id"] not in ids]
        if not found:
            continue
        if item and "ran_against" not in item:
            item.update(note="".join([_unsaid(item["note"], found), *(r.line for r in found)]), ran_against=any(r.wrong for r in found))
            if item["ran_against"]:
                item["checked_quotes"] = [r.said for r in found if r.wrong]
        # 说错了的那道题不夸。没核对出结果的那一句也不夸，其余照旧。
        loose = [r.said for r in found if r.kind == "unsure"]
        points = [p for p in points if p["kind"] != "keep" or p["turn_id"] not in ids
                  or not any(r.wrong for r in found) and not any(said and said in p["quote"] for said in loose)]
        wrong = next((r for r in found if r.wrong and not r.fixed), None)
        if (item and wrong and (place := _place(item, group, wrong.said))
                and not any(p["kind"] == "gap" and p.get("checked") and p["turn_id"] in ids for p in points)):
            # 跑出来就是凭据，不用再请人复核。原先那条没复核过的由它替下，一道题只列一处。
            points = [p for p in points if p["kind"] != "gap" or p["turn_id"] not in ids]
            item.pop("withdrawn", None)
            points.append({**{key: item[key] for key in ("turn_id", "turn_ids", "question_id", "question", "label", "answers", "stage") if key in item},
                           **place, "kind": "gap", "note": wrong.line, "practice": wrong.practice,
                           "know": "", "say": "", "variant": "", "checked": True, "ran": True})
    # 跑出来不对的那句，不能又在别的题上提醒他“也直接说出来”。
    wrong = [r for group in groups for r in grounds.remarks(group, ran) if r.wrong]
    for item in turns:
        if (cited := re.search(r"“([^”]+)”，这一问也直接说出来", item.get("more") or "")) and any(r.about(cited[1]) for r in wrong):
            item.pop("more")
    return points


def _place(item, group, said):
    """只引这次作答中确实说过的那句。"""
    home = next((row for row in group if row["turn_id"] == item["turn_id"]), None)
    at = home["answer"].find(said) if home and said else -1
    return {"quote": said, "offset": at} if at >= 0 else None


def _with_previous(hint, previous):
    """一次只评一问，带上紧挨着的上一问，"那这个呢"这类接话才看得懂。"""
    context = (f"\n上一问（只作背景，不评）：{previous['question'][:80]}\n上一答：{previous['answer'][:200]}"
               if previous else "")
    return hint[: 1500 - len(context)] + context


_ASK = ("这次只有一道题{again}。写一句讲评；答得不够或没答到就在points给一处gap，确实答得好给一处keep，都谈不上就留空。只评本人实际说过的内容。")
_REWRITE = "上一稿里这些写法，源码、改动和他的原话里都没有：{words}。重写时提到代码只能照抄看得到的写法，拿不准就用中文讲，不写代码。"
_TEXTS = ("note", "practice", "know", "say", "variant")


async def _feedback_one(mission_id, plan, group, rows, hint, generate, excluded_pairs, told, ran=None):
    """一道题一次送审。讲评里出现依据中没有的代码时重写一次，还有就去掉那一句。"""
    real = grounds.sources(plan, group, rows, ran)
    result = await _review_question(mission_id, plan, group, hint, generate, excluded_pairs, told, ran)
    words = _invented(result, real)
    if words:
        spent = result["usage"]
        try:
            second = await _review_question(mission_id, plan, group, hint, generate, excluded_pairs, told, ran,
                                            _REWRITE.format(words="、".join(words[:6])[:400]))
        except HTTPException:
            second = None  # 重写没成，第一稿去掉假代码照样能用
        if second and second["turns"]:
            result = {**second, "usage": {key: (spent.get(key) or 0) + (second["usage"].get(key) or 0) for key in spent}}
        _strike(result, real)
    _by_run(result, group, ran)
    if not grounds.proven(group, ran):
        for item in result["turns"]:
            result["points"] = unrun.tidy(item, result["points"], group)
    return result


def _invented(result, real):
    return list(dict.fromkeys(word for item in [*result["turns"], *result["points"]] for key in _TEXTS for word in invented(item.get(key) or "", real)))


_PLAIN_NOTE = {"clear": gap_check.CLEAR, "partial": "你讲到了一部分，题目点名要的还差一步。", "missing": "题目问的这一点，你还没有说到。",
               "unsure": "这一问你没答出来，要补。", "void": "这一问不算。"}


def _strike(result, real):
    """仍有假代码的那一句去掉。要点说不清缺什么就整条不留，练法空了换成不带代码的。"""
    for item in [*result["turns"], *result["points"]]:
        for key in _TEXTS:
            if item.get(key):
                item[key] = keep_real(item[key], real)
    for item in result["turns"]:
        item["note"] = item["note"] or _PLAIN_NOTE[item["grade"]]
    result["points"] = [p for p in result["points"] if p["note"]]
    for item in result["points"]:
        item["practice"] = item["practice"] or gap_check.PRACTICE


async def _review_question(mission_id, plan, group, hint, generate, excluded_pairs, told, ran, more=""):
    """送审一次并核对回来的结果。引文必须仍在原答的原位，没被讲评到时写明原因。"""
    chunk = gap_check.questions_numbered(group)
    given = grounds.evidence(plan, group, ran)
    batch = pack_episode(chunk, MAX_BLOCKS - len(given), excluded_pairs=excluded_pairs)
    evidence = [*given, *batch.evidence]
    result = await generate(
        "session_feedback",
        mission_id,
        _ASK.format(again=f"，他先后答了{len(group)}次" if len(group) > 1 else "") + more,
        evidence,
        mode="training",
        session_id=plan["session_id"],
        question=hint,
        budget={"total_timeout_s": 45, "max_tool_calls": len(evidence)},
    )
    blocks = {item["id"] for item in evidence}
    answers = {row["turn_id"]: row for row in chunk}
    positions = {row["turn_id"]: row["display_position"] for row in chunk}
    labels = {ref: f"第{positions[turn_id]}问" for ref, turn_id in batch.refs.items()}
    try:
        reads = set(result.get("retrieval_used_ids") or ())
        if reads != blocks or not set(result["evidence_ids"]) <= blocks:
            raise ValueError("unread or missing material")
        turns = [_located(item, batch, answers, ("grade", "skill", "note", "fault", "premise")) for item in result["turns"]]
        if len(turns) > 1:
            raise ValueError("duplicate assessment for one question")
        # 指不出题面里哪几个字没回应，就不能说他只讲了一部分。列了缺口的留给复核定。
        for item, row in zip(result["turns"], turns, strict=True):
            row["lacks"] = item["lacks"].strip()
            if row["grade"] == "partial" and not any(p["kind"] == "gap" for p in result["points"]) and not gap_check.named(
                    row["lacks"], questions.of(group[0])["question"]):
                row.update(grade="clear", note=_PLAIN_NOTE["clear"])
        points = [_located(item, batch, answers, ("kind", "note", "practice", "know", "say", "variant"))
                  for item in result["points"]]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(502, "逐轮讲评与原答对不上，这一段未保存。") from None
    if any(item["grade"] not in ORAL_GRADES or item["skill"] not in SKILL_LABELS for item in turns) or any(
        item["kind"] not in {"keep", "gap"} for item in points
    ):
        raise HTTPException(502, "逐轮讲评的类别不在约定范围内，这一段未保存。")
    if turns:
        # 讲评和引文要落在同一次回答上，不能拿另一句补位。
        points = [p for p in points if p["turn_id"] == turns[0]["turn_id"]]
    whole = {**group[0], "question": questions.of(group[0])["question"], "answers": [row["answer"] for row in group]}
    about = {"turn_ids": [row["turn_id"] for row in group], "question_id": questions.of(group[0])["question_id"],
             "question": whole["question"], "label": questions.label_of(positions.values()),
             "answers": questions.answers_of(group, positions),
             "stage": group[0].get("stage_title") or group[0].get("stage_id") or ""}
    for item in [*turns, *points]:
        item.update(about)
        for key in ("note", "practice"):
            if key in item:
                item[key] = _display_text(item[key], labels)
    turns, points = _rule(turns, points, {row["turn_id"]: whole for row in group}, {row["turn_id"]: told[group[0]["turn_id"]] for row in group}, told["all"])
    # 读不全或没被讲评的原答不留空，原因随记录保存，导出时逐轮显示。
    failures = []
    if not turns:
        long = {*batch.coverage["omitted_turns"], *batch.coverage["partial_turns"]}
        unread = [turn_id for turn_id in about["turn_ids"] if turn_id in long]
        rest = [turn_id for turn_id in about["turn_ids"] if turn_id not in long]
        if unread:
            failures.append({"turns": unread, "reason": "原答过长，超出单次讲评的读取范围。"})
        if rest:
            failures.append({"turns": rest, "reason": "模型没有对这一轮给出讲评。"})
    return {"turns": turns, "points": points, "failures": failures,
            "usage": {"calls": 1, **{key: (result.get("usage") or {}).get(key) or 0 for key in ("input_tokens", "output_tokens")}}}


def _located(item, batch, answers, keys):
    """服务端已把位置换成原话；这里回到原答再核对一次，对不上就拒绝这一块。"""
    turn_id = batch.refs[item["at"]]
    quote, offset = item["quote"], item["offset"]
    if not _quote_in(answers[turn_id]["answer"], quote, offset):
        raise ValueError("quote moved")
    return {"turn_id": turn_id, "quote": quote, "offset": offset, **{key: item[key] for key in keys}}


def _told(plan, selected):
    """每一问提出之前本人已经说过或写过的话。判断面试官有没有问出本人没说过的事时只看这些。"""
    dossier = plan.get("material", {}).get("dossier", {})
    said = json.dumps([dossier.get("priority"), dossier.get("projects"), plan.get("corrected_roles")], ensure_ascii=False)
    told = {}
    for row in selected:
        told[row["turn_id"]] = said
        said += row["answer"]
    return {**told, "all": said}


def dont_know(answer, question=""):
    """短回答里只有“不知道”一类的话。后面补了实质内容的长回答不算。问的就是做没做过，说没做过是回答。"""
    if guide.yes_or_no(question):
        answer = re.sub(r"没(?:有)?做过", "", answer)
    text = re.sub(r"[\s，。、！？,.!?…]+", "", answer)
    return len(text) <= 24 and bool(_DONT_KNOW.search(answer))


# 问的是题目本身：某个词指什么、面试官说的是哪一样。
_ABOUT = re.compile(r"什么意思|啥意思|指的是|是指|(?:你|您)(?:是)?(?:想)?(?:说|指|问|讲|提|听|了解)|没听懂|没听清|没太?明白")
_CUE = re.compile(_ABOUT.pattern + r"|是什么|是不是[说问]|想(?:先|再)?确认一下|不(?:太|是很)?确定.{0,30}(?:哪|什么)|再说一遍|再解释|(?<!可)能.{0,4}(?:解释|说明|讲讲)")


def _asks_only(answer):
    """整段都在问面试官。只要有一句在正面回答，就还算作答。"""
    parts = [part for part in re.findall(r"[^。？?！!\n]+[。？?！!]*", answer) if len(re.sub(r"\W", "", part)) > 4]
    # 问完补一句为什么要问，还是在问。长的多半已经在讲内容，不算。
    if len(parts) > 1 and re.match(r"\W*因为", parts[-1]) and len(re.sub(r"\W", "", parts[-1])) <= 20:
        parts.pop()
    return bool(parts) and all(re.search(r"[？?]$|[吗呢么]。?$", part.strip()) or _CUE.search(part) for part in parts)


def _only_asked(turn):
    """旧记录没有标出来的反问：整段都是问句，而且问的是题目里的词。试着猜答案的问句不算。"""
    text = turn.get("answer") or ""
    return ("asked_only" not in turn and not turn.get("control") and turn.get("stage_id") != "questions"
            and _asks_only(text) and bool(_ABOUT.search(text)))


# 问完补一句自己只是拿来用的，还是在问。
_ONLY_USED = re.compile(r"(?:直接|只是?|只会|就是?|都是?)(?:在|会)?(?:调|用|套)|没(?:有)?(?:深入|仔细|细|怎么)?(?:研究|了解|看|学|接触)过?")
_CORRECTS = re.compile(r"更正|纠正|说[错反]|弄反|记错|口误")
_OWNS = re.compile(rf"我(?:只|主要|自己)?(?:负责|做|写)|{_DONE_BY}|{guide.NOT_ME}")
_OTHERS = re.compile(rf"不归我|{guide.NOT_ME}|{_DONE_BY}")


def _not_answering(turn):
    """整段只是在提问、更正分工，或要求换题、往下走。说不知道的是作答，照样要评。"""
    text, asked = turn.get("answer") or "", turn.get("question") or ""
    if (turn.get("asked_only") or turn.get("control") or turn.get("stage_id") == "questions" or not text.strip()
            or turn.get("source_check") or turn.get("challenge_receipt") or dont_know(text, asked)):
        return False
    if turn_rules.wants_next_stage(text) or turn_rules.only_wants_change(text):
        return True
    heard = guide.read(text, asked)
    if heard.pure:
        # 说了自己没做过、不会，再请面试官先讲，是没答上来，要补。那块不归他管的不算。
        return not (heard.stuck or heard.help in {"tell", "show"} and not _OTHERS.search(text) and guide.at_a_loss(text, asked))
    clauses = [c.strip() for c in re.split(r"[，。！？；\n,;!?]", text) if c.strip()]
    if heard.asks in {"term", "method", "which"} and heard.said:
        return all(_ONLY_USED.search(c) for c in re.split(r"[，。；]", heard.said) if c.strip())
    # 题目问的就是谁做的，说分工就是回答。
    fixes = _CORRECTS.search(text) or (turn.get("decision") or {}).get("interaction") == "role_answer"
    return bool(fixes and not re.search(r"谁|分工|哪(?:些|部分|一?块).{0,8}你|你.{0,6}哪(?:些|部分|一?块)", re.split(r"[，。：]", asked.rstrip("？?。"))[-1])
                and any(_OWNS.search(c) and interview_control.duty_only(text, c) for c in clauses))


def _only_clarified(turn):
    """面试官问的是他想聊哪一个，答的是选哪个。澄清不是考题，不评。"""
    return bool(not turn.get("control") and guide.asks_topic(turn.get("question")))


def declined_answer(turn):
    """被现场当作“换个方向”略过、其实是本人对这一问的回答：说不知道，或讲了一段。点按钮换题不算。"""
    text = turn.get("control_text") or ""
    if (not turn.get("control") or turn.get("engine") == "control" or turn.get("stage_id") == "questions"
            or (turn.get("decision") or {}).get("intent") != "pivot" or turn.get("asked_only")):
        return None
    return text if dont_know(text) or len(text) >= 30 else None


def with_declined(turns):
    """复盘里这些回答要算数。现场记录不改，只改复盘看到的视图。"""
    return [{**t, "control": False, "answer": text} if (text := declined_answer(t)) else t for t in turns]


_CHECK_IN = re.compile(
    r"(?:那|请问|现在|这边|你|您|都|已经|还)*(?:可以|能不能|能否|能|有没有)?"
    r"(?:(?:看|听)(?:得?[到见清]|清楚)(?!.*(?:怎么|如何|哪|什么|为什么|多少)).{0,32}|准备好(?:开始面试|开始)?)"
    r"(?:了?[吗么吧]|没[有]?|了)?[？?]?")
_SKIP = re.compile(
    r"(?:要不|咱们?|我们|我想|可以|能不能|请|先|就|直接|这(?:一?道)?题|这个问题)*跳过"
    r"(?:这(?:一?道)?题|这个问题|一下)?(?:吧|了|好吗|可以吗|行吗|吗)?$")


def _process_note(turn):
    if turn.get("stage_id") == "questions" or turn.get("muted"):
        return ""
    question = re.split(r"[。！!？?\n]", (turn.get("question") or "").rstrip("。?？ "))[-1].strip()
    checking = bool(_CHECK_IN.fullmatch(re.split(r"[,，]", question)[-1].strip())
                    and not re.search(r"如果|要是|假[如设]|当.+时", question))
    parts = [c.strip() for c in re.split(r"[，。？！…,.!?\n]", turn.get("answer") or turn.get("control_text") or "") if c.strip()]
    if any(map(_SKIP.fullmatch, parts)) and (checking or all(_SKIP.fullmatch(c) or turn_rules.only_wants_change(c) for c in parts)):
        return "这题跳过了。"
    return "确认面试是否能继续，不计入作答。" if checking else ""


def review_turns(turns):
    """复盘看到的视图：补回被略过的回答，再标上每轮回答的是哪道原题。现场记录不改。muted是本人停用或撤回的，和没在作答的一样不评。"""
    shown = []
    for t in with_declined(turns):
        if note := _process_note(t):
            t = {**t, "asked_only": True, "review_note": note, "summary": note}
        elif t.get("muted") or _only_asked(t) or _not_answering(t) or _only_clarified(t):
            t = {**t, "asked_only": True}
        shown.append(t)
    return questions.with_questions(shown)


def _void_reason(item, row, said):
    """哪些问不计入由这里裁定：模型只能指认，指认的字句要在题面里、又不在本人说过的话里。"""
    premise = item.get("premise", "").strip(" 「」“”‘’\"'。？?")
    answers = row.get("answers") or [row["answer"]]
    if any(map(_DISPUTE.search, answers)) and (len(answers) == 1 or item.get("grade") != "clear"):
        return "你当场指出了这一问的前提不对，不算你答得不好。"
    question = row.get("question", "")
    # 面试官明说是假设出来的条件，不是在说本人做过什么。
    framed = premise in question and (re.search(r"假设|假如|设想", question[:question.find(premise) + len(premise)])
                                      or any(premise in s and re.search(r"如果|要是", s) for s in re.split(r"[。？！?!]", question)))
    # 固定题库里的题不带任何关于本人的事实，问不出“没说过的事”。
    fixed = question.removeprefix("假设有这样的情况。") in _BANK
    # 题面引了本人原话时，模型常把"你提到"连引号一起当成问错的字，要核对的是引号里那句。
    echoed = any(quoted in premise and quoted in said for quoted in re.findall(r"[“「『]([^“”「」『』]{2,})", question))
    # 本人照样讲清了，说明这一问没把他问住，照常算数；否则会把答得好的也抹掉。
    if item.get("fault") == "bad_question" and item.get("grade") != "clear" and not fixed and len(premise) >= 2 and premise in question and premise not in said and not framed and not echoed:
        return f"面试官问到了你没说过的事（“{premise}”），这一问不算。"
    if item.get("fault") == "role_fix" and _ROLE_FIX.search(answers[-1]):
        return "这句是在更正分工，后面按更正后的讲。"
    if item.get("fault") == "only_asked" and item.get("grade") != "clear" and all(map(_asks_only, answers)):
        return "这段是在问题目的意思，不算作答。"
    return None


# 讲得清不清楚看得见，说得对不对没人核对过。夸的话里不替他担保。
_SURELY = re.compile(r"(?:准确|正确|精准|严谨)(?:而?清晰)?地?(?=指出|识别|还原|推演|描述|解释|说明|判断|区分|拆解|列|讲|说|给|抓|把握)")
_VOUCH = re.compile(r"(?:准确|正确|精准)(?!率|性|度|段落|答案|结果|地)|严谨|闭环|自洽|无误|没错|(?:说|答|讲)对了?(?![比照应])|符合(?:实际|事实)|无懈可击")


def _visible(text):
    """去掉担保他说得对的字眼，只留看得见的部分。剩不成一句话就返回空。"""
    text = _SURELY.sub("", text)
    if not _VOUCH.search(text):
        return text
    kept = [part for part in re.split(r"[，。；]", text) if part and not _VOUCH.search(part)]
    return "，".join(kept) + "。" if kept and kept[0].startswith("你") else ""


# “我会先查状态”是打算。“我会说明是写入瓶颈”“这块由我主导”是在讲发生过的事，照着说就成了编经历。
_INTENDS = re.compile(r"我(?:会|打算|可以|想|需要|应该|的理解|理解|的思路|认为|觉得|没|还没|不)")
_RECOUNTS = re.compile(r"我(?:会|打算|可以|想|需要|应该)(?:先|再|直接|主动|明确|具体|重点|如实)*(?:说(?!服)|讲|分享|举|提到|介绍|指出|强调|承认|展示|提供|拿出|回答|回顾|补充说明)(?:清楚?|明白)?")
_HAPPENED = re.compile(r"^明?(?:是|因为|由于)|(?:导致|限制|造成|影响|遇到|出现|解决|采用|放弃|用|做|选)了|某[次个]|有一次|案例|报表|截图|日志")
_CREDIT = re.compile(r"(?:由|是)我(?:主导|牵头|独立|负责|做|写|定|完成)|我(?:来)?(?:主导|牵头|独立|单独|亲自|一个人|负责)")


def invents(say, said):
    """示范句有没有替他编经历。讲到做过的事，那几小句里得有近半的字眼在他说过、写过的话里找得到。"""
    for sentence in filter(None, map(str.strip, re.split(r"[。；！？;!?]", say))):
        told = _RECOUNTS.match(sentence)
        own = sentence.startswith("我") and not _INTENDS.match(sentence)
        for part in map(str.strip, re.split(r"[，,]", sentence[told.end():] if told else sentence)):
            claims = own or _CREDIT.search(part) or told and _HAPPENED.search(part) and not re.search(r"什么|怎么|如何|哪", part)
            if len(part) >= 4 and claims and not turn_rules.mostly_said(part, said, 0.45):
                return True
    return False


def _rule(turns, points, answers, told, said=""):
    """把模型的逐问评价收成可展示的结论：不算数的问不评，缺口和表扬各归各位。"""
    for item in turns:
        row = answers[item["turn_id"]]
        reason = _void_reason(item, row, told[item["turn_id"]])
        item.pop("fault", None)
        item.pop("premise", None)
        if reason:
            item.update(grade="void", note=reason)
        elif all(dont_know(said, row["question"]) for said in row.get("answers") or [row["answer"]]):
            item["grade"] = "unsure"
            if not _DONT_KNOW.search(item["note"]):
                item["note"] = "这一问你没答出来，要补。"
        if item["grade"] == "clear":
            item["note"] = _visible(item["note"]) or _PLAIN_NOTE["clear"]
        else:
            item["note"] = _DODGED.sub("你没有回应", item["note"])
    grades = {item["turn_id"]: item["grade"] for item in turns}
    allowed = {"gap": {"partial", "missing", "unsure"}, "keep": {"clear", "partial"}}
    kept = []
    # 同一问同一类只留第一处。
    for item in {(p["turn_id"], p["kind"]): p for p in reversed(points)}.values():
        if grades.get(item["turn_id"]) not in allowed.get(item["kind"], ()):
            continue
        if item["kind"] == "keep":
            item["note"] = _visible(item["note"])
            if not item["note"]:
                continue
        # 没答出来的题，本人没有做过的事可引。示范只能是打算怎么做，不能替他编经历。
        unanswered = grades[item["turn_id"]] in {"missing", "unsure"}
        if item["kind"] == "gap":
            item["note"] = _DODGED.sub("你没有回应", item.get("note") or "")
        if not item["say"].startswith(_PLANNED if unanswered else "我") or invents(item["say"], said):
            item["say"] = ""
        kept.append(item)
    return turns, kept


def _quote_in(answer, quote, offset):
    return (
        isinstance(quote, str)
        and bool(quote.strip())
        and type(offset) is int
        and offset >= 0
        and answer.startswith(quote, offset)
    )


def saved_feedback(records, turns):
    """每场取一份已保存的讲评：有当前版本用当前版本，只有旧版就照旧展示，重评由本人决定。

    同一版有好几份时取最新的。停用以后重评过、又再打开，先前那份评得更全，就还用先前的。"""
    shown = {}
    for row in records:
        if row.kind != "session_feedback":
            continue
        sid, now = row.data.get("session_id"), row.data.get("version") == FEEDBACK_VERSION
        if sid in shown and not now and not shown[sid].get("outdated"):
            continue
        found = current_feedback(row.data, turns, {t["turn_id"] for t in turns if _older(row, t)})
        if sid not in shown or not now or shown[sid].get("outdated") or len(found["turns"]) >= len(shown[sid]["turns"]):
            shown[sid] = found
    return shown


def _gap_quote(point, turn, grade):
    """只用本题回答里的相关原话指出不足。"""
    quote = point["quote"]
    if not _quote_in(turn.get("answer") or "", quote, point["offset"]):
        return False
    question = questions.of(turn)["question"]
    if dont_know(quote, question) or point.get("ran"):
        return True
    if _not_answering({"answer": quote, "question": question}) or turn_rules.off_topic(quote):
        return False
    if turn_rules.asks_back(quote) or re.search(r"(?:你们|贵司|你(?:后面|背后|自己)|福利|上班|待遇).*(?:吗|哪|什么|怎么|多少|[？?])", quote):
        return False
    if _CORRECTS.search(quote) and not re.search(r"谁|分工|负责|哪一?部分", question) and re.search(r"队友|同事|只管|负责|是.{1,8}[调写做]的", quote):
        return False
    # 摘了半句的，回到原句找题目里的词。只答了一句时可能省掉主语。
    topic = turn_rules.names(re.sub(r"怎么做|怎么|如何|怎样|什么|为什么|哪[个一]|当时|这个|做法|情况", "", question))
    sentences = guide.sentences(turn["answer"])
    sentence = next((s for s in sentences if quote in s), quote)
    return not topic or bool(turn_rules.names(sentence) & topic) or grade != "missing" and len(sentences) == 1


def current_feedback(data, turns, changed=()):
    """回读时逐条核对：原答仍有效且引文仍在原位才展示，不改历史记录。changed是讲评写下以后又改过口的那几答。"""
    valid = {row["turn_id"]: row for row in select_answers(turns, data.get("session_id"))}
    def kept(items):
        answer_of = lambda item: valid.get(item.get("turn_id"), {}).get("answer", "")  # noqa: E731
        return [item for item in items if _quote_in(answer_of(item), item.get("quote"), item.get("offset"))]

    asked = questions.view(turns, data.get("session_id"))
    # 当时当成作答一起评了、其实没在作答的几轮，拿掉以后其余的评价照旧作数。
    aside = {t["turn_id"] for t in turns if t.get("asked_only") and not t.get("muted")}
    old = _old_words(turns, set(changed))
    leaning = {key for item in [*data.get("turns", ()), *data.get("points", ())] if any(map(old.quotes, _says(item))) for key in item.get("turn_ids") or [item["turn_id"]]}
    touched = {t["turn_id"] for t in turns if t.get("muted")} | set(changed) | leaning
    def whole(item):
        # 同一道题里有一次回答改过、停用或撤回了，合起来的评价就不再作数。
        ids = item.get("turn_ids")
        return not touched.intersection(ids or [item["turn_id"]]) and (not ids or [key for key in ids if key not in aside] == asked.get(item["turn_id"], {}).get("turn_ids"))

    # 老记录可能重复。冲突评价不任选其一，也不为同一条原答重复计分。
    unique = {}
    for item in filter(whole, kept(data.get("turns", ()))):
        key = item["turn_id"]
        if unique.setdefault(key, item) != item:
            unique[key] = None
    from proofpilot.domain.reporting.reading import superseded_claims

    amendments = superseded_claims(list(valid.values()))
    entries = []
    for item in unique.values():
        if not item:
            continue
        key = item["turn_id"]
        # 同一道题里有哪次是提示之后说的，整道题就标上，不能拿来证明他自己会。
        if item.get("turn_ids") and not asked[key]["hint"]:
            item = {k: v for k, v in item.items() if k != "assisted"}
        if (helped := valid[key].get("assisted")) or item.get("turn_ids") and asked[key]["hint"]:
            item = {**item, "assisted": {**(helped or {}), "level": max((helped or {}).get("level") or 0, asked[key]["hint"])}}
        if item.get("turn_ids"):
            item = {**item, "turn_ids": asked[key]["turn_ids"], "answers": asked[key]["answers"]}
        if key in amendments:
            item = {**item, "amended_by": amendments[key], "note": "这是更正前的判断。后文已补正，以后来的回答为准。"}
        entries.append({**unrun.at_home(item, [valid[k] for k in item.get("turn_ids") or [key]])})
    order = {row["turn_id"]: n for n, row in enumerate(entries)}
    original = {row["turn_id"]: row for row in turns if row["turn_id"] in valid}
    against = {row["turn_id"] for row in entries if row.get("ran_against")}
    points = []
    for point in filter(whole, kept(data.get("points", ()))):
        key = point["turn_id"]
        if key not in order or point.get("ran") and key not in against:
            continue
        grade = entries[order[key]]
        if point.get("kind") == "gap" and (key in amendments or not _gap_quote(point, original[key], grade["grade"])):
            continue
        point = {**point, "excerpt": excerpt(point["quote"])}
        if point.get("turn_ids"):
            point.pop("assisted", None)
            if grade.get("assisted"):
                point["assisted"] = grade["assisted"]
        points.append(point)
    if data.get("version") != FEEDBACK_VERSION:
        # 旧版讲评按生成时的样子展示，不套新规则，也不补下结论。
        return {**data, "turns": entries, "points": points, "conclusion": None, "outdated": True}
    # 先前存下的讲评也过一遍：没跑过的不说跑过，也不判结果对错。
    for item in entries:
        if not unrun.proven(item):
            ids = item.get("turn_ids") or [item["turn_id"]]
            here = [p for p in points if p["turn_id"] in ids]
            tidied = unrun.tidy(item, here, [valid[key] for key in ids])
            points = [p for p in points if p["turn_id"] not in ids] + tidied
    points.sort(key=lambda p: order.get(p["turn_id"], 0))
    # 最容易被追住的排前面。每类只留几处，多了等于没有重点。
    severity = {row["turn_id"]: min(_SEVERITY.get(row.get("grade"), 3), 1 if row.get("ran_against") else 3) for row in entries}
    points.sort(key=lambda item: severity.get(item["turn_id"], 3))
    # 表扬反过来：先挑讲清了的。
    keeps = sorted((p for p in points if p.get("kind") == "keep"), key=lambda p: -severity.get(p["turn_id"], 3))
    # 只列复核过站得住的缺口。没来得及查的不拿出来说，但结论里要交代还有几处。
    gaps = [p for p in points if p.get("kind") == "gap"]
    shown = [p for p in gaps if p.get("checked")][:gap_check.SHOWN]
    # 列进要补的那道题，不同时放进答得好的，也不再另说一句“还可以补”。
    listed = {p["turn_id"] for p in shown}
    for row in entries:
        if row["turn_id"] in listed:
            row.pop("more", None)
    points = [*shown, *[p for p in keeps if p["turn_id"] not in listed | against][:2]]
    waiting = len(gaps) - sum(bool(p.get("checked")) for p in gaps) if len(shown) < gap_check.SHOWN else 0
    failures = list(data.get("failures") or ())
    # 作废的那几条，剩下还有效的回答可以补评。
    void = [[key for key in item.get("turn_ids") or [item["turn_id"]] if key in valid] for item in data.get("turns", ()) if touched.intersection(item.get("turn_ids") or [item["turn_id"]])]
    failures.extend({"turns": ids, "reason": "这条讲评引了你后来改掉的说法，不再作数。" if leaning.issuperset(ids) else "你改过或停用了这一题里的回答，原来的讲评不再作数。"} for ids in void if ids)
    judged = {key for row in [*entries, *failures] for key in [row.get("turn_id"), *(row.get("turn_ids") or ()), *(row.get("turns") or ())]}
    if again := [key for key, row in valid.items() if row.get("reopened") and key not in judged]:
        failures.append({"turns": again, "reason": "这几次回答你后来改过或又打开了，还没有评。"})
    if waiting and not any(row.get("check") for row in failures):
        # 一次核对的条数有上限。没轮到的也算没做完，本人点补做就接着核对。
        failures.append({"turns": [p["turn_id"] for p in gaps if not p.get("checked")], "reason": "一次只核对最要紧的几处", "check": True})
    unread = sum(not row.get("check") and any(key in valid for key in row.get("turns") or ()) for row in failures)
    standing = {turn["turn_id"] for turn, _ in owed.asked([t for t in turns if t.get("session_id") == data.get("session_id")])}
    return {**data, "turns": entries, "points": points, "failures": failures,
            "owed": [row for row in data.get("owed", ()) if row["turn_id"] in standing],
            "conclusion": conclusion(data.get("session_id"), entries, points, turns, unchecked=waiting, unread=unread)}


_SEVERITY = {"missing": 0, "unsure": 1, "partial": 2}


def excerpt(quote, limit=90):
    """按整句截取开头几句。一个字都不改，第一句再长也整句给出。"""
    if len(quote) <= limit:
        return quote.strip()
    end = 0
    for found in re.finditer(_SENTENCE_BREAK, quote):
        if end and found.start() > limit:
            break
        end = found.start()
    return quote[:end or len(quote)].strip()


def conclusion(session_id, entries, points, turns, unchecked=0, unread=0):
    """这场大概能不能过。只按逐问结果计数，不给分数。unread是模型没评成的几问，占到三成就先不下判断。"""
    counts = {grade: 0 for grade in (*ORAL_GRADES, "void")}
    for row in entries:
        if not row.get("amended_by") and row.get("grade") in counts:
            counts[row["grade"]] += 1
    total = sum(counts[grade] for grade in ORAL_GRADES)
    clear, partial, missing, unsure = (counts[grade] for grade in ORAL_GRADES)
    # 提示之后才讲清的照样写出来，但不能拿来证明他自己能过。
    good = [row for row in entries if row.get("grade") == "clear" and not row.get("amended_by")]
    helped = sum(bool(row.get("assisted")) for row in entries
                 if row.get("grade") in {"clear", "partial"} and not row.get("amended_by"))
    wrong = sum(bool(row.get("ran_against")) for row in good)
    solid = sum(not row.get("assisted") and not row.get("ran_against") for row in good)
    gaps = any(p.get("kind") == "gap" for p in points)
    if unread and unread * 7 >= total * 3:
        level, headline = "none", f"还有{unread}问没讲评完，先不下结论"
    elif not total:
        level, headline = "none", "这场还没有能下判断的回答"
    elif total >= 2 and (missing + unsure) * 2 >= total:
        level, headline = "risk", "按这场的状态去面，大概过不了"
    elif total < 3:
        level, headline = "short", f"只有{total}问能评，还看不出能不能过"
    elif not missing and not unsure and solid * 5 >= total * 3:
        level, headline = "ready", ("大概率能过，下面几处补上更稳" if gaps else "大概率能过" if unchecked or partial or wrong
                                    else "这场答得扎实，没有必须补的地方")
    else:
        level, headline = "close", "有机会过，但有几处会被追住"
    parts = [f"{value}问{label}" for value, label in
             ((clear, "讲清了"), (partial, "缺关键一步"), (missing, "没答到"), (unsure, "没答出来")) if value]
    basis = (f"{'已经讲评的' if unread else '能评的'}{total}问里：{'，'.join(parts)}。" if total
             else "点“补做”接着评，已经评好的会留着。" if unread else "反问、等待和现场操作不算作答。")
    if helped:
        basis += f"其中{helped}问是提示后答出的，不算独立答对。"
    if wrong:
        basis += f"讲清了的里面，有{wrong}问的说法和跑出来的不一样。"
    if any(len(row.get("turn_ids") or ()) > 1 for row in entries):
        basis += "同一道题答过几次的，合起来算一问。"
    if unchecked:
        basis += f"另有{unchecked}处可能要补的还没核对完，先没有列出来。"
    if unread and level != "none":
        basis += f"还有{unread}问没讲评完，没有算进来。"
    if counts["void"]:
        basis += f"另有{counts['void']}问不计入。"
    skipped = sum(
        1 for t in turns
        if t.get("session_id") == session_id and t.get("control") and t.get("stage_id") != "questions"
        and (t.get("decision") or {}).get("intent") == "ask_employer" and len(t.get("control_text") or "") >= 40
    )
    if skipped:
        basis += f"还有{skipped}段话当时被当成提问，没有评。"
    return {"level": level, "headline": headline, "basis": basis, "counts": counts}


def oral_observations(feedback):
    """口述讲评只给成长轨一个低权重信号；说明不知道或没做过的回答不产生观察。"""
    return [
        {"skill_id": item["skill"], "kind": "oral", "passed": item["grade"] == "clear" and not item.get("ran_against"), "admissible_retest": False,
         "hinted": bool(item.get("assisted"))}
        for item in feedback.get("turns", ())
        if not item.get("amended_by") and not item.get("unrun") and item.get("grade") in ORAL_GRADES[:3] and item.get("skill") in SKILL_LABELS
    ]


_NOT_ANSWERS = {"rephrase", "clarify_question", "ask_employer", "no_questions", "withdraw", "thinking"}


def feedback_text(turn, feedback, *, online, waiting=None):
    """导出时的逐轮反馈：有讲评用讲评，没有就写明原因，不留空。"""
    if turn.get("review_note"):
        return turn["review_note"]
    if turn.get("premise_slip"):
        return turn["summary"]
    item = next((row for row in (feedback or {}).get("turns", ()) if turn.get("turn_id") in (row.get("turn_ids") or [row["turn_id"]])), None)
    if item and item["turn_id"] != turn.get("turn_id"):
        # 同一道题的几次回答只评一次，讲评写在最能回答原题的那一次下面。
        place = next((a["position"] for a in item.get("answers", ()) if a["turn_id"] == item["turn_id"]), None)
        return f"这次和第{place}问答的是同一道题，合起来评，讲评写在那里。" if place else "这次和前后几问答的是同一道题，合起来评。"
    if item:
        helped = "提示后答出。" if (item.get("assisted") or turn.get("assisted")) and item["grade"] in {"clear", "partial"} else ""
        more = f"还可以补一句：{item['more']}" if item.get("more") else ""
        label = "讲清了，但有一处和跑出来的不一样" if item.get("ran_against") and item["grade"] == "clear" else GRADE_LABELS[item["grade"]]
        return f"{helped}{label}。{item['note']}{more}"
    if turn.get("muted"):
        return "你标了这一答不用，没有评。"
    if turn.get("next_action") == "wait" or turn.get("asked_only") or (turn.get("decision") or {}).get("intent") in _NOT_ANSWERS:
        return "澄清题意或思考停顿，不计入作答。"
    if feedback is None:
        if waiting:
            return waiting
        return "未生成逐轮讲评。" + ("打开本场复盘页会自动生成。" if online else "当前未连接模型。")
    failed = next((row["reason"] for row in feedback.get("failures", ()) if turn.get("turn_id") in row["turns"]), None)
    return "讲评未生成：" + (failed or "本场讲评没有覆盖这一轮。")


def feedback_markdown(feedback, notes, labels=None, waiting=None):
    """一场的教练反馈：重点反馈照原样列出，提升清单每条附原话，没生成的写明原因。
    labels 可用报告里的轮次编号替换默认的问次，方便对照下面的问答；waiting 说明这一场为什么还不能生成。"""
    lines = ["讲评由模型根据本场原话生成，可能理解错时间、因果和本人分工，请对照原话核对。", ""]
    # 逐问讲评没认可的那一问，重点反馈里也不拿它当亮点。
    doubted = {key for row in (feedback or {}).get("turns", ()) if row.get("ran_against") or row.get("unrun") or row.get("grade") in {"missing", "unsure"}
               for key in row.get("turn_ids") or [row["turn_id"]]}
    for note in notes:
        praised = note.get("strength_turn") not in doubted
        if note.get("strength_quote") and praised:
            lines.append(f"- 值得保留的原话：「{note['strength_quote']}」")
        if praised and note.get("strength") and note["strength"] != note.get("strength_quote"):
            lines.append(f"- 教练解读：{note['strength']}")
        lines.append(f"- 重点：{note.get('priority', '')}")
        lines.append(f"- 下一步：{note.get('next_step', '')}")
        lines.append("")
    lines.extend(["### 薄弱点与提升清单", ""])
    if feedback is None:
        lines.append(waiting or "本场还没有生成逐轮讲评。打开复盘页会自动生成，也可以在提升清单里点「生成逐轮讲评」。")
    elif not feedback["turns"] and not feedback["points"]:
        lines.append("逐轮讲评没有生成：" + ("；".join(dict.fromkeys(row["reason"] for row in feedback["failures"])) or "原因未记录。"))
    else:
        for kind, title in (("keep", "值得保留"), ("gap", "下次可以更好")):
            chosen = [item for item in feedback["points"] if item["kind"] == kind]
            if not chosen:
                continue
            lines.extend([f"**{title}**", ""])
            for item in chosen:
                quote = excerpt(item["quote"])
                label = (labels or {}).get(item["turn_id"], item.get("label", ""))
                lines.append(f"- {label}「{quote}」{item['note']}")
                lines.append(f"  - 下次回答：{item['practice']}")
            lines.append("")
        for check, words in ((False, "另有部分轮次没有生成讲评"), (True, "另有几处可能要补的还没核对完，先没有列出来")):
            if failed := "；".join(dict.fromkeys(row["reason"] for row in feedback["failures"] if bool(row.get("check")) is check)):
                lines.extend([f"{words}：{failed}", ""])
    return lines


async def evaluate(mission_id, plan, selected, retry, generate, excluded_pairs: list[tuple[str, str]] | None = None):
    """同题重答保留原工作流，整场复盘逐行定位来源。"""
    if not selected:
        raise HTTPException(422, "本场还没有有效回答。")
    if select_answers(selected, plan["session_id"]) != selected:
        raise HTTPException(409, "本场有效回答已经变化，请刷新后重试。")
    hint = review_hint(plan)
    if retry:
        if len(selected) != 1 or retry.get("review_turn_id", selected[0]["turn_id"]) != selected[0]["turn_id"]:
            raise HTTPException(409, "重答与本题不匹配。")
        evidence = evidence_for(selected, retry)
        result = await generate(
            "session_notes",
            mission_id,
            "只比较同一题的首答和这一次重答。区分补充、更正和没有变化，练习只围绕本人实际参与的部分。",
            evidence,
            mode="training",
            session_id=plan["session_id"],
            question=hint,
            budget={"total_timeout_s": 24},
        )
        if set(result.get("evidence_ids") or []) != {"r1"}:
            raise HTTPException(502, "反馈与原答不对应，未保存。")
        turn_id = selected[0]["turn_id"]
        labels = {"r1": f"第{selected[0].get('display_position', 1)}问"}
        sources = {"strength_turn": turn_id, "priority_turn": turn_id, "reviewed_turns": [turn_id]}
        shown = json.loads(evidence[0]["excerpt"])["本人重答"]
        sample = result.get("example")
        if retry["answer"].strip() == selected[0]["answer"].strip() or not sample or sample not in shown:
            result["example"] = None
        else:
            result["example"] = _spoken_example(sample, [retry["answer"]])
    else:
        result, labels, sources = await review_episode(
            mission_id, plan["session_id"], selected, hint, generate, excluded_pairs
        )
    for key in ("strength", "priority", "next_step", "effect"):
        if result.get(key):
            result[key] = _display_text(result[key], labels)
    if not retry:
        _ground_episode(result, selected, sources, excluded_pairs)
        _apply_source_receipt(result, selected, sources, excluded_pairs)
        if result.get("schema_version") == "episode_review-v12" and sources.get("strength_turn"):
            ref = sources["strength_turn"]
            if ref in sources["coverage"]["partial_turns"]:
                # 读到的是片段，后文可能更正。不能把截断的原答当成确定亮点。
                sources["strength_turn"] = result["strength"] = None
            else:
                sources.update(strength_quote=result.get("strength_quote"), strength_offset=result.get("strength_offset"))
                valid = {row["turn_id"]: row for row in selected}
                if not _current_strength({**sources, "schema_version": result["schema_version"],
                                          "strength": result.get("strength")}, valid):
                    raise HTTPException(502, "亮点原话与回答位置不一致，未保存。")
    note = {
        **{
            k: result[k]
            for k in (
                "strength",
                "priority",
                "next_step",
                "example",
                "usage",
                "engine",
                "model",
                "prompt_version",
                "schema_version",
            )
            if k in result
        },
        "session_id": plan["session_id"],
        **sources,
    }
    return transfer_feedback(note) if note.get("schema_version") == "episode_review-v12" else note


def _answered_check(turns, index, excluded_pairs):
    """只判断核对后是否已回应同一追问，不把后文拼回预测或当作已解释正确。"""
    if index + 1 >= len(turns):
        return False
    current, following = turns[index:index + 2]
    ids = {current["turn_id"], following["turn_id"]}
    return (
        current["session_id"] == following["session_id"]
        and following.get("stage_id") == current["stage_id"]
        and (not following.get("probe_id") or following["probe_id"] == current.get("probe_id"))
        and not following.get("source_check")
        and not following.get("correction_of")
        and bool(current.get("followup_question"))
        and current["followup_question"] == following["question"]
        and following.get("display_position", index + 2) == current.get("display_position", index + 1) + 1
        and not any(ids == set(pair) for pair in excluded_pairs or ())
    )


def _apply_source_receipt(result, selected, sources, excluded_pairs):
    """以本题实际选项和同版执行结果核对预测，不能从测试数目推演失败原因。"""
    checked = {row["turn_id"]: i for i, row in enumerate(selected) if _checked_source(row)}
    # 一次选择即使碰巧命中，也不足以支撑模型对本人实现或能力的表扬。
    if sources.get("strength_turn") in checked:
        sources["strength_turn"] = result["strength"] = None
    index = checked.get(sources["priority_turn"])
    insight = sources.get("insight")
    if index is None or not insight:
        return
    record = selected[index]["source_check"]
    insight.update(source_receipt_bound=True, source_receipt_version=SOURCE_REVIEW_VERSION)
    prediction = "全部通过" if record["prediction"] == "pass" else "至少一项不通过"
    if record.get("execution") != "completed":
        result["priority"] = f"你预测{prediction}。这次运行未完成，暂时无法核对。"
        insight.update(kind="boundary", effect="没有完整运行结果，不能判断预测是否命中。")
        result["next_step"] = "保留这版函数与输入，先核对运行中断的位置，再用同一组样例重试。"
        return
    total, passed = record["total_count"], record["passed_count"]
    matched = record["matches_prediction"]
    result["priority"] = (
        f"你预测{prediction}。本场版本共运行{total}项，通过{passed}项，"
        + ("与预测一致。" if matched else "与预测不同。")
    )
    insight["kind"] = "retain" if matched else "boundary"
    if passed < total:
        public_failure = any(
            test.get("passed") is False
            and isinstance(test.get("expected_preview"), str)
            and isinstance(test.get("actual_preview"), str)
            for test in record.get("tests", ())
        )
        if public_failure:
            insight["effect"] = "一项反例就能排除整组全过。仅凭结果还不能区分实现偏差与样例预期有误。"
            if sources["coverage"]["complete"] and _answered_check(selected, index, excluded_pairs):
                result["next_step"] = "重答时把运行前的判断和实测结果分开讲。原因未知就保留这个边界，试着只改一个输入条件再核对。"
            else:
                result["next_step"] = "选一项未通过的样例，先说预期来自哪条需求，再按代码顺序指出实际结果在哪一步分开。"
        else:
            insight["effect"] = "汇总说明至少一项与预期不同，没有给出具体输入，无法据此定位失败原因。"
            result["next_step"] = "自行构造一对只改变一个条件的输入，写出各自的预期值，再按本场代码逐步核对。"
    else:
        insight["effect"] = "通过的只是本组输入，不能据此断定其他边界也满足要求。"
        result["next_step"] = "挑一个影响返回值的条件，只把输入移到它的边界另一侧，先预测哪一步会变，再核对结果。"


# 允许引用后文只证明这段话确实存在，无法证明因果。把跨题关联变成可核实的问题。
_TRANSFER_CHECKS = {
    "mechanism": (
        "换一种实现，也可能出现后文这个结果吗？",
        "先讲决定结果的那一步，再讲你看到的现象。若只看过输出，就指出还需要核对哪条规则。",
    ),
    "cause": (
        "这个现象还可能由什么原因造成？",
        "找出一条能区分两种解释的记录。没有这条依据，就把原因表述为推测。",
    ),
    "timing": (
        "你能确认的是事情发生、系统记录，还是看到结果的时点？",
        "把同一次操作按先后顺序重讲，只给有记录的步骤标时间。把无法确定的间隔留空。",
    ),
    "scope": (
        "后文实际覆盖了哪些样本或条件？换一批输入，结论还成立吗？",
        "把本次核对的范围和结果放在同一句里，再举出一个还没验证的边界。",
    ),
    "ownership": (
        "后文哪一步是你亲手做的？哪些只是你看到或听到的？",
        "先讲自己的操作。如果还用到了别人提供的信息，再交代消息的来源。",
    ),
    "comparison": (
        "两次比较的对象和条件一致吗？",
        "先指出变化的条件，再讲比较结果。如果还有其他变化，就不要把差别归到单一原因上。",
    ),
    "direct": (
        "只听后面这句话，能回答原题要你判断的事吗？",
        "先用一句话回答原题，再挑后文里能支撑它的那一步。若后文只交代了背景，就别把它当作依据。",
    ),
}


def transfer_feedback(note):
    """后文是待核对的证据。禁止模型在联系两题时直接替用户断定实现、因果或做过的事。"""
    insight = note.get("insight") or {}
    if insight.get("kind") != "advance" or insight.get("source_receipt_bound"):
        return note
    check = insight.get("transfer_check")
    prompt, practice = _TRANSFER_CHECKS.get(check if isinstance(check, str) else None, _TRANSFER_CHECKS["direct"])
    # 同一个推断可能同时出现在点评、重点和练法中。只保留可定位的原话与待核对的问题。
    quote = insight.get("support_quote")
    priority = (f"你后来补充过：“{quote}”" if isinstance(quote, str) and 0 < len(quote) <= 112
                else "后面有一段补充。先对照原题，确认其中哪一部分能作为依据。")
    highlight = note.get("strength_quote") if note.get("strength_turn") else None
    return {**note, "insight": {**insight, "effect": prompt}, "priority": priority, "next_step": practice,
            "strength": highlight, "strength_turn": note.get("strength_turn") if highlight else None}


def _amendment_priority(quote):
    """只陈列经核对的后文，不让模型把尚未确定的结果改写成新事实。"""
    if isinstance(quote, str) and 0 < len(quote) <= 112:
        return f"你后来的原话是：“{quote}”"
    return "后文还有一段补充，请对照两次原话，确认最初的说法还能成立到哪一步。"


def _ground_episode(result, selected, sources, excluded_pairs):
    """用原题及核过的原话说明关联；拆开的事件不得借自由文本重新合并。"""
    priority = sources["priority_turn"]
    related = sources["related_turns"]
    positions = {t["turn_id"]: t.get("display_position", i) for i, t in enumerate(selected, 1)}
    answers = {t["turn_id"]: t["answer"].strip() for t in selected}
    if "kind" in result or result.get("schema_version") in {
        "episode_review-v2",
        "episode_review-v5",
        "episode_review-v6",
        "episode_review-v7",
        "episode_review-v11",
        "episode_review-v12",
    }:
        try:
            insight = EpisodeInsight.model_validate(result)
        except ValidationError as exc:
            raise HTTPException(502, "复盘缺少原话或调整依据，未保存。") from exc
        if insight.kind in {"advance", "distinguish", "amend"}:
            if len(related) != 1 or positions[related[0]] <= positions[priority] or not insight.example:
                raise HTTPException(502, "对照必须来自后续另一题的原话，未保存。")
        elif related or insight.example:
            raise HTTPException(502, "这条建议不应借用其他原答，未保存。")

        group = {priority, *related}
        focus = next(t for t in selected if t["turn_id"] == priority)
        frozen = focus.get("probe_id") and focus.get("stage_id") == "project"
        split = any(group.intersection(pair) for pair in excluded_pairs or ())
        partial = group.intersection(sources["coverage"]["partial_turns"])
        # 与第三题拆分只取消那一对。已授权的待区分原话仍可并列核对，
        # 不将它们传给兼容旧版的示范拼接逻辑，也不采纳可能借用已拆材料的转述。
        # 原函数的单题预测由本地回执重新生成全部判语，拆分后仍可单独核对这次选择。
        receipt_only = _checked_source(focus) and not related
        if (not split or insight.kind == "distinguish" or receipt_only) and not partial and not (frozen and related):
            support = related[0] if related else None
            original_answers = {t["turn_id"]: t["answer"] for t in selected}
            focus_offset = result.get("focus_offset")
            support_offset = result.get("support_offset")
            if result.get("schema_version") in {"episode_review-v6", "episode_review-v7", "episode_review-v11", "episode_review-v12"} and (
                focus_offset is None or (support and support_offset is None)
            ):
                raise HTTPException(502, "复盘缺少原答的准确位置，未保存。")
            focus_quote = _located_sentence(insight.focus_quote, original_answers[priority], focus_offset)
            detail = _located_sentence(insight.example, original_answers[support], support_offset) if support else None
            sources["insight"] = {
                "kind": insight.kind,
                "focus_quote": focus_quote,
                "support_turn": support,
                "support_quote": detail,
                "effect": insight.effect,
            }
            # 待区分的说法仅供核对，不能当成可以移入原答的示范。
            result["example"] = detail if insight.kind == "advance" else None
            # 保持早期工作流的内部回放契约。面向用户的历史读取入口统一再次核对。
            if insight.kind == "advance" and result.get("schema_version") == "episode_review-v12":
                check = result.get("transfer_check")
                if isinstance(check, str) and check in _TRANSFER_CHECKS:
                    sources["insight"]["transfer_check"] = check
            if insight.kind == "amend":
                # 被推翻的原答只用于定位，不能顺手成为亮点或被推荐为可直接复用的说法。
                if sources.get("strength_turn") == priority:
                    sources["strength_turn"] = result["strength"] = None
                n, m = positions[priority], positions[support]
                # 模型选中了一对原话，但不能据此认定后一句必然完全推翻前一句。
                result["priority"] = _amendment_priority(detail)
                sources["insight"]["effect"] = f"第{m}问改变了最初的判断，还是收窄了能确认的范围？"
                result["next_step"] = (
                    f"重答第{n}问时，把第{m}问里能确认的变化放在前面。"
                    "暂时无法核实的部分，说明还缺什么依据。"
                )
            if insight.kind == "distinguish":
                n, m = positions[priority], positions[support]
                # 定位和建议是两路输入。原话有效也不能把其他题的判断混进这对原话。
                if split or not _comparison_refs_match(result, n, m):
                    result["priority"] = f"第{n}问和第{m}问说的是同一件事吗？两句话各自适用于什么情况？"
                    result["next_step"] = f"重答第{n}问，先说明适用条件。亲自确认过的和仍然不确定的分开讲。"
                    sources["insight"]["effect"] = "把两句话对应的条件分开讲，听者才能判断它们是否适用于同一件事。"
            if (
                frozen
                and insight.kind == "retain"
                and not (focus.get("source_check") or focus.get("challenge_receipt"))
            ):
                # 未经执行的源码口述只能保留为本人判断，不认证题面和个人示例等价。
                result["priority"] = f"第{positions[priority]}问里可以保留你的判断，重讲时还要把它和题面条件对上。"
                sources["insight"]["effect"] = "先讲操作顺序和触发条件，才能判断你说的结果是否适用于原题。"
                result["next_step"] = "按原题的顺序走一遍。你的例子里，哪一步的条件和题面一致，哪一步有差别？"
            return
        # 此时不能让未经核验的跨题判断通过自然语言重新进入建议。
        if partial:
            result["example"] = None
            sources["related_turns"] = []
            result["priority"] = f"第{positions[priority]}问的材料没有读全，暂时无法判断。"
            result["next_step"] = "先核对原题与完整回答，再决定哪句最能回应问题。"
            return

    # 兼容旧工作流。涉及用户拆分或固定题面时也只展示能独立核对的内容。
    # 只有原题之后的回答才可能是“后来补充”。较早的说法可能已被本人修订。
    forward = [key for key in related if positions[key] > positions[priority]]
    backwards_only = bool(related and not forward)
    sources["related_turns"] = related = forward
    original = answers[priority]
    group = {priority, *related}
    complete = group.difference(sources["coverage"]["partial_turns"])
    sample = result.get("example")
    result["example"] = None if sample == original else _spoken_example(sample, [answers[key] for key in complete])

    split = any(group.intersection(pair) for pair in excluded_pairs or ())
    if not related and not split and not backwards_only:
        return
    # 长答只摘模型选中且能核对的原句，避免截掉后半句的限制条件。
    quote = original if len(original) <= 56 else _spoken_example(result.get("priority"), [original])
    anchor = f"回到第{positions[priority]}问。"
    if priority in complete and quote and len(quote) <= 100:
        anchor = f"第{positions[priority]}问你说「{quote.removesuffix('。')}」。"
    focus = next(t for t in selected if t["turn_id"] == priority)
    question = focus["question"].strip()
    prompt = f"「{question}」" if len(question) <= 80 else f"第{positions[priority]}问"
    if backwards_only and not split:
        result["priority"] = f"{anchor}这次回答里，最想让对方记住哪一点？"
        result["next_step"] = f"再答一次{prompt}，先说你最后确认的判断，再说依据。"
        return
    if not related:
        # 结构化引用通过核对也不代表模型没有在自然语言中借用已拆开的分工或数据。
        result["priority"] = f"{anchor}两段经历已经分开，重答时只讲这次你亲自参与的部分。"
        result["next_step"] = f"再答一次{prompt}，说清哪一步是你亲手做的。如果没有参与，直接说明就好。"
        return

    refs = "、".join(f"第{positions[key]}问" for key in related)
    if focus.get("probe_id") and focus.get("stage_id") == "project":
        # 同一个项目也可能有不同故障和版本。回忆可以对照，不能替代题面条件。
        result["example"] = None
        sources["related_turns"] = []
        result["priority"] = f"第{positions[priority]}问要你按题面推演，{refs}里看到的结果不能直接当成这题的答案。"
        result["next_step"] = f"按原题{prompt}里的条件，从第一处可能改变结果的操作开始，讲清接下来会发生什么。"
        return
    result["priority"] = f"{anchor}{refs}讲的也是这件事吗？"
    # 关联仍待确认。只让用户对照这次原题与明确选中的补充，不预设两段已经有关联。
    available = [key for key in related if key in complete]
    for key in available:
        detail = _spoken_example(result["example"], [answers[key]])
        if detail and len(detail) <= 100:
            result["next_step"] = f"如果是，重答{prompt}时，试着用第{positions[key]}问的原话展开——「{detail}」"
            return
    for key in available:
        detail = answers[key] if len(answers[key]) <= 100 else _sentences(answers[key])[-1]
        if len(detail) <= 100:
            result["next_step"] = f"如果是，带着第{positions[key]}问的这段原话再答一次{prompt}——「{detail}」"
            return
    result["next_step"] = f"如果是，从{refs}找一句自己的原话，带着这个细节再答一次{prompt}。"


def _comparison_refs_match(result, first: int, second: int) -> bool:
    """材料号已转成界面题号。对照建议只能显式指向这两题，不能另引一个未核对的来源。"""
    allowed = {str(first), str(second)}
    for field in ("priority", "effect", "next_step"):
        text = result[field]
        if not set(re.findall(r"第\s*(\d+)\s*问", text)) <= allowed:
            return False
        if re.search(r"\[[tT]\d+(?:[pP]\d+)?(?:[sS]\d+)?\]", text):
            return False
    return True


# 半角问号和叹号只有贴着话尾才算句末：“where id=? and”这类代码里的不能把一句话劈开。
_SENTENCE_BREAK = r"(?<=[。！？])|(?<=[^\s=<>!?&|(,.][!?])(?=\s|[一-龥])|(?<=\.)\s+|[\r\n]+"


def _located_sentence(anchor: str, answer: str, offset: int | None = None) -> str:
    """将短语还原到原答整句，保留可能落在短语之外的否定及分工。"""

    if offset is None:
        # 旧工作流没有位置时只接受唯一命中，避免把肯定句放回更早的否定语境。
        offset = answer.find(anchor)
        if offset >= 0 and answer.find(anchor, offset + 1) >= 0:
            raise HTTPException(502, "这段原话在回答中出现多次，无法确认引用位置。")
    if type(offset) is not int or offset < 0 or not answer.startswith(anchor, offset):
        raise HTTPException(502, "复盘摘录无法在对应回答中定位，未保存。")
    start = offset
    stop = start + len(anchor)
    left = 0
    for boundary in re.finditer(_SENTENCE_BREAK, answer):
        if boundary.end() <= start:
            left = boundary.end()
        elif boundary.start() >= stop:
            return answer[left : boundary.start()].strip()
    return answer[left:].strip()


def _spoken_example(example: str | None, originals: list[str]) -> str | None:
    """只展示能定位到同一条本人原话的连续整句，避免截掉否定、跨题拼接或代写业绩。"""
    if not example:
        return None
    sample = _sentences(example)
    if not 1 <= len(sample) <= 3:
        return None
    for answer in originals:
        parts = _sentences(answer)
        if any(parts[i : i + len(sample)] == sample for i in range(len(parts) - len(sample) + 1)):
            return example
    return None


def _sentences(text: str) -> list[str]:
    """只按句末标点或换行分隔，不在逗号、数字或技术名中间断开。"""
    return [s.strip() for s in re.split(_SENTENCE_BREAK, text) if s.strip()]
