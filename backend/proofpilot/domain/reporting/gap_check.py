"""要放到“最该补”里的缺口，逐条单独复核：原题要不要、他是不是已经说到了。不成立就撤下，换下一条。"""

from __future__ import annotations

import asyncio
import re

from fastapi import HTTPException

from proofpilot.domain import guide, turn_rules
from proofpilot.domain.reporting import grounds, questions
from proofpilot.domain.reporting.code_words import keep_real
from proofpilot.domain.reporting.episode_review import MAX_BLOCKS, pack_episode

SHOWN = 3  # 页面上最多放几处
MOST = 5  # 每场最多多花几次调用
AROUND = 2000  # 别的题上的原话最多带多少字
CLEAR = "这道题你讲清了。"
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


# 只是承认没做、没想过。问的是有没有时才算回答。
_NOT_DONE = re.compile(r"没(?:有)?(?:特意|专门|怎么|太|去|再|细|真)*(?:做|想|管|构造|处理|考虑|深究|验证|测|碰|接触|监控|研究|用)")


def _answering(sentence, question):
    """这一句是不是真在回应题目。题目问怎么做，只说没做过、不知道，拿来当凭据就站不住。"""
    from proofpilot.domain.reporting.interview_notes import _DONT_KNOW

    closed = guide.yes_or_no(question)
    parts = [part for part in re.split(r"[，。；！？,!?]", sentence) if part.strip()]
    if closed:  # 问做没做过，“没做过”就是回答；“不清楚”仍然不是
        return any(not _DONT_KNOW.search(re.sub(r"没(?:有)?做过", "", part) + "。") for part in parts)
    rest = [part for part in parts if not _NOT_DONE.search(part) and not _DONT_KNOW.search(part + "。")]
    return len(re.sub(r"\W", "", "".join(rest))) >= 4


def _next(group, rows):
    """他答完这道题紧接着说的那一段。刚说完“聊下一个”又把答案补上的，常常就在这里。"""
    last = group[-1]
    row = next((row for row in rows if row["display_position"] > last["display_position"]), None)
    return row if row and row.get("stage_id") == last.get("stage_id") else None


def _spot(question, *words):
    """题面里没回应的那几个字。要能原样指给他看，所以只认逐字出自题面的。"""
    return next((word for word in (w.strip(" “”‘’\"'，。？?") for w in words) if len(word) >= 2 and word in question), "")


def _settle(check, item, group, rows):
    """定下这条缺口的去处：stands列进最该补，drop撤下，more降成“还可以补一句”。

    撤下和抬高评级都要有凭据：逐字引得出他在这道题里、或紧接着说的哪一句，回应的又正是题面上缺口指的那几个字。
    隔得更远的题上说过的，不列进最该补，只提醒他这一问也说出来。
    """
    question = questions.of(group[0])["question"]
    first, need, by = item.get("lacks") or "", check["need"], check["by"].strip(" “”‘’。")
    own, after, closed = {row["turn_id"] for row in group}, _next(group, rows), guide.yes_or_no(question)
    aimed = named(need, question) and (not named(first, question) or named(need, first) or named(first, need))
    # 说题目没问缺口讲的事，need可以留空，但仍要引得出他回应了这道题的哪一句。
    # 初评已经指出题面里是哪几个字，复核却说题目没问，两边对不上，不算凭据。问是不是、有没有的除外：引得出他答的那句就是答了。
    unasked = check["verdict"] == "unfair" and not need.strip() and (closed or not named(first, question))
    order = sorted(rows, key=lambda row: 0 if row["turn_id"] in own else 1 if row is after else 2)
    source = next((row for row in order if turn_rules.quoted(by, [row["answer"]])), None) if by else None
    backed = bool(source) and (aimed or unasked) and _answering(by, question)
    spot = _spot(question, need, first)
    if item["grade"] in {"missing", "unsure"}:
        hint = f"题目问的是“{spot}”，直接回答这一处就好。" if spot else "先用一句话直接回答题目问的，再往下说。"
    else:
        hint = f"题目还问到“{spot}”，再补一句就更完整了。" if spot else "再用一句话直接回应题目问的，就更完整了。"
    if check["verdict"] != "stands":
        if backed and source["turn_id"] in own and (item["grade"] != "unsure" or check["grade"] == "clear"):
            return {"fate": "drop", "by": by}
        same = backed and aimed and source["turn_id"] not in own and named(first, question)  # 初评指的字题面里没有，那句多半答的是另一件事，不拿来撤，也不拿来指路
        if same and source is after:
            return {"fate": "drop", "by": by, "after": True}
        if same:
            return {"fate": "more", "more": f"你在第{source['display_position']}问说过“{by}”，这一问也直接说出来就更完整了。"}
        # 他明说答不上来的，引出来的多半就是那句“不清楚”。复核也没认为讲清了，这道题就还是要补。
        return {"fate": "stands"} if item["grade"] == "unsure" else {"fate": "more", "more": hint}
    # 问是不是、有没有，他答了，缺口就得逐字指得出题面里还有哪几个字没回应。指不出，多半是在追问题目没问的条件。
    if closed and not {"missing", "unsure"} & {item["grade"], check["grade"]} and not _spot(question, need):
        return {"fate": "unasked"}
    # 本人明说不知道、或者两次都判整题没回应的，缺的就是整道题，不用再对字眼。
    if item["grade"] == "unsure" or item["grade"] == check["grade"] == "missing" or named(need, question):
        return {"fate": "stands"}
    if named(first, question) or "missing" in {item["grade"], check["grade"]}:
        return {"fate": "more", "more": hint}
    return {"fate": "extra"}  # 两次都指不出题面里的字，是拿题目没问的来加码


async def _check(mission_id, session_id, plan, point, item, group, rows, hint, generate, excluded, ran):
    given, batch = materials(plan, group, rows, excluded, ran)
    # 有源码时，教他的话也要照着代码推得出来。
    taught = "".join(f"\n{name}：{point[key]}" for key, name in (("know", "要点"), ("say", "示范说法")) if point.get(key)) if given else ""
    after = _next(group, rows)
    follow = f"\nc{after['display_position']}是他答完这道题紧接着说的。" if after and after["turn_id"] in batch.refs.values() else ""
    result = await generate(
        "session_feedback", mission_id,
        f"核对这条缺口站不站得住：{point['note']}\n给他的练法：{point['practice']}{taught}{follow}",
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
        places = {row["turn_id"]: row["display_position"] for row in rows}
        check = {**check, "reason": _to_him(check["reason"], {ref: f"第{places[turn_id]}问" for ref, turn_id in batch.refs.items()})}
        check = {**check, **_settle(check, item, group, rows)}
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
            if check["fate"] == "stands":
                point["checked"] = True
                if check["advice"] == "wrong":
                    point.update(practice=PRACTICE, know="", say="", variant="")
                standing += 1
                continue
            dropped.add(point["turn_id"])
            if check["fate"] == "more":
                # 没有凭据就不改评级，也不当成最该补的。
                item["more"] = check["more"]
                continue
            item["withdrawn"] = True
            if check["fate"] == "unasked":  # 没有凭据，评级不动，只去掉评语里追问的那半句
                said = re.split(r"[，。；]?(?:(?<!不)但|不过|只是|却)", item["note"])[0].rstrip("，。；")
                item["note"] = f"{said}。" if len(said) > 4 else "你讲到了一部分。"
                continue
            if check["fate"] == "extra":
                item.update(grade="clear", note=CLEAR)
                continue
            if item["grade"] != "unsure" and _RANK[check["grade"]] > _RANK[item["grade"]]:
                item["grade"] = check["grade"]
            if item["grade"] != "unsure":
                reason = keep_real(check["reason"], grounds.sources(plan, group, rows, ran))
                item["note"] = f"你{'紧接着就' if check.get('after') else ''}说到了：“{check['by']}”。" if len(check["by"]) <= 60 else reason or CLEAR
    return [p for p in points if not (p["kind"] == "gap" and p["turn_id"] in dropped)], missed, usage
