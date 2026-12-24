"""取材之后、生成之前必经的一步。

用openJiuwen的ContextEngine为每次请求建一份上下文，材料和现场经过逐条放进去，由CasefileGate处理：

* 放进来时：没有登记、已撤回、已更正或属于别的项目的一律不收；较早的问答换成一句大意，原话归档在上下文里。
* 取出去时：必读的都在，其余按和这一问的相关程度挑，归档的原话需要时整段找回，装不下的记下原因。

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
RECALL = 3  # 一问最多找回几段旧话
PICKED = 0.3  # 后端也挑中的，加最高分的这个比例
TITLES = 90  # 其余轮次只列题目，最多花这么多，近的优先
ROOMY = 0.7  # 用到预算的这个比例以内，才把压短的材料换回原文
RELEVANT = 0.45  # 相关程度低于最高那条的这个比例，就不值得占预算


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
                if mark.brief and tokens(mark.brief) < tokens(message.content) * 0.9:
                    head = message.content.split("\n", 1)[0]
                    message = await self.offload_messages(
                        "user", mark.brief, [message], context=context, offload_handle="material:" + row["id"], offload_type="in_memory",
                        metadata={"case": {**row, "brief": f"{head}\n{mark.brief}", "short": True}})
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
        rows = list(context_window.context_messages)
        archive = context.save_state()["offload_messages"]
        case = [m.metadata["case"] for m in rows]
        fixed = [i for i, row in enumerate(case) if (row["must"] if row["kind"] == "material" else not row.get("archived"))]
        text = {i: case[i]["brief"] if case[i].get("short") else rows[i].content for i in fixed}
        spent = sum(tokens(body) for body in text.values())
        # 归档的原话和可选材料放在一起排，同一件事不带两遍。
        options = {i: str(archive[case[i]["id"]][0].content) if case[i].get("archived") else rows[i].content
                   for i in range(len(rows)) if i not in text}
        scores = dict(zip(options, rank_bm25(self.config.query, list(options.values())), strict=True))
        best, recalled, why = max(scores.values(), default=0), 0, {}
        # 后端按同一问挑过一遍的可选材料加一点分。两种排法都看中的，先给。
        scores = {i: score + best * PICKED if score and case[i]["kind"] == "material" else score for i, score in scores.items()}
        for i in sorted(scores, key=lambda i: (-scores[i], -i)):
            if recalled == RECALL or not scores[i] or scores[i] < best * RELEVANT:
                break
            if spent + tokens(options[i]) > self.config.file.budget:
                why[i] = "预算不够"
                continue
            text[i], recalled = options[i], recalled + 1
            spent += tokens(options[i])
        for i, body in options.items():
            # 后端已经按这一问挑过的可选材料，两边的排法不一样，有余量就带上。
            if case[i]["kind"] == "material" and i not in text and spent + tokens(body) <= self.config.file.budget:
                text[i] = body
                spent += tokens(body)
        for i in fixed:
            if case[i].get("short") and spent - tokens(text[i]) + tokens(full := str(archive["material:" + case[i]["id"]][0].content)) <= self.config.file.budget * ROOMY:
                spent += tokens(full) - tokens(text[i])
                text[i], case[i]["short"] = full, False
        titles = 0
        for i in reversed(options):
            brief = case[i].get("brief") if case[i].get("archived") and i not in text else ""
            if brief and titles + tokens(brief) <= TITLES and spent + tokens(brief) <= self.config.file.budget:
                text[i], why[i] = brief, "只列了题目"
                spent, titles = spent + tokens(brief), titles + tokens(brief)
        self.config.receipt.update(
            window=True, tokens=spent, titles=[case[i]["id"] for i in text if why.get(i) == "只列了题目"],
            shortened=[case[i]["id"] for i in fixed if case[i].get("short")], recalled=[case[i]["id"] for i in sorted(text) if case[i].get("archived") and i not in why],
            left=[*self.config.receipt.get("left", ()),
                  *({"id": case[i]["id"], "why": why.get(i, "和这一问关系不大")} for i in options if i not in text or i in why)])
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
            *(UserMessage(content=body, metadata={"case": {"kind": "material", "id": key}}) for key, body in sections.items())])
        window = await context.get_context_window()
    finally:
        await engine.clear_context()
    receipt = config.receipt
    if "left" not in receipt or not receipt.get("window"):
        return _essentials(file, sections)
    rows = [(m.metadata["case"], str(m.content)) for m in window.context_messages]
    materials = {row["id"]: body for row, body in rows if row["kind"] == "material"}
    titles = set(receipt["titles"])
    said = [(row["id"], body) for row, body in rows if row["kind"] == "turn" and row["id"] not in titles]
    listed = "；".join(body for row, body in rows if row["kind"] == "turn" and row["id"] in titles)
    history = [*([f"更早还问过这些，原话没带上：{listed}"] if listed else []), *(body for _, body in said)]
    return Given(list(materials.values()), history, list(materials), {
        "gate": "on", "tokens": receipt["tokens"], "given": list(materials), "turns": [key for key, _ in said],
        "recalled": receipt["recalled"], "shortened": receipt["shortened"], "left": receipt["left"][:60]})


def _essentials(file: CaseFile, sections) -> Given:
    """这一关没走通时的退路。宁可少给，不给没核对过的。"""
    blocked = set(file.blocked)
    safe = {m.id for m in file.marks if m.need == "must" and m.ref not in blocked and m.project_id in {None, file.project_id}}
    materials = {key: body for key, body in sections.items() if key in safe}
    turns = [t for t in file.turns if t.id not in blocked][-RECENT:]
    return Given(list(materials.values()), [t.text for t in turns], list(materials), {
        "gate": "fallback", "tokens": sum(tokens(x) for x in (*materials.values(), *(t.text for t in turns))), "given": list(materials),
        "turns": [t.id for t in turns], "recalled": [], "left": [{"id": key, "why": "没有核对"} for key in sections if key not in safe]})
