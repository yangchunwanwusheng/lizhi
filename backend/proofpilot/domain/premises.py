"""面试官开口之前，把“他做过、他说过、当时发生过”的话核一遍。

只有句子里带着这类说法才核。模型指出认定了什么、凭哪句原话；原话在不在、是不是只在说打算，由这里核对。
找不到出处的那一句，换成不默认那件事的问法。
"""

import logging
import re

import httpx

from proofpilot.core.config import get_settings
from proofpilot.domain import guide, turn_rules

# 带着这些说法的句子，多半默认了一件已经发生的事。宁可多核一句。
_AS_HAPPENED = re.compile(
    r"当时|那时候?(?!你会)|那次|之前(?!先)|以前|上次|后来|最终|曾经?|扛住|跑通|上线(?:以?后|了)|(?:你|同学|队友|同事|系统|项目)[^，。？?]{0,8}已经|既然你"
    r"|你(?:们)?(?:刚才?)?(?:说|提到|提过|讲过|担心|写|做|用|选|定|设|配|跑|测|试|标|加|改|删|拆|存|整理|清洗|处理|负责|发现|遇到|看到|汇报|拿到|验证|对比|统计|排查|优化|解决)[^，。？?]{0,14}(?:过|了|的(?=[？?，,。]))"
    r"|(?:你|后端|前端|代码|脚本|系统|项目)[^，。？?]{0,10}是(?:怎么|如何|靠什么|用什么|凭什么|依据什么|根据什么|从哪)[^。？?]{1,40}的?(?=[？?])"
    r"|(?:看到|拿到|发现|查到)(?:这|那|了)|(?:日志|记录|数据库|后台|页面|监控|报表)里?[^，。？?]{0,6}(?:能|可以)看到|(?:解决|稳住|做完)了|有没有[^。？?]*(?:因为|由于)|你(?:们|自己)?(?:写|做|搭|设计|用|选|定|整理)的|你的(?:项目|代码|脚本|系统|方案|做法)")
# 说的是他说过、想过什么，他的打算也能作数。
_SPOKE_OF = re.compile(r"你(?:刚才?|前面|之前)?(?:也)?(?:说|提到|提过|讲到|担心|觉得|打算|想)")
_DID = re.compile(r"当时|后来|那次|(?:是|你)(?:怎么|如何|靠什么)[^？?]*的[？?]|(?:做|写|用|试|跑|测|改|遇到)过")
# “你当时有没有想过……”只是在问，前面没有半句替他认定什么。
_ONLY_ASKS = re.compile(r"^(?:那|当时|之前|上次|后来|你们?|在|的?项目[里中]?|这个|这块|这里|回到[^，]{2,12}，|除了[^，]{1,16}，?|还|也)*[，,]?(?:有没有|有想过|想没想过|考虑过|有[^，。？?]{1,24}没有)(?![^？?]*(?:因为|由于|那次))[^，。？?]*[？?]$"
                        r"|^(?!.*(?:既然|因为|由于|那次|除了[^，]{9,}，))(?:[^？?]*，)?[^，。？?]*(?:过|做|有|在|是)[^，。？?]*吗[？?]$")
# “拿到这些题，你第一步先查什么？”问的是他会怎么做，前半句是情形。
_SCENE = re.compile(r"^(?:这时候?|那)?(?:看到|拿到|查到|发现|碰到|遇到)[^，。？?]{2,30}[，,]\s*(?!.*(?:当时|那时|之前|后来|你说|你做过))(?:你(?!是)|接着(?=你会|该|要|怎么|如何|先)|下一步)[^。？?]{2,40}[？?]$")
# “如果下游返回成功、本地没更新，怎么发现？”整句是设想。后半句又说“你当时”的要核。
_SUPPOSING = re.compile(r"^(?:[^，。？?]{0,14}，)?(?:那|这时)?(?:如果|假如|假设|要是|万一|换成你)(?!.*(?:当时|那时|那次|是(?:怎么|如何|靠什么)[^，。？?]*的[？?]))")
# 交接时应的那一声，另有一道核对。
_NODDED = re.compile(r"(?:我)?(?:清楚了|记下了|听明白了|明白了|有数了|知道了)[。！]?$|先聊到这(?:儿|里)[。！]?$|^我是[^，。]{2,10}，|^接下来|^刚才那题|^就刚才|^好，你继续|时间到了")
# 题目是假设的，他说“我会先……”“我先去……”，讲的都是打算。
_INTENDS = re.compile(r"我(?:肯定|应该|可能|大概|一般|就|也)?(?:会|得|要|想|打算|先|再)|可以|应该|建议|考虑|能不能|是不是(?:得|要|该)")
_DONE = re.compile(r"当时|之前|那时|后来|我们(?:那个)?(?:项目|当时)|(?:做|写|用|加|改|试|跑|测|调|换|设|选|查|看|遇到|发现|处理|上线)(?:过|了)")
# “你建了副本以后，有没有……”的前半句本身就在认定他做过。
_PRIOR = re.compile(r"^你们?(把[^，。？?]{3,22}|[^，。？?]{1,6}了[^，。？?]{2,16}?)(?:以后|之后|后)[，,]"
                    r"|^(?:在[^，,。？?]{2,16}[，,])?(?:你们?)?([^，。？?]{2,10}过的[^，。？?]{2,8}?)都")
_ASKS_AFTER = re.compile(r"^你(?:刚才)?(?:说过?|提到过?)([^，,。？?]{4,40})[，,]\s*(?:那|你|还)*(?:有没有|有没|是否)(?!.*(?:因为|由于|那次|当时|既然|后来))[^，,。？?]+[？?]$")
_PAST = re.compile(r"当时|之前|那次|后来|已经|既然|是(?:怎么|如何)[^？?]+的[？?]")


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[。！？!?])", text or "") if s.strip()]


def doubtful(text) -> list[str]:
    """这段话里要核的几句。"""
    return [s for s in sentences(text) if _AS_HAPPENED.search(s) and not _NODDED.search(s) and not _ONLY_ASKS.search(s) and not _SCENE.search(s) and not _SUPPOSING.search(s)
            and (re.search(r"[？?]", s) or re.search(r"你|(?:能|可以)看到", s))][:3]


def proves(quote, said, material, line="") -> bool:
    """这句原文真在，而且不是一句打算。said是(题目, 回答)。line只说他提过、担心过什么的，打算也能作数。"""
    def supports(text):
        return all(turn_rules.quoted(p, [text]) and not re.search(r"(?:没(?:有)?|未曾?|从没|并不)\s*" + re.escape(p), text)
                   for p in pieces)

    pieces = [p for p in (x.strip(" “”\"'「」，。") for x in re.split(r"…+|\.{3,}", quote)) if len(turn_rules.flat(p)) >= 4]
    if not pieces:
        return False
    if supports(material):
        return True
    only_spoke = bool(_SPOKE_OF.search(line)) and not _DID.search(line)
    for question, answer in reversed(said):
        if supports(answer):
            return only_spoke or not any(_only_meant(p, answer, question) for p in pieces)
    return False


def _only_meant(quote, answer, question) -> bool:
    if re.search(r"记得|最后(?:看|是|就)", quote):
        return False
    if turn_rules.rests_on_an_idea(quote, answer, question):
        return True
    around = next((s for s in re.split(r"(?<=[。！？!?\n])", answer) if turn_rules.quoted(quote, [s])), quote)
    # 面试官先把做法说给他听，他跟着念一遍，也不是他做过。
    return not _DONE.search(around) and (turn_rules.supposed(question) and bool(_INTENDS.search(around)) or turn_rules.quoted(quote, [question or ""]))


def transcript(said, room=5200) -> str:
    """最近说的在后面，太长就从最早的删起。"""
    rows, size = [], 0
    for question, answer in reversed(said):
        row = f"问{'（假设）' if turn_rules.supposed(question) else ''}：{guide.core(question)[-160:]}\n答：{answer[:900]}"
        if rows and size + len(row) > room:
            break
        rows.append(row)
        size += len(row)
    return "\n".join(reversed(rows))


# 改过的说法要么先问有没有，要么请他设想。还带着“你当时是怎么”的，等于没改。
_WHETHER = re.compile(r"有没有|没有|[过了有做是][^，。？?]{0,24}吗")
_STILL_SURE = re.compile(r"既然|因为|由于|当时(?:是)?(?:怎么|如何|靠什么|用什么)|是(?:怎么|如何|靠什么|用什么|为了)[^？?]*[？?]")


def rephrased(line, ask, premise, known="", asked=()) -> str:
    """不默认那件事的问法。模型给的那句不合用，就把它认定的事拿出来先问有没有。"""
    ask = (ask or "").strip()
    flat, before = turn_rules.flat(ask), turn_rules.flat(line)
    whether = _WHETHER.search(ask)
    if (re.search(r"[？?]$", ask) and 6 <= guide.size(ask) <= 70 and flat not in before and before not in flat
            and (whether or turn_rules.supposed(ask)) and not _STILL_SURE.search(ask[whether.end():] if whether and turn_rules.supposed(ask[whether.end():]) else ask)
            and not turn_rules.unfounded(ask, known) and not turn_rules.same_core(ask, asked)):
        return ask
    thing = re.sub(r"^他(?!们)|(?<!其)他(?![们人])", "你", premise.strip("。，,？? "))
    forms = []
    if 4 <= guide.size(thing) <= 40:
        if thing.startswith("你") and not thing.startswith(("你的", "你们")):
            action = re.sub(r"^(?:当时|之前|已经|曾经)+", "", thing[1:])
            if guarantee := re.fullmatch(r"(?:保证|确保)[过了]?(.{2,})", action):
                forms.append(("你会怎么确认", f"你会怎么确认{guarantee[1]}？"))
            else:
                past = action if "过" in action else action.replace("了", "过", 1)
                now = re.sub(r"(?<!通)过(?!程|滤)|了(?!解)", "", action, count=1)
                forms.extend([("你有没有", f"你有没有{past}？"), ("要是让你来", f"要是让你来{now}，你会从哪儿入手？"),
                              ("你会考虑", f"你会考虑{now}吗？")])
        else:
            forms.append((thing[:2], f"{thing}吗？"))
    forms.extend([("这件事", "这件事，你有亲手做过吗？"), ("碰到这种情况", "碰到这种情况，你打算怎么处理？")])
    return next((q for start, q in forms if not any(start in prev for prev in asked) and not turn_rules.same_core(q, asked)),
                guide.CONTINUE[0])


async def check(material, said, speech, lines) -> list[dict] | None:
    """逐句问一次：默认了什么、凭哪句原话。没问成返回None。"""
    from proofpilot.domain import studio_workflow

    settings = get_settings()
    if not settings.jiuwen_configured:
        return None
    try:
        async with httpx.AsyncClient(timeout=2.8, trust_env=False, verify=studio_workflow.certificates()) as client:
            response = await client.post(settings.jiuwen_url + "/premise-check", headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
                                         json={"material": material[:3600], "talk": transcript(said), "speech": speech[:900], "lines": [line[:300] for line in lines]})
            response.raise_for_status()
            return [{"line": lines[i["n"] - 1], "premise": i["premise"].strip(), "quote": i["quote"], "ask": i["ask"]}
                    for i in response.json()["items"] if 1 <= i["n"] <= len(lines)]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logging.getLogger(__name__).warning("前提没有核成 (%s)", type(exc).__name__)
        return None


async def settle(out, said, material, asked=()) -> None:
    """核这一轮要说的话，直接改在out上。拦下的原句和它认定的事记进held_back，复盘和排查时看得到。"""
    parts = list(dict.fromkeys(s for key in ("lead_in", "followup_question") for s in sentences(out.get(key))))
    speech = "".join(parts)
    lines = [s for s in doubtful(speech) if not ((lead := _ASKS_AFTER.match(s)) and proves(lead[1], said, material, s))]
    if not lines and not any(_PRIOR.search(s) for s in parts):
        return
    found = await check(material, said, speech, lines) if lines else None
    checks = {item["line"]: item for item in found or []}
    known = "\n".join([material, *(answer for _, answer in said)])
    sources = turn_rules.flat(known)
    old = list(asked)
    for line in parts:
        item = checks.get(line) or {}
        premise = item.get("premise", "")
        if premise:
            if _WISHES.match(premise) or proves(item["quote"], said, material, line):
                continue
        elif match := _PRIOR.search(line):
            fact = match[1] or match[2]
            if proves(fact, said, material, line):
                continue
        elif line in lines and _PAST.search(line):
            # “入库之前会先去核对一遍单号”说的是先后顺序。引言对不上原话，只留后面独立的假设。
            lead, _, question = line.replace(",", "，").partition("，")
            if (said_so := _SPOKE_OF.match(lead)) and "之前" in lead and turn_rules.scenario(question):
                step = re.sub(r"之前会?先去?", "前先", lead[said_so.end():]).replace("一遍", "")
                if proves(step, said, "", lead):
                    continue
                _swap(out, line, question)
                out["decision"].setdefault("held_back", []).append({"line": lead, "reason": "unproven_premise", "premise": ""})
                continue
            # 核对没返回，连三个字都对不上本人原话或材料，也不能凭空追问一段经历。
            words = turn_rules.flat(line)
            if len(words) < 10 or any(words[i:i + 3] in sources for i in range(len(words) - 2)):
                continue
        else:
            continue
        if _ASKS_HIM.search(line):
            better = rephrased(line, item.get("ask", ""), premise, known, old)
            old.append(better)
        else:
            better = ""  # 不是在问他，只是顺口替他认下了一件事，去掉就行
        _swap(out, line, better)
        out["decision"].setdefault("held_back", []).append({"line": line[:160], "reason": "unproven_premise", "premise": premise[:80]})


_WISHES = re.compile(r"他(?:现在|还|也|很)?(?:想|要|打算|希望|愿意|喜欢|在意|看重)")
_ASKS_HIM = re.compile(r"[？?]|多少|怎么|如何|什么|有没有|哪")


def _swap(out, line, better) -> None:
    decision = out["decision"]
    for holder, keys in ((out, ("followup_question", "next_step", "lead_in", "challenge_goal")), (decision, ("reply",))):
        for key in keys:
            if line in (holder.get(key) or ""):
                rest = holder[key].replace(line, better)
                # 去掉以后什么都不剩，就请他自己讲。
                holder[key] = rest if rest.strip() or key in {"reply", "lead_in"} else "这块你当时做过吗？做过的话，从头讲讲。"
