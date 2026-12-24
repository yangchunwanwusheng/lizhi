"""旁听的人：从一答里挑出一句跑一遍就知道对不对的话，交给检查员。跑出来不一样，再把看到的说成他听得懂的话。

只挑不判。原话是不是真在回答里，由调用方核对。对错由执行记录定，这里只管怎么说，说走了样就不用。
"""

from pydantic import BaseModel, Field

from agents.ask import ask

RULES = """你在旁听一场技术面试。屏幕上有一个函数，候选人刚回答完一个问题。从他的回答里挑出一句说这个函数自己会怎样的话，稍后会真的把程序跑一遍来核对。

挑这样的：给什么输入、遇到什么情形，函数就返回什么、抛什么错、调用谁几次、先做哪步后做哪步、改动了哪个数据。
这些不要挑：为什么这样设计，好坏和快慢，他当时做了什么，线上、前端、别的服务或别的函数会怎样，建议怎么改，明说不知道或拿不准的，反问，照着题目重复一遍题目已经说明的事。
有好几句时，挑说得最具体的一句。他中途改了口，以最后的说法为准。没有合适的就全部留空，不要硬挑。

quote：从回答里原样抄出那一句或半句，不改一个字。
claim：面试官稍后会当面念给他听的一句，要像他自己说的话。照用他的词和口气，去掉口头语和重复，只把省掉的情形补在前面，补的内容只能来自题目和他自己的话。不写函数名、变量名，不换成书面语，说错了也不要替他改对，不超过30字。例如题目问“余额不够会怎么样”，他说“那就，嗯，抛一个异常出去”，写成“余额不够的话会抛一个异常出去”。
changed：他说的是题目里改动之后的表现就填true，说的是现在这份代码就填false。"""


class Heard(BaseModel):
    quote: str = Field(max_length=300, description="原样抄出的那一句或半句，没有就留空")
    claim: str = Field(max_length=160, description="补全情形和主语的一句，没有就留空")
    changed: bool = Field(description="说的是不是改动之后的表现")


TELL = """面试官把候选人刚说的一句话真的跑了一遍，结果和他说的不一样。替面试官写要当面念给他听的两小段。他看不到执行记录，听完要能明白哪里对不上。

scene：在什么情形下。只说和他那句话有关的条件，写成“……的时候”，不超过40字。
outcome：实际怎么样。他那句话说的是哪件事，就先正面说这件事实际怎么样，需要时再带一句最后返回或抛出了什么，不超过40字。

- 数值、次数、先后照记录说，不添记录里没有的事。他说会做、记录里却没有的动作，直接说没有做；记录写明没有变化的，就说没有变。
- 说人话，不念变量名和`order1`这类代号，异常名和返回值保留原样。
- 不解释为什么，不说他错了，不评价，也不提该怎么改。

例如他说“失败了会重试三次”，条件是`client.post`每次都抛出`ConnectionError`，记录是调用`client.post`，然后抛出`ConnectionError`。
写成：{"scene": "每次都连不上的时候", "outcome": "只发了一次就把`ConnectionError`抛出来了，没有重试"}"""

HEAR = """候选人说了一句话，面试官把程序真跑了一遍，准备把看到的情形和结果念给他听。对着条件和执行记录核对要念的这段话。

wrong：要念的话里和条件、记录不符的，或者凭空多出来的，照抄那几个字。只是换了说法、省掉不相干的条件和步骤，都不算。没有就留空。
apart：只听这段话，他能不能听出实际发生的事和他自己说的哪里不一样。听得出填true，要靠猜才听得出就填false。"""


class Told(BaseModel):
    scene: str = Field(min_length=2, max_length=120)
    outcome: str = Field(min_length=2, max_length=120)


class Echoed(BaseModel):
    wrong: str = Field(max_length=200)
    apart: bool


async def tell(claim: str, head: str, conditions: list[str], observed: str) -> dict:
    """返回{"scene", "outcome"}。写完换一次独立的调用核对，走了样或听不出差别就带着原因重写一次，还不行就都留空。"""
    listed = "\n".join(f"{n}. {text}" for n, text in enumerate(conditions, 1)) or "没有特别的条件"
    facts, why = f"函数：\n{head}\n\n候选人说：{claim}\n\n条件：\n{listed}\n\n执行记录：{observed}", ""
    for heat in (0.2, 0.6):
        said = await ask(TELL, facts + (f"\n\n上一稿不能用：{why}。重写。" if why else ""), Told, max_tokens=300, temperature=heat, timeout=12)
        heard = await ask(HEAR, f"{facts}\n\n要念的话：{said.scene}，{said.outcome}", Echoed, max_tokens=200, temperature=0, timeout=12)
        if heard.apart and not heard.wrong.strip():
            return said.model_dump()
        why = f"和记录对不上的地方是“{heard.wrong}”" if heard.wrong.strip() else "听不出哪里和他说的不一样"
    return {"scene": "", "outcome": ""}


async def listen(question: str, answer: str, code: str, changed: str = "") -> dict:
    shown = f"现在的代码：\n{code}" + (f"\n\n题目里改动之后的样子：\n{changed}" if changed else "")
    found = await ask(RULES, f"{shown}\n\n面试官问：{question}\n\n他的回答：\n{answer}", Heard, max_tokens=320, temperature=0, timeout=15)
    return found.model_dump()
