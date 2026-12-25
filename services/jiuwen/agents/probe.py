"""面试里两种特殊提问的判断：错位清单的旧地方、面试官故意说错的那一句。

模型只给判断和一句原话。原话是不是真在回答里，由调用方核对。
"""

from typing import Literal

from pydantic import BaseModel, Field

from agents.ask import ask
from workflows.contracts import stronger_model


class Verdict(BaseModel):
    verdict: Literal["right", "wrong", "unclear"]
    quote: str = Field(max_length=300)


class Fuller(BaseModel):
    """问的是“我说得对吗”时，多一种：说的没错，问到的没答全。"""

    verdict: Literal["right", "short", "wrong", "unclear"]
    quote: str = Field(max_length=300)
    because: str = Field(default="", max_length=120)


class Weighed(BaseModel):
    """面完以后有工夫细看：先把成立和不成立的情形都写出来，再下判断。"""

    holds: str = Field(max_length=200, description="他说的在什么情形下成立，一句话")
    fails: str = Field(max_length=200, description="在什么情形下不成立，或者和哪条事实相反，一句话。想不出就写没有")
    verdict: Literal["right", "short", "wrong", "unclear"]
    quote: str = Field(max_length=300)
    because: str = Field(default="", max_length=120)


async def judge(rules: str, facts: str, answer: str, short: bool = False, careful: bool = False) -> dict:
    """careful是复盘时用的：换复盘那个模型，先列两面的情形再选。"""
    said = await ask(rules, f"{facts}\n\n他这次的回答：\n{answer}", Weighed if careful else Fuller if short else Verdict,
                     model=stronger_model("STUDIO_REVIEW_MODEL") if careful else "", max_tokens=700 if careful else 300,
                     temperature=0, timeout=25 if careful else 10)
    return said.model_dump(exclude={"holds", "fails"})
