"""面试官开口之前，核一遍这句话默认成立的事：他做过、他说过、当时发生过的，得在他的原话或材料里找得到。

只产出“认定了什么、凭哪一句、找不到时怎么改口”。原文在不在、能不能用，由调用方核对。
"""

import re

from pydantic import BaseModel, Field

from agents.ask import ask

RULES = """面试官马上要对候选人说一段话。其中几句可能把候选人没做过、没说过的事当成了已经发生的事。你逐句核对，只认原文。

premise：不管他怎么回答，这一句已经默认发生过的那件事，写成“他……”，不超过25字。
- 正在问的部分不算：怎么做的、选了哪样、为什么、是多少、最先做什么，都是在问他。例：“当时定告警线，看的是均值还是峰值？”默认的只是“他定过告警线”。
- 问“怎么验证的”“靠什么保证的”“怎么说服的”，默认的是他验证过、保证住了、说服了。
- 问“有没有因为甲出过乙”，默认的是他用过甲。例：“有没有因为缓存过期答错过？”默认的是“他用了缓存”。
- 一句里默认了几件事的，写原文里最难找到的那一件。
- 留空的几种：设想的情形（“如果……”“你会怎么……”，或者整段话接着前面的假设往下说）；整句只是问他有没有、是不是、想没想过；讲一般道理、教他怎么做；请他自己挑一件讲。
quote：能证明这件事的原文，从【材料】或【他说过的话】里照抄连着的一小段，6到25字，一个字不改。
- 他说做过，没说细节，就算数。换了说法、说的是同一件事，也算数。例：默认“他定过告警线”，他说过“超过八成我就让它发短信”，抄这一段。
- 标着“假设”的题，他说的是打算，不算数。“我会先……”“可以……”“应该……”“能不能……”也一样。
- 他说没做过、没注意、没细想，不算数。
- 只碰巧有同一个词，不算数。例：“用过缓存”证明不了“核对过缓存里的旧数据”。
- 只有面试官提过、他没认，不算数。
- 句子说的是“你刚才说的、担心的、打算的”，抄他说这话的那一段就行。
确实找不到才留空，不要凑。
ask：只在premise有、quote空的时候写，别的时候留空。把这一句换成不默认那件事的说法，问的还是同一处，口语，不超过40字。例：“你当时怎么确认旧数据清干净了？”换成“如果要确认旧数据清干净了，你会怎么查？”，或者“旧数据有没有清过？清过的话，怎么确认清干净的？”。

JSON写成一行，不换行，不缩进。"""


class Fact(BaseModel):
    n: int = Field(ge=1, le=4)
    premise: str = Field(max_length=120)
    quote: str = Field(max_length=120)
    ask: str = Field(max_length=120)


class Grounds(BaseModel):
    items: list[Fact] = Field(max_length=4)


# “有没有因为缓存过期答错过”：问的是答错没有，“因为”后面那半句已经当成有了。
_BECAUSE = re.compile(r"有没有[^。？?]*?(?:因为|由于)([^。？?，,]{3,30})")


def _numbered(n: int, line: str) -> str:
    cause = _BECAUSE.search(line)
    return f"{n}. {line}" + (f"（要核的是“{cause[1]}”里提到的那样东西，他用过没有）" if cause else "")


async def check(material: str, talk: str, speech: str, lines: list[str]) -> dict:
    listed = "\n".join(_numbered(n, line) for n, line in enumerate(lines, 1))
    found = await ask(RULES, f"【材料】\n{material or '没有'}\n\n【他说过的话】\n{talk}\n\n【面试官准备说的整段话】\n{speech}\n\n【要核对的句子】\n{listed}",
                      Grounds, max_tokens=320, temperature=0, timeout=4)
    return found.model_dump()
