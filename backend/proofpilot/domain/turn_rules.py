"""现场发言的文本级裁定：这句话能不能当控制话、追问有没有出处、同一考点问了几轮。

模型只能在这里放行的范围内选。判不准一律算作答。
"""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from typing import NamedTuple

from proofpilot.domain import guide, interview_modules
from proofpilot.domain.candidate_materials import disclaimer
from proofpilot.domain.interview_control import user_change_only

# 控制话之外还剩这么多字，就说明他同时在答题。
_SPARE = 24
_FILLER = re.compile(
    r"^(?:好的?|嗯+|呃+|那个|这个|那|对了|不好意思|抱歉|打断一下|请问(?:一下)?|想问(?:一下|下)?|我想问(?:一下)?|我想确认一下|可以|行|没问题|老师|面试官"
    r"|(?i:please|sorry|ok(?:ay)?|well|thanks|thank you|u[mh]+)\s*)*$"
)
_CUES = {
    "scope": r"(?:哪|指)(?:的)?(?:是)?哪?一?(?:个|份|段|项)(?:具体)?(?:的)?(?:项目|经历|仓库|系统|工程)|是指哪|指哪",
    "repeat": r"再(?:说|念|读|问|讲|放|听)一?(?:遍|次|下)|重复(?:一)?(?:遍|次|下(?!单))|重听|重播|没听(?:清|见)|声音断了"
              r"|(?i:say (?:that|it) again|repeat (?:the|that|your)|(?:didn't|did not|couldn't) (?:quite |really )?(?:hear|catch))",
    "rephrase": r"什么意思|没(?:太)?(?:听)?(?:懂|明白)|换.{0,4}(?:说法|问法|讲法|方式问|解释)|怎么理解|指(?:的是)?什么|什么叫|什么是"
                r"|能.{0,4}解释|想问什么|问的是(?:啥|什么|谁|哪)|指的是谁|(?:您|你)(?:是)?(?:在)?(?:问|指)的?是?[^。]{0,14}(?:还是|吗|么)|具体(?:是指|问什么)|重新表述"
                r"|(?i:what do you mean|(?:don't|didn't) (?:quite |really )?(?:understand|follow|get) (?:the|your|that)|rephrase)",
    "wait": r"让我(?:先)?.{0,3}(?:想|组织|整理|理一下|缓)|我(?:再|先)?想(?:一)?想|稍等|等我|等一下(?!游)|停一下|给我.{0,6}(?:时间|秒|分钟|想)|还没说完"
            r"|(?i:let me think|give me (?:a|one) (?:second|moment|minute)|(?:one|just a) (?:second|moment)|hold on)",
    "role": rf"{guide.NOT_ME}|不由我|不归我(?:做|负责|写)|没参与"
            r"|(?:队友|同事|别人|其他人)[^。！？]{0,10}(?:做|负责|写|实现)|(?:由|是)[^，。]{0,10}(?:做|负责|写)的"
            r"|我(?:只|仅)(?:是)?(?:做|负责|参与|写)|我负责的是|分工",
    "decline": r"不知道|不清楚|不记得|忘了|记不(?:清|得)|没(?:有)?做过|没(?:有)?参与|没接触过|不了解|不太会|答不(?:上|了)|没想过"
               r"|不想(?:说|聊|谈|回答)|不(?:太)?方便(?:说|透露|聊)?|无可奉告|不归我",
    "amend": r"我(?:可)?(?:没|从来没)(?:有)?(?:这么|这样)?说|哪(?:里|儿)(?:有)?说|为什么默认|凭什么(?:说|认为|默认)"
             r"|(?:题|问题|问法|前提|说法|假设)[^，。]{0,6}(?:不对|错|有问题|不成立)|你(?:理解|说|问|记|弄|搞)[^，。]{0,4}(?:错|反|混)"
             r"|不是这(?:样|个意思)|更正|纠正|改口|说错|说反|口误|(?:刚才|之前)[^，。]{0,8}(?:不对|错了)|不同意|不认同",
    # 不能照搬宽松的换题判断：实答里随口一句“问题”不算要换题。
    "topic": r"换(?:一)?(?:个|道|下)?(?:话题|方向|问题|题目?|角度|别的|其他的?)|换(?:一)?(?:个|道|题)(?:吧|呢|吗|行吗|好吗|可以吗)?$"
             r"|下一(?:道|个)?(?:题|问题|话题)|^(?:跳过|略过)|(?:题|问题)(?:先)?(?:跳过|略过|过吧|不聊了?|不谈了?)|(?:聊|问|说)(?:点|些)?(?:别的|其他的)|(?:聊|说|问|看|讲|来)(?:下|另)一?(?:个|题|道|部分|块)(?![人次])|^(?:下|另)一?(?:个|题|道)(?:吧|呢)?$"
             r"|(?:next|another|different) (?:topic|question)",
    "suggest_next": r"(?:跳过|结束|换|下一?个?|进入下一)[^，。]{0,4}环节|进(?:入)?下一(?:步|轮)|直接反问",
}
# “后端这边”“重试库这边”说的是自己手上的事。单说“这边”，或者“你们这边”“请问这边”，才是在问对方公司。
_EMPLOYER = re.compile(guide.EMPLOYER_TERMS + r"|(?<!我们)(?:公司|团队|部门)|(?:(?<![一-鿿])|你们?|您|咱们?|[想请]问|[一问]下|了解)这边(?!我)|实习生|薪")
_ASKING = re.compile(r"[？?]|吗|呢|么[。]?$|什么|怎么|多少|几|哪|有没有|是否|是不是|会不会|能不能")
_ASKS_BACK = re.compile(r"^(?:请问|想问|想请教|我想(?:问|确认|了解|请教)|想(?:了解|确认))")
_KEEP = re.compile(r"(?:不用|不要|不想|别|先不)换")
# “超时就等一下再重试”“失败会重复一遍请求”是在讲程序怎么跑，不是请面试官等、请面试官重说。
_NARRATING = re.compile(r"(?<![机一])会(?!儿)|失败|超时|请求|线程|客户端|服务|消息|接口|任务|拿到|锁|再(?:重试|去?[查试发取写连])|[它他]")
_SUBJECT = re.compile(r"用户|客户|系统|页面|前端|后端|接口|程序|模型|服务|客户端|线程|对方|下游|上游|调用方|[它他]们?|(?:不知道|不清楚)的|忘了(?!怎么|具体|是|当时)[^，。]{2,}")
_CHITCHAT = re.compile(
    r"天气|吃饭|午饭|晚饭|食堂|电影|追剧|游戏|旅游|股票|笑话|唱歌|明星|跑题|足球|篮球|羽毛球|乒乓|网球|游泳|健身|跑步|养猫|养狗|演唱会|奶茶"
)
_WORK = re.compile(
    r"(?i)项目|代码|接口|数据|测试|用户|系统|请求|缓存|模型|函数|服务|日志|超时|重试|验证|负责|实现|设计|优化|任务|队列|订单|库存"
    r"|检索|评测|消息|部署|发布|页面|查询|索引|事务|并发|bug|SQL|API"
)


# 卡壳的话只看最后一小句。“等等”“等会儿”在正经句子里很常见，必须单独成句；口径与前端voiceTurn一致。
_PAUSE_ALONE = re.compile(
    r"(?:(?:嗯+|呃+|啊|那个|这个|好|不好意思|你|您|请|先)\s*)*(?:我)?(?:等等|等会儿?(?:再说)?|等一下|稍等(?:一下)?|还没想好)(?:吧|啊|哈|好吗)?"
)
_PAUSE_TAIL = re.compile(r"(?:我想(?:想|一想|一下)|让我(?:再)?想(?:想|一想|一下)|再想(?:想|一想|一下))(?:吧|啊|哈|好吗)?$")


# 整句都在请面试官重述才算。“我再描述一下刚才的方案”是在回答。
_ASK_AGAIN = (r"(?:(?:能不能|能否|可不可以|可以|能|请问|请|麻烦|您|你|帮我|我想请(?:你|您))\s*)*(?:再|重新)?")
_ABOUT = r"(?:(?:一)?(?:遍|次|下))?(?:刚才|刚刚|刚|原来)?(?:的)?(?:这个|这道|那个|那道)?"
_THE_QUESTION = r"(?:问题|题目|原题|这道题|题)"
_ASK_END = r"(?:(?:可以|好|行)?吗|呢|吧|啊)?"
_REPEAT_ASKS = tuple(re.compile(pattern) for pattern in (
    _ASK_AGAIN + r"(?:说|念|读|讲|问|描述|复述|重复)" + _ABOUT + _THE_QUESTION + _ASK_END,
    r"(?:(?:刚才|刚刚)(?:的)?)?" + _THE_QUESTION + _ASK_AGAIN + r"(?:说|念|读|讲|问|描述|复述|重复)(?:一)?(?:遍|次|下)" + _ASK_END,
    _ASK_AGAIN + r"(?:(?:说|念|读)(?:一)?(?:遍|次)|(?:重复|复述)(?:一)?(?:遍|次|下))" + _ASK_END,
))
_DIDNT_HEAR = re.compile(r"(?:刚才|刚刚)?(?:我)?(?:没|没有)(?:太)?听(?:清|见)(?:楚)?")


def asks_repeat(text: str) -> bool:
    asked = False
    for clause in _parts(text):
        if any(cue.fullmatch(clause) for cue in _REPEAT_ASKS):
            asked = True
        elif not (_FILLER.match(clause) or _DIDNT_HEAR.fullmatch(clause)):
            return False
    return asked


# 只有一开口就说明在补上一问才算，拿不准的照常当回答。
_SUPPLEMENT = re.compile(
    r"(?:(?:嗯+|呃+|好的?|对了|那个|不好意思|抱歉|等一下|稍等)[，,。\s]*)*"
    r"(?:我(?:还?想)?(?:再)?补充(?:一下)?(?:上一(?:个)?(?:问题|问|题)|刚才(?:那|上一)(?:个)?(?:问题|问|题))"
    r"|(?:关于|对)?(?:上一(?:个)?(?:问题|问|题)|刚才(?:那|上一)(?:个)?(?:问题|问|题))[，,\s]*(?:我)?(?:还?想)?(?:再)?"
    r"(?:补充(?:一下|一点|一句|两句|几句|(?=[，,。：:]))|补(?:一下|一点|一句|两句|几句)))"
)


def supplements_previous(text: str) -> bool:
    found = _SUPPLEMENT.match(text.strip())
    # 只有开场白、还没说内容的，不记。
    return bool(found) and len(text.strip()[found.end():].strip(" ，,。.：:！!")) >= 6


def whole_sentences(text: str, limit: int) -> str:
    """超长时停在最后一个完整句子上，免得把半句话当成原文。"""
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind(mark) for mark in "。！？!?；;\n")
    return head[:end + 1] if end > 0 else head


def _pause_parts(text):
    return _parts(text, r"[，,。！？!?；;…\n]")


def trailing_pause(text: str) -> bool:
    """最后一小句是在要时间想。"""
    parts = _pause_parts(text)
    return bool(parts) and bool(_PAUSE_ALONE.fullmatch(parts[-1]) or _PAUSE_TAIL.search(parts[-1]))


def paused_midway(text: str) -> bool:
    """话说到一半停下来想。整句只是“让我想一下”的不算，仍照现场控制话处理。"""
    parts = _pause_parts(text)
    bare = len(parts) == 1 and (_PAUSE_ALONE.fullmatch(parts[0]) or _PAUSE_TAIL.match(parts[0]))
    return trailing_pause(text) and not bare


def before_pause(text: str) -> str:
    """停下来想之前已经说的那部分，留给本人接着说。没说出什么内容时返回空串。"""
    said = text.strip()
    while trailing_pause(said):
        last = _pause_parts(said)[-1]
        tail = None if _PAUSE_ALONE.fullmatch(last) else _PAUSE_TAIL.search(last)
        head = last[:tail.start()].rstrip("我") if tail else ""
        said = said[:said.rindex(last)].strip() + (head if len(head) >= 8 else "")  # “这个方案我再想想”不是半句回答
    return said if re.sub(r"[嗯呃啊哦那个，,。…\s]+", "", said) else ""


def _parts(text, seps=r"[，,。！？!?；;\n]|\.(?=\s|$)"):
    return [p.strip() for p in re.split(seps, text) if p.strip()]


def _size(clause):
    """按说出来的长短算：汉字一个算1，英文一个词算2。"""
    return len(clause) if re.search(r"[一-鿿]", clause) else len(clause.split()) * 2


# “换个问法它就懵了”“用户换种说法就搜不到”讲的是模型和用户，不是请面试官换个问法。
_REWORDED = re.compile(r"换.{0,4}(?:说法|问法|讲法|方式问|解释)")
_REWORD_IT = re.compile(_REWORDED.pattern + r"(?:一下|一遍|再?问我?|给我|来问){0,3}(?:(?:好|行|可以|成)?[吗么]|吧|呢|啊|呀|行不行|好不好|可不可以|谢谢)*$")


def _kinds(clause):
    found = {kind for kind, cue in _CUES.items() if re.search(cue, clause)}
    if "rephrase" in found and _REWORDED.search(clause) and not re.search(_CUES["rephrase"], _REWORDED.sub("", clause)) and (
            not _REWORD_IT.search(clause) or _SUBJECT.search(clause) or re.search(r"如果|会不会|同一|同样|比如|就算|哪怕|即使", clause)):
        found.discard("rephrase")
    if _KEEP.search(clause):
        found.discard("topic")
    if _NARRATING.search(clause):
        found -= {"wait", "repeat"}
    if "decline" in found and not guide.about_self(clause) and _SUBJECT.search(clause):
        found.discard("decline")
    return found


def exchanges(text: str) -> frozenset[str]:
    """这句话里有明确字面依据、允许模型考虑的发言类型。空集就是作答。"""
    cued, spare = set(), 0
    employer = set()
    for sentence in re.findall(r"[^。！？!?\n]+[？?]?", text):
        if _EMPLOYER.search(sentence) and _ASKING.search(sentence) and not guide.asks_meaning(sentence):
            employer.update(_parts(sentence))
    for clause in _parts(text):
        found = _kinds(clause)
        if clause in employer and (_EMPLOYER.search(clause) or _ASKING.search(clause)):
            found.add("ask_employer")
        cued |= found
        if not found and not _FILLER.match(clause):
            spare += _size(clause)
    if disclaimer(text):
        cued.add("role")
    # 开头就说明是在问对方的长问题，后半句不带“你们”也仍是反问。
    if _ASKS_BACK.match(text) and _EMPLOYER.search(text) and text.rstrip().endswith(("？", "?", "吗", "呢")) and not guide.asks_meaning(text):
        cued.add("ask_employer")
        spare = 0
    # 更正分工常常连着说新职责，整段都算在更正里。
    limit = _SPARE * 2 if "role" in cued else _SPARE
    allowed = set(cued) if spare <= limit else set()
    for control, combined in (("ask_employer", "answer_employer"), ("rephrase", "answer_term"),
                              ("role", "role_answer"), ("amend", "amend_answer")):
        if control in cued:
            allowed.add(combined)
    if trailing_pause(text):
        allowed.add("wait")
    if asks_repeat(text):
        allowed.add("repeat")
    return frozenset(allowed)


def asks_back(text: str) -> bool:
    """整句就是在问对方公司。"""
    text = text.strip()
    if not _EMPLOYER.search(text) or not text.endswith(("？", "?", "吗", "呢")) or guide.asks_meaning(text):
        return False
    return bool(_ASKS_BACK.match(text)) or (len(text) <= 50 and bool(re.search(r"你们|贵(?:公司|司)", text)))


def off_topic(text: str) -> bool:
    """只认明显的闲聊。带一点工作内容就照常当回答。"""
    return len(text) <= 80 and bool(_CHITCHAT.search(text)) and not _WORK.search(text)


_CHANGE_BARE = re.compile(
    r"(?:能不能|能否|能|可以|要不|请|麻烦|那|就|先|再|直接|还是|我想|我们|咱们|这块|这题)*"
    r"(?:换一?(?:个|道|下)|(?:换|聊|说|问|看|讲|来|进|到|过)*(?:下|另)一?(?:个|道|题|部分|块)(?:题目?|问题|话题|项目)?)(?:吧|呢|吗|了|好吗|行吗|可以吗)*")
_CHANGE_EN = re.compile(
    r"(?:(?:(?:can|could|may|shall) (?:we|you|i)|let's|i'd (?:like|prefer) to|i want to|please) (?:[a-z]+ ){0,3})?"
    r"(?:the )?(?:next|another|different) (?:topic|question)(?: please| instead)?", re.I)
# 说的是这道题本身，不是在作答。
_ABOUT_THIS = re.compile(
    r"(?:这|那|刚才|上一|我)[^。！？]{0,8}(?:(?:答|聊|说|讲|问)(?:过|完|得差不多)|不(?:太|大|想|怎么)?(?:会|熟|懂|了解|清楚|知道|记得|答|聊|说|谈)"
    r"|没(?:有)?(?:做|接触|用|学|准备|想)过|太难)|^[这那](?:题|块|个|部分)?(?:就|先|大概)*(?:这样|这些|到这(?:儿|里)?)(?:了|吧)?$")


def _wants_change(clause):
    """整小句就是要换题才算。“答完自动进下一题”“换个角度看”“答错了就换一题”都是在讲事情。"""
    return not clause.startswith("就") and (
        user_change_only(clause) or any(ask.fullmatch(clause) for ask in (_CHANGE_BARE, _CHANGE_EN)))


def only_wants_change(text: str) -> bool:
    """除了要换题没说别的。夹着别的内容就可能是回答，不能当场换掉。"""
    parts = _parts(text)
    rest = [c for c in parts if not _wants_change(c)]
    return len(rest) < len(parts) and all(
        _FILLER.match(c) or _ABOUT_THIS.search(c) and not _WORK.search(c) for c in rest)


# 要往下走一个环节。“进入下一部分处理”后面接着宾语，是在讲程序，整小句对上才算。
_ONWARD = re.compile(
    r"(?:那么?|就|好|行|可以|能不能|能|咱们?|我们|我|你|您|想|要不|直接|请|麻烦|先|现在)*"
    r"(?:(?:进(?:入|到)?|换(?:到|个|一个)?|转到|跳到|到|去|来|开始|继续|聊聊?|看|说|往)?(?:下一?个?|后面的?|下面的?)(?:环节|部分|阶段|段|轮|模块)"
    r"|往(?:下|后)(?:走|聊|进行|推进)|(?:跳过|结束)(?:这|本|当前)(?:个|一)?(?:环节|部分|段|阶段))"
    r"(?:聊|走|开始|继续)?(?:了|吧|吗|呢|啊|行吗|可以吗|好吗|好不好|行不行)*"
    r"|(?:(?:can|could|shall|let'?s|let us|we|i'?d like to|please|ok(?:ay)?|now) )*(?:move on|go on|go|jump|skip) (?:on )?to the next (?:part|section|stage)(?: please| now)?", re.I)
_DONE_HERE = re.compile(
    r"(?:(?:这|刚才这|刚刚这|上面这)(?:个|一)?(?:部分|块|段|环节|题|道题|问题|里|边|儿)?|我|目前|先|就|也|已经|大概|基本上?|应该|都)*"
    r"(?:差不多|(?:说|讲|答|聊)(?:完|得差不多|清楚)|(?:说|讲|答|聊)?到(?:这|此)(?:里|儿)?(?:为止)?|可以过|没(?:有)?(?:什么|别的|其他)?(?:要|可|好)?(?:补充|说|讲)的?)(?:了|吧|啊|哈)*")


_STAGE_NAMES = {
    "intro": ("introduction", "self-introduction"),
    "knowledge": ("basics", "fundamentals", "technical basics", "基础", "八股", "八股文", "专业知识"),
    "resume": ("projects", "project", "project experience", "resume", "résumé", "cv", "项目", "简历", "简历面", "项目面"),
    "project": ("source code", "code reading", "read code", "code review", "源码", "读代码", "源码题", "看代码"),
    "design": ("system design", "系统设计题"),
    "industry": ("technology choices", "tech stack"),
    "code": ("coding", "programming", "write code", "coding question", "coding test", "hands-on", "live coding",
             "编程", "写代码", "代码题", "上机", "编程题", "代码实战", "上机题"),
    "vibe": ("vibe coding", "辅助编程"),
    "match": ("job fit", "role fit", "岗位匹配", "岗位匹配度"),
    "questions": ("Q&A", "questions", "my questions", "candidate questions", "反问", "反问时间"),
}
_STAGE_ALIASES = {name.casefold(): key for key, names in _STAGE_NAMES.items() for name in (*names, interview_modules.TITLES[key])}
_NAMED_ZH = re.compile(
    r"(?P<lead>(?:那么?|好|行|咱们?|我们|我|你|您|能不能|可以|能|想|要不?|请|麻烦|直接|先|现在|接下来|就|来)*)"
    r"(?P<verb>进[入到]?|切换?到|切换|换[到成个]?|转[到入]|跳到|去|到|开始(?:聊|做)?|继续|过|做|聊聊?|谈谈?|看|说说)?"
    r"(?:一下|一聊|一道|一个|下|一)?(?P<name>.+?)(?:这[个一]?)?(?P<part>环节|阶段|部分|段|轮|模块)?"
    r"(?P<end>吧|了吧|了吗|吗|好吗|可以吗|行吗|好不好|行不行|了|呢|啊)?")
_NAMED_EN = re.compile(
    r"(?P<lead>(?:(?:(?:can|could|may|shall) (?:we|i|you)|let['’]?s|let us|i['’]d like to|i want to|please|now|just) )*)"
    r"(?P<verb>(?:(?:move|go|jump|skip|switch|proceed|advance)(?: on)?(?: straight| directly)? to|start(?: with)?|do|discuss|talk about|begin) )?"
    r"(?:(?:the|a|my) )?(?P<name>.+?)(?: (?:stage|part|section|round|phase))?(?: please| now| next)?", re.I)


class StageRequest(NamedTuple):
    target: str
    answered: bool


def _destination(clause, names):
    if _ONWARD.fullmatch(clause):
        return "next"
    match = _NAMED_ZH.fullmatch(clause) if re.search(r"[一-鿿]", clause) else _NAMED_EN.fullmatch(clause)
    if not match:
        return ""
    # 只提到环节名不算，得有让面试官现在带过去的意思。
    if match.re is _NAMED_ZH:
        intent = re.search(r"请|麻烦|能|可以|想|要|直接|现在|接下来|来", match["lead"])
        moving = match["verb"] and re.match(r"进|切|换|转|跳|开始|继续|去|到|聊|谈", match["verb"])
        if not (intent or moving or match["end"] not in {None, "了"}):
            return ""
    elif not (match["verb"] or match["lead"]):
        return ""
    return names.get(match["name"].strip().casefold(), "")


def stage_request(text, stages=()) -> StageRequest | None:
    """只看收尾的换环节请求。前面夹着回答时，回答仍归原题。"""
    names = _STAGE_ALIASES.copy()
    titles = {s["title"].casefold(): s["id"] for s in stages}
    if "vibe" in titles.values() and "code" not in titles.values():
        names.update({name: "vibe" for name, key in names.items() if key == "code" and name != "独立编程"})
    names.update(titles)
    target = ""
    for clause in reversed(_parts(text)):
        if _FILLER.fullmatch(clause) or _DONE_HERE.fullmatch(clause):
            continue
        if key := _destination(clause, names):
            if not target or target == "next":
                target = key
            continue
        if not target or re.search(r"(?:说|问|告诉我|said|asked)$", clause, re.I):
            return None
        return StageRequest(target, True)
    return StageRequest(target, False) if target else None


def stage_name(key, english):
    return _STAGE_NAMES[key][0] if english else interview_modules.TITLES[key]


def skip_choice(text, request, offer):
    """只在刚问过要不要跳时用，不能把一句“好”当成同意跳过。"""
    words = re.sub(r"[，,。.!！?？\s]+", " ", text).strip().casefold()
    if request and request.target == offer and re.search(r"跳到|\b(?:jump|skip)\b", words):
        return True
    if re.fullmatch(r"(?:好[的啊]? ?|那就?|我们|请|直接|先|就)*跳(?:过(?:去|中间的?)?|到那[里儿])?(?:吧|好了|啊)?"
                    r"|(?:yes |please |let's )?(?:skip|jump)(?: it| them| ahead| straight there)?(?: please)?", words):
        return True
    if re.fullmatch(r"(?:那|我们|还是|先)*(?:[不别]跳过?了?|聊完|继续|按顺序)(?:这[段块]|再说)?(?:吧|好了)?"
                    r"|(?:let's )?(?:stay|continue|finish(?: this| first)?|don't skip)", words):
        return False
    return None


def wants_next_stage(text: str, stages=()) -> bool:
    """整段只是在说这里差不多了、往下走。夹着别的内容就是回答，不能当场带走。"""
    request = stage_request(text, stages)
    return request is not None and not request.answered


def trailing_next_stage(text: str, stages=()) -> bool:
    """答完之后说往下走。"""
    request = stage_request(text, stages)
    return request is not None and request.answered


def trailing_change(text: str) -> bool:
    """答完之后顺口要求换题。"""
    parts = _parts(text)
    return len(parts) > 1 and _wants_change(parts[-1])


def has_nothing_more(text: str, question: str = "") -> bool:
    """本人说自己不会、没做过，或没更多可说。讲程序不会怎样、别人不知道什么，都是在作答。"""
    return len(text) <= 60 and guide.nothing_more(text, question)


def point_streak(rows, stage_id) -> int:
    """当前考点上已经收到过几次回答。换方向、换项目、进环节都重新数。"""
    count = 0
    for row in reversed(rows):
        if row.get("stage_id") != stage_id:
            break
        decision = row.get("decision") or {}
        # 模型自称换了方向的那一轮常常还在原地，不能据此清零；只认本人要求和后端换过的。
        if (decision.get("new_point") or decision.get("intent") == "pivot"
                or decision.get("project_switch") or row.get("move_to")):
            break
        if not row.get("control") and decision.get("intent") not in {"rephrase", "wait"}:
            count += 1
    return count


# ---------------------------------------------------------------- 项目归属

_GENERIC = frozenset(
    "我负 负责 责后 后端 前端 端订 项目 个人 功能 接口 模块 实现 系统 平台 数据 队友 算法 处理 设计 开发 服务 用户 一个 做了 人工 问题 由队 友实 "
    "推荐 应用 支持 管理 信息 记录 结果 使用 进行 相关 以及 页面 测试 优化 流程 工作 内容 业务 "
    # 问话里人人会说的词。写进某个项目的简介也不能证明在谈那个项目，“什么标准”不是在说标准库。
    "标准 条件 情况 方式 方法 步骤 顺序 数量 时间 场景 例子 原因 目标 效果 指标 依据 规则 版本 问题 需要 可以 完成 保证 得到 返回 "
    "判断 检查 验证 对比 比较 选择 修改 增加 减少 保存 查找 解决 发现 部分 整个 每次 多个 不同 同一 直接 自动 简单 复杂 重要 主要 最多 最后".split()
)


# 带这些字的两个字是句子的零件，不是东西的名字。“写了”算成某个项目的词，别的项目一说就误中。
_PARTICLE = re.compile(r"[的了和与或是把被就都也又很我你他她它们这那]")
# “算出”“挑出”“找出”是谁都会说的动作，不是哪个项目的名字。
_DID = re.compile(r"[算挑选找得给列指筛分写做看查测提标读捞抽拿报猜认识拼画推导配问说想]出|出[来去过]")
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9_+#.]{1,}")


def names(text) -> set[str]:
    """提取英文名和去掉套话后的两字词。"""
    latin = {w.casefold() for w in _LATIN.findall(text)}
    chinese = set()
    for run in re.findall(r"[一-鿿]+", text):
        chinese.update(run[i:i + 2] for i in range(len(run) - 1))
    return latin | {w for w in chinese - _GENERIC if not _PARTICLE.search(w) and not _DID.fullmatch(w)}


def project_terms(catalog) -> dict[str, set[str]]:
    """每个项目独有的词。两个项目都有的词说明不了在谈哪一个。"""
    own = {p.project_id: names(" ".join((re.sub(r"[（(].*", "", p.name), p.stack, p.contribution))) for p in catalog.projects}
    return {
        key: words - set().union(*(other for k, other in own.items() if k != key), set())
        for key, words in own.items()
    }


def _hits(words, text):
    folded = text.casefold()
    return {w for w in words if w in folded}


def mentioned_project(catalog, target, text):
    """回答明显在讲另一个项目时返回它。当前项目的词一个都不能出现。"""
    if not target or len(catalog.projects) < 2:
        return None
    terms = project_terms(catalog)
    if _hits(terms.get(target.project_id, ()), text):
        return None
    scored = [(len(_hits(terms[p.project_id], text)), p) for p in catalog.projects if p.project_id != target.project_id]
    score, entry = max(scored, key=lambda item: item[0])
    return entry if score >= 2 else None


# 哪个项目的材料里都可能出现，一个词对上说明不了他点的是哪个项目。
_ANYWHERE = frozenset("每个 自动 回答 函数 参数 说明 最多 多次 只用 覆盖 稳定 代码 关键 方法 调用 返回 接口 查询".split())
_INVITE = r"问问|问一下|聊|谈|说说|讲讲|换到|换成|转到"
# “跟同事聊了检索怎么切”“当时谈过”是在讲经过，不是点名要谈哪个项目。
_RECOUNTED = re.compile(r"(?:跟|和|与|同|找|给)(?!你|您|面试官)[^，。]{1,10}(?:聊|谈|说说|讲讲)|(?:聊|谈)(?:过|到|完|起|的时候)|(?:聊|谈)了(?!吧)")


# “我指的是校园问答助手那个项目”
_I_MEANT = re.compile(r"我(?:刚才|刚刚|这里)?(?:指|说|讲)的(?:其实|就)?是[^，。]{2,24}(?:项目|那个|那块|那段)")


def requested_project(catalog, target, text):
    """点名要谈另一个项目。项目名可以落在提要求的那一小句，也可以落在它前一句。"""
    parts = _parts(text)
    asks = [i for i, c in enumerate(parts) if (re.search(_INVITE, c) or _I_MEANT.search(c)) and not _RECOUNTED.search(c)]
    named = {k for i in asks for k in (i - 1, i) if k >= 0}
    spare = sum(len(c) for k, c in enumerate(parts) if k not in named)
    if not asks or spare > 40 or any(len(parts[i]) > 40 for i in asks):
        return None
    terms, words = project_terms(catalog), "，".join(parts[k] for k in sorted(named))

    def meant(entry):
        found = _hits(terms[entry.project_id], words) - _EVERYDAY - _ANYWHERE
        return bool(found & names(bare_name(entry))) or len(found) >= 2 or bool(found and re.search(r"项目|经历|那个|那块|那段", words))

    hits = [p for p in catalog.projects if (not target or p.project_id != target.project_id) and meant(p)]
    return hits[0] if len(hits) == 1 else None


def bare_name(entry) -> str:
    return re.sub(r"[（(].*", "", entry.name).strip()


def first_question(catalog, answer) -> str:
    """听完自我介绍没问好时用：点明聊他说的哪个项目，再问其中一处他自己定的。"""
    terms = project_terms(catalog)
    told = [(len(_hits(terms[p.project_id], answer)), p) for p in catalog.projects if p.ownership == "confirmed"]
    count, entry = max(told, key=lambda item: item[0], default=(0, None))
    return f"先聊你说的「{bare_name(entry)}」。里面哪个地方是你自己定的，当时怎么想的？" if count >= 2 else ""


def project_opening(entry, request) -> str:
    """从本人材料里挑和他请求最贴近的一句开问，不添任何前提。"""
    name = bare_name(entry)
    clauses = [c for c in _parts(entry.contribution, r"[。！？；;\n]") if len(c) >= 6 and not re.fullmatch(r".{0,4}项目", c)]
    if not clauses:
        return f"好，聊「{name}」。里面哪件事是你自己拿的主意？"
    # “我负责检索和引用：合同按条款切块，混合检索”，冒号后面才是具体做的事，一次只问其中一件。
    pieces = [p for c in clauses for p in re.split(r"，", c.split("：", 1)[-1]) if len(p) >= 4] or clauses
    wanted = names(request)
    piece = max(pieces, key=lambda c: len(names(c) & wanted))[:40].replace("我", "你")
    return f"好，聊「{name}」。{piece}，这件事当时是怎么做的？"


# ---------------------------------------------------------------- 早先说过的同一件事

_EVERYDAY = frozenset("时候 后来 当时 现在 一下 一次 一遍 一条 一样 一直 没有 不会 不能 不到 他答 可以 可能 需要 应该 知道 觉得 比较 因为 所以 如果 但是 然后 先看 就行 自己 大概 主要 负责 "
                      "最近 看到 有人 别人 对方 发现 上次 实际 另一 一边 等着 不行 情形 反应 我们 你们 团队 做过 做法 看过 看一 "
                      "这个 那个 什么 怎么 为什 开始 最后 直接 以前 之前 之后 以后 里面 出来 起来 问题 办法 情况 东西 地方 时间 正常 固定".split())


def _together(shared, text, within=40):
    """对上的词里有没有两处挨得近。连成一串的只算一处；一大段里隔着几句各对上一个，多半是两件事。"""
    marks = sorted((m.start(), w) for w in shared for m in re.finditer(re.escape(w), text))
    return any(2 <= b - a <= within and v != w for i, (a, v) in enumerate(marks) for b, w in marks[i + 1:])


def same_matter(rows, question, answer, skip=()):
    """案卷里和他刚说的是同一件事的那一条，最多一条。rows是(编号, 原文)。对不上两处就算没有，不硬扯。"""
    known = {key: text.casefold() for key, text in rows}
    terms = {key: names(text) - _EVERYDAY for key, text in known.items()}
    said, asked = names(answer) - _EVERYDAY, names(question) - _EVERYDAY
    often = {}
    for words in terms.values():
        for word in words:
            often[word] = often.get(word, 0) + 1
    best, top = "", 0.0
    for key, words in terms.items():
        shared, near = words & said, words & (said | asked)
        if key in skip or not shared or not _together(near, known[key]) or rehashes(known[key], [answer], 0.8):
            continue
        score = sum(1 / often[w] for w in shared) + sum(0.5 / often[w] for w in near - shared)
        if score > top:
            best, top = key, score
    return best if top >= 1 else ""


def talked_before(rows, question, named):
    """以前说过的和这一题是不是同一件事，返回那一条的编号。要当着他的面说“你说过”，宁可说没找到，也不能对错题。

    他自己点了名的词（“上一场聊过限流”）对上就算。只凭题目去对的，要连着三个字以上，或者同一个英文名：
    “用户”“设计”这样各对上两个字，多半是两道题。
    """
    wanted = names(named) - _EVERYDAY

    def close(text):
        ours = (names(text) & names(question)) - _EVERYDAY
        runs = {a + b[1] for a in ours for b in ours if not a.isascii() and not b.isascii() and a[1] == b[0] and a + b[1] in text and a + b[1] in question}
        return len(wanted & names(text)), len(runs) + sum(w.isascii() for w in ours)

    best = max(rows, key=lambda r: close(r[1]), default=None)
    if not best:
        return ""
    by_name, by_question = close(best[1])
    return best[0] if by_name or by_question and not wanted else ""


def in_common(one, other) -> set[str]:
    """两段话里都有的、能拿来认东西的词。"""
    return (names(one) & names(other)) - _EVERYDAY


def draws_on(line, text, heard) -> bool:
    """这句问话里真用上了那条旧话：带着它独有、他这一轮和题面里都没有的说法。不看模型自己怎么报。"""
    return len(names(line) & (names(text) - names(heard) - _EVERYDAY)) >= 2


def beside_posting(line) -> str:
    """去掉引岗位要求的那半句。剩下的才是在说他，要按他讲过的核对。"""
    kept = [c for c in re.split(r"(?<=[，。；！？,;!?])", line) if not re.search(r"岗位|招聘|职责里|要求里", c)]
    return "".join(kept)


# ---------------------------------------------------------------- 追问出处

# 说出来就等于认定对方做过或有过的东西。
_FACTS = re.compile(
    r"缓存|压测|上线|线上|灰度|回滚|监控|告警|日志|消息队列|队列|索引|事务|分布式|集群|微服务|容器|部署|单测|测试|评测|标注|数据集"
    r"|微调|向量|重排|限流|降级|熔断|用户反馈|生产环境|故障|事故|客户|定时任务|唯一约束|幂等|版本号|乐观锁|悲观锁"
)
_IF = r"如果|假如|假设|要是|万一"
_IF_OR_EVENT = _IF + r"|碰到|遇到|碰上|遇上"
_HYPOTHETICAL = re.compile(_IF + r"|换成|倘若|若是|打算|准备怎么|会怎么")
_EXISTENCE = re.compile(r"有没有|是否|做没做|有无|过没有|是不是")


def flat(text):
    return re.sub(r"[\s，,。！？!?；;：:、“”\"'‘’「」『』（）()`…]+", "", text).casefold()


def evidence_text(item) -> str:
    """模型引用的那条材料里，属于本人或代码的原文。面试官自己的问句不算出处。"""
    if re.fullmatch(r"h\d+", item["id"]):
        try:
            return json.loads(item["excerpt"])["本人回答"]
        except (ValueError, KeyError, TypeError):
            return ""
    return item["excerpt"]


def cites(line) -> list[str]:
    """问句里照着念的东西：引号里的原文，和英文名、参数名。"""
    return [*(m[1] for m in re.finditer(r"[“「『]([^”」』]{2,})[”」』]", line)), *(m[0].rstrip(".") for m in _LATIN.finditer(line))]


def cite_code(line, evidence, cited, known) -> list[str]:
    """他念的是这一轮给过他的代码，只是忘了报出处，替他补上。有一处哪段代码里都找不到，就一处也不补，照样会被拦。"""
    loose = [word for word in map(flat, cites(line)) if word and word not in flat(known)]
    code = {e["id"]: flat(evidence_text(e)) for e in evidence if e["id"].startswith("code") or e["id"] in {"src", "run"}}
    if any(not any(word in text for text in code.values()) for word in loose):
        return cited
    found = [key for key, text in code.items() if key not in cited and any(word in text for word in loose)]
    return [*cited, *found[:2]]


def shared_run(one, other) -> int:
    """两段话的最长公共子串长度。"""
    a, b = flat(one or ""), flat(other or "")
    return SequenceMatcher(None, a, b, autojunk=False).find_longest_match().size


def quoted(quote, sources) -> bool:
    needle = flat(quote or "")
    return len(needle) >= 2 and any(needle in flat(s) for s in sources)


def _negated_only(term, text):
    text = text.replace("是不是", "是")
    spots = [m.start() for m in re.finditer(re.escape(term), text)]
    return bool(spots) and all(re.search(r"(?:不|没|未|无)[^，。！？；]{0,4}$", text[:i]) for i in spots)


# 问“怎么发现的”等于认定事情发生过。本人只说了可能出问题时不能这么问。
_INCIDENT = re.compile(r"(?:怎么|如何|什么时候)(?:第一次)?(?:发现|察觉|排查出)|(?:出问题|出错|报错|故障)的?那次|当时[^，。？]{0,4}(?:真)?遇到[^，。？]{0,10}时")
_WITNESSED = re.compile(r"发现|察觉|遇到|出现|发生|排查|看到|试过|测")


_REDIRECT = re.compile(r"^(?:刚才|原题)(?:我)?(?:问|聊)的是(?:[^。？]*?，你[^。？，]*[。，]|[^。，？]*。|[^。，？]{1,4}，)(?:比如)?")
_ASKED_WAS = re.compile(r"^(?:刚才|原题)(?:我)?(?:问|聊)的是")


_QUESTIONING = re.compile(r"什么|怎么|怎样|如何|为何|哪|多少|多久|几[个次种条步]|谁|吗$|呢$|是不是|能不能|会不会|有没有")


# “如果哈希对不上，你当时是怎么处理的”：前半句是设想，后半句却当成发生过。改成问他会怎么做。
_SUPPOSED_THEN_PAST = re.compile(rf"((?:{_IF_OR_EVENT})" r"[^。！？?]{4,60}?[，,]\s*)(?:那么?)?你(?:们)?(?:当时|那时候?|后来)(?:是)?((?:怎么|如何)[^。！？?，,的]{1,10})的?(?=[？?])")
# “既然没做监控，当时你是怎么算出这个数的”：刚说了没做，又当他做过。“既然可能重复”也只是说可能。
_NOT_DONE_THEN = re.compile(r"(既然[^，。？?]{0,8}(?:没|不|可能)[^，。？?]{1,24}[，,]\s*(?:那么?)?)(?:当时你|你当时|当时)(?:们)?(?:是)?((?:怎么|如何)[^。！？?，,]{2,30}?)的?(?=[？?])")
# “后端收到重复请求时，是怎么避免存两遍的”：他没说过防过。
_HOW_KEPT = re.compile(r"((?:时|时候|之后|以后|后)[，,]\s*)(?:你们?|后端|代码里?|系统|程序)?(?:当时|那时候?)?是?(?:怎么|如何)(避免|防止|保证|确保)([^，。？?]{3,24}?)的(?=[？?])")
# “步骤特别长、你当时觉得很难编问题的段落”：替他说了一句他没说过的感受。
_FELT = re.compile(r"[、，,](?:而且?|又)?(?:你当时|当时你)(?:自己)?觉得([^，。？?、]{2,14})的(?=[^，。？?、的])")


# “可以加Redis缓存热点问题的结果”讲的是能怎么做。问“你当时怎么定义热点问题”，就把打算当成了做过。
_BACK_THEN = re.compile(r"(?:你当时|当时你)(?:们)?(?:是)?((?:怎么|如何)[^。！？?，,]{2,30}?)的?(?=[？?])")
# “当时你人工抽检那批数据，具体是怎么比对答案的”：前半句替他认定了一件他没做过的事。
_DID_THEN = re.compile(r"(?:当时你|你当时)(?:们)?([^，。？?]{4,20}?)(?:的?时候?)?[，,](?:你)?(?:具体)?(?:又)?是?((?:怎么|如何)[^，。？?]{2,24}?)的?(?=[？?])")
_WOULD = re.compile(r"可以|打算|应该|建议(?!的)|考虑(?!到)|想着|能不能|可能(?:得|要|会|需要)|是不是(?:得|要|该)")
_HAD_IN_MIND = re.compile(r"当时[^，。]{0,6}(?:想着|想过|在想)")  # “当时就是想着能不能多存几个字段”，也还是想法
_HAPPENED = re.compile(r"当时|之前|那时|后来|(?:用|做|写|加|改|试|跑|调|测|换|设|选|查|看|发现|参考|打|定|建|接|搭|拆|标|限)(?:过|了)")
# “怎么说服队友接受的”“发生过哪次分歧”：他没说说服过，也没说有过。
_WON_OVER = re.compile(r"说服([^，。？?了]{1,8}?)(?:接受|同意|(?=的?[？?]))")
# “你否掉过什么方案”：他没说考虑过第二种。
_RULED_OUT = re.compile(r"(?:否掉|否定|放弃|排除|淘汰|舍弃)(?:过|了)(?:的)?(?:是)?(?:什么|哪(?:一)?[些个种]?)(?:别的|其他)?(方案|做法|办法|思路)")
_WEIGHED = re.compile(r"否掉|否定|放弃|排除|淘汰|舍弃|考虑过|对比|比较过|没选")
_WHICH_TIME = re.compile(r"(?:发生|有|出现|遇到|产生)过(?:的)?(?:哪(?:一)?(?:次|些|个)|什么|一次|一些)(?:比较|最)?(印象(?:最)?深(?:刻)?的|具体的?|大的)?(分歧|冲突|争执|矛盾|不同意见)(?:是什么|是哪次)?")


# “如果中途断了，你当时靠什么记录来判断”：前半句是设想，后半句又当他判断过。
_SUPPOSED_THEN_BY = re.compile(rf"((?:{_IF})" r"[^。！？?]{4,60}?[，,]\s*)(?:那么?)?(?:你们?(?:当时|那时候?)|(?:当时|那时候?)你们?)(?:是)?((?:靠|凭|用|拿|根据)(?:什么|哪)[^。！？?]{0,40}?)的?(?=[？?])")
# “当时是决定先优化检索，还是直接改提示词”：他没说做过这个决定，问他会先选哪样。
_CHOSE_THEN = re.compile(r"(?:你当时|当时你|当时)(?:是)?(?:决定|选择)((?:先|直接)?[^，。？?]{2,16}?)[，,]?(还是[^，。？?]{2,20}?)的?(?=[？?])")
# “既然没做过缓存，那当时发现切分粒度有问题时，你能看到什么”：他只是猜“应该是切得太碎”，没说发现过。
_FOUND_THEN = re.compile(r"(?:当时|那时候?)(?:你)?(?:发现|看到|遇到)([^，。？?]{3,20}?)(?:的?时候?|以后|之后|后)?([，,])")
_FOUND = re.compile(r"发现|看到|看出|查到|查出|定位|遇到|碰到")
# “那换个场景。这时候你会用什么数据”：场景没说出来，“这时候”就没了着落。
_NO_SCENE = re.compile(r"^(?:好的?|行|嗯)?[，,]?(?:那|那么)?(?:咱们?|我们)?换(?:一)?个(?:场景|情形|情景|情况|角度)[。，,]\s*(?:这时候?|这种时候|那时候?)?[，,]?")
# “脚本里是怎么自动标记这一点的”：他没说脚本标记过。
_CODE_DOES = re.compile(r"(?<!在)((?:脚本|代码|程序|系统|后端|前端|页面)(?:里|上)?)是?(怎么|如何)([^，。？?]{3,24}?)的(?=[？?])")


def _only_meant(core, spoken) -> bool:
    """问的那样东西，他只在说“可以怎么做”的时候提到过。"""
    core = flat(re.sub(r"^(?:怎么|如何)", "", core))
    runs = {core[i:i + 3] for i in range(len(core) - 2)}
    return _all_ideas(idea for part, idea in _told(spoken) if any(run in flat(part) for run in runs))


# 题目自己就是假设的：“如果搜不到，你会优先查什么？”
_IF_ASKED = re.compile(_IF + r"|设想|换成你|你会|你打算|怎么设计|如何设计")
# 平时说“我会先看日志”多半是在讲一贯的做法，接着假设的题说才是打算。
_WOULD_DO = re.compile(r"我(?:们)?(?:肯定|应该|可能|大概|一般|就|也|还)?(?:会|得|要|想|先|再)(?!了)")


def supposed(question) -> bool:
    """这道题问的是假设的情形。前面应的那一声、解释的话不算。"""
    return bool(_IF_ASKED.search((re.findall(r"[^。！!]+", question or "") or [""])[-1]))


def _told(spoken, meant=False):
    """把他的话拆成小段，每段标上是不是只在说想法。话里停顿一下接着说的，前半段是想法，后半段没说做过，也还是想法。meant是他在答一道假设的题。"""
    out = []
    for sentence in re.split(r"(?<=[。！？!?\n])", spoken):
        idea = False
        for part in re.split(r"(?<=…)(?!…)", sentence):
            if flat(part):
                idea = not _HAPPENED.search(_HAD_IN_MIND.sub("", part)) and (idea or bool(_WOULD.search(part)) or meant and bool(_WOULD_DO.search(part)))
                out.append((part, idea))
    return out


def _all_ideas(marks) -> bool:
    marks = list(marks)
    return bool(marks) and all(marks)


# “当时存这个IP主要是为了解决什么问题”：他说的是“能不能多存几个字段，比如IP地址”。只是想过，改成问他如果这么做图的是什么。
_FOR_WHAT = re.compile(r"(?:你当时|当时你|当时)([^，。？?]{2,14}?)(?:主要)?(?:是)?为了([^，。？?]{0,8}(?:什么|啥)[^，。？?]{0,6})(?=[？?])")
# “有没有哪道题是裁判打错了的？当时是怎么处理的？”：前半句还在问有没有，后半句已经当成有了。
_ANY_THEN = re.compile(r"((?:有没有|有过)[^。？?]{2,60}[？?]\s*)(?:你?当时|当时你|那时候?|后来)?你?(?:们)?(?:是)?((?:怎么|如何)[^。？?]{1,16}[？?])")


def _only_floated(thing, spoken) -> bool:
    """这样东西他只在说想法的时候提过。按英文名、数字和两个字以上的词去找。"""
    words = re.findall(r"[A-Za-z0-9]{2,}", thing) or [w for w in re.split(r"[这那个些的了把用存加做上]", thing) if len(flat(w)) >= 2]
    return _all_ideas(idea for part, idea in _told(spoken) if any(flat(w) in flat(part) for w in words))


# 照着他的一个想法往下问：“如果没有结束标志，我就抛个异常？”接着问“后端是怎么判断完整的”，又成了他做过。
_WAS_HOW = re.compile(r"(?:你当时|当时你|当时|你)(?:们)?(?:是)?((?:怎么|如何|靠什么|用什么|依据什么|凭什么)[^。！？?，,]{2,40}?)的?(?=[？?])")
_IF_SO = re.compile(r"(?:如果|假如|要是|万一).*[？?]\s*$", re.S)


# “看到两份输出不一样，你接着怎么判断？”：情形是面试官现摆的，不说清楚，他会以为在讲他那个系统真出过的事。
_LOOK_AT = re.compile(r"(^|[。！？!?]\s*)(?:这时候?|那)?((?:看到|发现|碰到|遇到)([^，。？?]{4,30})，)(?=你(?:接着|第一步|会|先|打算|准备|怎么|下一步))")


# “你当时怎么确定正则不会误杀”：正则、过滤这些词，他只在说想法的时候提过。
_THEN_HOW = re.compile(r"(?:你当时|当时你|当时)(?:们)?(?:是)?((?:怎么|如何|靠什么|用什么)[^。！？?，,]{4,60}?)的?(?=[？?])")
# “你当时是怎么跟课题组沟通这个结论的”：他没说跟谁讲过。
_TOLD_WHOM = re.compile(r"(?:你当时|当时你|当时)(?:是)?怎么(跟|向|和)([^，。？?]{1,10}?)(沟通|汇报|解释|说明|交代)([^，。？?]{0,12}?)的?(?=[？?])")
_TELLING = re.compile(r"沟通|汇报|解释给|说明了|讨论|商量|告诉|交代|(?:跟|向|和)[^，。]{1,8}(?:说|讲|聊)")


def _all_floated(text, spoken) -> bool:
    """这半句里能在他的话里找到的词，全都只出现在他说想法的句子里。一个都找不到的不算。"""
    parts = [(flat(part), idea) for part, idea in _told(spoken)]
    return _all_ideas(idea for word in names(text) - _EVERYDAY for part, idea in parts if word in part)


def rests_on_an_idea(basis, said, question="") -> bool:
    """这一问依据的那句原话，他只是在说想法，没说做过。question是他当时在答的那道题。"""
    return bool(basis) and _all_ideas(idea or bool(_IF_SO.search(part)) and not _HAPPENED.search(part)
                                      for part, idea in _told(said, supposed(question)) if flat(basis) in flat(part))


def as_supposed(line, spoken, basis="", said="", question="") -> str:
    """设想的情形他没说过发生过，就问他会怎么做，不问他当时怎么做的。他讲过的照旧问当时。"""
    if rests_on_an_idea(basis, said, question):
        line = _WAS_HOW.sub(r"你会\1", _CODE_DOES.sub(r"\1会\2\3", line))
    if (match := _THEN_HOW.search(line)) and _all_floated(match[1], spoken):
        line = _THEN_HOW.sub(r"你会\1", line)
    if (match := _TOLD_WHOM.search(line)) and not _TELLING.search(spoken):
        line = _TOLD_WHOM.sub(r"有没有\1\2\3过\4？有的话，你是怎么说的", line)
    line = _LOOK_AT.sub(lambda m: m[0] if mostly_said(m[3], spoken) else f"{m[1]}假如{m[2]}", line)
    if "说服" not in spoken:
        line = _WON_OVER.sub(r"跟\1商量", line)
    if not _WEIGHED.search(spoken):
        line = _RULED_OUT.sub(r"有没有考虑过别的\1", line)
    if (match := _WHICH_TIME.search(line)) and match[2] not in spoken:
        line = _WHICH_TIME.sub(lambda m: f"有没有过{m[2]}，印象最深的是哪次" if "印象" in (m[1] or "") else f"有没有过{m[1] or ''}{m[2]}", line)
    if (match := _BACK_THEN.search(line)) and _only_meant(match[1], spoken):
        line = _BACK_THEN.sub(r"你会\1", line)
    if (match := _DID_THEN.search(line)) and not mostly_said(match[1], spoken):
        line = _DID_THEN.sub(r"换成你来\1，你会\2", line)
    if (match := _FOR_WHAT.search(line)) and _only_floated(match[1], spoken):
        line = _FOR_WHAT.sub(r"如果\1，你想用它\2", line).replace("你想用它解决", "你想解决")
    line = _ANY_THEN.sub(r"\1有的话，\2", line)
    line = _FELT.sub(lambda m: m[0] if mostly_said(m[1], spoken, 0.75) else "的", line)
    if (match := _HOW_KEPT.search(line)) and not mostly_said(match[3], spoken):
        line = _HOW_KEPT.sub(r"\1你会怎么\2\3", line)
    if (match := _NOT_DONE_THEN.search(line)) and not mostly_said(re.sub(r"^(?:怎么|如何)", "", match[2]), spoken):
        line = _NOT_DONE_THEN.sub(r"\1你会\2", line)
    if (match := _CHOSE_THEN.search(line)) and flat(re.sub(r"^(?:先|直接)", "", match[1])) not in flat(spoken):
        line = _CHOSE_THEN.sub(r"你会\1\2", line)
    if (match := _FOUND_THEN.search(line)) and not (_FOUND.search(spoken) and mostly_said(match[1], spoken)):
        line = _FOUND_THEN.sub(r"如果发现\1\2", line)
    if (match := _CODE_DOES.search(line)) and not mostly_said(match[3], spoken):
        line = _CODE_DOES.sub(r"\1会\2\3", line)
    if (match := _SUPPOSED_THEN_BY.search(line)) and not mostly_said(re.sub(rf"^(?:{_IF})", "", match[1]), spoken, 0.8):
        line = _SUPPOSED_THEN_BY.sub(r"\1你会\2", line)
    match = _SUPPOSED_THEN_PAST.search(line)
    if not match or mostly_said(re.sub(rf"^(?:{_IF_OR_EVENT})", "", match[1]), spoken):
        return line
    return _SUPPOSED_THEN_PAST.sub(r"\1你会\2", line)


# 他正说不上来，问句却问“你当时把它设成了多少”，等于认定他做过。改成问他会怎么设。
_SET_THEN = re.compile(r"你(?:们)?(?:当时|那时候?|后来)把([^。！？?，,]{1,16}?)(设|定|写|调|选|配|改|存)(成|为|到|在)了")


# “这时候最先要确认的是什么？”是在让他猜一个词。问他会先做什么，说得上来。
_FIRST_WORD = re.compile(r"(^|[，,。！]|这时候|那时候|的时候|这一步)你?(?:最先|首先|第一步|先)(?:要|该|得|需要|想)?(?:去)?(?:确认|弄清楚?|搞清楚?|确定|核对)的?(?:是|会是)?(?:什么|啥)(?=[？?])")


def as_tried(line) -> str:
    if not supposed(line):
        line = _FIRST_WORD.sub(r"\1你第一步会做什么", line)
    return _SET_THEN.sub(r"你会把\1\2\3", line)


def to_the_point(line) -> str:
    """开头那句“刚才问的是取舍，你讲的是流程”是在挑他的错，拿掉以后就是一句正常的追问。问句写成了句号的，补上问号。"""
    if not re.search(r"[？?]", line):
        body = line.strip().rstrip("。.")
        if _QUESTIONING.search(re.split(r"[。！!；;]", body)[-1]):
            line = body + "？"
    rest = _NO_SCENE.sub("", _ASKED_WAS.sub("", _REDIRECT.sub("", line, count=1).strip(), count=1), count=1)
    return rest if re.search(r"[？?]", rest) else line


def _shortened(quote, said) -> bool:
    """他说“取最像的五段”，引成“取五段”只是缩短，不算编。得在同一小句里按原来的顺序出现。"""
    quote = flat(quote)
    for clause in re.split(r"[，。；！？,;!?\n]", said):
        rest = iter(flat(clause))
        if len(quote) >= 2 and all(c in rest for c in quote):
            return not (_flips(clause, quote))
    return False


# “哪条规则后来被你删掉了”“哪次反馈让你决定不改数据”，问的是哪一次，其实已经替他认定做过这件事。
_TAKEN_FOR_GRANTED = re.compile(r"哪(?:一)?(?:次|条|个|件|处|回|版|步)[^，。？?]{0,14}?(?:[，,][^，。？?]{0,2}?)?(?:让你|使你|被你|你后来|后来你|你最后|最后你)(?!的)(?:后来|最后|最终|当时)*(?:决定|选择|打算|去)?([^，。？?]{2,24}?)(?:掉|过)?(?:了|的)?[？?]")


def _presumes(line, spoken) -> bool:
    """问“哪一次”之前，那件事他得说过。多半的字眼在他的话里找不到，就是替他编的。"""
    match = _TAKEN_FOR_GRANTED.search(line)
    # “让你觉得最费劲”是请他挑一次，“让你有这个判断”指的是他刚说过的，“让你改了看法”是拿他前后两句对着问，都没有替他认定什么。
    return (bool(match) and not re.search(r"^(?:觉得|感到|感觉|印象|记|头疼|犯难|为难)|[这那](?:个|样|么|种|点|一)|(?:改|变)[^，。]{0,3}(?:看法|想法|主意|说法|判断|口)", match[1])
            and not mostly_said(match[1], spoken))


def mostly_said(text, spoken, most=0.5) -> bool:
    """这句话里相邻两个字的搭配，过半能在他的话里找到。"""
    wanted = pairs(text) or {flat(text)}
    known = flat(spoken)
    return sum(pair in known for pair in wanted) >= len(wanted) * most


def _flips(clause, quote) -> bool:
    """缩短时把“不”“没”丢了，意思就反了。"""
    return any(word in clause and word not in quote for word in "不没未无别")


# “你向课题组汇报时重点强调了什么”：他只说帮课题组选过模型，没说汇报过。问的是后半句，前半句已经替他认定了一件事。
_WHEN_YOU = re.compile(r"(?:^|[，。！？,])(?:那|既然|所以)?(?:当时|那时候?|后来)?你(?:们)?(?:当时|那时候?|后来)?(?!是?(?:怎么|如何)|会|觉得|说|提到|刚才|打算|准备|想)([^，。？?]{3,18}?)(?:的时候|(?<!当)时(?!间|长|延|效|序|刻|段)|以后|之后|后(?!台|端|面|续))(?=[，,一-鿿])")
_ALREADY = re.compile(r"当时|那时|后来|(?:了|过)(?:什么|哪|多少|几|吗)|是(?:怎么|如何)[^，。？?]{0,20}的[？?]")


def _takes_as_done(line, spoken) -> bool:
    """问已经发生的事，前面那半句“你……时”说的事，他得讲过。"""
    return any(not mostly_said(match[1], spoken)
               for part in re.split(r"(?<=[。！？!?])", line) if re.search(r"[？?]", part) and _ALREADY.search(part) and not re.search(r"有没有|是否", part)
               for match in _WHEN_YOU.finditer(part))


def _turned_around(line, said) -> bool:
    """“既然钱没退成”是替他下结论，他刚说的却是退成了。只认做没做成这一种，别的拿不准。"""
    for since in re.finditer(r"既然([^，。？！]{2,20})", line):
        if spot := re.search(r"(?:没(?:有)?|未)(?:能)?([一-鿿])", since[1]):
            verb = re.escape(spot[1])
            done = rf"已(?:经)?{verb}|(?<![没不未有]){verb}[^，。！？；]{{0,2}}(?:了|成功|完)"
            if re.search(done, said) and not re.search(rf"(?:没(?:有)?|未|不)(?:能)?{verb}", said):
                return True
    return False


# “你当时有没有遇到因为正则没覆盖到，误杀了好文档”：问的是有没有误杀，可用正则这件事，他只是刚想到。
_BECAUSE_OF = re.compile(r"(?:当时|那时|之前)[^。？?]{0,24}(?:有没有|有过)[^。？?]{0,8}因为([^，。？?]{2,12}?)(?=没|不|太|被|会|写|漏|出|，)")
_ALIASES = {"key": ("去重键", "主键", "唯一键", "幂等键", "键值", "缓存键", "当键", "作键"), "case": ("用例", "案例", "样例", "例子")}


def scenario(line):
    """只问一种设想，没顺带说他做过或说过什么。"""
    return (bool(re.match(rf"^(?:那|那么)?(?:{_IF}|你会在)", line))
            and len(guide.sentences(line)) == 1 and line.endswith(("？", "?"))
            and not re.search(r"刚才|当时|之前|上次|那次|那时|曾经|后来|既然|你们?(?:说|提|的|已经|[^\s，。？?]{1,8}(?:过|了的|上线的))|是(?:怎么|如何).*的[？?]", line))


def unfounded(line, spoken, foreign=(), said="") -> str:
    """问句里当成事实说出来的东西，必须在本题项目的原话或材料里出现过。返回不通过的原因。"""
    known = spoken.casefold()
    if _turned_around(line, said):
        return "turned_around"
    for match in re.finditer(r"[“「『]([^”」』]{2,})[”」』]", line):
        lead = re.split(r"[。！？!?；;]", line[:match.start()])[-1]
        if scenario(line) and re.search(r"返回(?:值为|的是|的是不是|值是|一个)?\s*$", lead) and not re.search(r"代码|材料|简历|说的", lead):
            continue
        if _HYPOTHETICAL.search(lead) and not re.search(r"你|代码|材料|简历|刚才", lead):
            continue  # “假设存到‘步骤三’时断电”，是情形里起的名字，没有说成他的话
        if flat(match[1]) not in flat(spoken) and not _shortened(match[1], said):
            return "invented_quote"
    if any(word in line.casefold() and word not in known for word in foreign):
        return "other_project"
    if (match := _BECAUSE_OF.search(line)) and _only_floated(match[1], spoken):
        return "unsupported_premise"
    if _EXISTENCE.search(line):
        return ""
    if _HYPOTHETICAL.search(line) or scenario(line):
        return ""
    if _INCIDENT.search(line) and not _WITNESSED.search(said or spoken) or _presumes(line, spoken) or _takes_as_done(line, spoken):
        return "unsupported_premise"
    terms = {m[0] for m in _FACTS.finditer(line)} | {m[0].rstrip(".") for m in _LATIN.finditer(line)}
    terms = {next((alias for alias in _ALIASES.get(term.casefold(), ()) if alias in known), term)
             if term.casefold() not in known else term for term in terms}
    if any(term.casefold() not in known for term in terms):
        return "unsupported_premise"
    if any(_negated_only(term.casefold(), known) and not re.search(r"(?:不|没|未|无)[^，。？]{0,4}" + re.escape(term), line)
           for term in terms):
        return "reversed_premise"
    return ""


def pairs(text):
    plain = flat(text)
    return {plain[i:i + 2] for i in range(len(plain) - 1)}


def rehashes(line, asked, most=0.6) -> bool:
    """换汤不换药：和问过的某一句大半重合。"""
    words = pairs(line)
    return bool(words) and any(len(words & pairs(q)) / len(words) >= most for q in asked)


_BACK_TO = re.compile(r"^(?:(?:刚才那题|回到(?:刚才|最初)的?(?:问题|那一步|那一问)|换个角度说|那我再问一句)[，,：:]\s*)+")
_CONDITION = re.compile(rf"^(?:那|那么)?(?:{_IF}|换成|给|当|遇到|碰到|现在只有|只能)")
_LIMITS = re.compile(r"\d+(?:\.\d+)?|[零一二两三四五六七八九十百千万]+(?=秒|分|天|次|倍|条|人|台|%|毫秒)|[<>!=]=?|[≥≤]|[大小]于(?:等于)?|(?:没(?:有)?|未|不)(?!是)|成功|失败|超时")


def _questions(text):
    scene = ""
    for part in guide.sentences(text or ""):
        part = _BACK_TO.sub("", part)
        if part.endswith(("？", "?")):
            yield scene + part
        scene = part.rstrip("。.") + "，" if _CONDITION.match(part) and part.endswith(("。", ".")) else ""


def _different_case(one, other):
    """条件里的数量、正反或对象变了，可以再问同一句。"""
    a, b = (flat(s) for s in (one, other))
    if a == b:
        return False
    if _LIMITS.findall(a) != _LIMITS.findall(b):
        return True
    left, right = (re.split(r"[，,]", s)[0] for s in (one, other))
    # “支付结果没回来”和“退款结果没回来”，变的是对象。
    if left != one and right != other:
        common = SequenceMatcher(None, left, right, autojunk=False).find_longest_match()
        x, y = left[:common.a], right[:common.b]
        if (common.size >= 2 and common.a + common.size == len(left) and common.b + common.size == len(right)
                and x not in y and y not in x and names(x) and names(y)):
            return True
    if not (_CONDITION.match(left) and _CONDITION.match(right)):
        return False
    x, y = (pairs(_CONDITION.sub("", part)) for part in (left, right))
    return len(x & y) < 0.5 * min(len(x), len(y))


def same_core(line, asked, most=0.7) -> bool:
    """逐问比较相邻字对。短句只比原文，长问也看去掉铺垫的末句。"""
    def overlap(a, b, minimum):
        shorter = min(len(a), len(b))
        return shorter >= minimum and len(a & b) >= most * shorter

    def parts(q):
        plain = re.sub(r"你(?=怎么|如何|会怎么)", "", flat(q))
        return plain, pairs(q), pairs(re.split(r"[，,]", q)[-1])

    current = [(q, *parts(q)) for q in _questions(line)]
    if not current:
        return False
    for text in asked:
        for prev in _questions(text):
            old, words, end = parts(prev)
            for q, plain, whole, tail in current:
                if plain == old or (overlap(whole, words, 4) or overlap(tail, end, 8)) and not _different_case(q, prev):
                    return True
    return False


def covered(line, exchanges, most=0.5) -> bool:
    """换了说法的重复问题：这一问里实在的词，有一半在前面某一问一答里已经说到。英文的虚词去不干净，不这样比。"""
    words = names(line) - _EVERYDAY if re.search(r"[一-鿿]", line) else set()
    return len(words) >= 3 and any(len(words & names(f"{q}。{a}")) / len(words) >= most for q, a in exchanges)


# 只认他自己承认没做到、靠不住的说法。缺陷检测、漏检率、风险评分、临时表是东西的名字，
# 说成“你自己也说到有个缺口”就冤枉了他。拿不准的不算，照常追问就行。
_GAP = re.compile(
    r"没(?:有|来得及)?(?:做|处理|考虑|加(?!载)|测(?!出)|解决|覆盖|验证|优化)(?!过|完)|[还就只也]缺|漏掉?了(?!的)|会漏|只靠|只能靠"
    r"|临时(?:方案|办法|顶|凑)|不确定(?:这|对不对|行不行|够不够)|(?<!没)有(?:个|点|一定的?)?(?:问题|隐患|风险)(?!的)"
    r"|偶尔(?:会|还)|会丢(?!掉|弃)|会重复")
_FIXED = re.compile(r"后来|于是|因为|我(?:在|用|加|改|就|又|再|给)")


# 姓名、学校、专业、年级这类背景，追问“当时为什么选这个做法”不成话。
_BACKGROUND = re.compile(
    r"我(?:叫|姓|来自|今年|是[^，。]{0,16}(?:学生|专业|毕业|大学|学院|大[一二三四]|研[一二三]|届))"
    r"|(?:就读|毕业)于|(?:大学|学院|专业|本科|硕士|研究生|博士|应届)[^，。]{0,8}$|(?:谢谢|感谢|很高兴)"
)


def _clauses(answer):
    out = []
    for clause in _parts(answer, r"[，,。！？!?；;\n]"):
        clause = re.sub(r"^(?:然后|所以|但是?|另外|对了|还有|就是|其实|因为|不过)", "", clause).strip("“”\"「」")
        if (6 <= len(clause) <= 36 and not _CHITCHAT.search(clause) and not _kinds(clause) - {"role"}
                and (_WORK.search(clause) or not _BACKGROUND.search(clause))):
            out.append(clause)
    return out


def exposed_gaps(answer) -> list[str]:
    # “会重复，所以我加了约束”“一开始没考虑并发，后来加了锁”讲的是已经处理掉的事，不能当缺口去问。
    def handled(clause):
        rest = answer.partition(clause)[2]
        return _FIXED.search(clause + rest[:40]) or re.search("会丢|会重复", clause) and re.search(r"所以|我(?:在|用|加|改|就)", rest)

    return [c for c in _clauses(answer) if _GAP.search(c) and not handled(c)][:2]


# 兜底问法：接着他刚说的那件事问，不把原话念回去。同一场里问过的不再用。
_GAP_ASKS = (
    "你自己也说到那儿还有个缺口。要是现在补，你先做哪一步？",
    "你说的那个缺口要是一直放着，最先会在哪里出问题？",
    "你说的那个缺口，眼下有什么办法兜着吗？",
)
_ASKS = (
    "这一步你会拿什么来验证？",
    "选这个办法，你最看重哪一点？",
    "你这个办法，什么情况下会不管用？",
    "这里面有哪个细节是你自己定的？",
    "要是重做一遍，你会先改哪里？",
    "能拿个具体例子说说吗？",
    "这一块要是交给别人接手，你会提醒他注意什么？",
    "还有别的办法值得比较吗？",
)


def rotated(forms, session_id):
    """同场的备用问法顺序固定，换场错开起点。"""
    start = sum(ord(c) - ord("a") for c in session_id) % len(forms)
    return forms[start:] + forms[:start]


def grounded_question(answer, asked, session_id=""):
    """模型两次都没问好时用。只在他确实讲了做法时接着问，返回问句和所依据的原话。"""
    used = "".join(asked)
    plain = sorted(_clauses(answer), key=lambda c: (bool(_WORK.search(c)), len(c)), reverse=True)
    for clauses, forms in ((exposed_gaps(answer), _GAP_ASKS), (plain, _ASKS)):
        for line in rotated(forms, session_id) if clauses else ():
            if line not in used and not same_core(line, asked):
                return line, clauses[0]
    return None, None


def carried(line, own, answer, told="", question="") -> bool:
    """回答整段没碰本题项目，问句却把项目里的名词安到这段经历上。这个环节里他一直在用的词不算。"""
    said = _hits(own, told)
    # 这个环节他前面一直在讲这个项目，这一段只是没再点名，不算换了话题。
    new = _hits(own, line) - said
    if scenario(line) and (new <= _hits(own, question) or re.search(r"你会|你打算|你准备|谁|哪|怎么|如何", line)):
        return False  # 沿用题面，或摆个情形问下一步。不能凭空认定他刚说的做法就用在这个项目上。
    return len(answer) >= 20 and len(said) < 3 and not _hits(own, answer) and bool(new)
