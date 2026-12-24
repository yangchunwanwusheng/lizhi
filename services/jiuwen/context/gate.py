"""取材之后、生成之前必经的一步。

用openJiuwen的ContextEngine为每次请求建一份上下文，材料、书架和现场经过逐条放进去，由CasefileGate处理：

* 放进来时：没有登记、已撤回、已更正或属于别的项目的一律不收；较早的问答换成一句大意，原话归档在上下文里。
* 取出去时：总量装得进额度就全给，归档的原话全部找回。装不下才挑：必读的都在，其余按和这一问的相关程度填满额度，
  没进来的列一行目录。最相关的排在最后，离当前问题最近。

框架会吞掉处理器里的异常并放行原来的内容。所以这里不看有没有抛错，只认处理器留下的回执；
没有回执就只给必读材料和最近几轮，不把没核对过的东西交给模型。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from openjiuwen.core.context_engine import ContextEngine, ContextEngineConfig
from openjiuwen.core.context_engine.processor.base import ContextEvent, ContextProcessor
from openjiuwen.core.context_engine.processor.forked.compressor.recall.bm25 import (
    rank_bm25,
)
from openjiuwen.core.context_engine.token.base import TokenCounter
from openjiuwen.core.foundation.llm import UserMessage
from pydantic import BaseModel, ConfigDict, Field

from context.contract import CaseFile, tokens

RECENT = 2  # 最近几轮始终用原话
PICKED = 0.3  # 后端也挑中的，加最高分的这个比例
CODE = 0.15  # 装不下时，本题项目的代码先占到额度的这个比例。代码和口头说法常常对不上字，全凭相关程度会一段都轮不到
SPARE = 60  # 装不下时，给标题和“另有几条”这类衔接的话留的余量
TITLES = 150  # 装不下时，目录最多花这么多，越相关越先列


class Estimate(TokenCounter):
    """只做估算，不读也不下载分词表。"""

    def count(self, text, *, model="", **kwargs):
        return tokens(str(text))

    def count_messages(self, messages, *, model="", **kwargs):
        return sum(tokens(str(m.content)) for m in messages)

    def count_tools(self, tools, *, model="", **kwargs):
        return 0


class GateConfig(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    file: CaseFile
    query: str = ""
    # 处理器留下的回执，按阶段记录。没有它就说明这一关没有真的走到。
    receipt: dict[str, Any] = Field(default_factory=dict)


@ContextEngine.register_processor()
class CasefileGate(ContextProcessor):
    """同一请求里先收材料再给窗口，配置和回执都只属于这一次请求。"""

    def load_state(self, state: dict[str, Any]) -> None:
        self.config.receipt.update(state)

    def save_state(self) -> dict[str, Any]:
        return dict(self.config.receipt)

    async def trigger_add_messages(self, context, messages_to_add, **kwargs):
        return True

    async def on_add_messages(self, context, messages_to_add, **kwargs):
        file, left, kept = self.config.file, [], []
        marks, blocked = {m.id: m for m in file.marks}, set(file.blocked)
        # 书架上的条目挂在哪段材料下，那段材料就得先过关。
        sections = {m.metadata["case"]["id"] for m in messages_to_add if m.metadata["case"]["kind"] == "material"} & marks.keys()
        sections -= {m.id for m in file.marks if m.project_id and m.project_id != file.project_id}
        turns = [m for m in messages_to_add if m.metadata["case"]["kind"] == "turn" and m.metadata["case"]["id"] not in blocked]
        recent = {id(m) for m in turns[-RECENT:]}
        for message in messages_to_add:
            row = message.metadata["case"]
            if row["kind"] == "material":
                mark = marks.get(row["id"])
                if why := ("没有登记" if mark is None else "已撤回或已更正" if mark.ref and mark.ref in blocked
                           else "别的项目" if mark.project_id and mark.project_id != file.project_id else ""):
                    left.append({"id": row["id"], "why": why})
                    continue
                row["must"] = mark.need == "must"
                row["filled"] = bool(mark.body)
                if mark.body:
                    message = message.model_copy(update={"content": message.content.split("\n", 1)[0] + "\n" + mark.body})
                if mark.brief and tokens(mark.brief) < tokens(message.content) * 0.9:
                    head = message.content.split("\n", 1)[0]
                    message = await self.offload_messages(
                        "user", mark.brief, [message], context=context, offload_handle="material:" + row["id"], offload_type="in_memory",
                        metadata={"case": {**row, "brief": f"{head}\n{mark.brief}", "short": True}})
            elif row["kind"] == "row":
                if row["group"] not in sections:
                    left.append({"id": row["id"], "why": "没有登记"})
                    continue
            elif row["id"] in blocked:
                left.append({"id": row["id"], "why": "已撤回或已更正"})
                continue
            elif id(message) not in recent and not row["keep"]:
                message = await self.offload_messages(
                    "user", row["brief"], [message], context=context, offload_handle=row["id"], offload_type="in_memory",
                    metadata={"case": {**row, "archived": True}})
            kept.append(message)
        self.config.receipt["left"] = left
        return ContextEvent(event_type=self.processor_type(), messages_to_modify=list(range(len(messages_to_add)))), kept

    async def trigger_get_context_window(self, context, context_window, **kwargs):
        return True

    async def on_get_context_window(self, context, context_window, **kwargs):
        rows, budget = list(context_window.context_messages), self.config.file.budget
        archive = context.save_state()["offload_messages"]
        case = [m.metadata["case"] for m in rows]
        holders = {row["group"] for row in case if row["kind"] == "row"}

        def original(i):
            """原话。归档过的从上下文里找回来。"""
            key = case[i]["id"] if case[i].get("archived") else "material:" + case[i]["id"] if case[i].get("short") else ""
            return str(archive[key][0].content) if key else rows[i].content

        full = {i: original(i) for i in range(len(rows))}
        size = {i: tokens(f"{case[i]['label']}：{body}" if case[i]["kind"] == "row" else body) for i, body in full.items()}
        scores = dict(zip(full, rank_bm25(self.config.query, [f"{body}\n{case[i].get('alias', '')}" for i, body in full.items()]), strict=True))
        best = max(scores.values(), default=0)
        # 后端按同一问挑过一遍的可选材料加一点分。两种排法都看中的，先给。
        scores = {i: score + best * PICKED if score and case[i]["kind"] == "material" and not case[i]["must"] else score for i, score in scores.items()}
        whole, why = sum(size.values()) <= budget, {}
        if whole:
            text = full
        else:
            budget -= SPARE
            fixed = [i for i, row in enumerate(case) if (not row.get("archived") if row["kind"] == "turn" else row["must"])]
            text = {i: case[i]["brief"] if case[i].get("short") else full[i] for i in fixed}
            spent, options = sum(tokens(text[i]) if case[i].get("short") else size[i] for i in fixed), [i for i in full if i not in text]
            ranked = sorted(options, key=lambda i: (-scores[i], -i))
            code, share = [i for i in ranked if case[i].get("group", "").startswith("code")], spent + budget * CODE
            for i, limit in [*((i, min(share, budget - TITLES)) for i in code), *((i, budget - TITLES) for i in ranked)]:
                if i not in text and spent + size[i] <= limit:
                    text[i], spent = full[i], spent + size[i]
            for i in fixed:
                if case[i].get("short") and spent - tokens(text[i]) + size[i] <= budget - TITLES:
                    spent += size[i] - tokens(text[i])
                    text[i] = full[i]
            listed = 0
            for i in ranked:
                tip = "" if i in text else case[i].get("brief" if case[i]["kind"] == "turn" else "tip") or ""
                why.update({} if i in text else {i: "预算不够"})
                if tip and spent + tokens(tip) <= budget and listed + tokens(tip) <= TITLES:
                    text[i], why[i] = tip, "只列了题目"
                    spent, listed = spent + tokens(tip), listed + tokens(tip)
        chosen = [i for i in sorted(text) if i not in why]
        # 一段材料看它里面最相关的那条，越相关越靠后。固定的几段在前，顺序不动。
        rank = {row: max([scores[i] for i in chosen if case[i].get("group") == row], default=0) for row in holders}
        for i in text:
            case[i]["score"] = rank.get(case[i]["id"], scores[i]) if case[i]["kind"] == "material" and (case[i]["id"] in holders or not case[i]["must"]) else scores[i]
        self.config.receipt.update(
            window=True, whole=whole, tokens=sum(size[i] if body == full[i] else tokens(body) for i, body in text.items()), titles=[case[i]["id"] for i in text if why.get(i) == "只列了题目"],
            shortened=[case[i]["id"] for i in chosen if case[i].get("short") and text[i] != full[i]], recalled=[case[i]["id"] for i in chosen if case[i].get("archived")],
            left=[*self.config.receipt.get("left", ()), *({"id": case[i]["id"], "why": why[i]} for i in why)])
        context_window.context_messages = [rows[i].model_copy(update={"content": text[i]}) for i in sorted(text)]
        return ContextEvent(event_type=self.processor_type(), messages_to_modify=sorted(text)), context_window


@dataclass
class Given:
    """这一问最后交给模型的内容，以及能查回去的记录。"""

    materials: list[str]
    history: list[str]
    used_ids: list[str]
    record: dict[str, Any] = field(default_factory=dict)


async def assemble(file: CaseFile, sections: dict[str, str], query: str) -> Given:
    """sections是已读材料，按编号排好。返回过关以后的材料、前文和记录。"""
    config = GateConfig(file=file, query=query)
    engine = ContextEngine(ContextEngineConfig())
    context = await engine.create_context("casefile-" + uuid4().hex, processors=[(CasefileGate.processor_type(), config)],
                                          history_messages=[], token_counter=Estimate())
    try:
        await context.add_messages([
            *(UserMessage(content=t.text, metadata={"case": {"kind": "turn", **t.model_dump(exclude={"text"})}}) for t in file.turns),
            *(UserMessage(content=body, metadata={"case": {"kind": "material", "id": key}}) for key, body in sections.items()),
            *(UserMessage(content=r.text, metadata={"case": {"kind": "row", **r.model_dump(exclude={"text"})}}) for r in file.shelf)])
        window = await context.get_context_window()
    finally:
        await engine.clear_context()
    receipt = config.receipt
    if "left" not in receipt or not receipt.get("window"):
        return _essentials(file, sections)
    rows = [(m.metadata["case"], str(m.content)) for m in window.context_messages]
    titles, holders = set(receipt["titles"]), {r.group for r in file.shelf}
    said = [(row["id"], body) for row, body in rows if row["kind"] == "turn" and row["id"] not in titles]
    listed = "；".join(body for row, body in rows if row["kind"] == "turn" and row["id"] in titles)
    held = {key: [(row, body) for row, body in rows if row["kind"] == "row" and row["group"] == key] for key in holders}
    lost = {key: sum(r.group == key for r in file.shelf) - sum(row["id"] not in titles for row, _ in held[key]) for key in holders}
    materials, order = {}, {}
    for row, body in rows:
        if row["kind"] != "material":
            continue
        key = row["id"]
        if key in holders:
            shown = _shelved([(r, b) for r, b in held[key] if r["id"] not in titles], [b for r, b in held[key] if r["id"] in titles], lost[key])
            if not row.get("filled") and not shown:
                continue
            body = "\n".join(filter(None, [body if row.get("filled") else body.split("\n", 1)[0], shown]))
        materials[key] = body
        order[key] = (1, row["score"]) if not row.get("filled") and key in holders or not row["must"] else (0, 0)
    materials = {key: materials[key] for key in sorted(materials, key=order.get)}
    history = [*([f"更早还问过这些，原话没带上：{listed}"] if listed else []), *(body for _, body in said)]
    return Given(list(materials.values()), history, list(materials), {
        "gate": "on", "whole": receipt["whole"], "tokens": receipt["tokens"], "given": list(materials), "turns": [key for key, _ in said],
        "rows": [row["id"] for key in materials if key in holders for row, _ in _sorted(held[key]) if row["id"] not in titles],
        "recalled": receipt["recalled"], "shortened": receipt["shortened"], "left": receipt["left"][:400]})


def _sorted(rows):
    return sorted(rows, key=lambda pair: (pair[0]["order"] is None, pair[0]["order"] or 0, pair[0]["score"]))


def _shelved(rows, tips, lost) -> str:
    """书架上的几条排成一段。同一个标签连着时只写一次。"""
    lines, last = [], None
    for row, body in _sorted(rows):
        lines.append(body if row["label"] == last and row["order"] is not None else f"{row['label']}：{body}")
        last = row["label"]
    if lost:
        lines.insert(0, f"（另有{lost}条没带上" + (f"，其中有：{'；'.join(tips)}" if tips else "") + "）")
    return "\n".join(lines)


def _essentials(file: CaseFile, sections) -> Given:
    """这一关没走通时的退路。宁可少给，不给没核对过的。"""
    blocked = set(file.blocked)
    safe = {m.id for m in file.marks if m.need == "must" and m.ref not in blocked and m.project_id in {None, file.project_id}}
    holders = {r.group for r in file.shelf} - {m.id for m in file.marks if m.body}  # 只占着位置、还没填内容的不给
    materials = {key: body for key, body in sections.items() if key in safe - holders}
    turns = [t for t in file.turns if t.id not in blocked][-RECENT:]
    return Given(list(materials.values()), [t.text for t in turns], list(materials), {
        "gate": "fallback", "tokens": sum(tokens(x) for x in (*materials.values(), *(t.text for t in turns))), "given": list(materials),
        "turns": [t.id for t in turns], "recalled": [], "left": [{"id": key, "why": "没有核对"} for key in sections if key not in safe]})
