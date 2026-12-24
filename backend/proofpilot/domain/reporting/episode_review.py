"""在一次复盘调用内按时间读取原答，保留真实来源和未读范围。"""

import json
from dataclasses import dataclass
from itertools import pairwise

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

BLOCK_CHARS = 3000
MAX_BLOCKS = 8
FULL_PAIR_LIMIT = 12


@dataclass
class ReviewBatch:
    """本场实际发送的材料及服务端私有行号表。"""

    evidence: list[dict]
    refs: dict[str, str]
    coverage: dict
    links: set[tuple[str, str]]


class ReviewResult(BaseModel):
    """内部工作流响应中的引用和阅读回执。"""

    strength: str | None = Field(min_length=1, pattern=r"\S")
    priority: str = Field(min_length=1, pattern=r"\S")
    next_step: str = Field(min_length=1, pattern=r"\S")
    effect: str | None = None
    strength_at: str | None
    priority_at: str
    related: list[str] = Field(max_length=3)
    retrieval_used_ids: list[str]
    evidence_ids: list[str]


_CHECKS = {
    "counterexample": "变更条件",
    "restore": "回到原条件",
    "repair": "补救办法",
    "reconcile": "核对说法",
}


def answered_checks(answers, batch, primary):
    """一条决定产生下一问。只标出已经作为下一题出现并收到回答的追问。"""
    partial = set(batch.coverage["partial_turns"])
    checks = []
    for first, second in pairwise(answers):
        source, response = first["turn_id"], second["turn_id"]
        decision = first.get("decision") or {}
        kind = _CHECKS.get(decision.get("probe"))
        if (
            not kind
            or decision.get("intent") != "ask"
            or decision.get("wording") != "generated"
            or (source, response) not in batch.links
            or source in partial or response in partial
            or first.get("session_id") != second.get("session_id")
            or first.get("stage_id") != second.get("stage_id")
            or not first.get("followup_question")
            or first["followup_question"].strip() != second["question"].strip()
        ):
            continue
        if "display_position" in first and "display_position" in second:
            if second["display_position"] != first["display_position"] + 1:
                continue
        checks.append([primary[source], primary[response], kind])
    return checks


async def review_episode(mission_id, session_id, selected, hint, generate, excluded_pairs):
    """一次送审，关联由用户确认。已经拆开的经历不得再次串联。"""

    batch = pack_episode(selected, excluded_pairs=excluded_pairs)
    if not batch.refs:
        raise HTTPException(422, "本场还没有有效回答。")
    primary = {turn_id: ref for ref, turn_id in batch.refs.items() if "p" not in ref}
    # 同一对来源以面试显示顺序传给模型，不能按随机生成的记录ID决定先后。
    rank = {key: pos for pos, key in enumerate(primary)}
    ordered_pairs = [
        sorted((a, b), key=rank.__getitem__) for a, b in excluded_pairs or () if a in primary and b in primary
    ]
    excluded = [(primary[a], primary[b]) for a, b in sorted(ordered_pairs, key=lambda p: (rank[p[0]], rank[p[1]]))]
    instruction = (
        "只围绕本人实际说过的内容。找一问，帮他把其中一个判断讲得更准确。"
        "先核对本场是否已给出直接的补充。保留本人明确说出的分工和限制。"
    )
    checks = answered_checks(selected, batch, primary)
    if any((t.get("source_check") or {}).get("prediction") for t in selected):
        instruction += (
            "运行回执中的prediction是运行前的明确选择，pass表示预测整组全过，fail表示预测至少一项未通过。"
            "只以对应回执核对该次预测，不能从通过数推出具体输入或失败原因。运行后的解释不能倒算成事先知道。"
        )
    if checks:
        instruction += (
            "以下每组为[原答、已实际作答的追问、提问目的]，不是评分：" + _compact(checks) + "。"
            "先核对每个追问中真正改变的条件，尤其是操作先后、取数时点、样本和前提。"
            "若原答只是又执行了一次相同步骤，要核对该步骤之后是否仍存在原来的风险。"
            "原题和追问条件不同不能把后者挪作前者的依据。回答另一个条件时，直接指出答的是哪种情形、"
            "题面实际问哪种情形，主定位落在被追问那一答。别凭空增加故障，别把未确定的条件当成事实。"
            "若已经解决就指出真正起作用的条件，不再追要原题以外的细节。"
        )
    if len(selected) == 1:
        instruction += (
            "本次只有一条回答。若只有‘没做过’，这已答清职责，不要求补经历或学习意愿。"
            "若只说了动作，追问这个动作的一个关键细节，不要举技术例子。"
        )
    if not batch.coverage["complete"]:
        partial = [primary[key] for key in batch.coverage["partial_turns"]]
        instruction += "本次只读到部分材料，不得推断缺失内容。"
        if partial:
            instruction += "这些回答或回执未读全：" + "、".join(partial) + "。"
    # 所有可见回答都已两两拆开时，关联没有候选项，不让模型再从语义相似度猜测。
    separated = {frozenset(pair) for pair in excluded if pair[0] != pair[1]}
    if separated and len(separated) == len(primary) * (len(primary) - 1) // 2:
        instruction += (
            "用户确认每道题都属于不同事件。本次只围绕选中的一道题给出建议。"
        )
    elif excluded:
        instruction += (
            "用户已确认以下每对原答属于不同事件（含续片）："
            + _compact(excluded)
            + "。两者可以各自作为独立亮点或原题。选中其中一题重答时，另一题的事实不能进入关联、建议、追问或示范。"
        )
    frozen = [
        primary[t["turn_id"]]
        for t in selected
        if t["turn_id"] in primary and t.get("probe_id") and t.get("stage_id") == "project"
    ]
    if frozen:
        instruction += "这些是指定代码条件的题，只按原题对照，不得关联其他回答：" + _compact(frozen) + "。"
    if len(instruction) > 5000:
        raise HTTPException(422, "本场拆分记录过长，无法在一次复盘中核对。")

    result = await generate(
        "episode_review",
        mission_id,
        instruction,
        batch.evidence,
        mode="training",
        session_id=session_id,
        question=hint,
        budget={"total_timeout_s": 24, "max_tool_calls": len(batch.evidence)},
    )
    try:
        review = ReviewResult.model_validate(result)
    except ValidationError as exc:
        raise HTTPException(502, "反馈正文、原答位置或阅读回执不完整，未保存。") from exc
    if (review.strength is None) != (review.strength_at is None):
        raise HTTPException(502, "亮点与原答位置必须同时提供，未保存。")
    refs = [review.priority_at, *review.related]
    if review.strength_at is not None:
        refs.append(review.strength_at)
    if not set(refs).issubset(batch.refs):
        raise HTTPException(502, "反馈引用了未提供的回答，未保存。")
    read = {block["id"] for block in batch.evidence}
    if set(review.retrieval_used_ids) != read or not review.evidence_ids or not set(review.evidence_ids) <= read:
        raise HTTPException(502, "反馈与实际阅读的材料不一致，未保存。")

    priority, *related = (batch.refs[ref] for ref in [review.priority_at, *review.related])
    strength = batch.refs[review.strength_at] if review.strength_at is not None else None
    if "kind" in result or result.get("schema_version") in {"episode_review-v5", "episode_review-v6", "episode_review-v7", "episode_review-v11", "episode_review-v12"}:
        linked = result.get("kind") in {"advance", "distinguish", "amend"}
        if len(related) != int(linked) or (linked and (priority, related[0]) not in batch.links):
            raise HTTPException(502, "反馈必须使用本次允许的原题和后续补充，未保存。")
        cited = {
            item["id"]
            for item in batch.evidence
            if item["source_type"] == "self_declared"
            and any(row["ref"] in refs for row in json.loads(item["excerpt"]))
        }
        if set(review.evidence_ids) != cited:
            raise HTTPException(502, "反馈定位与原答所在的材料不一致，未保存。")
    group = list(dict.fromkeys([priority, *related]))
    if any(a in group and b in group for a, b in excluded_pairs or ()):
        raise HTTPException(502, "反馈重复关联了你已拆开的两个片段，未保存。")
    labels = {ref: f"第{ref[1:].partition('p')[0]}问" for ref in batch.refs}
    return (
        result,
        labels,
        {
            "strength_turn": strength,
            "priority_turn": priority,
            "related_turns": group[1:],
            "reviewed_turns": list(primary),
            "coverage": batch.coverage,
        },
    )


def pack_episode(answers: list[dict], max_blocks: int = MAX_BLOCKS, *, excluded_pairs=None) -> ReviewBatch:
    """先为执行记录预留一块。普通回答整行装箱，超长原答才按字符边界续写。"""

    if not 1 <= max_blocks <= MAX_BLOCKS:
        raise ValueError("复盘读取预算应为1至8块")
    runs = []
    blocks = []
    refs = {}
    partial = set()
    links = set()
    split = {frozenset(pair) for pair in excluded_pairs or ()}
    isolated = {
        t["turn_id"]
        for t in answers
        if (t.get("probe_id") and t.get("stage_id") == "project")
        or t.get("correction_of") or t.get("source_check") or t.get("challenge_receipt")
    }
    if split:
        ids = {t["turn_id"] for t in answers}
        isolated.update(k for k in ids if all(frozenset((k, other)) in split for other in ids - {k}))
    previous: dict[str, str] = {}
    has_runs = any(t.get("challenge_receipt") or t.get("source_check") for t in answers)
    answer_limit = max_blocks - int(has_runs and max_blocks > 1)
    for i, turn in enumerate(answers, 1):
        turn_id = turn["turn_id"]
        base = turn.get("ref") or f"t{turn.get('display_position', i)}"
        prior = []
        if turn_id not in isolated:
            if len(answers) <= FULL_PAIR_LIMIT:
                candidates = previous.keys()
            else:
                # 记录中明确引用的前题优先。近邻只看真实相邻两次作答，不跨过中间的独立题去凑数。
                sources = (turn.get("decision") or {}).get("source_turn_ids") or ()
                cited = [key for key in sources if key in previous]
                recent = [t["turn_id"] for t in answers[max(0, i - 3) : i - 1]]
                candidates = dict.fromkeys([*cited[-2:], *recent])
            prior = [
                previous[key] for key in candidates
                if key in previous and frozenset((key, turn_id)) not in split
            ]
        for row, shortened in _answer_parts(turn, base, turn_id in isolated, prior):
            if not blocks or len(_compact([*blocks[-1], row])) > BLOCK_CHARS:
                if len(blocks) == answer_limit:
                    if base in refs:
                        partial.add(turn_id)
                    break
                blocks.append([])
            if row["ref"] in refs:
                raise HTTPException(409, "面试问题位置重复，请刷新后重试。")
            blocks[-1].append(row)
            if row["ref"] == base:
                first_row = row
            refs[row["ref"]] = turn_id
            if shortened:
                partial.add(turn_id)
        if base in refs and turn_id in partial:
            first_row.pop("prior", None)
        elif base in refs and turn_id not in isolated:
            previous[turn_id] = base
            links.update((refs[key], turn_id) for key in prior)
        if base in refs and (run := _execution(turn, base)):
            if max_blocks > 1 and len(_compact([*runs, run])) <= BLOCK_CHARS:
                runs.append(run)
            else:
                partial.add(turn_id)

    evidence = [
        {"id": f"b{i}", "path": "本场原话，按发生顺序", "source_type": "self_declared", "excerpt": _compact(rows)}
        for i, rows in enumerate(blocks, 1)
    ]
    if runs:
        evidence.append(
            {
                "id": "runs",
                "path": "本题实测，仅覆盖对应样例",
                "source_type": "workbench_run",
                "excerpt": _compact(runs),
            }
        )
    read = set(refs.values())
    omitted = [t["turn_id"] for t in answers if t["turn_id"] not in read]
    return ReviewBatch(
        evidence,
        refs,
        {
            "complete": not partial and not omitted,
            "total": len(answers),
            "read": len(read),
            "omitted_turns": omitted,
            "partial_turns": [t["turn_id"] for t in answers if t["turn_id"] in partial],
        },
        links,
    )


def _answer_parts(turn, base, isolated, prior):
    """每片自带题面。极长题面只保留开头并显式标记不完整。"""

    # 由提示、换说法派生出来的小问题，按原题评。当时换成了什么问法、提示到第几级，一并写明。
    review = turn.get("review") or {}
    row = {"ref": base, "stage": turn.get("stage_id") or "interview", "q": review.get("question") or turn["question"], "a": turn["answer"]}
    if review.get("asked"):
        row["asked"] = _prefix(review["asked"], 300)
    if review.get("hint"):
        row["hint"] = min(review["hint"], 3)
    if isolated:
        row["standalone"] = True
    if turn.get("correction_of"):
        row["revised"] = True
    if prior:
        row["prior"] = prior
    if len(_compact([row])) <= BLOCK_CHARS:
        yield row, False
        return
    shortened = len(_compact(row["q"])) > 1500
    if shortened:
        row["q"] = _prefix(row["q"], 1499) + "…"
    remaining = row["a"]
    part = 1
    while remaining:
        row = {**row, "ref": base if part == 1 else f"{base}p{part}", "a": ""}
        row["a"] = _prefix(remaining, BLOCK_CHARS - len(_compact([row])))
        if not row["a"]:
            raise HTTPException(422, "本场题面超出复盘预算，未生成反馈。")
        yield row, shortened
        if "prior" in row:
            row = {k: v for k, v in row.items() if k != "prior"}
        remaining = remaining[len(row["a"]) :]
        part += 1


def _prefix(text, budget):
    """按JSON转义后的实际长度查找可容纳的最长原文前缀。"""

    low, high = 0, min(len(text), budget)
    while low < high:
        mid = (low + high + 1) // 2
        if len(_compact(text[:mid])) - 2 <= budget:
            low = mid
        else:
            high = mid - 1
    return text[:low]


def _execution(turn, ref):
    """只传本题的实际回执字段，不传源码、其他场次的记录或模型评语。"""

    receipt = turn.get("challenge_receipt")
    if receipt and receipt.get("verification") == "unverified":
        return None
    if receipt and receipt.get("session_id", turn["session_id"]) != turn["session_id"]:
        raise HTTPException(409, "执行回执与当前场次不符，未生成反馈。")
    record = receipt or turn.get("source_check")
    if not record:
        return None
    keys = ("verdict", "execution", "passed_count", "total_count", "hinted", "question")
    summary = {"for_ref": ref, **{key: record[key] for key in keys if key in record}}
    if not receipt and "prediction" in record:
        # 勾选是独立输入，口述草稿不一定包含它。只给工作流汇总，不带代码、样例或文件指纹。
        prediction = record["prediction"]
        total, passed = record.get("total_count"), record.get("passed_count")
        matched = record.get("matches_prediction")
        if prediction not in ("pass", "fail") or type(total) is not int or total < 1:
            raise HTTPException(409, "原函数预测与样例数量不完整，无法核对。")
        if record.get("execution") == "completed":
            if type(passed) is not int or not 0 <= passed <= total:
                raise HTTPException(409, "原函数通过数与样例总数不一致，无法核对。")
            observed = "pass" if passed == total else "fail"
            if matched is not (prediction == observed):
                raise HTTPException(409, "原函数预测与执行回执不一致，无法核对。")
        elif matched is not None or passed is not None:
            raise HTTPException(409, "未完成的执行不能确认预测结果。")
        summary.update(prediction=prediction, matches_prediction=matched)
    return summary


def _compact(value):
    """装箱和传输使用相同的JSON编码。"""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
