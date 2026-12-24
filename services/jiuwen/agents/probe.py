"""面试里两种特殊提问的判断：错位清单的旧地方、面试官故意说错的那一句。

模型只给判断和一句原话。原话是不是真在回答里，由调用方核对。
"""

from typing import Literal

from pydantic import BaseModel, Field

from agents.ask import ask


class Verdict(BaseModel):
    verdict: Literal["right", "wrong", "unclear"]
    quote: str = Field(max_length=300)


class Fuller(BaseModel):
    """问的是“我说得对吗”时，多一种：说的没错，问到的没答全。"""

    verdict: Literal["right", "short", "wrong", "unclear"]
    quote: str = Field(max_length=300)
    because: str = Field(default="", max_length=120)


async def judge(rules: str, facts: str, answer: str, short: bool = False) -> dict:
    said = await ask(rules, f"{facts}\n\n他这次的回答：\n{answer}", Fuller if short else Verdict, max_tokens=300, temperature=0, timeout=10)
    return said.model_dump()
