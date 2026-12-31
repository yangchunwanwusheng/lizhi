"""旁听的人：从一答里挑出一句跑一遍就知道对不对的话，交给检查员。跑出来不一样，先替他想想是不是抠字眼，再把看到的说成他听得懂的话。

原话是不是真在回答里，由调用方核对。对错由执行记录定。这里只能把“不一样”压下来不说，不能反过来说他错；说走了样就不用。
"""

import asyncio
import re
from typing import Literal

from pydantic import BaseModel, Field

from agents.ask import ask
from workflows.contracts import stronger_model

RULES = """你在旁听一场技术面试。屏幕上有一个函数，候选人刚回答完一个问题。从他的回答里挑出一句说这个函数自己会怎样的话，稍后会真的把程序跑一遍来核对。

挑这样的：给什么输入、遇到什么情形，函数就返回什么、抛什么错、调用谁几次、先做哪步后做哪步、改动了哪个数据。
这些不要挑：为什么这样设计，好坏和快慢，他当时做了什么，线上、前端、别的服务或别的函数会怎样，明说不知道或拿不准的，反问，照着题目重复一遍题目已经说明的事。
后面跟着一句“对吗”“我这样理解没错吧”的，照样挑前面说程序会怎样的那句。他用“我”来说程序怎么处理的也照样挑，例如“找不到的我单独处理了，返回一个空列表”。
有好几句时，挑说得最具体的一句。他中途改了口，以最后的说法为准。没有合适的就全部留空，不要硬挑。

quote：从回答里原样抄出那一句或半句，不改一个字。保留条件与范围词，尤其是“只要…就”“只有…才”“无论…都”“每次”“不一定”。claim也须保留这些限制，不能按代码补上他没说过的条件。
claim：面试官稍后会当面念给他听的一句，要像他自己说的话。照用他的词和口气，去掉口头语和重复，只把省掉的情形补在前面，补的内容只能来自题目和他自己的话。他前面举了具体的数或情形，例如“比如总次数是3，每次都超时”，要一起带上，丢了就成了另一句话。不写函数名、变量名，不换成书面语，说错了也不要替他改对，不超过30字。例如题目问“余额不够会怎么样”，他说“那就，嗯，抛一个异常出去”，写成“余额不够的话会抛一个异常出去”。
changed：他说的是题目里改动之后的表现就填true，说的是现在这份代码就填false。
plan：抄出来的这一句，说的是他想改成什么样、觉得该怎么写，填true；说的是屏幕上的代码本来就会这样，填false。先看面试官问的是什么：问“你会怎么改”“还差什么”“怎样更好”，他答“那就先提交再发消息”“应该先查一遍”“可以不抛异常”“我会把这一步去掉”，都是还没写出来的，填true。问“这段会怎样”，他答“它先提交再发消息”，填false。"""


class Heard(BaseModel):
    quote: str = Field(max_length=300, description="原样抄出的那一句或半句，没有就留空")
    claim: str = Field(max_length=160, description="补全情形和主语的一句，没有就留空")
    changed: bool = Field(description="说的是不是改动之后的表现")
    plan: bool = Field(default=False, description="说的是不是他想改成的样子，还没写出来")


FAIR = """面试官把候选人刚说的一句话真的跑了一遍，程序判定有一组情形和他说的对不上。程序只认字面，常常较真，有时还会弄错他的意思。当面提出来之前，请你替他把一把关。

he：他这句话想说的是哪件事，按最合理的理解，一句话。
plan：他想说的是打算怎么改、觉得该怎么写，填true；说的是现在这份代码就会这样，填false。先看面试官问的是什么：问“你会怎么改”“你想怎么改得更好”“怎么保证”，他顺着答的是还没写出来的代码，填true。
ran：就这件事，记录里实际是怎样的，一句话。只看他说的那件事，记录里别的步骤不用管。
kind选一个：
same：就他说的那件事，记录和他说的一致，或者只差在他没说全、没数清楚有几条、用词不讲究。
edge：他说的是一般情形，这一组是他没提到的特殊情形，所以结果不一样。例如数量是0、只允许试一次、没有权限、参数是空的。
wrong：就在他说的那种情形里，实际和他说的相反。他说会做的没有做，他说不会的发生了，或者返回、抛出、改成的不是他说的那个。
unsure：分不清他说的是哪件事，或者记录看不明白。"""

TELL = """面试官把候选人刚说的一句话真的跑了一遍，结果和他说的不一样。替面试官写要当面念给他听的两小段。他看不到执行记录，听完要能明白哪里对不上。

scene：在什么情形下。只说和他那句话有关的条件，写成“……的时候”，不超过40字。
outcome：实际怎么样。他那句话说的是哪件事，就先正面说这件事实际怎么样，需要时再带一句最后返回或抛出了什么，不超过40字。

- 数值、次数、先后照记录说，不添记录里没有的事。停不下来的，只说会一直怎么样、停不下来，不说做了几轮以后。他说会做、记录里却没有的动作，直接说没有做；记录写明没有变化的，就说没有变。
- 条件里写明谁给回什么，那是试跑时替它摆好的，不是这段代码算出来的，不要当成结果念。返回的文字就是某样东西的代号的，也不念：他说返回`None`，记录返回`'order1'`，就说“返回了一段文字，不是`None`”。
- 说人话，不念变量名和`order1`这类代号，异常名和返回值保留原样。
- 不解释为什么，不说他错了，不评价，也不提该怎么改。

例如他说“失败了会重试三次”，条件是`client.post`每次都抛出`ConnectionError`，记录是调用`client.post`，然后抛出`ConnectionError`。
写成：{"scene": "每次都连不上的时候", "outcome": "只发了一次就把`ConnectionError`抛出来了，没有重试"}"""

HEAR = """候选人说了一句话，面试官把程序真跑了一遍，准备把看到的情形和结果念给他听。对着条件和执行记录核对要念的这段话。

wrong：要念的话里和条件、记录不符的，或者凭空多出来的，照抄那几个字。只是换了说法、省掉不相干的条件和步骤，都不算。他说会做、记录里却没有的动作，说成没有做，是对的。没有就留空。
apart：只听这段话，他能不能听出实际发生的事和他自己说的哪里不一样。听得出填true，要靠猜才听得出就填false。"""


REALLY = """候选人说了一句他这段代码会怎样的话。我们把这个函数单独拿出来试跑，它用到的外部东西都是临时摆的替身，试跑的结果和他说的不一样。当面告诉他之前，请你对着代码把一把关：换成真的库、真的数据，在他说的那种情形下，结果还是执行记录里这样吗？

先找到决定结果的那几行，想清楚真的东西会给回什么，不要照替身来想。
fake：记录里哪几处是替身造成的，真的会是怎样，一句话。例如把替身给回的东西、替身的代号当成了真会出现的结果，或者替身不像真东西，才冒出代码本来不会抛的错。没有就留空。
kind选一个：
yes：真跑起来就是这样。条件里写明拿到的是None、是空的、没有那一项，代码接着就出错的，是代码自己的问题，也算yes。
part：有几处是替身造成的，可是不看那几处，剩下的照样成立，也照样看得出他说错了。
no：说他错，靠的主要是替身造成的那一处。真跑起来不会这样。
unsure：要看别处的代码才知道。"""
THINK = 1000  # 把这一关先想多少token。同一批记录，想500个时拦错、漏拦的都多一倍


class Really(BaseModel):
    fake: str = Field(max_length=400, description="哪几处是替身造成的，真的会是怎样，没有就留空")
    kind: Literal["yes", "part", "no", "unsure"]


class Fair(BaseModel):
    he: str = Field(max_length=200)
    plan: bool = Field(default=False, description="说的是不是打算改成的样子，还没写出来")
    ran: str = Field(max_length=300)
    kind: Literal["same", "edge", "wrong", "unsure"]


class Told(BaseModel):
    scene: str = Field(min_length=2, max_length=120)
    outcome: str = Field(min_length=2, max_length=120)


class Echoed(BaseModel):
    wrong: str = Field(max_length=200)
    apart: bool


WHICH = """候选人在面试里说了一段话，问自己说得对不对。下面是他这个项目里几个能单独跑的函数，编了号。他没点名是哪一个。请你看他问的那件事，是不是其中某个函数自己做的。是的话，稍后会真跑一遍来回答他。

quote：他问对不对的那一句，从他的话里原样抄，不改一个字。只抄说程序会怎样的，例如给什么输入、遇到什么情形，就返回什么、抛什么错、调用什么、先做哪步。他问的是做法好不好、为什么这样设计、经历该怎么讲，就留空。
line：哪一行代码在管这件事，从函数里原样抄一整行。他说得不对，也照抄管这件事的那一行，不用管对错。
n：这一行所在函数的编号。
这几种都填0，line留空：没有哪一行在管他说的事；他说是靠某样东西做到的，例如唯一约束、锁、缓存、重试，而函数里没有这样东西；几个函数都沾边，分不清是哪个。宁可填0，不要硬凑。"""


class Pointed(BaseModel):
    quote: str = Field(max_length=300, description="原样抄出的那一句，没有就留空")
    line: str = Field(max_length=300, description="原样抄出的一行代码，没有就留空")
    n: int = Field(ge=0, le=8, description="函数编号，分不清填0")


async def which(question: str, answer: str, functions: list[str]) -> dict:
    """他没点名时，看他说的是哪个函数。抄出来的两句是不是原文，由调用方核对。他在等回话，只问一次，问不出来就算没认出来。"""
    listed = "\n\n".join(f"【{n}】\n{code}" for n, code in enumerate(functions, 1))
    found = await ask(WHICH, f"{listed}\n\n面试官问：{question}\n\n他说：\n{answer}", Pointed, max_tokens=300, temperature=0, timeout=6)
    return found.model_dump()


def _named(text: str, conditions: list[str], his: str) -> str:
    """条件里的变量名念进了话里，他自己又没说过的。返回值里带着的不算。"""
    said = re.sub(r"`[^`]*[^\w`][^`]*`", "", text)
    names = [m[1] for c in conditions if (m := re.match(r"`([A-Za-z_]\w*)`(?:是|用默认值)", c))]
    return "、".join(n for n in dict.fromkeys(names) if n not in his and re.search(rf"(?<![A-Za-z0-9_]){n}(?![A-Za-z0-9_])", said))


def _thrown(observed: str) -> str:
    """最后抛出来的是哪种错。"""
    last = re.search(r"抛出`([A-Za-z_]\w*)[^`]*`[^，。]*$", observed)
    return last[1] if last else ""


def _looks(code: str, conditions: list[str], observed: str) -> tuple[float, ...]:
    """说他错之前，请几位对着代码再看一遍，各用多高的温度。

    最后抛出来的就是情形里安排好的那个错，只是代码没接住，不会是替身造成的，不用再看。
    代码里没写明要抛、情形里也没安排的，多半是取不到、用错类型冒出来的，替身不像真东西时最容易这样，请两位。"""
    if not code:
        return ()
    if name := _thrown(observed):
        if any(name in c for c in conditions):
            return ()
        if not re.search(rf"raise\s+(?:\w+\.)*{name}\b", code) and not (name == "AssertionError" and re.search(r"\bassert\b", code)):
            return (0, 0.5)
    return (0,)


def _placed(conditions: list[str], observed: str) -> list[str]:
    """结果是一个列表或字典时，里面有哪几样是试跑时替别处摆的返回值。"""
    last = re.search(r"返回`([\[{(].*)`$", observed)
    given = [m[1] for c in conditions if (m := re.match(r"`[^`]+`(?:第\d+次)?(?:查不到，)?返回`([^`]+)`$", c))] if last else []
    return [v for v in dict.fromkeys(given) if re.search(rf"(?<![A-Za-z0-9_'\"]){re.escape(v)}(?![A-Za-z0-9_'\"])", last[1])]


def _bogus(real: Really, observed: str) -> bool:
    """说他错，靠的是不是替身造成的那一处。最后抛出来的错就是替身造成的，也算。"""
    return real.kind == "no" or real.kind == "part" and bool(name := _thrown(observed)) and name in real.fake


async def tell(claim: str, head: str, conditions: list[str], observed: str, quote: str = "", question: str = "", code: str = "") -> dict:
    """返回{"scene", "outcome", "fair"}。fair是same、plan或unsure时前两项留空，调用方不拿它去说人。

    带着code时，先请看得到代码的人想一遍真跑起来会不会这样。结果靠的是替身造成的那一处，就算看不准；只有几处是，写的时候避开。
    措辞写完换一次独立的调用核对，走了样或听不出差别就带着原因重写一次，还不行就都留空。念了变量名的也重写一次，重写不成就用原来那稿。"""
    listed = "\n".join(f"{n}. {text}" for n, text in enumerate(conditions, 1)) or "没有特别的条件"
    facts, why = f"函数：\n{head}\n\n候选人说：{claim}\n\n条件：\n{listed}\n\n执行记录：{observed}", ""
    asked = (f"面试官当时问：{question}\n\n" if question else "") + facts + (f"\n\n他的原话：{quote}" if quote else "")
    # 有一位说是替身造成的就不说
    checking = asyncio.gather(*(ask(REALLY, f"代码：\n{code}\n\n{facts}", Really, model=stronger_model("STUDIO_REVIEW_MODEL"), max_tokens=400, temperature=heat,
                                    think=THINK, timeout=40) for heat in _looks(code, conditions, observed)))
    try:
        seen = await ask(FAIR, asked, Fair, max_tokens=400, temperature=0, timeout=14)
        fair = "plan" if seen.plan else seen.kind  # 他说的是还没写出来的代码，跑现在这份说明不了什么
        if fair not in {"wrong", "edge"}:
            return {"scene": "", "outcome": "", "fair": fair}
        real = await checking
        if any(_bogus(r, observed) for r in real):
            return {"scene": "", "outcome": "", "fair": "unsure"}
        fake = [r.fake.strip() for r in real if r.kind == "part" and r.fake.strip()]
        if placed := _placed(conditions, observed):
            fake.append(f"结果里的{'、'.join(f'`{v[:60]}`' for v in placed[:4])}是试跑时替别处摆的返回值，真的会给回什么不知道，只说它们照样在结果里")
        if fake:
            facts += "\n\n这几处是试跑时的替身造成的，真的不会这样。要念的话里不要出现它们，也不要说真的会是怎样：" + "；".join(fake)
    finally:
        checking.cancel()
    spare = {"scene": "", "outcome": ""}
    for heat in (0.2, 0.6):
        said = await ask(TELL, facts + (f"\n\n上一稿不能用：{why}。重写。" if why else ""), Told, max_tokens=300, temperature=heat, timeout=12)
        heard = await ask(HEAR, f"{facts}\n\n要念的话：{said.scene}，{said.outcome}", Echoed, max_tokens=200, temperature=0, timeout=12)
        if heard.apart and not heard.wrong.strip():
            if not (names := _named(f"{said.scene}，{said.outcome}", conditions, claim + quote + question)):
                return {**said.model_dump(), "fair": fair}
            spare, why = spare if spare["scene"] else said.model_dump(), f"念了代码里的名字{names}，他听不懂，换成人话或者不提"
            continue
        why = f"和记录对不上的地方是“{heard.wrong}”" if heard.wrong.strip() else "听不出哪里和他说的不一样"
    return {**spare, "fair": fair}


_SCOPE = re.compile(r"只要[^。！？；]+就|只有[^。！？；]+才|(?:无论|不论|不管)[^。！？；]+都")


async def listen(question: str, answer: str, code: str, changed: str = "") -> dict:
    shown = f"现在的代码：\n{code}" + (f"\n\n题目里改动之后的样子：\n{changed}" if changed else "")
    found = await ask(RULES, f"{shown}\n\n面试官问：{question}\n\n他的回答：\n{answer}", Heard, max_tokens=320, temperature=0, timeout=15)
    if found.plan:
        return {"quote": "", "claim": "", "changed": False}
    result = found.model_dump(exclude={"plan"})
    quote = found.quote.strip(" 。")
    # 整句已有明确的充分、必要或全称条件时，沿用原话。片段仍需要从问题里补全主语和条件。
    if found.claim.strip() and len(quote) <= 160 and quote == answer.strip(" 。") and _SCOPE.search(quote):
        result["claim"] = quote
    return result
