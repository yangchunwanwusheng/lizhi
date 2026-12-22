"""自动出卷。

每道题是一句关于某个函数的话，真假由真实执行决定：真话是原代码在一类情形里的共同表现，假话是某种
误解的人会说、而执行能推翻的话。模型只负责把它改成口语，另一次独立请求核对意思有没有变，变了就不用。
所以出题不需要人工标注，换一份代码就能再出一套。
"""

import asyncio
import hashlib

from mindiff import build_bench, pick, propose
from pydantic import BaseModel, ConfigDict, Field

from agents.ask import Unusable, ask
from agents.duel import tight

STYLES = ("像在面试里回答追问那样说", "像跟同学解释自己写的代码那样说", "说得简短一点，像随口一提")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Saying(Strict):
    said: str = Field(description="改写后的一句话，60字以内")


class Same(Strict):
    first: str = Field(description="第一句在什么情形下、说了什么结果，20字以内")
    second: str = Field(description="第二句在什么情形下、说了什么结果，20字以内")
    same: bool


async def reword(code: str, text: str, style: str, *, model: str = "", judge: str = "") -> str:
    """改成口语。意思变了、或者还留着代码里的名字，都返回空。"""
    made = await ask(
        f"把一句关于代码的说法改成口语，{style}。用它们代表的事情来说，不要出现函数名、变量名和代码，也不要出现英文异常名，例如把TimeoutError说成超时。"
        "什么情形、什么结果、次数和先后都要保留，不能增加、减少、放宽或收紧，也不要判断它对不对。",
        f"代码：\n{code}\n\n原句：{text}", Saying, model=model, temperature=0.8, max_tokens=200)
    said = tight(made.said)
    if not 6 <= len(said) <= 70 or any(mark in said for mark in ("_", "()", "原句", "代码", "其实", "因为")):
        return ""  # 带着代码名字的不算口语，带着解释的多半在替这句话下判断
    seen = await ask(
        "两句话都在描述同一段代码的行为。判断它们说的是不是同一件事：情形的范围一样，结果也一样。一句多了条件、少了条件、换了结果或者说得更宽更窄，都不算同一件事。"
        "只比较两句话的意思，不要判断它们符不符合代码。",
        f"代码：\n{code}\n\n第一句：{text}\n第二句：{said}", Same, model=judge or model, temperature=0, max_tokens=240)
    return said if seen.same else ""


async def make(functions: list[dict], *, per: int = 8, seed: str = "1", model: str = "", judge: str = "", width: int = 8) -> list[dict]:
    """functions是[{name, source, entry}]。每个函数出per道，真假大致对半。"""
    gate, out = asyncio.Semaphore(width), []

    async def one(fn, bench, row, n):
        async with gate:
            for turn in range(2):
                try:
                    said = await reword(bench.function_text, row["text"], STYLES[(n + turn) % len(STYLES)], model=model, judge=judge)
                except Unusable:
                    said = ""
                if said:
                    key = hashlib.sha256(f"{fn['name']}|{row['when']}|{row['expect']}|{said}".encode()).hexdigest()[:12]
                    return {"id": key, "fn": fn["name"], "claim": said, "text": row["text"], "truth": row["truth"], "when": row["when"], "expect": row["expect"],
                            "family": row["family"]}
        return None

    jobs = []
    for fn in functions:
        bench = await build_bench(fn["source"], fn["entry"])
        for n, row in enumerate(pick(propose(bench), per, seed + fn["name"])):
            jobs.append(one(fn, bench, row, n))
    for item in await asyncio.gather(*jobs):
        if item:
            out.append(item)
    return out
