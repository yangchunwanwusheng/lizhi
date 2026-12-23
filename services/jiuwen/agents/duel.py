"""当场对质：检查员把一句话写成能执行的检查，复核员只看程序的实际表现，两人互相看不到。

检查员是带工具的ReActAgent，唯一的工具run_check在已经执行好的全部情形里核对。它只能提出检查，
不能宣布结论：次数用完或检查得到结果就强制收尾，最后说的话不作数。复核员是另一次独立请求，输入里
没有代码，也没有检查。两人看法不一致时，把具体情形交回检查员重写，仍不一致就如实交给本人定夺。
业务后端收到检查和意见后会自己再算一遍，这里的结论只用来决定要不要重写。

已有情形分不出对错时，检查员可以自己设计输入。智能体服务不执行用户的代码：设计好的输入交给lab，由持有沙箱
的一方跑完再把记录交回来。
"""

import ast
import asyncio
import contextlib
import json
import os
import re
import uuid

from mindiff.claims import (
    GUIDE,
    LAB_LIMIT,
    SWEEPING,
    BadProperty,
    Bench,
    cases,
    check,
    covers,
    extend,
    perform,
    plan,
    ruling,
)
from mindiff.messages import Explained
from openjiuwen.core.foundation.llm import ModelRequestConfig
from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
from openjiuwen.core.single_agent import AgentCard, ReActAgent, ReActAgentConfig
from openjiuwen.core.single_agent.rail.base import AgentRail
from pydantic import BaseModel, ConfigDict, Field

from agents.ask import Unusable, ask, plain_mode
from agents.retrieval import config_from_env

LIMIT = 4
ROUNDS = 3
THINK = 800
SYSTEM = """你是检查员。有人对一段Python函数说了一句话，你要把它写成能执行的检查，看它站不站得住。结论由真实执行给出，你不下结论。

先想清楚：原话说对了和说错了，程序的表现会差在哪里，要什么样的输入才看得出来。然后调用run_check，给出：
reading 用一句人话说明你检查的是什么，写成“在……时，应当……”
when 在什么情形下检查。没有限制就写 True
expect 应当看到什么
examples 已有情形里没有能分出对错的输入时，自己给1到4组具体的调用，程序会真的拿去跑。挑正好在边界上、能让说错的人露馅的，数值小一点、好算一点。要看前后几次调用之间的事，就用before依次写出之前的几次

{guide}

要求：
1. 忠实于原话。这句话很可能是错的，不要因为它和代码不一致就改写成对的，也不要缩小范围来躲开反例。
2. expect只写原话说到的事，原话没提的细节不要加。原话明说的前提才写进when，代码里另外的分支不用管。原话没说抛哪种异常，就写 raised != ""。
3. 原话里的数字、次数、先后、比例，照原话算出应有的值再比较，不要照代码算。前提写在实际取值上，例如“超过上限”写成 got("store.incr") > arg("limit")。比较相邻两项时，when里先保证至少有两项。
4. 工具说检查有问题时，按提示改写后再调用，最多{limit}次。
5. 原话是评价、感受、取值的理由，或者从运行结果看不出来时，不要硬写检查，直接回答“不能检查：”加一句原因。
6. 原话说的是前后几次之间的事，例如淘汰、限流、熔断、过期、缓存、去重、累计、清零，就用earlier、total、waited来写，并在examples里安排能分出说对和说错的先后次序。例如要分清先去掉“最久没用的”还是“最早放进去的”，就依次放a、放b、再用一次a、放c，最后看a还在不在。"""


_GAP = re.compile(r"(?<=[一-龥]) +(?=[\w~])|(?<=[\w~]) +(?=[一-龥])".replace("~", chr(96)))


def tight(text: str) -> str:
    """模型喜欢在中文和字母之间加空格，给人看之前去掉。"""
    return _GAP.sub("", text.strip())


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Seen(Strict):
    id: str
    covers: str = Field(description="原话说的情形包不包括这一种，20字以内。先核对原话限定的条件，要比大小、比次数就把两个数写出来")
    should: str = Field(description="照原话这时应当看到什么，20字以内。原话没说到就写“没说到”")
    saw: str = Field(description="在这一点上实际看到什么，20字以内")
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


_ONCE = {
    "args": {"type": "object", "description": "传入的参数，例如 {\"text\": \"abcdefgh\", \"size\": 3}。对象写成字典，自己的字段写成 \"self.limit\"。很长的值写成等号开头的算式，例如 \"='0123456789' * 60\""},
    "returns": {"type": "object", "description": "外部调用给回什么，例如 {\"store.get\": null}。第2次调用写成 \"store.get#2\""},
    "raises": {"type": "object", "description": "哪个外部调用失败，例如 {\"client.post\": \"TimeoutError\"}，一直没响应写 \"hang\""},
}
_STEP = {
    "type": "object",
    "properties": {
        **_ONCE,
        "times": {"type": "integer", "description": "这一步连着做几次，不写就是1次"},
        "wait": {"type": "number", "description": "做这一步之前先过几秒"},
        "call": {"type": "string", "description": "改为调用同一个对象的别的方法，例如 reset。不写就是这个函数本身"},
    },
}
_CALL = {
    "type": "object",
    "properties": {
        **_ONCE,
        "before": {"type": "array", "items": _STEP, "description": "在这次之前依次做过的调用，从全新的状态开始，容器和存储里留下的东西后面看得到。没写的参数和这次相同，例如 [{\"args\": {\"name\": \"a\"}}, {\"args\": {\"name\": \"b\"}, \"times\": 2}]"},
        "wait": {"type": "number", "description": "最后这次之前先过几秒"},
        "twice": {"type": "boolean", "description": "用同样的参数连着调用两次"},
    },
}
CARD = {
    "type": "object",
    "properties": {
        "reading": {"type": "string", "description": "在……时，应当……"},
        "when": {"type": "string", "description": "在什么情形下检查，例如 arg(\"size\") > 0 或 fails(\"client.post\") != \"\""},
        "expect": {"type": "string", "description": "应当看到什么，例如 len(result) <= 3 或 count(\"client.post\") == 1"},
        "examples": {"type": "array", "maxItems": LAB_LIMIT, "items": _CALL, "description": "自己设计的输入，每组是一次调用。已有情形够用时留空"},
    },
    "required": ["reading", "when", "expect"],
}


NUDGE = "你还没有提交检查。请调用run_check提交一条。确实没法核对时，只回答“不能检查：”加一句原因。"
DISAGREE = {
    "strict": "认为下面的表现并没有违反原话，说明检查比原话更严。请去掉原话没说到的部分，原话里的限定（最久、连续、每次、只有、都）要留着",
    "loose": "认为下面的表现已经违反了原话，检查却放过了它。请把expect写严，让它能发现这种情况",
    "narrow": "认为下面的情形也在原话的范围里，而且违反了原话，检查却用when把它排除了。请放宽when",
    "beside": "认为下面的表现和原话无关，说明检查看错了地方。请检查原话真正说的事",
}


class Checker:
    """一次对质里的检查员。重写时接着同一段对话往下说，所以记得自己试过什么。"""

    def __init__(self, runner, claim, bench: Bench, notes="", model="", limit=LIMIT, lab=None, think=None):
        self.runner, self.claim, self.bench, self.limit = runner, claim, bench, limit
        self.key, self.found, self.tries = uuid.uuid4().hex, None, []
        self.lab, self.labs = lab or self._here, []
        client, request = config_from_env()
        self.tool = LocalFunction(
            ToolCard(id="lizhi_run_check_" + self.key, name="run_check", description="在已经执行好的全部情形里核对一次检查，返回真实结果和修改建议", input_params=CARD), self.run_check)
        self.agent = ReActAgent(AgentCard(id="lizhi_checker_" + self.key, name="checker", description="把一句技术主张写成可执行的检查"))
        system = SYSTEM.format(guide=GUIDE, limit=limit) + (f"\n\n以往核验总结出的经验：\n{notes}" if notes else "")
        name = model or request.model_name
        mode, think = plain_mode(client.api_base), int(os.environ.get("STUDIO_DUEL_THINK", "0") or 0) if think is None else think
        if mode and think:
            mode = {"enable_thinking": True, "extra_body": {"enable_thinking": True, "thinking_budget": think}}
        self.agent.configure(ReActAgentConfig(
            model_client_config=client, model_config_obj=ModelRequestConfig(model=name, temperature=0.2, max_tokens=700 + think, **mode),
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

    async def _here(self, rows: list[dict]) -> tuple[str, dict]:
        """没有另外指定时就地执行，供评测使用。"""
        return str(len(self.labs) + 1), await perform(self.bench, rows)

    async def _try_out(self, wishes) -> None:
        """把自己设计的输入真的跑一遍，并入后面要核对的情形。"""
        wishes = [w for w in wishes if isinstance(w, dict) and any(w.get(k) for k in ("args", "returns", "raises", "twice", "before", "wait"))][:LAB_LIMIT]
        done = {json.dumps(s["knobs"], sort_keys=True) for s in self.bench.scenarios}
        rows = [r for r in (plan(self.bench, w) for w in wishes) if json.dumps(r, sort_keys=True) not in done]
        if not rows:
            return
        try:
            ticket, found = await self.lab(rows)
        except (Explained, TimeoutError) as error:
            raise BadProperty("lab_broken", detail=str(error) or "等得太久") from error
        if not found["scenarios"]:
            raise BadProperty("lab_broken", detail=found.get("why") or "这些输入走不通")
        self.labs.append(ticket)
        self.bench = extend(self.bench, found)

    async def run_check(self, reading: str = "", when: str = "", expect: str = "", examples: list | None = None):
        if self.found:
            return "已执行"
        row = {"reading": tight(reading)[:160], "when": when.strip()[:600], "expect": expect.strip()[:600], "labs": []}
        self.tries.append(row)
        try:
            if isinstance(examples, list) and examples:
                await self._try_out(examples)
            row["labs"] = list(self.labs)
            told = any(t.get("status") == "unseen" for t in self.tries)  # 同样的提醒只给一次，避免误会了原话却一直拦着
            result = check(self.bench, when, expect, self.claim, remind=not told)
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
        inputs = "\n".join(f'- {"got" if n in names["calls"] else "arg"}("{n}")，出现过的取值：{"、".join(seen)}' for n, seen in names["inputs"].items())
        facts = "\n".join("- " + f for f in self.bench.facts(8))
        return (f"原话：{self.claim}\n\n代码：\n{self.bench.function_text}\n\n可以引用的外部调用：{'、'.join(names['calls']) or '无'}\n"
                f"可以引用的输入：\n{inputs or '无'}\n\n已经执行好的几种情形，供你了解：\n{facts}")


def signature(bench: Bench) -> str:
    """函数叫什么、收哪些参数、默认值是多少。复核员看不到代码，但要知道返回True是“该停了”还是“放行”，哪些取值算默认设置。"""
    owner, _, name = bench.entry.rpartition(".")
    for node in ast.walk(ast.parse(bench.text)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            plain = [*node.args.posonlyargs, *node.args.args]
            usual = dict(zip((a.arg for a in reversed(plain)), reversed(node.args.defaults), strict=False))
            usual |= {a.arg: d for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True) if d is not None}
            names = [a.arg + (f"={ast.unparse(usual[a.arg])[:30]}" if a.arg in usual else "") for a in (*plain, *node.args.kwonlyargs) if a.arg not in {"self", "cls"}]
            back = f" -> {ast.unparse(node.returns)[:40]}" if node.returns else ""
            return f"{owner + '.' if owner else ''}{name}({', '.join(names)}){back}"
    return bench.entry


async def review(claim, rows, *, about="", model="", think=0) -> list[dict]:
    """独立复核。rows只有情形和表现，不含代码、检查和检查员的判断。about是函数名和参数名。think给出时先想清楚再答，慢几秒，用在关键的几条上。"""
    listed = "\n".join(f"{c['id']}：{c['text']}" for c in rows)
    found = await ask(
        "有人对一段程序说了一句话。下面是程序在几种情形下的实际表现。它们来自这段程序的不同版本，彼此可能矛盾，请逐条独立判断，互不参考。\n"
        "箭头前面是条件，后面按先后列出程序做的全部动作。没有列出来的动作就是没有做。条件里写了先后调用几次时，箭头后面先说前几次各是什么表现，再说最后一次。\n"
        "每条先写原话说的情形包不包括这一种，再写照原话应当看到什么、实际看到什么，最后下判断：\n"
        "breaks：原话说的情形包括这一种，而且实际和原话说的不一样。只要有一处不一样就是breaks。\n"
        "fits：原话说的情形包括这一种，实际和原话说的一样。原话没提的别的动作不影响。\n"
        "silent：这一种不满足原话限定的条件，或者原话没有说到它。\n"
        "原话限定的条件都满足、结果却不是原话说的那样，就是breaks。这时多出来的状态（例如已锁定、已满、名单为空）正是说话的人漏掉的，不能因为TA没提就判silent。"
        "只有外部调用出错或没有响应是另一回事：原话没说到出问题时怎样，就判silent；原话说的正是出问题时怎样，例如“挂了也没事”“照样拿得到”，抛异常和一直没响应就都算出问题，照样要判。\n"
        "返回None、False或空的结果，都算原话说的“不行”“没有”“不让”。\n"
        "情形里别的参数不改变原话里词语的意思。“开头”“第一条”指传入的列表里的第一个。\n"
        "只按原话的字面意思判断，不要替TA补充，也不要评价程序写得好不好。原话说“都会”“不会”“只有”“一定”时，一个例外就算breaks。",
        (f"函数：{about}\n" if about else "") + f"原话：{claim}\n\n实际表现：\n{listed}", Review, model=model, temperature=0.1, think=think, max_tokens=1500)
    known = {c["id"] for c in rows}
    return [{"id": x.id, "label": x.label, "because": tight(x.covers if x.label == "silent" else x.saw), "should": tight(x.should)} for x in found.items if x.id in known]


class Part(Strict):
    text: str = Field(description="完整的一句陈述")
    look: str = Field(description="把程序跑一遍，看哪里能知道这句对不对，10字以内，例如 返回值、调用几次、抛出的异常、先后次序、等待时间、参数有没有被改。跑一遍也看不出来时留空")
    about: str = Field(description="look留空时写属于哪一类，不超过8个字，例如 评价、分工、取值理由、试验经历。否则留空")


class Parts(Strict):
    items: list[Part]


async def split(claim, *, model="") -> list[dict]:
    """把一段话拆成能单独核对的短句。看不到代码，所以不会照着代码替TA改口。"""
    found = await ask(
        "有人在面试里介绍自己写的一个函数。把TA的话拆成能单独核对的短句，最多5句。\n"
        "每句写成完整的陈述，补上省略的主语和条件，例如前半句说了“超时的时候”，后半句也要带上。其余措辞保持原样，不要改正，不要补充没说过的事。"
        "说的是同一件事就不要拆开，次数和条件要留在同一句里。“先A再B”是一件事的先后，不拆。“这样做，所以有那个效果”也不拆，做法和效果留在同一句。\n"
        "只要说的是程序会怎样、算出来的是什么、比例怎么算、谁能做什么、哪些参数能改，跑一遍就看得出来，要填look。\n"
        "“根据什么来判断”“看的是哪一项”也算程序会怎样，换个输入就看得出来，要填look。保证也算，例如不会超过多少、至少有几个、顺序乱了也没关系、改个名字骗不过去、某项一直都在。\n"
        "下面这些跑一遍看不出来，look留空：评价好坏、快慢、准不准，为什么取这个值、为什么这样设计，当时试过什么、觉得怎样，用途，谁写的，用了什么技术或产品，多台机器之间会不会冲突。\n"
        "一句话的主干是在讲理由或经历时，哪怕里面提到了具体数值，look也留空。",
        f"TA说：{claim}", Parts, model=model, temperature=0.1, max_tokens=600)
    rows = [p for p in found.items if p.text.strip()][:5]
    return [{"id": f"s{i}", "text": tight(p.text), "checkable": bool(p.look.strip()), "about": "" if p.look.strip() else p.about.strip()} for i, p in enumerate(rows, 1)]


async def trial(runner, *, claim, bench: Bench, notes="", model="", reviewer="", width=3, lab=None):
    """一段话的完整对质。先拆句，再逐句并行核验，事件按发生先后产出，part标明属于哪一句。

    lab(凭据)等待持有沙箱的一方交回实验记录。不给时就地执行。
    """
    parts = await split(claim, model=reviewer or model)
    yield {"event": "parts", "items": parts}
    queue, gate = asyncio.Queue(), asyncio.Semaphore(width)

    async def follow(part):
        async def ask_lab(rows):
            ticket = uuid.uuid4().hex
            waiting = lab(ticket)
            queue.put_nowait({"part": part["id"], "event": "lab", "ticket": ticket, "rows": rows})
            return ticket, await waiting

        try:
            async with gate, contextlib.aclosing(run(
                    runner, claim=part["text"], bench=bench, notes=notes, model=model, reviewer=reviewer, lab=ask_lab if lab else None)) as events:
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


async def run(runner, *, claim, bench: Bench, notes="", model="", reviewer="", lab=None):
    """核验一句话。依次产出：try 每次检查，cases 交给复核员的表现，review 复核意见，ruling 本轮结论，unchecked 不能检查。"""
    async with Checker(runner, claim, bench, notes, model, lab=lab) as checker:
        about = signature(bench)
        feedback, labels, weighed, first, last = "", {}, set(), "", None
        for turn in range(ROUNDS):
            done = len(checker.tries)
            said = await checker.write(feedback)
            if checker.found is None and len(checker.tries) == done and not said.startswith("不能检查"):
                said = await checker.write(NUDGE)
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
                for x in await review(claim, fresh, about=about, model=reviewer):
                    labels[next(c["text"] for c in fresh if c["id"] == x["id"])] = x
            opinion = {c["id"]: labels[c["text"]] for c in shown if c["text"] in labels}
            yield {"event": "review", "n": len(checker.tries), "items": [{**x, "id": i} for i, x in opinion.items()]}
            last = ruling(found["result"], shown, {i: x["label"] for i, x in opinion.items()})
            # 要说这句话错了，或者要推翻检查员，都再把关键的一两条想清楚重看一遍。
            # 两遍都认为违反了才算违反，有一遍不这么看就不冤枉人。说“原话没提到”而要推翻检查员时，也想清楚再说
            while crux := [c for c in (*last.get("proof", ()), *last.get("about", ())) if last["kind"] != "holds" and c["text"] not in weighed
                           and labels.get(c["text"], {}).get("label") in ({"breaks", "silent"} if last["kind"] == "disputed" else {"breaks"})][:2]:
                weighed |= {c["text"] for c in crux}
                try:
                    again = {x["id"]: x for x in await review(claim, crux, about=about, model=reviewer, think=THINK)}
                except Unusable:  # 想的时候格式容易写坏，沿用第一遍的意见
                    again = {}
                for c in crux:
                    if c["id"] in again:
                        labels[c["text"]] = opinion[c["id"]] = {**again[c["id"]], "again": True}
                yield {"event": "review", "n": len(checker.tries), "items": [{**x, "id": i} for i, x in opinion.items()]}
                last = ruling(found["result"], shown, {i: x["label"] for i, x in opinion.items()})
            if first and last["kind"] in {"partial", "fails"} and not SWEEPING.search(claim) and not any(covers(checker.bench, first, c["scenario"]) for c in last["proof"]):
                # 检查员起先认为原话不包括这种情形，复核员认为包括。结果已经清楚，争的只是话的意思，该由本人定。原话说了“任何”的不用问
                last = {"kind": "disputed", "why": "narrow", "about": last["proof"], "settled": True}
            yield {"event": "ruling", "n": len(checker.tries), "kind": last["kind"], "why": last.get("why", ""), **({"open": True} if last.get("settled") else {})}
            if last["kind"] != "disputed" or last.get("settled") or turn == ROUNDS - 1:
                return
            if last["why"] == "narrow":
                first = first or found["when"]
            lines = "\n".join(f"- {c['text']}" + (f"（{opinion[c['id']]['because']}）" if c["id"] in opinion else "") for c in last["about"][:2])
            fine = found["result"].get("control")
            hint = f"\n而下面的情形符合你的检查，两者差在哪里，就把它写进when：\n- {'；'.join(fine['conditions'])} → {fine['text']}" if last["why"] == "strict" and fine else ""
            if last["why"] == "strict" and found["when"] == "True":
                hint += "\n你的when写的是True，等于要求任何情形都这样。原话其实限定了某种情形，先把那种情形写进when。"
            feedback = f"另一位复核员没看代码，也没看检查，只看表现，{DISAGREE[last['why']]}：\n{lines}{hint}\n如果你确信原检查忠实于原话，可以原样再提交一次。"
