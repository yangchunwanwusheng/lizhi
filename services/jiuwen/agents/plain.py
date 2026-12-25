"""把真实执行得到的题目写成面试官会说的话。

写的人看不到代码，也不知道哪个结果是真的，所以泄不了题。写完换一次独立的调用，只凭句子认回原来的意思。
认不回来就带着原因重写一次，再不行就不用这份措辞，页面照旧显示执行记录。对错始终由执行决定。
"""

import asyncio
import random
import re

from pydantic import BaseModel, Field

from agents.ask import ask

WRITE = """你是技术面试官，正和候选人聊他项目里的一个函数。给你函数的签名和说明、某种情形的条件、几种可能的结果。你看不到代码，也不知道哪种结果是真的。把它们说成人话，让对方不看代码也能听懂。

scene用一两句说清情形：
- 每个条件都说到，数值、次数和先后要准，不添条件里没有的事，也不提问、不暗示会发生什么。
- 说它在业务里是什么，不念变量名。占位名`order1`、`cached`、`text2`只是代号，不要念出来。
- 空字典、空列表、空字符串照实说是空的，不能说成“查不到”，那是`None`。
- “没有响应”说成一直等不到回应，不能说成“超时”：会不会超时、超时以后怎样，正是要他猜的。

options按原顺序，每种结果一句，不超过40字：
- 说程序做了什么决定、最后给出什么，重点是它和另外几种的差别。几种都一样的步骤不提。
- 一种写了、另一种没写的动作，另一种就是没做，该点明时点明。
- 不写成“调用某某”的流水账。异常名和返回值保留原样，如`KeyError`、`None`、`[]`。
- 各句长短和语气接近，看不出哪个对。

例一
条件：1. `cache.get`返回`{}` 2. `db.load_config`返回`config`
结果：1. 调用`cache.get`，然后返回`{}` 2. 调用`cache.get`、调用`db.load_config`、调用`cache.set`，然后返回`config` 3. 调用`cache.get`，再调用`db.load_config`，然后返回`config`
写成：{"scene": "缓存里存着一个空字典，数据库里能查到配置。", "options": ["直接把缓存里的空字典返回，不查库", "当作没缓存，去查库，再写回缓存", "当作没缓存，去查库，但不写回缓存"]}

例二
条件：1. `attempts`是`3` 2. `client.send`每次都抛出`TimeoutError`
结果：1. 调用`client.send`（连续3次），然后抛出`TimeoutError` 2. 调用`client.send`，然后抛出`TimeoutError` 3. 调用`client.send`（连续3次），然后返回`None`
写成：{"scene": "最多允许试3次，但每次发送都超时。", "options": ["试满3次，然后把`TimeoutError`抛出来", "第一次超时就把`TimeoutError`抛出来", "试满3次，然后返回`None`，不报错"]}

例三
条件：1. `self.seen`是`{}` 2. 用同样的参数连续调用两次
结果：1. 第一次返回`True`，`self.seen`变成`{msg}`。第二次返回`False` 2. 第一次返回`True`。第二次返回`True`
写成：{"scene": "之前什么都没处理过，同一条消息连着来了两次。", "options": ["第一次放行并记下来，第二次拒绝", "两次都放行，也没有记下来"]}"""

CHECK = """有人把一道题改写成了口语，你核对有没有走样。先看原来的条件和结果，再看改写后的情形和句子。
wrong写情形里说错了的条件编号：意思说反，或者数值、次数、先后不对。没提到的、换了说法的、省掉代号的都不算错。
added写情形里凭空多出来、会让人误会的事。从函数名、说明和条件看得出来的不算，没有就留空。
picks按顺序给每句话找到它说的是哪个结果，写结果的编号。次数、数值、先后、同时跑还是一次一次来，有一处说反或说错就算对不上。和哪个都对不上，或者同时符合两个，写0。"""

EMPTY = {"`{}`": ("空字典", "{}", "空对象", "空的"), "`[]`": ("空列表", "[]", "空的", "为空", "没有任何"), "`''`": ("空字符串", "空串", "''", "空的", "为空")}


class Wording(BaseModel):
    scene: str = Field(min_length=4, max_length=220)
    options: list[str] = Field(min_length=2, max_length=6)


class Reading(BaseModel):
    wrong: list[int]
    added: str = Field(max_length=200)
    picks: list[int]


def _listed(rows) -> str:
    return "\n".join(f"{n}. {text}" for n, text in enumerate(rows, 1))


def _bare(text: str) -> str:
    """只比说了什么，不比有没有反引号、空格和句末标点。"""
    return re.sub(r"[`\s]|[。.；;]+$", "", text)


def _hollow(scene: str, conditions: list[str]) -> list[int]:
    """空字典这类假值最容易被顺口说成“查不到”，一说就把题眼说没了。"""
    return [n for n, text in enumerate(conditions, 1) for mark, ways in EMPTY.items() if text.endswith(mark) and not any(w in scene for w in ways)]


def _hushed(scene: str, conditions: list[str]) -> list[int]:
    """把“没有响应”说成“超时”，等于先告诉他会超时，也和真的抛出TimeoutError的那一题分不开。"""
    if "超时" not in scene or any(re.search("timeout|超时", text, re.IGNORECASE) for text in conditions):
        return []
    return [n for n, text in enumerate(conditions, 1) if "没有响应" in text]


async def _draft(head: str, facts: str, conditions: list[str], options: list[str], model: str, why: str, heat: float) -> tuple[dict | None, str]:
    """写一稿并核对。返回(可用的措辞, 哪里走样)。"""
    said = await ask(WRITE, f"函数：\n{head}\n\n{facts}" + (f"\n\n上一稿走样了：{why}。重写。" if why else ""), Wording,
                     model=model, max_tokens=700, temperature=heat, timeout=12)
    if len(said.options) != len(options) or len(set(said.options)) != len(options):
        return None, f"options要正好{len(options)}句，而且每句不同"
    if hollow := _hollow(said.scene, conditions):
        return None, "scene要点明这几处拿到的是空的值：" + "、".join(conditions[n - 1] for n in hollow)
    if hushed := _hushed(said.scene, conditions):
        return None, "scene把没有响应说成了超时，要说一直等不到回应：" + "、".join(conditions[n - 1] for n in hushed)
    order = [i for i, text in enumerate(said.options) if _bare(text) != _bare(options[i])]  # 一字没改的不用再问，模型连“返回`1205`”都会配错
    random.Random(said.scene).shuffle(order)
    lines = "\n".join(f"第{n}句：{said.options[i]}" for n, i in enumerate(order, 1)) or "（和原来的结果一字不差，不用配，picks留空）"
    seen = await ask(CHECK, f"{facts}\n\n改写后的情形：{said.scene}\n\n改写后的句子：\n{lines}", Reading, model=model, max_tokens=300, temperature=0.0, timeout=12)
    blurred = [i for n, i in enumerate(order) if n >= len(seen.picks) or seen.picks[n] != i + 1]
    wrong, extra = [n for n in seen.wrong if 1 <= n <= len(conditions)], seen.added.strip()
    if not (blurred or wrong or extra):
        return {"scene": said.scene, "options": said.options}, ""
    return None, "；".join(filter(None, (
        wrong and "情形说错了" + "、".join(conditions[n - 1] for n in wrong), extra and "情形多说了" + extra,
        blurred and "这几句看不出说的是哪个结果：" + "、".join(f"第{i + 1}句“{said.options[i]}”" for i in blurred))))


async def question(head: str, conditions: list[str], options: list[str], *, model: str = "") -> dict | None:
    """返回{"scene", "options"}。同时写两稿，先对上的先用；都没对上就带着原因再写一稿，还不行返回None。"""
    facts = f"条件：\n{_listed(conditions)}\n\n结果：\n{_listed(options)}"
    drafts = [asyncio.create_task(_draft(head, facts, conditions, options, model, "", heat)) for heat in (0.3, 0.7)]
    why, broken = "", None
    try:
        for done in asyncio.as_completed(drafts):
            try:
                said, reason = await done
            except Exception as error:  # noqa: BLE001 一稿没写成不影响另一稿，两稿都没写成才往外抛
                broken = error
                continue
            if said:
                return said
            why = reason
    finally:
        for task in drafts:
            task.cancel()
        await asyncio.gather(*drafts, return_exceptions=True)
    if not why:
        raise broken
    return (await _draft(head, facts, conditions, options, model, why, 0.3))[0]
