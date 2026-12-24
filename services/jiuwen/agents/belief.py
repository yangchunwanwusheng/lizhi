"""还原员：说错的那句话，在TA脑子里的那份代码里多半是对的。把那份代码写出来。

还原员是带工具的ReActAgent，只有一个工具rebuild：写出TA以为的写法，程序放进真实情形里跑。没看过代码的复核员对着两份表现挑哪份
合原话，另一位看这处改动像不像人会记错的样子，都过了才算还原。提出的人说了不算。

目录里没有的理解会被收下来。规则不由模型写，由程序从这处改动里提炼（mindiff.distill），再送去检验（mindiff.exam）：
前五项看真实执行，最后一项请人看换到别的代码里还说不说得通。通不过的只记在本人名下，或者不收。
"""

import asyncio
import contextlib
import difflib
import hashlib
import logging
import uuid
from collections import Counter

from mindiff import (
    adopt,
    alike,
    distill,
    imagine,
    settle,
    shifts,
    spoils,
    weigh,
    witness,
)
from mindiff.belief import acts
from mindiff.claims import Bench
from mindiff.messages import Explained
from pydantic import Field

from agents.ask import Unusable, ask
from agents.readers import Strict, lineup, listing, quoted, signature, tight
from agents.worker import Worker

logger = logging.getLogger(__name__)
TRIES, WORDS, DRAFTS, SAMPLES = 3, 900, 2, 3  # 改法最多试几次，想清楚再答时给多少token，规则最多送检几条，换到几段代码里看说不说得通
READERS, SCENES = 3, 4  # 同一样东西请几位各看各的，两位说法一致才算，单独一位偶尔会看走眼。一处改法最多摆几种情形给他们看
SPAN, EDIT_WAIT, RULE_WAIT, BEAT = 360, 25, 120, 20  # 一句话最多还原多久，请业务后端跑一处改动、检验一条规则各等多久，没动静时隔多久报个平安
SYSTEM = """你是还原员。有人在面试里介绍自己写的一段Python代码，说了一句话，真实运行已经证明这句话和代码对不上。TA不是瞎说，多半是把代码里的某一处记成了另一种写法，照那种写法这句话就是对的。请把TA脑子里的那种写法还原出来。

调用rebuild：old从代码里原样照抄要改的几行，new写TA以为这几行是怎么写的。
1. 只改让TA误会的那一处，别的都不动。原话没提到的情形，改完以后表现要和原来一样，不能凭空少了数据、多放了一个，也不能拿别的数据充数。
2. 写成一个写过这段代码的人真会记错的样子，不要为了让这句话成立硬凑没人会写的代码，也不要凭空写死一个结果。有的话只是没想到某种情形，找不出这样一处写法，就不要再试，直接回答“找不到”。
3. 程序会把改好的代码放进真实情形里跑，告诉你像不像。不像就按说明换一种写法，最多{limit}次。
4. belief写TA以为怎样，fact写代码实际怎样，各一句话，30字以内，口语，直接说行为，不要写“说话者”“TA”“代码中”这类字眼。"""

REBUILD = {
    "type": "object",
    "properties": {
        "old": {"type": "string", "description": "从代码里原样照抄要改的几行，连同缩进"},
        "new": {"type": "string", "description": "TA以为这几行是怎么写的，缩进和原处一致"},
        "belief": {"type": "string", "description": "TA以为怎样，30字以内，例如：同一个键再放一次，会挪到最后面"},
        "fact": {"type": "string", "description": "代码实际怎样，30字以内，例如：同一个键再放一次，位置不变"},
    },
    "required": ["old", "new", "belief", "fact"],
}


class Look(Strict):
    because: str = Field(description="理由，50字以内")
    odd: str = Field(description="改动顺带弄出来的、原话没提也没有人会以为的表现，40字以内。没有就留空")
    natural: bool = Field(description="一个写过这段代码的人，会不会真的记成这样")


async def likely(quote: str, shown: str, change: str, effects: list[str], *, model="") -> dict:
    """像不像人会记错的样子。任何一处胡乱改动都会让结果变样，光看结果变没变不够。"""
    found = await ask(
        "有人介绍一段Python代码，说的话和真实表现对不上。我们猜TA把其中一处记成了另一种写法，请你看看猜得像不像。\n"
        "像：这处改动就是TA那句话的意思，写过这段代码的人完全可能这样记错。\n"
        "不像有三种：改动顺带弄出了TA没提、也没有人会以为的表现，例如数据凭空少了、多放了一个、拿别人的数据充数；为了让那句话成立硬凑的代码，例如凭空写死一个结果，没有人会以为自己是这么写的；"
        "那句话放在这段代码里根本说不通，或者没有意义。\n"
        "改动写得好不好看、全不全面，不用管。",
        f"{shown}\n\n{quote}\n\n猜TA记成的样子，减号是真实的代码，加号是TA以为的：\n{change}\n\n真的跑过，结果跟着变了的情形：\n" + "\n".join(f"{n}. {e}" for n, e in enumerate(effects, 1)),
        Look, model=model, temperature=0.1, think=WORDS, max_tokens=400, timeout=60)
    return {"natural": found.natural, "odd": tight(found.odd), "because": tight(found.because)}


class Name(Strict):
    called: str = Field(description="给这种误解起个名字，10字以内，例如：重放会挪到最后")
    belief: str = Field(description="以为怎样，30字以内，用花括号引用记号")
    fact: str = Field(description="实际怎样，30字以内，用花括号引用记号")


async def name(rule: dict, mend: dict, *, model="") -> dict:
    """给规则起名字、写说明。说明里的记号会换成当时的代码，换个函数也能用。"""
    found = await ask(
        "下面是一种容易记错的代码写法，和它被记成的样子，$开头的是记号，代表任意的名字或一小段代码。请给这种误解起个名字，再各用一句话说清：以为怎样、实际怎样。\n"
        "这条误解会拿去问别的代码，所以不能提原来那段代码的业务，只说这种写法本身。提到具体的东西时用花括号写记号，例如{a}，显示时会换成当时的代码。口语，直接说行为。\n"
        "例如 $d.get($k, $v) 被记成 ($d.get($k) or $v)：called写“空值也换默认值”，belief写“{d}里的值为空或0时，也会换成{v}”，fact写“只有键不存在时才用{v}”。",
        f"真实的写法：\n{rule['pattern']}\n\n被记成的样子：\n{rule['rewrite']}\n\n最初是这样发现的。以为：{mend['belief']}。实际：{mend['fact']}。", Name, model=model, temperature=0.2, max_tokens=300)
    return {"title": tight(found.called)[:20], "belief": tight(found.belief)[:120], "fact": tight(found.fact)[:120]}


def agreed(seen: list[dict], key: str):
    """两位以上说法一致的那种。各说各的就是None。"""
    said = Counter(x[key] for x in seen).most_common(1)
    return said[0][0] if said and said[0][1] >= 2 else None


def patch(before: str, after: str, context: int = 1) -> str:
    """只给改动处和前后一两行。"""
    rows = difflib.unified_diff(before.split("\n"), after.split("\n"), n=context, lineterm="")
    return "\n".join(r for r in rows if not r.startswith(("---", "+++", "@@")))


class Refused(Exception):
    """业务后端跑不了这处改法，或者检验不了这条规则。说明可以直接反馈给提出者。"""


class Rebuilder(Worker):
    """proof是推翻原话的情形，fine是本来就对得上的情形，都是bench里的编号。lab负责执行：edit放进情形里跑，rule拿去检验。show收下每一步的进展。"""

    def __init__(self, runner, quote, bench: Bench, proof, fine, *, should="", because="", about="", model="", reviewer="", think=WORDS, lab=None, limit=TRIES, show=None):
        super().__init__(runner, "rebuilder", "把一句说错的话还原成代码", SYSTEM.format(limit=limit),
                         [("rebuild", "把改法放进真实情形里跑，看像不像TA脑子里的那份代码", REBUILD, self.rebuild)], limit=limit, model=model, think=think, temperature=0.3)
        self.quote, self.bench, self.proof, self.fine = quote, bench, list(proof), list(fine)
        self.should, self.because, self.about, self.reviewer = should, because, about, reviewer
        self.lab, self.tries, self.drafts, self.mend, self.rule = lab, [], [], None, None
        self.show = show or (lambda event, **_: None)

    def settled(self) -> bool:
        return self.mend is not None or len(self.tries) >= self.limit

    async def go(self) -> dict | None:
        told, fits = ("\n".join(witness.told(self.bench, i) for i in rows[:3]) for rows in (self.proof, self.fine))
        await self.tell_agent(
            f"{self.quote}\n\n{listing(self.bench)}\n\n推翻这句话的真实情形（箭头前是条件，后面是程序依次做的全部动作）：\n{told}\n照原话，这时应当：{self.should}\n读代码的同事说：{self.because}"
            + (f"\n\n这几种情形本来就和原话对得上，改完以后最好不变：\n{fits}" if fits else ""))
        return self.mend

    async def rebuild(self, old: str = "", new: str = "", belief: str = "", fact: str = ""):
        if self.mend:
            return "已经还原出来了"
        row = {"old": old, "new": new, "belief": tight(belief)[:120], "fact": tight(fact)[:120]}
        self.tries.append(row)
        try:
            ticket, found = await (self.lab(edit=row) if self.lab else self._here(row))
        except (Explained, Refused, TimeoutError) as error:
            row["why"] = str(error) or "等得太久"
            self.show("try", ticket="", why=row["why"], votes=[], natural=None)
            return row["why"]
        bench = adopt(self.bench, found, "mine", row["belief"], row["fact"])
        row["why"] = await self._unlike(bench, found)
        look = row.get("look")
        self.show("try", ticket=ticket, why=row["why"], votes=[{k: v[k] for k in ("scenario", "label", "real")} for v in row.get("votes", ())], natural=look and look["natural"])
        if row["why"]:
            return row["why"]
        self.mend = {**{k: row[k] for k in ("old", "new", "belief", "fact", "at")}, "ticket": ticket, "line": found["line"], "text": found["text"], "known": alike(bench, "mine")}
        self.show("mend", ticket=ticket)
        return "像，照这样写这句话就成立了。"

    async def _here(self, row: dict) -> tuple[str, dict]:
        return "1", await imagine(self.bench, row["old"], row["new"])

    async def _unlike(self, bench: Bench, found: dict) -> str:
        """还原得像不像。像就返回空，不像时说明差在哪。"""
        moved, same = {i for i, _ in found["cells"]}, f"不像。推翻原话的那种情形里，改完以后表现还是老样子：{witness.told(bench, self.proof[0])}。照原话应当：{self.should}。换一处改。"
        broken = [i for i in spoils(bench, "mine") if self._broken(bench, i)]
        if 0 in broken or len(broken) * 5 > len(bench.scenarios):
            return f"不像。改完以后，原来好好的情形里出了毛病：{witness.told(bench, broken[0], 'mine')}。没有人会以为自己的代码是坏的，换一种写法。"
        places, beside = [i for i in self.proof if i in moved][:2], shifts(bench, "mine", skip=[*self.proof, *self.fine, *broken])  # 只在冷僻的输入上才坏，人记错时也想不到，不拿来为难
        if not places and not beside:
            return same
        # 顺带变了的情形也要看：当初的反例可能不满足原话的条件，改法也可能把原来对的弄错了
        chosen = [*(places or self.proof[:1]), *[i for i in self.fine if i in moved][:2], *beside][:SCENES]
        *votes, look = await asyncio.gather(*(self._compare(bench, i) for i in chosen), self._natural(bench, found, [*places[:1], *beside]))
        self.tries[-1].update(votes=votes, look=look)
        found = weigh(self.proof, moved, votes)
        after = "" if found["kind"] in {"like", "same"} else witness.told(bench, found["at"], "mine")
        if found["kind"] == "same":
            return same
        if found["kind"] == "silent":
            return f"还不像。没看过代码的人说，改完以后的结果看不出原话说的事：{after}。照原话应当：{self.should}。"
        if found["kind"] != "like":
            should = next(v["should"] for v in votes if v["scenario"] == found["at"])
            return f"还不像。没看过代码的人觉得改完以后仍然和原话对不上：{after}。照原话应当{should}。"
        self.tries[-1]["at"] = found["at"]
        if look and not look["natural"]:
            return f"结果对得上了，但是不像一个人会记错的样子：{look['odd'] or look['because']}。换一种只影响原话的写法。"
        return ""

    def _broken(self, bench: Bench, at: int) -> bool:
        """改完以后代码自己坏掉了。改法里写明要抛的、情形里本来就安排好的外部故障，都不算坏。"""
        seen = acts(bench, "mine", at)
        faults = {k.get("raise", "hang").rsplit(".", 1)[-1] for k in bench.scenarios[at]["knobs"].values() if isinstance(k, dict) and k.keys() & {"raise", "hang"}}
        return seen["o"] == "loop" or seen["o"] == "hang" and "hang" not in faults or seen["o"] == "raise" and seen["v"] not in faults and seen["v"] not in self.bench.text + self.tries[-1]["new"]

    async def _compare(self, bench: Bench, at: int) -> dict:
        """真实表现和改完以后的表现并排摆出来，不说哪个是哪个，请几位没看过代码的人想清楚再挑。"""
        seen = [x for x in await asyncio.gather(*(self._glance(bench, at, n) for n in range(READERS))) if x]
        label = agreed(seen, "label")
        return {"scenario": at, "label": label, "real": agreed(seen, "real"), "should": next((x["should"] for x in seen if x["label"] == label), ""), "seen": [f"{x['label']}/{x['real']}" for x in seen]}

    async def _glance(self, bench: Bench, at: int, turn: int) -> dict | None:
        real, mine = witness.versus(bench, at, "mine")
        rows = [("mine", mine["told"]), ("real", real["told"])]
        if (at + turn) % 2:
            rows.reverse()
        named = {chr(65 + n): row for n, row in enumerate(rows)}
        try:
            found = await lineup(self.quote, "；".join(real["conditions"] + real["defaults"]), [{"id": k, "text": text} for k, (_, text) in named.items()], about=self.about, model=self.reviewer, think=WORDS)
        except Unusable:
            return None
        label = {named[x["id"]][0]: x for x in found}
        return {"label": label["mine"]["label"], "real": label["real"]["label"], "should": label["mine"]["should"]}

    async def _natural(self, bench: Bench, found: dict, moved: list[int]) -> dict | None:
        effects = [f"{'；'.join(real['conditions'])}。原来：{real['told']}。照TA以为的：{mine['told']}" for real, mine in (witness.versus(bench, i, "mine") for i in moved)]
        return await self._sound(self.quote, listing(self.bench), patch(self.bench.text, found["text"]), effects)

    async def _sound(self, *said) -> dict | None:
        """像不像人会记错的样子，也请几位各看各的。说法不一就当不像，宁可少还原一句，也不把没影的事说成是人家想的。"""
        async def one() -> dict | None:
            try:
                return await likely(*said, model=self.reviewer)
            except Unusable:
                return None

        seen = [x for x in await asyncio.gather(*(one() for _ in range(READERS))) if x]
        if not seen:
            return None  # 一位都没答上来，别的几样照样算数
        natural = agreed(seen, "natural") is True or len(seen) == 1 and seen[0]["natural"]
        return {**next(x for x in seen if x["natural"] is natural), "seen": [x["natural"] for x in seen]}

    async def learn(self) -> dict | None:
        """目录里还没有这种理解，就提炼成规则送检。从通用的写法试起，第一条收得下的就算。"""
        if not self.mend or self.mend["known"] or not self.lab:
            return None
        for draft in distill(self.bench.piece(), self.mend["text"])[:DRAFTS]:
            row = {"id": "x" + hashlib.sha256(f"{draft['pattern']}\n{draft['rewrite']}".encode()).hexdigest()[:10], **draft, **await name(draft, self.mend, model=self.reviewer)}  # 同一种误解在哪里发现编号都一样
            self.drafts.append(row)
            try:
                row["ticket"], report = await self.lab(rule={k: v for k, v in row.items()}, place=self.proof[0])
            except (Explained, Refused, TimeoutError) as error:
                row["why"] = str(error) or "等得太久"
                continue
            looks = []
            if report["status"] != "rejected" and report["spread"]:
                looks = await asyncio.gather(*(self._sensible(s["sample"]) for s in report["spread"][:SAMPLES]))
                row["looks"] = looks
                report = settle(report, [look and look["natural"] for look in looks])
            row["report"] = report
            self.show("rule", ticket=row["ticket"], votes=[look and look["natural"] for look in looks])
            if report["status"] != "rejected":
                self.rule = row
                return row
        return None

    async def _sensible(self, sample: dict) -> dict | None:
        """换到没见过的代码里，这种误解还说不说得通。"""
        return await self._sound(f"TA以为：{sample['belief']}\n实际上：{sample['fact']}", f"代码：\n{sample['code']}", patch(sample["code"], sample["body"]),
                                 [f"{sample['when']}。原来：{sample['real']}。照TA以为的：{sample['mine']}"])


async def restore(runner, *, claim, bench: Bench, proof, fine=(), should="", because="", whole="", model="", reviewer="", lab):
    """还原一句说错的话。依次产出：lab 请业务后端去跑，try 一次改法和几位的看法，mend 哪一次像，rule 从中提炼的规则。产出None表示还在忙。

    lab(凭据, 等多久)等待业务后端交回记录。这里只说哪张凭据像，像不像、收不收，业务后端用自己跑出来的结果再算一遍。
    """
    events = asyncio.Queue()

    def show(event: str, **more) -> None:
        events.put_nowait({"event": event, **more})

    async def errand(edit=None, rule=None, place=None) -> tuple[str, dict]:
        ticket = uuid.uuid4().hex
        waiting = lab(ticket, RULE_WAIT if rule else EDIT_WAIT)
        show("lab", ticket=ticket, **({"rule": rule, "place": place} if rule else {"edit": {k: edit[k] for k in ("old", "new", "belief", "fact")}}))
        found = await waiting
        if found["why"]:
            raise Refused(found["why"])
        return ticket, found["report" if rule else "edit"]

    maker = Rebuilder(runner, quoted(claim, whole), bench, proof, fine, should=should, because=because, about=signature(bench), model=model, reviewer=reviewer, lab=errand, show=show)

    async def work() -> None:
        async with maker:
            await maker.go()
        try:
            await maker.learn()
        except Exception as error:  # noqa: BLE001 写法已经还原出来了，提炼不成规则不影响它
            logger.warning("rule not learned cause=%s", type(error).__name__)

    job = asyncio.create_task(work())
    job.add_done_callback(lambda _: events.put_nowait(None))
    try:
        while True:
            try:
                item = await asyncio.wait_for(events.get(), BEAT)
            except TimeoutError:
                yield None
                continue
            if item is None:
                break
            yield item
        await job
    finally:
        job.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await job
