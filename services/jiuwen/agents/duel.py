"""当场对质：检查员把一句话写成能执行的检查，复核员只看程序的实际表现，两人互相看不到。

检查员是带工具的ReActAgent，唯一的工具run_check在已经执行好的全部情形里核对。它只能提出检查，
不能宣布结论：次数用完或检查得到结果就强制收尾，最后说的话不作数。复核员是另一次独立请求，输入里
没有代码，也没有检查。两人看法不一致时，把具体情形交回检查员重写，仍不一致就如实交给本人定夺。
业务后端收到检查和意见后会自己再算一遍，这里的结论只用来决定要不要重写。
"""

import asyncio
import contextlib
import re
import uuid

from mindiff.claims import GUIDE, BadProperty, Bench, cases, check, ruling
from openjiuwen.core.foundation.llm import ModelRequestConfig
from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
from openjiuwen.core.single_agent import AgentCard, ReActAgent, ReActAgentConfig
from openjiuwen.core.single_agent.rail.base import AgentRail
from pydantic import BaseModel, ConfigDict, Field

from agents.ask import ask, plain_mode
from agents.retrieval import config_from_env

LIMIT = 4
ROUNDS = 3
SYSTEM = """你是检查员。有人对一段Python函数说了一句话，你要把它写成能执行的检查，看它站不站得住。结论由真实执行给出，你不下结论。

每次调用run_check时给出：
reading 用一句人话说明你检查的是什么，写成“在……时，应当……”
when 一个表达式，说明在什么情形下检查。没有限制就写 True
expect 一个表达式，说明应当看到什么

{guide}

要求：
1. 忠实于原话。这句话很可能是错的，不要因为它和代码不一致就改写成对的，也不要缩小范围来躲开反例。
2. 只检查原话说到的事。原话没提的细节不要写进expect。原话明说的前提才写进when。
3. 工具说检查有问题时，按提示改写后再调用，最多{limit}次。
4. 原话是评价、原因、感受，或者从运行结果看不出来时，不要硬写检查，直接回答“不能检查：”加一句原因。"""


_GAP = re.compile(r"(?<=[一-龥]) +(?=[\w~])|(?<=[\w~]) +(?=[一-龥])".replace("~", chr(96)))


def tight(text: str) -> str:
    """模型喜欢在中文和字母之间加空格，给人看之前去掉。"""
    return _GAP.sub("", text.strip())


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Seen(Strict):
    id: str
    because: str = Field(description="这种表现和原话说的哪一点有关，15字以内")
    label: str = Field(pattern="^(breaks|fits|silent)$")


class Review(Strict):
    items: list[Seen]


class Budget(AgentRail):
    """次数用完，或者工具已经给出定论，就不再让模型往下写。"""

    def __init__(self, limit, settled):
        super().__init__()
        self.limit, self.settled, self.used = limit, settled, 0

    async def before_invoke(self, ctx):
        self.used = 0

    async def before_tool_call(self, ctx):
        self.used += 1
        if self.used > self.limit:
            ctx.request_force_finish({"output": "次数用完", "result_type": "answer"})

    async def after_tool_call(self, ctx):
        if self.settled():
            ctx.request_force_finish({"output": "已有定论", "result_type": "answer"})


CARD = {
    "type": "object",
    "properties": {
        "reading": {"type": "string", "description": "在……时，应当……"},
        "when": {"type": "string", "description": "在什么情形下检查，例如 fails(\"client.post\") != \"\""},
        "expect": {"type": "string", "description": "应当看到什么，例如 count(\"client.post\") <= 3"},
    },
    "required": ["reading", "when", "expect"],
}


DISAGREE = {
    "strict": "认为下面的表现并没有违反原话，说明检查比原话更严。请只检查原话说到的事",
    "loose": "认为下面的表现已经违反了原话，检查却放过了它。请把expect写严，让它能发现这种情况",
    "narrow": "认为下面的情形也在原话的范围里，而且违反了原话，检查却用when把它排除了。请放宽when",
    "beside": "认为下面的表现和原话无关，说明检查看错了地方。请检查原话真正说的事",
}


class Checker:
    """一次对质里的检查员。重写时接着同一段对话往下说，所以记得自己试过什么。"""

    def __init__(self, runner, claim, bench: Bench, notes="", model="", limit=LIMIT):
        self.runner, self.claim, self.bench, self.limit = runner, claim, bench, limit
        self.key, self.found, self.tries = uuid.uuid4().hex, None, []
        client, request = config_from_env()
        self.tool = LocalFunction(
            ToolCard(id="lizhi_run_check_" + self.key, name="run_check", description="在已经执行好的全部情形里核对一次检查，返回真实结果和修改建议", input_params=CARD), self.run_check)
        self.agent = ReActAgent(AgentCard(id="lizhi_checker_" + self.key, name="checker", description="把一句技术主张写成可执行的检查"))
        system = SYSTEM.format(guide=GUIDE, limit=limit) + (f"\n\n以往核验总结出的经验：\n{notes}" if notes else "")
        name = model or request.model_name
        self.agent.configure(ReActAgentConfig(
            model_client_config=client, model_config_obj=ModelRequestConfig(model=name, temperature=0.2, max_tokens=700, **plain_mode(client.api_base)),
            model_name=name, max_iterations=limit + 2, parallel_tool_calls=False, prompt_template=[{"role": "system", "content": system}]))

    async def __aenter__(self):
        self.runner.resource_mgr.add_tool(self.tool)
        self.agent.ability_manager.add(self.tool.card)
        await self.agent.register_rail(Budget(self.limit, lambda: self.found is not None))
        return self

    async def __aexit__(self, *_):
        self.runner.resource_mgr.remove_tool(self.tool.card.id)
        with contextlib.suppress(Exception):
            await asyncio.shield(self.runner.release(self.key))

    async def run_check(self, reading: str = "", when: str = "", expect: str = ""):
        if self.found:
            return "已执行"
        row = {"reading": tight(reading)[:160], "when": when.strip()[:600], "expect": expect.strip()[:600]}
        self.tries.append(row)
        try:
            told = any(t.get("status") == "unseen" for t in self.tries)  # 同样的提醒只给一次，避免误会了原话却一直拦着
            result = check(self.bench, when, expect, "" if told else self.claim)
        except BadProperty as error:
            row.update(status="invalid", message=str(error))
            return "检查写法有误：" + str(error)
        row.update({k: result[k] for k in ("status", "matched", "total", "broken")})
        if "message" in result:
            row["message"] = result["message"]
            return result["message"]
        self.found = {**row, "result": result}
        return "已执行"

    async def write(self, feedback="") -> str:
        """写出一个能执行的检查。返回检查员最后说的话，只在它认为不能检查时有用。"""
        self.found = None
        said = await self.runner.run_agent(self.agent, {"query": feedback or self._ask(), "conversation_id": self.key}, session=self.key)
        return str(said.get("output", "") if isinstance(said, dict) else said)

    def _ask(self) -> str:
        names = self.bench.names()
        inputs = "\n".join(f"- {n}，出现过的取值：{'、'.join(map(repr, seen))}" for n, seen in names["inputs"].items())
        facts = "\n".join("- " + f for f in self.bench.facts(8))
        return (f"原话：{self.claim}\n\n代码：\n{self.bench.function_text}\n\n可以引用的外部调用：{'、'.join(names['calls']) or '无'}\n"
                f"可以引用的输入：\n{inputs or '无'}\n\n几种情形下的真实表现，供你了解有哪些情形：\n{facts}")


async def review(claim, rows, *, model="") -> list[dict]:
    """独立复核。rows只有情形和表现，不含代码、检查和检查员的判断。"""
    listed = "\n".join(f"{c['id']}：{c['text']}" for c in rows)
    found = await ask(
        "有人对一段程序说了一句话。下面是程序在几种情形下的实际表现，它们来自这段程序的不同版本，彼此可能矛盾，请逐条独立判断。\n"
        "breaks：如果程序真的这样表现，这句话就说错了。\n"
        "fits：这种表现正是这句话说的那样。\n"
        "silent：这句话没有说到这种情形，既不能证明它对，也不能证明它错。\n"
        "箭头后面按先后列出了程序做的全部动作，没有列出来的动作就是没有做。\n"
        "只按原话的字面意思判断。原话说“都会”“不会”“只有”时，一个例外就算breaks。不要因为表现不合理就算breaks。",
        f"原话：{claim}\n\n实际表现：\n{listed}", Review, model=model, temperature=0.1)
    known = {c["id"] for c in rows}
    return [x.model_dump() for x in found.items if x.id in known]


class Part(Strict):
    text: str = Field(description="完整的一句陈述")
    checkable: bool
    about: str = Field(description="不能核对时写属于哪一类，不超过8个字，例如 评价、分工、技术选型。能核对时留空")


class Parts(Strict):
    items: list[Part]


async def split(claim, *, model="") -> list[dict]:
    """把一段话拆成能单独核对的短句。看不到代码，所以不会照着代码替TA改口。"""
    found = await ask(
        "有人在面试里介绍自己写的一个函数。把TA的话拆成能单独核对的短句，最多5句。\n"
        "每句写成完整的陈述，补上省略的主语和条件，例如前半句说了“超时的时候”，后半句也要带上。其余措辞保持原样，不要改正，不要补充没说过的事。"
        "说的是同一件事就不要拆开，次数和条件要留在同一句里。\n"
        "checkable为true：说的是程序会做什么，运行后能从调用了谁、调用几次、先后次序、返回什么、抛出什么、等多久看出来。\n"
        "checkable为false：评价好坏、性能、准确率、原因、用途、谁写的、用了什么技术或产品。",
        f"TA说：{claim}", Parts, model=model, temperature=0.1, max_tokens=600)
    return [{"id": f"s{i}", **p.model_dump(), "text": tight(p.text)} for i, p in enumerate((p for p in found.items if p.text.strip()), 1)][:5]


async def trial(runner, *, claim, bench: Bench, notes="", model="", reviewer="", width=3):
    """一段话的完整对质。先拆句，再逐句并行核验，事件按发生先后产出，part标明属于哪一句。"""
    parts = await split(claim, model=reviewer or model)
    yield {"event": "parts", "items": parts}
    queue, gate = asyncio.Queue(), asyncio.Semaphore(width)

    async def follow(part):
        try:
            async with gate, contextlib.aclosing(run(runner, claim=part["text"], bench=bench, notes=notes, model=model, reviewer=reviewer)) as events:
                async for e in events:
                    queue.put_nowait({"part": part["id"], **e})
        except Exception as error:  # noqa: BLE001 一句没核完不影响其他句
            queue.put_nowait({"part": part["id"], "event": "lost", "why": type(error).__name__})
        finally:
            queue.put_nowait({"part": part["id"], "event": "settled"})
            queue.put_nowait(None)

    jobs = [asyncio.create_task(follow(p)) for p in parts if p["checkable"]]
    try:
        for _ in jobs:
            while (e := await queue.get()) is not None:
                yield e
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


async def run(runner, *, claim, bench: Bench, notes="", model="", reviewer=""):
    """核验一句话。依次产出：try 每次检查，cases 交给复核员的表现，review 复核意见，ruling 本轮结论，unchecked 不能检查。"""
    async with Checker(runner, claim, bench, notes, model) as checker:
        feedback, labels, last = "", {}, None
        for turn in range(ROUNDS):
            done = len(checker.tries)
            said = await checker.write(feedback)
            for n, row in enumerate(checker.tries[done:], done + 1):
                yield {"event": "try", "n": n, **row}
            if checker.found is None:
                if last is None:
                    yield {"event": "unchecked", "said": tight(said.removeprefix("不能检查："))[:200] if said.startswith("不能检查") else ""}
                return
            found, shown = checker.found, cases(checker.found["result"])
            yield {"event": "cases", "n": len(checker.tries), "items": [{k: c[k] for k in ("id", "text")} for c in shown]}
            fresh = [c for c in shown if c["text"] not in labels]
            if fresh:
                for x in await review(claim, fresh, model=reviewer):
                    labels[next(c["text"] for c in fresh if c["id"] == x["id"])] = x
            opinion = {c["id"]: labels[c["text"]] for c in shown if c["text"] in labels}
            yield {"event": "review", "n": len(checker.tries), "items": [{**x, "id": i} for i, x in opinion.items()]}
            last = ruling(found["result"], shown, {i: x["label"] for i, x in opinion.items()})
            yield {"event": "ruling", "n": len(checker.tries), "kind": last["kind"], "why": last.get("why", "")}
            if last["kind"] != "disputed" or turn == ROUNDS - 1:
                return
            lines = "\n".join(f"- {c['text']}" + (f"（{opinion[c['id']]['because']}）" if c["id"] in opinion else "") for c in last["about"][:2])
            fine = found["result"].get("control")
            hint = f"\n而下面的情形符合你的检查，两者差在哪里，就把它写进when：\n- {'；'.join(fine['conditions'])} → {fine['text']}" if last["why"] == "strict" and fine else ""
            feedback = f"另一位复核员没看代码，也没看检查，只看表现，{DISAGREE[last['why']]}：\n{lines}{hint}\n如果你确信原检查忠实于原话，可以原样再提交一次。"
