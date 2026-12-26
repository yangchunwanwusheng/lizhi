"""当场对质：读代码的人起疑，程序真的跑一遍，没看代码的人对着结果表态，三样对得上才下结论。

审读员先把代码读明白，三位各读各的，两位一致就算数。检查员是带工具的ReActAgent，照着审读员的意见用run_it把最能
分出对错的情形交给程序跑，看过真实结果再用tell说出看法。挑刺员同时开工，只管想办法推翻这句话。复核员看不到代码
和别人的看法，也不知道哪条记录来自原代码、哪条来自改动过的版本。跑出来的结果和读代码的意见不一样时，请审读员对着
记录重想，还说不清就请检查员换一组更直白的情形。结论由记录和各人的表态算出来，规则在mindiff.witness里，业务后端
收到后会自己再算一遍。

智能体服务不执行用户的代码：设计好的输入交给lab，由持有沙箱的一方跑完再把记录交回来。
"""

import asyncio
import contextlib
import json
import random
import uuid

from mindiff import witness
from mindiff.claims import BadProperty, Bench, extend, perform, plan, rooms, single
from mindiff.messages import Explained

from agents.ask import Unusable
from agents.readers import (
    MOST,
    THINK,
    challenge,
    concurrent,
    lasting,
    lineup,
    listing,
    panel,
    quoted,
    review,
    shape,
    siblings,
    side,
    signature,
    split,
    tight,
)
from agents.worker import Worker

LIMIT, PATIENCE, SPAN = 2, 3, 90  # 检查员每轮试跑几次，等挑刺员最多几秒，一句话最多核几秒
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
ALONE = "这段代码没有参数，也不读外面的东西，每次运行都是同一个结果，"
NUDGE = "你还没有说出看法。请调用tell。"


class Checker(Worker):
    """一次对质里的检查员。被人提出异议时接着同一段对话往下说，所以记得自己试过什么。"""

    def __init__(self, runner, claim, bench: Bench, notes="", model="", limit=LIMIT, lab=None, show=None, aside=None, think=0, whole=""):
        more = [t for t, use in ((CHAINS, lasting(bench)), (CROWDS, concurrent(bench)), (OTHERS.format(name=bench.entry.rpartition(".")[2]), siblings(bench))) if use]
        system = SYSTEM.format(limit=limit, more="".join(f"\n{n}. {t}" for n, t in enumerate(more, 4))) + (f"\n\n以往核验总结出的经验：\n{notes}" if notes else "")
        super().__init__(runner, "checker", "安排具体情形，用真实执行核对一句技术主张", system, [
            ("run_it", "把具体情形交给程序真的跑一遍，返回真实结果", _run(bench), self.run_it),
            ("tell", "看过真实结果之后，说出你对这句话的看法", TELL, self.tell),
        ], limit=limit + 2, model=model, think=think)
        self.quote, self.bench = quoted(claim, whole), bench
        self.view, self.tries, self.labs = None, [], []
        self.opposed = False  # 读代码的同事说这句话不对
        self.lab, self.show, self.aside = lab or self._here, show or (lambda *_: None), aside
        self.seen = witness.landscape(bench, 8)

    def settled(self) -> bool:
        return self.view is not None

    async def _here(self, rows: list[dict]) -> tuple[str, dict]:
        """没有另外指定时就地执行，供评测使用。"""
        return str(len(self.labs) + 1), await perform(self.bench, rows)

    async def attempt(self, wishes, strict=False) -> tuple[list[int], str]:
        """把设计好的输入真的跑一遍，并入全部情形。返回这几组的位置，和跑不成的原因。"""
        rows, found, why, self.left = [], [], "", []
        for wish in wishes:
            try:
                row = plan(self.bench, wish, self.left if self.bench.live and not strict else None)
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
        wishes = [{}] if single(self.bench) else [w for w in examples if isinstance(w, dict)][:3] if isinstance(examples, list) else []
        picked = [self.seen[n - 1] for n in look or () if isinstance(n, int) and 0 < n <= len(self.seen)][:3]
        mine, why = await self.attempt(wishes)
        left = list(dict.fromkeys(map(str, self.left)))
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
        if mine and left:
            lines.append(f"{'、'.join(left)}没有摆上：代码里没有这个名字，或者写法认不出。上面的结果是没有它们时跑出来的。原话的前提要靠它们才成立的，这几组不能算数。")
        return "\n".join([*lines, "请对照原话调用tell。这几组还分不出对错时，可以再调用run_it。"])

    async def tell(self, because: str = "", cases: list | None = None, verdict: str = ""):
        if verdict not in {"right", "wrong", "half", "unseen"}:
            return "verdict只能是right、wrong、half、unseen之一"
        known = [n for n in cases or () if isinstance(n, int) and 0 < n <= len(self.seen)][:3]
        if verdict in witness.BAD and not known:
            return "说它不对，要写出推翻它的那几组的编号。还没有跑过这样的情形，就先调用run_it。"
        if verdict == "right" and self.opposed:
            self.opposed = False  # 实测有时理由写着原话说反了，结论却填right，当成了“同事说得对”。只多问这一次
            return "确认一下，verdict说的是原话，不是同事的意见：真实结果和原话说的一样填right，不一样填wrong。请再调用一次tell。"
        self.view = {"verdict": verdict, "cases": known, "because": tight(because)[:200]}
        return "已经说出看法"

    async def hear(self, opinion="", feedback="") -> dict | None:
        """按同事的意见去取证，说出看法。被提出异议时接着往下查。"""
        self.view = None
        for query in (feedback or self._ask() + opinion, NUDGE):
            await self.tell_agent(query)
            if self.view is not None:
                break
        return self.view

    def _ask(self) -> str:
        names = self.bench.names()
        inputs = "\n".join(f"- {n}：{'、'.join(seen)}" for n, seen in names["inputs"].items())
        known = "\n".join(f"{n}：{witness.told(self.bench, i)}" for n, i in enumerate(self.seen, 1))
        if single(self.bench):
            return f"{self.quote}\n\n{listing(self.bench)}\n\n{ALONE}所以没有别的情形可以安排。照这一个结果说这句话对不对，不要因为情形少就填unseen。\n\n已经跑过的情形：\n{known}"
        if self.bench.live:
            return f"{self.quote}\n\n{listing(self.bench)}\n\n可以安排的：{rooms(self.bench)}\n出现过的取值：\n{inputs or '无'}\n\n已经跑过的情形：\n{known}"
        return (f"{self.quote}\n\n{listing(self.bench)}\n\n可以安排的外部调用：{'、'.join(names['calls']) or '无'}\n"
                f"可以安排的输入，和出现过的取值：\n{inputs or '无'}\n\n已经跑过的情形：\n{known}")


SAYS = {"right": "这句话站得住", "wrong": "这句话不对", "half": "这句话大体对，但说过了头", "unseen": "运行程序看不出这句话的对错"}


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
        self.about, self.reviewer, self.judge = signature(bench) + (f"\n{ALONE}原话说的就是这个结果。" if single(bench) else ""), reviewer, judge or model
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
            found, _ = await self.checker.attempt(await challenge(self.quote, self.checker.bench, model=model), strict=True)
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
            self.checker.opposed = side(opinion) == "bad"
            async with self.checker as checker:
                view = await self._heard(await checker.hear(f"\n\n同事读完代码的意见：{SAYS[opinion['verdict']]}。照原话应当：{opinion['should']}。{opinion['because']}"))
                view = await self._weigh(opinion, view)
                ruled = await self._rule(view)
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
        if side(opinion) == "bad":
            return view if side(view) == "bad" else await self._again(view)
        cited = view["cases"] if side(view) == "bad" else []
        hot = [r["id"] for r in self.records if not r["variant"] and (votes := self.votes.get(r["id"], []))
               and (witness.breaks(votes) or r["id"] in cited and any(v["label"] == "breaks" for v in votes))]
        because = view["because"] if view["verdict"] == "right" else opinion["because"]
        if hot:
            found = await self._again(view)
            if side(found) == "bad" and (about := [i for i in found["cases"] if i in hot]):
                return {"verdict": "doubt", "cases": about, "because": found["because"]}
            because = found["because"] if found["verdict"] == "right" else because
        return {"verdict": "right", "cases": [], "because": because}

    async def _deeper(self, ruled: dict, view: dict) -> tuple[dict, dict]:
        """看过代码的人有了判断，摆出来的记录却没让别人看明白。先请复核员想清楚再看一遍，还不行就换一组更直白的情形。"""
        for last in (False, True):
            if await self._careful([r["id"] for r in self.records if r["id"] in (view["cases"] or self.cited) and not r["variant"]][-2:]):
                ruled = witness.decide(self.records, self.votes, view)
            if last or ruled["kind"] not in {"ask", "unclear"}:
                break
            wants = PLAINER if side(view) == "bad" else CLOSER
            second = await self._heard(await self.checker.hear(feedback=wants.format(says=SAYS[view["verdict"]], because=view["because"], why=self._why(view))))
            if side(view) == "bad":
                view = {**second, "cases": [*view["cases"], *second["cases"]]} if side(second) == "bad" else await self._again(view)
            ruled = await self._rule(view)
            if ruled["kind"] not in {"ask", "unclear"}:
                break
        return ruled, view

    async def _rule(self, view: dict) -> dict:
        """凭记录和表态算结论。要说人家错，先请复核员想清楚再看一遍证据：实测不想就答时，十条里有一条其实不满足原话的条件。"""
        ruled = witness.decide(self.records, self.votes, view)
        return witness.decide(self.records, self.votes, view) if ruled["proof"] and await self._careful(ruled["proof"]) else ruled

    async def _careful(self, ids: list[str]) -> bool:
        """想清楚再看一遍，主要核对这几种情形满不满足原话的条件。看过的不再看，返回这次有没有新看。"""
        rows = [r for r in self.records if r["id"] in ids and not any(v["by"] == "careful" for v in self.votes.get(r["id"], []))]
        if rows:
            await self._look([{**r, "text": witness.told(self.checker.bench, r["scenario"])} for r in rows], think=THINK)
        return bool(rows)

    def _why(self, view: dict) -> str:
        """没看代码的人为什么没被说服。"""
        ids = view["cases"] if side(view) == "bad" else [r["id"] for r in self.records if not r["variant"]]
        says = [f"{v['because']}，照原话应当{v['should']}" for i in ids for v in self.votes.get(i, []) if v["label"] != "breaks" and v["because"]]
        return "；".join(dict.fromkeys(says[-3:])) or "没有说理由"

    async def _again(self, view: dict) -> dict:
        """审读员们对着真实记录重新想一遍，这次的判断算数。"""
        rows = [{"id": r["id"], "text": witness.told(self.checker.bench, r["scenario"]), "remark": self._remark(r["id"])} for r in self.records if not r["variant"]]
        try:
            found = await panel(self.quote, self.bench, rows, notes=self.notes, model=self.judge)
        except Unusable:
            return view
        cases = found["cases"] or (view["cases"] if side(found) == side(view) else [])
        if side(found) == "bad" and not cases:  # 说它不对却没写凭哪几条，就看没看代码的人也觉得对不上的是哪几条
            cases = [r["id"] for r in self.records if not r["variant"] and witness.breaks(self.votes.get(r["id"], []))]
        found = {"verdict": found["verdict"], "cases": cases, "because": found["because"]}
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
