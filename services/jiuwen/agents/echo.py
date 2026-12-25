"""你走之后：三位只听过这段话的听众各留一段转述，拍板的人只看得到转述。

    start ─┬→ lead / hr / peer（各自转述）─┬→ decide（拍板的人写下一句话印象）─┐
           │                               ├→ carried（核对转述带走了什么）────┤
           │                               └→ added（核对转述多说了什么）──────┤
           ├→ quiz（出题）→ lead / hr / peer 各自作答 ─────────────────────────┼→ end
           └→ check（核对有没有说出口）────────────────────────────────────────┘

转述节点的输入映射里只有逐字稿，作答节点只多一份题面，拍板的人只有转述。简历、档案、岗位、要点和正确选项都不在它们的输入里。
选对没有、引文在不在原话里，由业务后端用代码核对。
"""

import asyncio
import random
import re
import time
import uuid

from openjiuwen.core.session.stream.base import CustomSchema
from openjiuwen.core.workflow import (
    End,
    Start,
    Workflow,
    WorkflowCard,
    WorkflowComponent,
)
from pydantic import BaseModel, ConfigDict, Field

from agents.ask import Unusable, ask
from workflows.contracts import stronger_model

UNCLEAR = "none"
LISTENERS = {
    "lead": "你是技术负责人，写了十年代码。你关心候选人亲手做了什么、为什么这样选、结果怎么知道的。",
    "hr": "你是招聘同事，不写代码。你关心这个人做成了什么、是不是他自己做的、说话清不清楚。技术名词听不懂就当没听懂，不要替他补全。",
    "peer": "你是另一个组的负责人，懂技术，但完全不了解候选人的项目背景。你关心他做的事能不能搬到你组里用。",
}
RULE = "你没有看过他的简历、代码和任何背景资料，只听到了下面这些话。"
OWNED = re.compile("亲手|亲自|独立|独自|一个人|一人|自己|主导|全程|从零|全包|包办|负责|牵头|单独|全是TA")
NUMBER = re.compile(r"\d+(?:\.\d+)?%?|[一二两三四五六七八九十百千万亿]{2,}")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Strict):
    id: str
    question: str = Field(description="中性的问题，不带出答案，20字左右")
    wrong: list[str] = Field(min_length=2, max_length=2, description="两个听错时可能记成的说法")


class Paper(Strict):
    items: list[Item]


class Answer(Strict):
    id: str
    choice: str = Field(description="选项字母")
    quote: str = Field(description="照抄的原话，选没说清楚时留空")


class Sheet(Strict):
    answers: list[Answer]


class Line(Strict):
    say: str = Field(description="转述的一句话，口语")
    quote: str = Field(description="这句话依据的候选人原话，照抄连续一段，10到40个字")


class Note(Strict):
    lines: list[Line] = Field(min_length=1, max_length=4)
    puzzled: str = Field(description="听完仍没明白的一点，没有就留空")


class Spoken(Strict):
    id: str
    said: str = Field(pattern="^(full|partly|no)$", description="full说出口了，partly只说了一半，no没提")
    quote: str = Field(description="最直接的一段原话，没提就留空")


class Check(Strict):
    items: list[Spoken]


class Carry(Strict):
    id: str
    core: str = Field(description="这件事里别人最该记住的一点，12字以内")
    quote: str = Field(description="转述里和这件事直接相关的一段，照抄。没提就留空")
    lost: str = Field(description="没带到或说错的地方，12字以内，没有就留空")
    carried: str = Field(pattern="^(full|partly|reversed|no)$")


class Taken(Strict):
    items: list[Carry]


class Opposite(Strict):
    belief: str = Field(description="甲听完后对这件事的看法，20字以内")
    opposite: bool


class Over(Strict):
    say: str = Field(description="转述里说过头的那半句，照抄")
    claim: str = Field(description="听的人会因此以为什么，18字以内，以TA开头")
    quote: str = Field(description="候选人在这件事上实际说的原话，照抄。完全没提过就留空")


class Overs(Strict):
    items: list[Over] = Field(max_length=3)


class Backed(Strict):
    basis: str = Field(description="原话里和这句转述最相关的一段，照抄。没有就留空")
    fair: bool = Field(description="这句转述是否符合原话")
    believes: bool = Field(description="只听到这句转述的人，是否真的会这样以为")


class Memory(Strict):
    remember: str = Field(description="一句话，不超过36个字")
    ask: str = Field(description="最想追问的一句")


def transcript(lines) -> str:
    return "\n".join(("候选人：" if x["who"] == "me" else "面试官：") + x["text"] for x in lines)


def paper_text(sheet) -> str:
    return "\n\n".join(f"题号{q['id']}：{q['question']}\n" + "\n".join(f"{o['key']}. {o['text']}" for o in q["options"]) for q in sheet)


async def write_paper(points, model):
    """只见到讲述者想让人记住的事，见不到逐字稿。正确选项沿用本人原句，模型改不了它。"""
    listed = "\n".join(f"{p['id']}：{p['text']}" for p in points)
    paper = await ask(
        "你给听众出“听懂没有”的选择题。每条是讲述者希望别人记住的一件事，它本身就是正确选项。你为每条写一个中性的问题和两个错误选项。\n"
        "问题只问话题，不能带出答案里的做法、数字或对象。\n"
        "两个错误选项是听岔了会记成的样子，要针对原句里最关键的那件事：一个说反（自己做的说成别人做的、做了说成没做、有数据说成只凭感觉），"
        "一个换成同类项目里更常见的情况。必须是现实中说得通的话，不要写越改越差这类荒唐说法，也不要只改一个数字。和原句长度相近、口吻一致，单看不出对错。",
        listed, Paper, model=model, temperature=0.4)
    found = {i.id: i for i in paper.items}
    if set(found) != {p["id"] for p in points}:
        raise Unusable("题号不全")
    return [{"id": p["id"], "question": found[p["id"]].question.strip(), "truth": p["text"], "wrong": [w.strip() for w in found[p["id"]].wrong]} for p in points]


def sheets(questions, seed):
    """每位听众的选项次序不同，正确项的位置只写进答案，不写进题面。"""
    out, key = {}, {}
    for name in LISTENERS:
        rng = random.Random(f"{seed}:{name}")
        out[name], key[name] = [], {}
        for q in questions:
            options = [("truth", q["truth"]), *((f"wrong{i}", w) for i, w in enumerate(q["wrong"]))]
            rng.shuffle(options)
            out[name].append({"id": q["id"], "question": q["question"], "options": [{"key": "ABC"[i], "text": text} for i, (_, text) in enumerate(options)]})
            key[name][q["id"]] = {"ABC"[i]: kind for i, (kind, _) in enumerate(options)}
    return out, key


class Step(WorkflowComponent):
    """单步失败只影响自己这一路，原因随结果返回。"""

    name = ""

    async def work(self, inputs, tell):
        raise NotImplementedError

    async def invoke(self, inputs, session, context):
        async def tell(kind, **data):
            await session.write_custom_stream({"event": kind, **data})

        try:
            return await self.work(inputs, tell)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 只上报类型，不带模型正文
            await tell("lost", step=self.name, why=type(error).__name__)
            return {"ok": False}


class Quiz(Step):
    name = "quiz"

    async def work(self, inputs, tell):
        questions = inputs.get("questions") or await write_paper(inputs["points"], inputs["model"])
        papers, key = sheets(questions, inputs["seed"])
        await tell("quiz", questions=questions, key=key)
        return {"ok": True, **papers}


class CheckSpoken(Step):
    name = "check"

    async def work(self, inputs, tell):
        points = "\n".join(f"{p['id']}：{p['text']}" for p in inputs["points"])
        found = await ask(
            "下面有讲述者希望听众记住的几件事，和他实际说的话。逐件核对他有没有说出口。\n"
            "明确说到了选full，只说了一部分或只是暗示选partly，完全没提选no。选full或partly时照抄最直接的一段候选人原话，不改字。",
            f"希望被记住的事：\n{points}\n\n实际说的话：\n{transcript(inputs['lines'])}", Check, model=inputs["model"], temperature=0.1)
        await tell("check", items=[x.model_dump() for x in found.items])
        return {"ok": True}


class Retell(Step):
    """听完就走，留一段口头转述。输入里只有逐字稿。"""

    def __init__(self, name):
        super().__init__()
        self.name = name

    async def work(self, inputs, tell):
        made = await ask(
            f"{LISTENERS[self.name]}{RULE}\n面试刚结束，候选人已经离开。你要给没到场、但最后拍板的人留一段口头转述。\n"
            "称呼候选人一律写“TA”，像平时跟同事说话那样，说三到四句，总共不超过110个字。只说你真正记住、觉得值得转述的。"
            "没听懂的不要装懂，也不要用行业常识补全。每句话都附上你依据的候选人原话，从逐字稿里照抄。",
            transcript(inputs["lines"]), Note, model=inputs["model"])
        told = [{"say": neutral(x.say), "quote": x.quote} for x in made.lines]
        await tell("note", listener=self.name, lines=told, puzzled=neutral(made.puzzled))
        return {"ok": True, "told": "".join(x["say"] for x in told)}


class Understand(Step):
    """同一位听众凭听到的话做选择题。只看得到题面，看不到哪个选项是讲述者的本意。"""

    def __init__(self, name):
        super().__init__()
        self.who, self.name = name, name + "_quiz"

    async def work(self, inputs, tell):
        if not (sheet := inputs.get("sheet")):
            return {"ok": False}
        done = await ask(
            f"{LISTENERS[self.who]}{RULE}\n请回答下面的选择题，只能凭TA说过的话来选。选项里最关键的那件事和TA的原话一致就选它，次要细节没讲到也没关系。"
            f"最关键的那件事TA没提到、说得含糊或你没听懂，就选{UNCLEAR}，表示没说清楚。不能凭常识猜。选字母时要照抄TA的一段原话作依据，不改字。",
            f"TA说的话：\n{transcript(inputs['lines'])}\n\n题目：\n{paper_text(sheet)}\n\n每题的choice填A、B、C或{UNCLEAR}。",
            Sheet, model=inputs["model"], temperature=0.1)
        await tell("heard", listener=self.who, answers=[x.model_dump() for x in done.answers])
        return {"ok": True}


class Carried(Step):
    """核对每段转述里有没有这几件事。要点只有它和check节点知道，听众和拍板的人都看不到。"""

    name = "carried"

    async def work(self, inputs, tell):
        notes = {name: inputs[name] for name in LISTENERS if inputs.get(name)}
        if not notes:
            return {"ok": False}
        points = "\n".join(f"{p['id']}：{p['text']}" for p in inputs["points"])

        async def one(name, text):
            found = await ask(
                "讲述者希望别人记住几件事。下面是一位同事听完后留下的转述，逐件核对这几件事有没有被带到。\n"
                "先写出这件事里别人最该记住的一点，通常是谁做的、做成了什么、结果是多少。再从转述里照抄直接相关的一段，写下没带到的地方，最后下结论：\n"
                "full：最该记住的那一点带到了。措辞不同，或者少了参数、条数、工具名这类细节，都算带到。\n"
                "partly：提到了这件事，但最该记住的那一点没了，比如只说做过，没说是TA自己做的；只说效果变好，没说好了多少。\n"
                "reversed：转述明确说了与它相反的事，比如把队友做的说成TA做的、把没做说成做了。只是没提到，或者说的是另一件事，都不算相反。\n"
                "no：没提到。\n"
                "转述里的“TA”就是讲述者，也就是事情里的“我”。只看转述写了什么，不替它补充。",
                f"要核对的事：\n{points}\n\n同事的转述：\n{text}\n\n每件事一条。", Taken, model=inputs["model"], temperature=0.1)
            items = [x.model_dump() for x in found.items]
            real = {p["id"]: p["text"] for p in inputs["points"]}

            async def confirm(item):
                sure = await ask(
                    "甲没见过讲述者，只听到了一段转述。判断甲听完后，会不会对某件事得出与真实情况相反的结论。\n"
                    "先写出甲会怎么认为，再下结论。转述没提到、说得不全、或者说的是另一个方面，甲就不会有相反的结论，opposite填false。",
                    f"转述：{text}\n\n真实情况（“我”就是转述里的TA）：{real.get(item['id'], '')}", Opposite, model=stronger_model("STUDIO_REVIEW_MODEL") or inputs["model"], temperature=0.1)
                if not sure.opposite:
                    item["carried"] = "partly" if item["quote"].strip() else "no"

            # “说反了”最伤人，要两次独立核对都成立才报
            await asyncio.gather(*(confirm(x) for x in items if x["carried"] == "reversed"))
            await tell("carried", listener=name, items=items)

        await asyncio.gather(*(one(name, text) for name, text in notes.items()))
        return {"ok": True}


def neutral(text: str) -> str:
    """不替人猜性别。模型偶尔仍写“他”，统一成TA，“其他”“他们”“他人”不动。"""
    return re.sub("(?<!其)[他她](?![们人])", "TA", text)


def loud(say: str, heard: str) -> bool:
    """只追究两种硬信号：明说是TA自己做的，或者出现原话里没有的数字。“做了个助手”这类口语不算。"""
    return bool(OWNED.search(say)) or any(n not in heard for n in NUMBER.findall(say))


class Added(Step):
    """找出转述替讲述者多说的话。把团队的说成个人的，或者补了原话没有的事实，下一轮追问时最容易出事。"""

    name = "added"

    async def work(self, inputs, tell):
        heard, reviewer = transcript(inputs["lines"]), stronger_model("STUDIO_REVIEW_MODEL") or inputs["model"]

        async def one(name, text):
            found = await ask(
                "对照候选人的原话，检查同事的转述有没有说过头。只找两类：\n"
                "一是明说TA亲手、独立、负责或主导了某件事，而原话说的是“我们”、队友，或者没说清是谁做的；\n"
                "二是说出了原话里没有的数字、规模或结果。\n"
                "同事自己的评价、感想、疑问和建议不算，换个说法、合理概括、由原话数字算出来的差值也不算。没有就返回空列表。",
                f"候选人的原话：\n{heard}\n\n同事的转述：\n{text}", Overs, model=inputs["model"], temperature=0.1)

            async def sure(item):
                back = await ask(
                    "核对同事的一句转述是否符合候选人的原话。先从原话里照抄最相关的一段，再判断：\n"
                    "fair：这句转述是否符合原话。措辞不同、合理概括、由原话数字算出来的都算符合。候选人说过某部分是自己写的，转述成TA负责那部分也算符合。"
                    "候选人只说“我们”、说是队友做的，或者没说清是谁做的，转述却说是TA亲手、独立、负责做的，才算不符合。\n"
                    "believes：只听到这句转述的人，是否真的会得出下面的“以为”。以为的范围比转述更大时填false。",
                    f"候选人的原话：\n{heard}\n\n同事的转述：{item.say}\n以为：{item.claim}", Backed, model=reviewer, temperature=0.1)
                return item.model_dump() if back.believes and not back.fair else None

            kept = [x for x in await asyncio.gather(*(sure(x) for x in found.items if loud(x.say, heard))) if x]
            await tell("added", listener=name, items=kept)

        await asyncio.gather(*(one(name, inputs[name]) for name in LISTENERS if inputs.get(name)))
        return {"ok": True}


class Decide(Step):
    name = "decide"

    async def work(self, inputs, tell):
        notes = [inputs[name] for name in LISTENERS if inputs.get(name)]
        if not notes:
            return {"ok": False}
        made = await ask(
            "你是最后拍板的人，没见过候选人。几位同事各留了一段转述。写下你现在对这个人的印象，只用转述里的信息。\n"
            "remember用一句大白话，以“TA”开头，不超过36个字，像隔天别人问起时你会脱口而出的那句。ask是你最想当面追问的一句话，用“你”称呼对方。",
            "\n\n".join(f"同事{i}：{x}" for i, x in enumerate(notes, 1)), Memory, model=inputs["model"], temperature=0.3)
        await tell("memory", remember=neutral(made.remember.strip()), ask=made.ask.strip())
        return {"ok": True}


def graph() -> Workflow:
    flow = Workflow(card=WorkflowCard(id="lizhi_echo", name="after_you_leave", version="1"))
    model, lines = "${start.model}", "${start.lines}"
    flow.set_start_comp("start", Start(), inputs_schema={k: "${" + k + "}" for k in ("lines", "points", "questions", "model", "seed")})
    flow.add_workflow_comp("quiz", Quiz(), inputs_schema={k: "${start." + k + "}" for k in ("points", "questions", "model", "seed")})
    flow.add_workflow_comp("check", CheckSpoken(), inputs_schema={"points": "${start.points}", "lines": lines, "model": model})
    for name in LISTENERS:
        flow.add_workflow_comp(name, Retell(name), inputs_schema={"lines": lines, "model": model})
        flow.add_workflow_comp(name + "_quiz", Understand(name), inputs_schema={"lines": lines, "sheet": "${quiz." + name + "}", "model": model})
        flow.add_connection("start", name)
        flow.add_connection("quiz", name + "_quiz")
    told = {name: "${" + name + ".told}" for name in LISTENERS}
    flow.add_workflow_comp("carried", Carried(), inputs_schema={**told, "points": "${start.points}", "model": model})
    flow.add_workflow_comp("added", Added(), inputs_schema={**told, "lines": lines, "model": model})
    flow.add_workflow_comp("decide", Decide(), inputs_schema={**told, "model": model})
    flow.set_end_comp("end", End(), inputs_schema={"ok": "${decide.ok}"})
    flow.add_connection("start", "quiz")
    flow.add_connection("start", "check")
    flow.add_connection(list(LISTENERS), "carried")
    flow.add_connection(list(LISTENERS), "added")
    flow.add_connection(list(LISTENERS), "decide")
    flow.add_connection(["check", "carried", "added", "decide", *(name + "_quiz" for name in LISTENERS)], "end")
    return flow


async def run(runner, *, lines, points, questions=None, model="", seed=""):
    """逐条产出事件。调用方中断时图随之取消，会话一定释放。"""
    session, began = "echo-" + uuid.uuid4().hex, time.perf_counter()
    try:
        async for chunk in runner.run_workflow_streaming(
                graph(), {"lines": lines, "points": points, "questions": questions, "model": model, "seed": seed or session}, session=session):
            if isinstance(chunk, CustomSchema):
                yield {**chunk.model_dump(), "ms": round((time.perf_counter() - began) * 1000)}
    finally:
        await runner.release(session)
