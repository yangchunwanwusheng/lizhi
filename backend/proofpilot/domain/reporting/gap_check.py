"""要放到“最该补”里的缺口，逐条单独复核：原题要不要、他是不是已经说到了。不成立就撤下，换下一条。"""

from __future__ import annotations

import asyncio
import re

from fastapi import HTTPException

from proofpilot.domain.reporting import grounds, questions
from proofpilot.domain.reporting.code_words import keep_real
from proofpilot.domain.reporting.episode_review import MAX_BLOCKS, pack_episode

SHOWN = 3  # 页面上最多放几处
MOST = 5  # 每场最多多花几次调用
AROUND = 2000  # 别的题上的原话最多带多少字
PRACTICE = "把这道题重新讲一遍，先直接回答题目问的，再说依据。"
_RANK = {"missing": 0, "unsure": 1, "partial": 2, "clear": 3}


def _elsewhere(group, rows, excluded):
    """他在同一环节、同一个项目里别处说过的话。由近到远取，超出预算就不再往外找。"""
    own = {row["turn_id"] for row in group}
    first = group[0]
    project = (first.get("decision") or {}).get("project_id")
    apart = {other for pair in excluded or () if own.intersection(pair) for other in pair}
    near = sorted((row for row in rows if row["turn_id"] not in own | apart and (
        row.get("stage_id") == first.get("stage_id") or project and (row.get("decision") or {}).get("project_id") == project)),
        key=lambda row: (row.get("stage_id") != first.get("stage_id"), abs(row["display_position"] - first["display_position"])))
    kept, size = [], 0
    for row in near:
        size += len(row["answer"]) + min(len(questions.of(row)["question"]), 80)
        if size > AROUND:
            break
        kept.append(row)
    return kept


def materials(plan, group, rows, excluded, ran):
    """原题、本人全部相关原话和依据，按发生先后排好。"""
    given = grounds.evidence(plan, group, ran)
    lined = sorted([*questions_numbered(group), *(
        {**row, "ref": f"c{row['display_position']}", "review": {**questions.of(row), "question": questions.of(row)["question"][:80], "hint": 0}}
        for row in _elsewhere(group, rows, excluded))], key=lambda row: (int(row["ref"][1:].partition("v")[0]), row["display_position"]))
    batch = pack_episode(lined, MAX_BLOCKS - len(given), excluded_pairs=excluded)
    return given, batch


def questions_numbered(group):
    """同一道题答过几次、或是从提示里派生出来的，行号是这道题的问次加第几次。"""
    if len(group) == 1 and not (questions.of(group[0]).get("asked") or questions.of(group[0])["hint"]):
        return [{**group[0], "ref": f"t{group[0]['display_position']}"}]
    return [{**row, "ref": f"t{group[0]['display_position']}v{i}"} for i, row in enumerate(group, 1)]


def _marks(text):
    """拆成能对照的字眼：英文和数字按词，中文按字，虚字不算。"""
    return set(re.findall(r"[a-z0-9_]+|[一-鿿]", (text or "").lower())) - set("的了吗呢吧啊你他我它是在和与或有没不被把就都也还这那个")


def named(lacks, question):
    """说缺的这一点是不是原题点了名的。模型偶尔换个说法转述，所以看字眼有没有一半出自题面，不要求逐字相同。"""
    marks = _marks(lacks)
    return bool(marks) and len(marks & _marks(question)) * 2 >= len(marks)


def _to_him(reason, labels):
    """复核理由是说给本人听的：行号换成第几问，“缺口不成立”这类内部说法去掉。"""
    from proofpilot.domain.reporting.interview_notes import _display_text, _visible

    kept = [part for part in re.split(r"[，。；]", _visible(reason)) if part and "缺口" not in part and "lacks" not in part]
    return _display_text("，".join(kept) + "。", labels) if kept and kept[0].startswith("你") else ""


async def _check(mission_id, session_id, plan, point, item, group, rows, hint, generate, excluded, ran):
    given, batch = materials(plan, group, rows, excluded, ran)
    # 有源码时，教他的话也要照着代码推得出来。
    taught = "".join(f"\n{name}：{point[key]}" for key, name in (("know", "要点"), ("say", "示范说法")) if point.get(key)) if given else ""
    result = await generate(
        "session_feedback", mission_id,
        f"核对这条缺口站不站得住：{point['note']}\n给他的练法：{point['practice']}{taught}",
        [*given, *batch.evidence],
        mode="training", session_id=session_id, question=hint[:1500],
        candidates=[{"action": "check_gap", "eligible": True, "detail": "核对一条缺口"}],
        budget={"total_timeout_s": 45, "max_tool_calls": len(given) + len(batch.evidence)},
    )
    try:
        check = result["check"]
        if set(result.get("retrieval_used_ids") or ()) != {item["id"] for item in [*given, *batch.evidence]}:
            raise ValueError("unread material")
        if check["verdict"] not in {"stands", "said", "unfair"} or check["grade"] not in _RANK or check["advice"] not in {"ok", "wrong", "none"}:
            raise ValueError("unknown verdict")
        if check["at"]:
            row = next(r for r in rows if r["turn_id"] == batch.refs[check["at"]])
            if not check["quote"].strip() or not row["answer"].startswith(check["quote"], check["offset"]):
                raise ValueError("quote moved")
            check = {**check, "turn_id": row["turn_id"]}
        elif check["verdict"] == "said":
            raise ValueError("no words behind the verdict")
        places = {row["turn_id"]: row["display_position"] for row in rows}
        check = {**check, "reason": _to_him(check["reason"], {ref: f"第{places[turn_id]}问" for ref, turn_id in batch.refs.items()})}
        # 题面里指不出是哪几个字没回应，这条缺口就经不起他拿原题来对。原来的说法不能再用。
        # 本人明说不知道、或者两次都判整题没回应的，缺的就是整道题，不用再对字眼。
        if item["grade"] != "unsure" and check["grade"] != "missing" and not named(check["lacks"], questions.of(group[0])["question"]):
            if check["verdict"] == "stands":
                check = {**check, "verdict": "unfair", "reason": ""}
            if check["grade"] == "partial":
                check = {**check, "grade": "clear"}
    except (KeyError, TypeError, ValueError, StopIteration):
        raise HTTPException(502, "缺口复核与原答对不上，这一条先不列出。") from None
    return check, result.get("usage") or {}


async def recheck(mission_id, plan, turns, points, groups, rows, hint, generate, *, excluded=None, ran=None):
    """从最严重的缺口查起。站住的打上标记，不成立的撤下来，并把那道题的评价改公道。返回剩下的要点、没查成的题和用量。"""
    graded = {item["turn_id"]: item for item in turns}
    owner = {row["turn_id"]: group for group in groups for row in group}
    waiting = sorted((p for p in points if p["kind"] == "gap" and not p.get("checked")),
                     key=lambda p: (_RANK.get(graded[p["turn_id"]]["grade"], 3), owner[p["turn_id"]][0]["display_position"]))
    standing = sum(p["kind"] == "gap" and bool(p.get("checked")) for p in points)
    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    dropped, missed = set(), []
    while waiting and standing < SHOWN and usage["calls"] < MOST:
        width = min(SHOWN - standing, MOST - usage["calls"])
        batch, waiting = waiting[:width], waiting[width:]
        usage["calls"] += len(batch)
        results = await asyncio.gather(*(
            _check(mission_id, plan["session_id"], plan, point, graded[point["turn_id"]], owner[point["turn_id"]], rows, hint, generate, excluded, ran) for point in batch
        ), return_exceptions=True)
        for point, value in zip(batch, results, strict=True):
            if isinstance(value, HTTPException):
                missed.append((point["turn_id"], value.detail))
                continue
            if isinstance(value, BaseException):
                raise value
            check, spent = value
            for key in ("input_tokens", "output_tokens"):
                usage[key] += spent.get(key) or 0
            group, item = owner[point["turn_id"]], graded[point["turn_id"]]
            better = item["grade"] != "unsure" and _RANK[check["grade"]] > _RANK[item["grade"]]
            if check["verdict"] == "stands" and check["grade"] != "clear":
                point["checked"] = True
                if check["advice"] == "wrong":
                    point.update(practice=PRACTICE, know="", say="", variant="")
                standing += 1
                if better:
                    item["grade"] = check["grade"]
                    item["note"] = keep_real(check["reason"], grounds.sources(plan, group, rows, ran)) or item["note"]
                continue
            # 不成立：这条不列，评价只会改好，不会因为复核变差。
            dropped.add(point["turn_id"])
            if better:
                item["grade"] = check["grade"]
            if item["grade"] != "unsure":
                reason = keep_real(check["reason"], grounds.sources(plan, group, rows, ran))
                item["note"] = reason or ("这道题你讲清了。" if item["grade"] == "clear" else "你讲到了一部分，题目要的还可以说得更完整。")
            item["withdrawn"] = True
    return [p for p in points if not (p["kind"] == "gap" and p["turn_id"] in dropped)], missed, usage
