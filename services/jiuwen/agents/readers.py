"""只动脑不动手的几位：拆句的、读代码的审读员、挑刺员，和看不到代码的复核员。每位都是一次结构化提问，各看各的。"""

import ast
import asyncio
import contextlib
import json
import re

from mindiff import witness
from mindiff.claims import Bench
from pydantic import BaseModel, ConfigDict, Field

from agents.ask import Unusable, ask

THINK = 1000  # 想清楚再答时给多少token
SCOPE = ("先独立列清原话明说的限制，再看程序。不能把实现需要的附加条件当成说话人已经说了。"
         "“只要A就B”涵盖所有满足A的正常输入。特别检查先后次序、是否相邻、时间间隔和中间状态。"
         "原话明确限定了这些条件时须遵守，未限定时不能为了让结论成立而补上。")
LISTEN = SCOPE + """怎么听一句话：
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
_GAP = re.compile(r"(?<=[一-龥]) +(?=[\w`])|(?<=[\w`]) +(?=[一-龥])")


def tight(text: str) -> str:
    """模型喜欢在中文和字母之间加空格，给人看之前去掉。"""
    return _GAP.sub("", str(text or "").strip())


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def siblings(bench: Bench) -> list[str]:
    """同一个对象还有哪些公开的方法。"""
    owner, _, name = bench.entry.rpartition(".")
    return [n.name for c in ast.parse(bench.text).body if isinstance(c, ast.ClassDef) and c.name == owner for n in c.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_") and n.name != name] if owner else []


def concurrent(bench: Bench) -> bool:
    return any(isinstance(n, ast.AsyncFunctionDef) for n in ast.walk(ast.parse(bench.text)))


def lasting(bench: Bench) -> bool:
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
    if lasting(bench):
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
    if concurrent(bench):
        out["at_once"] = {"type": "integer", "description": "最后同时来几个一样的调用"}
    return {"type": "object", "properties": out}


def quoted(claim: str, whole: str = "") -> str:
    """拆出来的一句可能省了上文，整段原话也一起给。"""
    return f"原话：{claim}" if not whole or whole.strip() == claim.strip() else f"TA的整段话：{whole}\n现在只核对其中这一句，原话：{claim}"


def code(bench: Bench) -> str:
    """给人读的代码：函数本身，连同它用到的常量、辅助函数和所在的类。少了这些，上限是多少、别的方法怎么改同一份状态就看不见。"""
    if len(bench.text) > 9000:
        return f"代码：\n{bench.function_text}"
    owner, _, name = bench.entry.rpartition(".")
    others = sum(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for n in ast.parse(bench.text).body) > 1
    return f"代码：\n{bench.text.strip()}" + (f"\n\nTA介绍的是{name}。" if others and not owner else "")


def listing(bench: Bench) -> str:
    """给安排试跑的人看的代码。"""
    owner, _, name = bench.entry.rpartition(".")
    return code(bench) + (f"\n\n试跑时，没有另外写call的，调用的是{name}。" if owner else "")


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
    said = STUDY.format(more=more), f"{code(bench)}\n\n{quote}{listed}"
    try:
        found = await ask(*said, Opinion, model=model, temperature=0.3, think=THINK, max_tokens=700, timeout=60)
    except Unusable:  # 先想再答时没有严格结构兜底，偶尔写坏。那就不想，直接按结构答
        found = await ask(*said, Opinion, model=model, temperature=0.3, max_tokens=700)
    return {"verdict": found.verdict, "should": tight(found.should)[:120], "because": tight(found.because)[:240], "cases": [c for c in found.cases if any(c == r["id"] for r in rows)]}


def side(view: dict) -> str:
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
            if len(same := [f for f in found if side(f) == side(found[-1])]) == 2:
                return same[0]
        if not found:
            raise wrong
        return min(found, key=lambda f: ["right", "bad", "unseen"].index(side(f)))  # 三位各说各的时，先当它站得住，让试跑去挑毛病
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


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
FAIR = SCOPE + (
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
        (f"函数：{about}\n" if about else "") + f"{quote}\n\n实际表现：\n{listed}", Review, model=model, temperature=0.1, think=think, strict_repair=True, max_tokens=1500, timeout=60)
    return _labels(found, rows)


def _labels(found: Review, rows) -> list[dict]:
    known = {c["id"] for c in rows}
    return [{"id": x.id, "label": x.label, "because": tight(x.covers if x.label == "silent" else x.saw), "should": tight(x.should)} for x in found.items if x.id in known]


class Pointed(Strict):
    covers: str = Field(description="原话说的情形包不包括这一种，30字以内。先核对原话限定的条件，要比大小、比次数就把两个数写出来")
    inside: bool = Field(description="包括就是true，条件不满足或者原话没说到就是false")
    should: str = Field(description="照原话，这种情形下应当看到什么，30字以内")
    against: list[str] = Field(description="和原话对不上的版本。全都对得上就给空列表")


async def lineup(quote, setting, rows, *, about="", model="", think=0) -> list[dict]:
    """辨认：同一种情形下，真实表现混在改动过的版本里，由没看过代码的人挑出和原话对不上的。"""
    listed = "\n".join(f"{c['id']}：{c['text']}" for c in rows)
    found = await ask(
        "有人对一段程序说了一句话。下面是同一种情形下，这段程序的几个版本各自的表现。先写原话说的情形包不包括这一种，再写照原话应当看到什么，然后挑出和原话对不上的版本。"
        "可能全都对得上，也可能全都对不上。版本之间的差别原话没有提到时，不算对不上。\n" + HOW + FAIR,
        (f"函数：{about}\n" if about else "") + f"{quote}\n\n情形：{setting}\n\n各个版本的表现：\n{listed}", Pointed, model=model, temperature=0.1, think=think, max_tokens=500, timeout=60 if think else 30)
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
