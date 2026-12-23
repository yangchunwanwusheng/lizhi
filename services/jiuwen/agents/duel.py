"""当场对质：读代码的人起疑，程序真的跑一遍，没看代码的人对着结果表态，三样对得上才下结论。

审读员先把代码读明白，三位各读各的，两位一致就算数。检查员是带工具的ReActAgent，照着审读员的意见用run_it把最能
分出对错的情形交给程序跑，看过真实结果再用tell说出看法。挑刺员同时开工，只管想办法推翻这句话。复核员看不到代码
和别人的看法，也不知道哪条记录来自原代码、哪条来自改动过的版本。跑出来的结果和读代码的意见不一样时，请审读员对着
记录重想，还说不清就请检查员换一组更直白的情形。结论由记录和各人的表态算出来，规则在mindiff.witness里，业务后端
收到后会自己再算一遍。

智能体服务不执行用户的代码：设计好的输入交给lab，由持有沙箱的一方跑完再把记录交回来。
"""

import ast
import asyncio
import contextlib
import json
import random
import re
import uuid

from mindiff import witness
from mindiff.claims import BadProperty, Bench, extend, perform, plan
from mindiff.messages import Explained
from openjiuwen.core.foundation.llm import ModelRequestConfig
from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
from openjiuwen.core.single_agent import AgentCard, ReActAgent, ReActAgentConfig
from openjiuwen.core.single_agent.rail.base import AgentRail
from openjiuwen.harness.rails.model_anomaly_detection_rail import (
    ModelAnomalyDetectionRail,
)
from pydantic import BaseModel, ConfigDict, Field

from agents.ask import Unusable, ask, plain_mode
from agents.retrieval import config_from_env

LIMIT, THINK, PATIENCE, SPAN = 2, 1000, 3, 90  # 检查员每轮试跑几次，想清楚再答时给多少token，等挑刺员最多几秒，一句话最多核几秒
LISTEN = """怎么听一句话：
1. 口头说话会省略明摆着的前提，按常理补上再判断。例如说“按用户存好的地址发货”，前提就是TA存过地址；说“连着按两下”，就是隔得很短，中间没有别的事。
2. 说它不对，要有一种满足原话条件、真实使用中会遇到的情形，结果和原话说的正好相反。把上限设成0或1、传进类型不对的东西、故意构造的怪输入，都不算。原话没提到的事不算它的错：外部调用出错或者没响应，只有原话说的就是出问题时怎样，才能拿来反驳。
3. 想象把这个例子当面摆给TA看：TA会说“对，我漏了这一点”，还是“我说的本来就不是这种情形”？后一种不能算TA错。
4. 原话说“只要……就……”“不会”“都”“一定”时，仔细想想有没有一种平常的用法会让它落空：中间又来了一次会怎样，别人插进来会怎样，隔得正好会怎样。原话说的就是出问题时怎样，还要想想抛异常和一直没响应是不是都这样。"""
STUDY = """有人在面试里介绍自己写的一段Python代码，说了一句话。请仔细读代码，判断这句话对不对。
right：说的是程序会怎样，而且和代码的真实行为一致。
wrong：和代码的真实行为不一致。
half：大多数时候对，但说过头了，漏了一个要紧的前提，在一种平常会遇到的情形下不成立。
unseen：这句话是评价、感受、取值的理由或试验经历，运行程序看不出对错。

""" + LISTEN + """{more}
先在心里拿具体的输入把代码走一遍，再下结论。"""
SYSTEM = """你是检查员，负责取证。有人在面试里介绍自己写的一段Python代码，说了一句话；一位同事读过代码，给出了意见。读代码会看走眼，你要安排具体情形让程序真的跑一遍，拿真实结果印证或者推翻他的意见。

第一步，调用run_it：
同事说这句话不对或者说过了头，就照他说的那种情形安排，看真实结果是不是真的和原话对不上；
同事说这句话对，就安排最可能让它露馅的情形，看它是不是真的站得住，不能只跑一组顺利的。
第二步，看真实结果，调用tell说出看法。真实结果和同事说的不一样时，以真实结果为准：
right 真实表现就是原话说的那样
wrong 在原话说的最平常的情形下，真实表现就不是那样
half 平常是对的，但说过了头，在一种平常会遇到的情形下不成立
unseen 运行程序看不出对错，或者那种情形怎么也安排不出来

要求：
1. 说它错，要指出一组真实跑过的情形：满足原话自己限定的条件，结果却和原话说的不一样。
2. 数值小一点、好算一点。
3. run_it最多调用{limit}次。跑不起来时按提示改了再试。{more}"""
CHAINS = "原话说的是前后几次之间的事，例如淘汰、限流、熔断、过期、缓存、去重、累计、清零，就用before把先后次序安排好。例如要分清先去掉的是“最久没用的”还是“最早放进去的”：上限给2，before依次放a、放b、再用一次a，最后放c，看留下的是谁。"
CROWDS = "原话说几个调用同时来，写at_once。"
OTHERS = "这句话说的可能是这个对象的任何一个方法，不一定是{name}。说的是别的方法时，在examples最外层写call。"


_GAP = re.compile(r"(?<=[一-龥]) +(?=[\w`])|(?<=[\w`]) +(?=[一-龥])")


def tight(text: str) -> str:
    """模型喜欢在中文和字母之间加空格，给人看之前去掉。"""
    return _GAP.sub("", str(text or "").strip())


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Budget(AgentRail):
    """给出看法就收尾。次数用完也收尾，不让模型一直试下去。"""

    def __init__(self, limit, settled):
        super().__init__()
        self.limit, self.settled, self.used = limit, settled, 0

    async def before_invoke(self, ctx):
        self.used = 0

    async def before_tool_call(self, ctx):
        self.used += 1
        if self.used > self.limit + 1:
            ctx.request_force_finish({"output": "次数用完", "result_type": "answer"})

    async def after_tool_call(self, ctx):
        if self.settled():
            ctx.request_force_finish({"output": "已经说出看法", "result_type": "answer"})


def siblings(bench: Bench) -> list[str]:
    """同一个对象还有哪些公开的方法。"""
    owner, _, name = bench.entry.rpartition(".")
    return [n.name for c in ast.parse(bench.text).body if isinstance(c, ast.ClassDef) and c.name == owner for n in c.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_") and n.name != name] if owner else []


def _concurrent(bench: Bench) -> bool:
    return any(isinstance(n, ast.AsyncFunctionDef) for n in ast.walk(ast.parse(bench.text)))


def _lasting(bench: Bench) -> bool:
    """前一次会不会留下什么给后一次看到。"""
    return any("@before" in s["knobs"] for s in bench.scenarios)


def shape(bench: Bench) -> dict:
    """一组输入可以写哪些项。这个函数用不上的项不给，少一项就少一处写错。"""
    names, others = bench.names(), "、".join(siblings(bench))
    fields = [n for n in names["inputs"] if n.startswith("self.") and n.count(".") == 1 and n not in names["calls"]][:4]
    own = f"。对象自己的字段也写在这里，例如 \"{fields[0]}\"" if fields else ""
    once = {"args": {"type": "object", "description": f"传入的参数{own}。对象写成字典。很长的值写成等号开头的算式，例如 \"='0123456789' * 60\""}}
    if names["calls"]:
        call = names["calls"][0]
        once |= {
            "mock_returns": {"type": "object", "description": f"外部调用给回什么，例如 {{\"{call}\": null}}。第2次调用写成 \"{call}#2\"。不是写函数自己的结果"},
            "mock_raises": {"type": "object", "description": f"哪个外部调用失败，例如 {{\"{call}\": \"TimeoutError\"}}，一直没响应写 \"hang\""},
        }
    out = dict(once)
    if _lasting(bench):
        step = {**once, "times": {"type": "integer", "description": "这一步连着做几次，不写就是1次"},
                "every": {"type": "number", "description": "连着做几次时，每两次之间隔几秒"},
                "wait": {"type": "number", "description": "做这一步之前先过几秒"}}
        if others:
            step["call"] = {"type": "string", "description": f"这一步改为调用别的方法：{others}"}
        out |= {
            "before": {"type": "array", "items": {"type": "object", "properties": step},
                       "description": "在最后这次之前依次做过的调用，从全新的状态开始，留下的东西后面看得到。每步没写的参数和最后这次相同"},
            "wait": {"type": "number", "description": "最后这次之前先过几秒"},
            "times": {"type": "integer", "description": "最后这次连着做几次，不写就是1次"},
            "every": {"type": "number", "description": "连着做几次时，每两次之间隔几秒"},
        }
    if others:
        out["call"] = {"type": "string", "description": f"最后这次改为调用别的方法：{others}。原话说的是那个方法时才写"}
    if _concurrent(bench):
        out["at_once"] = {"type": "integer", "description": "最后同时来几个一样的调用"}
    return {"type": "object", "properties": out}


def _run(bench: Bench) -> dict:
    return {
        "type": "object",
        "properties": {
            "means": {"type": "string", "description": "照原话，什么情形下应当看到什么，50字以内"},
            "expect": {"type": "string", "description": "估计真实结果会是什么，60字以内"},
            "look": {"type": "array", "items": {"type": "integer"}, "maxItems": 3, "description": "已经跑过的情形里，和这句话直接有关的编号"},
            "examples": {"type": "array", "maxItems": 3, "items": shape(bench), "description": "自己安排的输入，每组是一次调用。最能考验这句话的放第一组"},
        },
        "required": ["means", "expect", "examples"],
    }


TELL = {
    "type": "object",
    "properties": {
        "because": {"type": "string", "description": "理由，60字以内。说清是哪一组、原话说应当怎样、真实结果怎样"},
        "cases": {"type": "array", "items": {"type": "integer"}, "maxItems": 3, "description": "凭哪几组说的，写编号。说它错时，只写推翻它的那几组"},
        "verdict": {"type": "string", "enum": ["right", "wrong", "half", "unseen"], "description": "right对，wrong错，half大体对但说过了头，unseen跑一遍看不出来"},
    },
    "required": ["because", "cases", "verdict"],
}
NUDGE = "你还没有说出看法。请调用tell。"


class Checker:
    """一次对质里的检查员。被人提出异议时接着同一段对话往下说，所以记得自己试过什么。"""

    def __init__(self, runner, claim, bench: Bench, notes="", model="", limit=LIMIT, lab=None, show=None, aside=None, think=0, whole=""):
        self.runner, self.quote, self.bench, self.limit = runner, quoted(claim, whole), bench, limit
        self.key, self.view, self.tries, self.labs = uuid.uuid4().hex, None, [], []
        self.lab, self.show, self.aside = lab or self._here, show or (lambda *_: None), aside
        self.seen = witness.landscape(bench, 8)
        client, request = config_from_env()
        self.tools = [
            LocalFunction(ToolCard(id="lizhi_run_it_" + self.key, name="run_it", description="把具体情形交给程序真的跑一遍，返回真实结果", input_params=_run(bench)), self.run_it),
            LocalFunction(ToolCard(id="lizhi_tell_" + self.key, name="tell", description="看过真实结果之后，说出你对这句话的看法", input_params=TELL), self.tell),
        ]
        self.agent = ReActAgent(AgentCard(id="lizhi_checker_" + self.key, name="checker", description="安排具体情形，用真实执行核对一句技术主张"))
        more = [t for t, use in ((CHAINS, _lasting(bench)), (CROWDS, _concurrent(bench)), (OTHERS.format(name=bench.entry.rpartition(".")[2]), siblings(bench))) if use]
        system = SYSTEM.format(limit=limit, more="".join(f"\n{n}. {t}" for n, t in enumerate(more, 4))) + (f"\n\n以往核验总结出的经验：\n{notes}" if notes else "")
        name = model or request.model_name
        mode = plain_mode(client.api_base)
        if mode and think:
            mode = {"enable_thinking": True, "extra_body": {"enable_thinking": True, "thinking_budget": think}}
        self.agent.configure(ReActAgentConfig(
            model_client_config=client, model_config_obj=ModelRequestConfig(model=name, temperature=0.2, max_tokens=1500 + think, **mode),
            model_name=name, max_iterations=limit + 3, parallel_tool_calls=False, prompt_template=[{"role": "system", "content": system}]))

    async def __aenter__(self):
        for tool in self.tools:
            self.runner.resource_mgr.add_tool(tool)
            self.agent.ability_manager.add(tool.card)
        await self.agent.register_rail(Budget(self.limit, lambda: self.view is not None))
        await self.agent.register_rail(ModelAnomalyDetectionRail(transient_max_retries=4, transient_base_delay_seconds=0.5))  # 断网、限流时接着刚才的地方再试
        return self

    async def __aexit__(self, *_):
        for tool in self.tools:
            self.runner.resource_mgr.remove_tool(tool.card.id)
        with contextlib.suppress(Exception):
            await asyncio.shield(self.runner.release(self.key))

    async def _here(self, rows: list[dict]) -> tuple[str, dict]:
        """没有另外指定时就地执行，供评测使用。"""
        return str(len(self.labs) + 1), await perform(self.bench, rows)

    async def attempt(self, wishes) -> tuple[list[int], str]:
        """把设计好的输入真的跑一遍，并入全部情形。返回这几组的位置，和跑不成的原因。"""
        rows, found, why = [], [], ""
        for wish in wishes:
            try:
                row = plan(self.bench, wish)
            except BadProperty as error:
                why = why or str(error)
                continue
            key = json.dumps(row, sort_keys=True)
            old = next((i for i, s in enumerate(self.bench.scenarios) if json.dumps(s["knobs"], sort_keys=True) == key), None)
            if old is not None:
                found.append(old)
            elif row not in rows:
                rows.append(row)
        if rows:
            try:
                ticket, done = await self.lab(rows)
            except (Explained, TimeoutError) as error:
                return found, str(error) or "等得太久"
            why = why or done.get("why", "")
            if done["scenarios"]:
                start = len(self.bench.scenarios)
                self.labs.append(ticket)
                self.bench = extend(self.bench, done)
                found += range(start, len(self.bench.scenarios))
        return found, why

    def _numbered(self, indexes) -> list[int]:
        for i in indexes:
            if i not in self.seen:
                self.seen.append(i)
        return [self.seen.index(i) + 1 for i in dict.fromkeys(indexes)]

    async def run_it(self, means: str = "", expect: str = "", look: list | None = None, examples: list | None = None):
        if self.view is not None:
            return "已经说出看法"
        row = {"means": tight(means)[:200], "expect": tight(expect)[:300]}
        if examples:
            row["examples"] = json.dumps(examples, ensure_ascii=False, default=str)[:900]  # 留着看它当时想试什么，不参与裁定
        self.tries.append(row)
        wishes = [w for w in examples if isinstance(w, dict)][:3] if isinstance(examples, list) else []
        picked = [self.seen[n - 1] for n in look or () if isinstance(n, int) and 0 < n <= len(self.seen)][:3]
        mine, why = await self.attempt(wishes)
        mine = [*mine, *(i for i in picked if i not in mine)]
        row.update(labs=list(self.labs), cases=self._numbered(mine), why=why)
        self.show(row, mine, mine[:2])
        others = [(i, remark) for i, remark in (await self.aside() if self.aside else ()) if i not in mine]
        if not mine and not others:
            return f"没有跑成：{why or '没有给出可以跑的情形'}。改一改再试。"
        lines = ["真实结果：", *(f"{n}：{witness.told(self.bench, self.seen[n - 1])}" for n in self._numbered(mine))]
        if others:
            lines += ["另一位同事专门挑刺，他安排的几组也跑了，算不算推翻由你判断：",
                      *(f"{self._numbered([i])[0]}：{witness.told(self.bench, i)}{remark}" for i, remark in others)]
        if why:
            lines.append(f"有一组没有跑成：{why}")
        return "\n".join([*lines, "请对照原话调用tell。这几组还分不出对错时，可以再调用run_it。"])

    async def tell(self, because: str = "", cases: list | None = None, verdict: str = ""):
        if verdict not in {"right", "wrong", "half", "unseen"}:
            return "verdict只能是right、wrong、half、unseen之一"
        known = [n for n in cases or () if isinstance(n, int) and 0 < n <= len(self.seen)][:3]
        if verdict in witness.BAD and not known:
            return "说它不对，要写出推翻它的那几组的编号。还没有跑过这样的情形，就先调用run_it。"
        self.view = {"verdict": verdict, "cases": known, "because": tight(because)[:200]}
        return "已经说出看法"

    async def hear(self, opinion="", feedback="") -> dict | None:
        """按同事的意见去取证，说出看法。被提出异议时接着往下查。"""
        self.view = None
        for query in (feedback or self._ask() + opinion, NUDGE):
            await self.runner.run_agent(self.agent, {"query": query, "conversation_id": self.key}, session=self.key)
            if self.view is not None:
                break
        return self.view

    def _ask(self) -> str:
        names = self.bench.names()
        inputs = "\n".join(f"- {n}：{'、'.join(seen)}" for n, seen in names["inputs"].items())
        known = "\n".join(f"{n}：{witness.told(self.bench, i)}" for n, i in enumerate(self.seen, 1))
        return (f"{self.quote}\n\n{listing(self.bench)}\n\n可以安排的外部调用：{'、'.join(names['calls']) or '无'}\n"
                f"可以安排的输入，和出现过的取值：\n{inputs or '无'}\n\n已经跑过的情形：\n{known}")


def quoted(claim: str, whole: str = "") -> str:
    """拆出来的一句可能省了上文，整段原话也一起给。"""
    return f"原话：{claim}" if not whole or whole.strip() == claim.strip() else f"TA的整段话：{whole}\n现在只核对其中这一句，原话：{claim}"


def listing(bench: Bench) -> str:
    """给安排试跑的人看的代码。核对的是某个对象的一个方法时，把整个类都给出来，别的方法怎么改动同一份状态才看得见。"""
    owner, _, name = bench.entry.rpartition(".")
    if not owner or len(bench.text) > 9000:
        return f"代码：\n{bench.function_text}"
    return f"代码：\n{bench.text.strip()}\n\n试跑时，没有另外写call的，调用的是{name}。"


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


class Opinion(BaseModel):
    should: str = Field(description="照原话，什么情形下应当看到什么，40字以内")
    because: str = Field(description="理由，80字以内。说它不对时，写出一种具体的情形：先后做什么、输入是什么、真实结果会怎样")
    cases: list[str] = Field(default_factory=list, description="凭哪几条运行记录，写编号。没有给记录就留空")
    verdict: str = Field(pattern="^(right|wrong|half|unseen)$")


async def study(quote, bench: Bench, rows=(), *, notes="", model="") -> dict:
    """审读员。先想清楚再下判断，实测比不想就答少冤枉一半以上说对的人。rows给出真实记录时，对着记录重新想一遍。"""
    more = f"\n\n以往核验总结出的经验：\n{notes}" if notes else ""
    if rows:
        more += ("\n\n下面给出的运行记录是真的，箭头前是条件，后面是程序依次做的全部动作，以它为准。这些情形是专门安排来挑错的，有的平时根本遇不到，"
                 "例如时间倒着走、缺了该有的字段、上限是0或1、别的参数改得离谱；有的和原话没有关系，或者不满足原话的条件。这两种都不算数。"
                 "说它不对时，要挑得出一条平时真会遇到、又满足原话条件的，写进cases。只挑得出不算数的，就是right。理由要给没看过记录的人看，直接说是什么情形，不要写编号。")
    listed = "\n\n真实运行记录：\n" + "\n".join(f"{r['id']}：{r['text']}{r.get('remark', '')}" for r in rows) if rows else ""
    owner = bench.entry.rpartition(".")[0]
    code = bench.text.strip() if owner and len(bench.text) <= 9000 else bench.function_text
    said = STUDY.format(more=more), f"代码：\n{code}\n\n{quote}{listed}"
    try:
        found = await ask(*said, Opinion, model=model, temperature=0.3, think=THINK, max_tokens=700, timeout=60)
    except Unusable:  # 先想再答时没有严格结构兜底，偶尔写坏。那就不想，直接按结构答
        found = await ask(*said, Opinion, model=model, temperature=0.3, max_tokens=700)
    return {"verdict": found.verdict, "should": tight(found.should)[:120], "because": tight(found.because)[:240], "cases": [c for c in found.cases if any(c == r["id"] for r in rows)]}


def _side(view: dict) -> str:
    return "bad" if view["verdict"] in witness.BAD else view["verdict"]


async def panel(quote, bench: Bench, rows=(), **more) -> dict:
    """同一句话请三位审读员各读各的，两位说法一致就定下来，不等第三位。单独一位偶尔会看走眼，两位错在同一处少得多。"""
    jobs, found, wrong = [asyncio.create_task(study(quote, bench, rows, **more)) for _ in range(3)], [], None
    try:
        for job in asyncio.as_completed(jobs):
            try:
                found.append(await job)
            except Exception as error:  # noqa: BLE001 少一位照样定得下来，都不在才算没法核对
                wrong = error
                continue
            if len(same := [f for f in found if _side(f) == _side(found[-1])]) == 2:
                return same[0]
        if not found:
            raise wrong
        return min(found, key=lambda f: ["right", "bad", "unseen"].index(_side(f)))  # 三位各说各的时，先当它站得住，让试跑去挑毛病
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


SAYS = {"right": "这句话站得住", "wrong": "这句话不对", "half": "这句话大体对，但说过了头", "unseen": "运行程序看不出这句话的对错"}


class Seen(Strict):
    id: str
    covers: str = Field(description="原话说的情形包不包括这一种，20字以内。先核对原话限定的条件，要比大小、比次数就把两个数写出来")
    should: str = Field(description="照原话这时应当看到什么，20字以内。原话没说到就写“没说到”")
    saw: str = Field(description="在这一点上实际看到什么，20字以内")
    label: str = Field(pattern="^(breaks|fits|silent)$")


class Review(Strict):
    items: list[Seen]


HOW = (
    "箭头前面是条件，后面按先后列出程序做的全部动作。没有列出来的动作就是没有做。条件里写了先后调用几次时，箭头后面先说前几次各是什么表现，再说最后一次。\n")
FAIR = (
    "原话限定的条件都满足、结果却不是原话说的那样，就是对不上。这时多出来的状态（例如已锁定、已满、名单为空）正是说话的人漏掉的，不能因为TA没提就放过。"
    "只有外部调用出错或没有响应是另一回事：原话没说到出问题时怎样，就算没说到；原话说的正是出问题时怎样，例如“挂了也没事”“照样拿得到”，抛异常和一直没响应就都算出问题，照样要判。\n"
    "返回None、False或空的结果，都算原话说的“不行”“没有”“不让”。情形里别的参数不改变原话里词语的意思。“开头”“第一条”指传入的列表里的第一个。\n"
    "只按原话的字面意思判断，不要替TA补充，也不要评价程序写得好不好。原话说“都会”“不会”“只有”“一定”时，一个例外就算对不上。")


LABELS = (
    "breaks：原话说的情形包括这一种，而且实际和原话说的不一样。只要有一处不一样就是breaks。\n"
    "fits：原话说的情形包括这一种，实际和原话说的一样。原话没提的别的动作不影响。\n"
    "silent：这一种不满足原话限定的条件，或者原话没有说到它。\n")


async def review(quote, rows, *, about="", model="", think=0) -> list[dict]:
    """复核员。rows只有情形和表现，不含代码和检查员的看法。think给出时先想清楚再答，慢几秒，只在说法不一样时用。"""
    listed = "\n".join(f"{c['id']}：{c['text']}" for c in rows)
    found = await ask(
        "有人对一段程序说了一句话。下面是程序在几种情形下的实际表现。它们来自这段程序的不同版本，彼此可能矛盾，请逐条独立判断，互不参考。\n" + HOW +
        "每条先写原话说的情形包不包括这一种，再写照原话应当看到什么、实际看到什么，最后下判断：\n" + LABELS + FAIR,
        (f"函数：{about}\n" if about else "") + f"{quote}\n\n实际表现：\n{listed}", Review, model=model, temperature=0.1, think=think, max_tokens=1500, timeout=60)
    return _labels(found, rows)


def _labels(found: Review, rows) -> list[dict]:
    known = {c["id"] for c in rows}
    return [{"id": x.id, "label": x.label, "because": tight(x.covers if x.label == "silent" else x.saw), "should": tight(x.should)} for x in found.items if x.id in known]


class Pointed(Strict):
    covers: str = Field(description="原话说的情形包不包括这一种，30字以内。先核对原话限定的条件，要比大小、比次数就把两个数写出来")
    inside: bool = Field(description="包括就是true，条件不满足或者原话没说到就是false")
    should: str = Field(description="照原话，这种情形下应当看到什么，30字以内")
    against: list[str] = Field(description="和原话对不上的版本。全都对得上就给空列表")


async def lineup(quote, setting, rows, *, about="", model="") -> list[dict]:
    """辨认：同一种情形下，真实表现混在改动过的版本里，由没看过代码的人挑出和原话对不上的。"""
    listed = "\n".join(f"{c['id']}：{c['text']}" for c in rows)
    found = await ask(
        "有人对一段程序说了一句话。下面是同一种情形下，这段程序的几个版本各自的表现。先写原话说的情形包不包括这一种，再写照原话应当看到什么，然后挑出和原话对不上的版本。"
        "可能全都对得上，也可能全都对不上。版本之间的差别原话没有提到时，不算对不上。\n" + HOW + FAIR,
        (f"函数：{about}\n" if about else "") + f"{quote}\n\n情形：{setting}\n\n各个版本的表现：\n{listed}", Pointed, model=model, temperature=0.1, max_tokens=500)
    return [{"id": c["id"], "label": "silent" if not found.inside else "breaks" if c["id"] in found.against else "fits",
             "because": tight(found.covers) if not found.inside else "", "should": tight(found.should)} for c in rows]


class Wishes(BaseModel):
    inputs: list[dict] = Field(default_factory=list, description="想推翻这句话的几组输入")


async def challenge(quote, bench: Bench, *, model="") -> list[dict]:
    """挑刺员。只管想办法推翻这句话。想出来的输入会真的拿去跑，跑出来算不算推翻由别人看表现判断。"""
    found = await ask(
        "有人对一段Python代码说了一句话。你专门挑刺：想几组具体的输入，让程序的真实表现和这句话对不上。输入会真的拿去跑，你不用下结论。\n"
        "容易说过头的地方：正好在边界上的数、空的、重复的、负的；中间隔了一段时间或者中途又来过；先后次序换一换，中间换一个人；同一时刻来好几个；原话提到出错时，外部调用第几次才失败。\n"
        "每组都要满足原话自己限定的条件，而且真实使用中会遇到，否则推翻不了它。挑最有把握的，最多3组，每组只写必要的几项。这句话站得住、想不出能推翻它的输入时，inputs给空列表。\n"
        f"inputs里每一组的字段：{json.dumps(shape(bench)['properties'], ensure_ascii=False)}",
        f"{quote}\n\n{listing(bench)}", Wishes, model=model, temperature=0.4, max_tokens=900, think=THINK, timeout=60)
    return [w for w in found.inputs if isinstance(w, dict) and w][:3]


class Part(Strict):
    n: int = Field(description="第几句")
    text: str = Field(description="标了（长）的，写拆开后的其中一句。没标的留空")
    look: str = Field(description="把程序跑一遍，看哪里能知道这句对不对，10字以内，例如 返回值、调用几次、抛出的异常、先后次序、等待时间、参数有没有被改。跑一遍也看不出来时留空")
    about: str = Field(description="look留空时写属于哪一类，不超过8个字，例如 评价、分工、取值理由、试验经历、口头语。否则留空")


class Parts(Strict):
    items: list[Part]


class Doing(Strict):
    n: int = Field(description="第几句")
    does: str = Field(description="照抄说程序会做什么、做几次、什么时候做、结果怎样的那半句。没有就留空")


class Doings(Strict):
    items: list[Doing]


_STOP = re.compile(r"(?<=[。！？!?；;\n])")
MOST, LONG = 8, 50  # 一次最多核几句，多长的一句才允许拆开


async def split(claim, *, model="") -> list[dict]:
    """把一段话分成能单独核对的几句，照TA自己断的句来分。

    不让模型随意拆：拆成半句就丢了上文，实测说对的话被挑错的比例从一成升到三成。看不到代码，所以不会照着代码替TA改口。
    """
    said = [s.strip(" \n。；;") for s in _STOP.split(claim) if re.search(r"\w", s)]
    listed = "\n".join(f"{n}{'（长）' if len(s) > LONG else ''}：{s}" for n, s in enumerate(said, 1))
    found = await ask(
        "有人在面试里介绍自己写的一个函数。下面是TA说的几句话，逐句判断把程序跑一遍能不能看出对错。每句给一项，不要漏。\n"
        "标了（长）的句子可以按事情分成两三项，每项写成完整的一句，条件和它管的结果留在同一项，措辞保持原样，不要补充没说过的事。没标的不要拆。\n"
        "只要说的是程序会怎样、算出来的是什么、比例怎么算、谁能做什么、哪些参数能改，跑一遍就看得出来，要填look。\n"
        "“根据什么来判断”“看的是哪一项”“是哪一种策略”也算程序会怎样，换个输入就看得出来，要填look。说某种人、某种用法会遇到什么，例如“点得勤的人会一直被挡”“用得少的不受影响”，也是程序会怎样，要填look。保证也算，例如不会超过多少、至少有几个、顺序乱了也没关系、改个名字骗不过去、某项一直都在。\n"
        "下面这些跑一遍看不出来，look留空：评价好坏、快慢、准不准，为什么取这个值、为什么这样设计，当时试过什么、觉得怎样，用途，谁写的，用了什么技术或产品，多台机器之间会不会冲突，以及“嗯”“大概就是这样”这类口头语。\n"
        "一句里只要有一处在说这段程序自己会怎样，就填look，前后带着评价、理由也一样，例如“每次都要写一遍库，挺费劲的”。整句都在讲评价、理由或者当时的经历，look才留空，哪怕里面提到了具体数值，例如“写库挺费劲的，所以当时定了五分钟”。",
        listed, Parts, model=model, temperature=0.1, max_tokens=400 + 80 * len(said))
    rows = []
    for n, s in enumerate(said, 1):
        mine = [p for p in found.items if p.n == n and (len(s) <= LONG or p.text.strip())][:3 if len(s) > LONG else 1]
        rows += [(tight(p.text).strip("。；;") if len(mine) > 1 else s, p.look.strip(), p.about.strip()) for p in mine] or [(s, "看", "")]  # 漏了哪句就当它能核对
    rows = [r for r in rows if r[1] or r[2] != "口头语"] or rows
    mixed = [n for n, (text, look, _) in enumerate(rows) if not look and re.search("[，,]", text)]
    if mixed:  # 半句讲程序、半句讲感受的，容易整句被当成感受
        with contextlib.suppress(Unusable):
            again = await ask(
                "有人在面试里介绍自己写的一个函数。下面几句里，有没有哪半句说了这段程序自己会做什么、做几次、什么时候做、结果怎样？有就照抄那半句。"
                "评价、感受、取这个值的理由、当时试过什么、谁写的、用了什么技术、给谁用，都不算。",
                "\n".join(f"{i}：{rows[n][0]}" for i, n in enumerate(mixed, 1)), Doings, model=model, temperature=0.1, max_tokens=200 + 60 * len(mixed))
            for x in again.items:
                if x.does.strip() and 0 < x.n <= len(mixed):
                    rows[mixed[x.n - 1]] = (rows[mixed[x.n - 1]][0], "看", "")
    return [{"id": f"s{i}", "text": text, "checkable": bool(look), "about": "" if look else about} for i, (text, look, about) in enumerate(rows, 1)]


async def trial(runner, *, claim, bench: Bench, notes="", model="", reviewer="", judge="", width=3, lab=None):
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
            async with gate, asyncio.timeout(SPAN), contextlib.aclosing(run(
                    runner, claim=part["text"], bench=bench, notes=notes, model=model, reviewer=reviewer, judge=judge, lab=ask_lab if lab else None, whole=claim)) as events:
                async for e in events:
                    queue.put_nowait({"part": part["id"], **e})
        except Exception as error:  # noqa: BLE001 一句没核完不影响其他句
            queue.put_nowait({"part": part["id"], "event": "lost", "why": type(error).__name__})
        finally:
            queue.put_nowait({"part": part["id"], "event": "settled"})
            queue.put_nowait(None)

    checkable = [p for p in parts if p["checkable"]]
    for late in checkable[MOST:]:
        yield {"part": late["id"], "event": "unchecked", "n": 0, "said": f"一次最多核{MOST}句，这句还没核，单独再说一遍就行"}
        yield {"part": late["id"], "event": "settled"}
    jobs = [asyncio.create_task(follow(p)) for p in checkable[:MOST]]
    try:
        for _ in jobs:
            while (e := await queue.get()) is not None:
                yield e
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


class Hearing:
    """一句话的核对过程。审读员读代码给意见，检查员拿真实执行取证，复核员只看记录，凭他们的话算出结论。"""

    def __init__(self, runner, claim, bench, notes, model, reviewer, judge, lab, whole):
        self.quote, self.bench, self.notes = quoted(claim, whole), bench, notes
        self.about, self.reviewer, self.judge = signature(bench), reviewer, judge or model
        self.records, self.votes, self.looks, self.events, self.cited = [], {}, [], asyncio.Queue(), []
        self.checker = Checker(runner, claim, bench, notes, model, lab=lab, show=self.show, aside=self.aside, whole=whole)
        self.reading = asyncio.create_task(panel(self.quote, bench, notes=notes, model=self.judge))
        self.digging = asyncio.create_task(self._dig(model))

    def say(self, event: str, **more) -> None:
        self.events.put_nowait({"event": event, "n": len(self.checker.tries), **more})

    def _add(self, places) -> list[dict]:
        """新的记录进账，附上给人看的文字。编号里看不出哪条是真的。"""
        known, fresh = {(r["scenario"], r["variant"]) for r in self.records}, []
        for scenario, variant in dict.fromkeys(places):
            if (scenario, variant) not in known:
                self.records.append({"id": f"r{len(self.records) + 1}", "scenario": scenario, "variant": variant})
                fresh.append({**self.records[-1], "text": witness.told(self.checker.bench, scenario, variant)})
        return fresh

    async def _dig(self, model) -> list[int]:
        """挑刺员想出几组来推翻这句话，真的跑，再请复核员看。和检查员读代码同时进行。"""
        try:
            found, _ = await self.checker.attempt(await challenge(self.quote, self.checker.bench, model=model))
        except Exception:  # noqa: BLE001 多一双眼睛，少了也不影响
            return []
        if fresh := self._add([(i, "") for i in found]):
            self.say("dig", items=fresh, labs=list(self.checker.labs))
            await self._look(fresh)
        return found

    async def aside(self) -> list[tuple[int, str]]:
        """挑刺员的几组和复核员对它们的说法，交给检查员一起看。太慢就不等。"""
        try:
            found = await asyncio.wait_for(asyncio.shield(self.digging), PATIENCE)
        except TimeoutError:
            return []
        ids = {r["scenario"]: r["id"] for r in self.records if not r["variant"]}
        return [(i, self._remark(ids[i])) for i in found]

    def show(self, row: dict, cases: list[int], key: list[int]) -> None:
        """检查员的情形一跑完，复核员马上开始看，不等检查员说话。"""
        bench = self.checker.bench
        self.say("try", **row)
        fresh = self._add([(i, "") for i in cases])
        tests = [self._add([(i, v) for v in witness.lineup(bench, i)]) for i in key if any(r["scenario"] == i for r in fresh)]
        if rows := [*fresh, *(x for t in tests for x in t)]:
            self.say("cases", items=rows)
        if fresh:
            self.looks.append(asyncio.create_task(self._look(fresh)))
        self.looks += [asyncio.create_task(self._lineup(t[0]["scenario"], t)) for t in tests if t]

    async def _look(self, rows, think=0) -> None:
        self._count("careful" if think else "reviewer", await review(self.quote, [{"id": r["id"], "text": r["text"]} for r in rows], about=self.about, model=self.reviewer, think=think))

    async def _lineup(self, scenario: int, altered: list[dict]) -> None:
        bench = self.checker.bench
        real = next(r for r in self.records if r["scenario"] == scenario and not r["variant"])
        rows = random.Random(f"{self.quote}{scenario}").sample([real, *altered], len(altered) + 1)
        named = {chr(65 + n): r["id"] for n, r in enumerate(rows)}
        setting = "；".join((e := witness.record(bench, scenario))["conditions"] + e["defaults"])
        try:
            found = await lineup(self.quote, setting, [{"id": chr(65 + n), "text": witness.record(bench, scenario, r["variant"])["told"]} for n, r in enumerate(rows)],
                                 about=self.about, model=self.reviewer)
        except Unusable:
            return  # 少这一票，结论照样算得出来，只是证据弱一些
        self._count("lineup", [{**x, "id": named[x["id"]]} for x in found])

    def _count(self, by: str, found: list[dict]) -> None:
        for x in found:
            self.votes[x["id"]] = witness.cast(self.votes.get(x["id"], []), {k: v for k, v in x.items() if k != "id"} | {"by": by})
        self.say("review", by=by, items=found)

    async def _settled(self) -> None:
        looks, self.looks = self.looks, []
        await asyncio.gather(*looks)

    def _view(self) -> dict:
        """检查员说的编号换成记录的编号。它凭先前跑过的情形说话时，那几组也要给复核员看。"""
        view = self.checker.view
        at = [self.checker.seen[n - 1] for n in view["cases"]]
        fresh = self._add([(i, "") for i in at])
        if fresh:
            self.say("cases", items=fresh)
            self.looks.append(asyncio.create_task(self._look(fresh)))
        return {**view, "cases": [r["id"] for r in self.records if r["scenario"] in at and not r["variant"]]}

    async def go(self) -> None:
        try:
            opinion = await self.reading
            self.say("study", **opinion)
            if opinion["verdict"] == "unseen":
                self.say("unchecked", said=opinion["because"])
                return
            async with self.checker as checker:
                view = await self._heard(await checker.hear(f"\n\n同事读完代码的意见：{SAYS[opinion['verdict']]}。照原话应当：{opinion['should']}。{opinion['because']}"))
                view = await self._weigh(opinion, view)
                ruled = witness.decide(self.records, self.votes, view)
                if view["verdict"] in SAYS and ruled["kind"] in {"ask", "unclear"}:
                    ruled, view = await self._deeper(ruled, view)
                if ruled["kind"] == "holds" and not ruled["firm"]:
                    ruled = await self._firm(ruled, view)
                self.say("ruling", view=view, labs=list(checker.labs), **ruled)
        finally:
            for job in (self.reading, self.digging, *self.looks):
                job.cancel()
            await asyncio.gather(self.reading, self.digging, *self.looks, return_exceptions=True)
            self.events.put_nowait(None)

    async def _heard(self, view: dict | None) -> dict:
        view = self._view() if view else {"verdict": "unseen", "cases": [], "because": ""}
        self.cited = view["cases"]
        self.say("tell", by="checker", **view)
        await self._settled()
        return view

    async def _weigh(self, opinion: dict, view: dict) -> dict:
        """读代码的意见和跑出来的结果放在一起，定下看法。

        读代码说它对，跑出来却有记录让别人觉得对不上时，请审读员对着记录重想。实测这时改判对错各半，所以只记成doubt，由本人说清楚话的意思，不判TA错。
        读代码说它不对，检查员照着安排却没有跑出那种结果，也重想，这次以记录为准。
        """
        if _side(opinion) == "bad":
            return view if _side(view) == "bad" else await self._again(view)
        cited = view["cases"] if _side(view) == "bad" else []
        hot = [r["id"] for r in self.records if not r["variant"] and (votes := self.votes.get(r["id"], []))
               and (witness.breaks(votes) or r["id"] in cited and any(v["label"] == "breaks" for v in votes))]
        because = view["because"] if view["verdict"] == "right" else opinion["because"]
        if hot:
            found = await self._again(view)
            if _side(found) == "bad" and (about := [i for i in found["cases"] if i in hot]):
                return {"verdict": "doubt", "cases": about, "because": found["because"]}
            because = found["because"] if found["verdict"] == "right" else because
        return {"verdict": "right", "cases": [], "because": because}

    async def _deeper(self, ruled: dict, view: dict) -> tuple[dict, dict]:
        """看过代码的人有了判断，摆出来的记录却没让别人看明白。先请复核员想清楚再看一遍，还不行就换一组更直白的情形。"""
        for last in (False, True):
            if rows := [r for r in self.records if r["id"] in (view["cases"] or self.cited) and not r["variant"]][-2:]:
                await self._look([{**r, "text": witness.told(self.checker.bench, r["scenario"])} for r in rows], think=THINK)
                ruled = witness.decide(self.records, self.votes, view)
            if last or ruled["kind"] not in {"ask", "unclear"}:
                break
            wants = PLAINER if _side(view) == "bad" else CLOSER
            second = await self._heard(await self.checker.hear(feedback=wants.format(says=SAYS[view["verdict"]], because=view["because"], why=self._why(view))))
            if _side(view) == "bad":
                view = {**second, "cases": [*view["cases"], *second["cases"]]} if _side(second) == "bad" else await self._again(view)
            ruled = witness.decide(self.records, self.votes, view)
            if ruled["kind"] not in {"ask", "unclear"}:
                break
        return ruled, view

    def _why(self, view: dict) -> str:
        """没看代码的人为什么没被说服。"""
        ids = view["cases"] if _side(view) == "bad" else [r["id"] for r in self.records if not r["variant"]]
        says = [f"{v['because']}，照原话应当{v['should']}" for i in ids for v in self.votes.get(i, []) if v["label"] != "breaks" and v["because"]]
        return "；".join(dict.fromkeys(says[-3:])) or "没有说理由"

    async def _again(self, view: dict) -> dict:
        """审读员们对着真实记录重新想一遍，这次的判断算数。"""
        rows = [{"id": r["id"], "text": witness.told(self.checker.bench, r["scenario"]), "remark": self._remark(r["id"])} for r in self.records if not r["variant"]]
        try:
            found = await panel(self.quote, self.bench, rows, notes=self.notes, model=self.judge)
        except Unusable:
            return view
        found = {"verdict": found["verdict"], "cases": found["cases"] or (view["cases"] if _side(found) == _side(view) else []), "because": found["because"]}
        self.say("tell", by="reader", **found)
        return found

    def _remark(self, rid: str) -> str:
        said = [v for v in self.votes.get(rid, []) if v["label"] == "breaks" and v["because"]]
        return f"（没看代码的复核员觉得对不上：{said[0]['because']}，照原话应当{said[0]['should']}）" if said else ""

    async def _firm(self, ruled: dict, view: dict) -> dict:
        """都对得上，可是还没有一个改坏的版本被认出来。换几个情形再辨认一次，看这几组考不考得到它。"""
        done = {r["scenario"] for r in self.records if r["variant"]}
        places = [r["scenario"] for r in self.records if r["id"] in ruled["fine"] and r["scenario"] not in done][-2:]
        tests = [t for t in (self._add([(i, v) for v in witness.lineup(self.checker.bench, i)]) for i in places) if t]
        if tests:
            self.say("cases", items=[r for t in tests for r in t])
            await asyncio.gather(*(self._lineup(t[0]["scenario"], t) for t in tests))
        return witness.decide(self.records, self.votes, view)


PLAINER = ("读代码的同事也认为{says}：{because}\n可是没看过代码的人只看这几条运行记录，看不出和原话有冲突：{why}。"
           "请调用run_it换一组更直白的，让没看过代码的人一眼就能看出原话说的没有发生，再调用tell。例如原话说“存进去了”，就再取一次，看取不取得到。")
CLOSER = ("读代码的同事也认为{says}：{because}\n可是没看过代码的人说，这几条记录都不是原话讲的那种情形：{why}。"
          "请调用run_it换一组，正好就是原话说的那种情形，再调用tell。")


async def run(runner, *, claim, bench: Bench, notes="", model="", reviewer="", judge="", lab=None, whole=""):
    """核对一句话。依次产出：try 每次试跑，cases 进账的记录，review 各人的表态，tell 检查员的看法，ruling 本轮结论，unchecked 不能核对。"""
    hearing = Hearing(runner, claim, bench, notes, model, reviewer, judge, lab, whole)
    job = asyncio.create_task(hearing.go())
    try:
        while (e := await hearing.events.get()) is not None:
            yield e
        await job
    finally:
        job.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await job
