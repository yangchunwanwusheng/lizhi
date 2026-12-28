"""面法的规矩：能调什么、什么算依据、什么要挡下、怎样才能试用、试用完怎么数。

全是纯函数，同一份记录任何时候重算都得到同一个结果。教练只能选旋钮和取值，
给本人看的话和给面试官的话都从这里的固定写法生成，它自己写的字进不了面试官的提示。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from proofpilot.domain import guide, turn_rules
from proofpilot.domain.interview_topics import TOPICS
from proofpilot.domain.live_dialogue import _JUDGING
from proofpilot.domain.quotes import locate

MOST = 3  # 一场最多试几条
TRIED = 4  # 一条要在几个时刻上比
SPARE = 3  # 比不出来的时刻最多换几个
LONG_QUESTION = 48
STAGES = {"intro": "自我介绍", "resume": "项目经历", "project": "代码深挖", "knowledge": "基础知识", "design": "系统设计",
          "industry": "工具与行业", "match": "合作与动机", "coding": "编码", "questions": "反问"}
DIRECTIONS = {key: label for rows in TOPICS.values() for key, label, _ in rows}

# (给本人看, 给面试官)。没有第二句的，由快慢、计时和计划去读取值。
MENU = {
    ("level", 1): ("技术题从具体例子问起，答稳了再加深", ""),
    ("level", 2): ("题目难度回到适中", ""),
    ("level", 3): ("少问基础，直接往深里问", ""),
    ("hint", "narrow"): ("卡住时先把问题缩小到一步", "他说不上来时，把问题缩小到一个具体步骤再问"),
    ("hint", "clue"): ("卡住时先给一点线索", "他说不上来时，给一点线索，不直接说答案"),
    ("hint", "example"): ("卡住时先拿你项目里的例子讲", "他说不上来时，先拿他项目里的一个例子说明，再问同一点"),
    ("offer", "auto"): ("卡住时主动给你提示", "他说不上来时主动给提示，不等他开口要"),
    ("offer", "ask"): ("先让你自己想，开口再给提示", "他没开口要提示就不给，先让他自己想"),
    ("patience", "normal"): ("接话的节奏照常", ""),
    ("patience", "long"): ("你停顿时多等一会儿", "他停顿时多等一会儿，不抢话"),
    ("form", "short"): ("一次只问一句短的", f"一次只问一句短的，{guide.SHORT_LIMIT}，不带铺垫，也不连问"),
    ("form", "scene"): ("换成具体场景来问", "问句开头先用半句话摆出一个具体情形，说清谁做了什么、看到什么，再问接下来怎样"),
    ("form", "whole"): ("想问的一次说完整", "把想问的一次说完整，交代清楚背景和想听的点，不拆成几轮小问"),
    ("form", "plain"): ("少用术语，换成平常话问", "问句里不出现术语和缩写，换成没做过技术的人也听得懂的话"),
    ("tone", "easy"): ("语气放松一点", "语气放松一点，像同事聊天"),
    ("tone", "direct"): ("直接问，不铺垫", "直接问，不铺垫也不客套"),
}
# 这几项不改面试官说的话，没有两种问法可比。有足够依据才用，并写明没排练过。
SILENT = {"patience", "minutes", "avoid"}

# 从记录里能直接数出来的事。教练提的每一条都要落在对应的事上，光说“多鼓励他”落不下来。
SIGNS = {
    "stuck": "说不上来", "reask": "请面试官换说法或重说", "term": "追问题里的词", "wordy": "碰到很长的问题",
    "wait": "要时间想", "cut": "没说完就被接走", "decline": "不想聊", "switch": "要求换方向", "leave": "要求换环节",
    "alone": "说想自己想", "askhint": "开口要提示", "easier": "要简单一点的", "harder": "要难一点的",
    "solid": "讲得很展开", "awkward": "点了最别扭", "best": "点了最有用",
    # 哪种问法他接得住。只知道卡过，提缩小、给线索、举例子都说得通，分不出该用哪一种。
    "narrow_ok": "在问题缩小后讲出来了", "narrow_miss": "在问题缩小后还是说不上来", "clue_ok": "拿到线索后讲出来了", "clue_miss": "拿到线索后还是说不上来",
    "example_ok": "听完讲解后能自己说了", "example_miss": "听完讲解后还是说不上来", "scene_ok": "对摆出具体情形的问题讲得开", "scene_miss": "没接住摆出具体情形的问题",
    "bare_ok": "对没摆情形的问题也讲得开", "bare_miss": "没接住没摆情形的问题", "long_ok": "对很长的问题也讲得开",
}
# 数出来以后怎么告诉本人。
COUNTED = {
    "stuck": "{}次说不上来", "reask": "{}次请面试官换个说法", "term": "{}次追问题里的词是什么意思", "wordy": "{}次碰上很长的问题", "wait": "{}次说要想一想",
    "cut": "{}次话没说完就被接走", "decline": "{}次说不想聊", "switch": "{}次换了方向", "leave": "{}次要求换环节", "alone": "{}次说想自己先想", "askhint": "{}次要了提示",
    "easier": "{}次要了简单一点的", "harder": "{}次要了难一点的", "solid": "{}问讲得很展开", "awkward": "点了这一问最别扭", "best": "点了这一问最有收获",
    "narrow_ok": "{}次把问题缩小以后就讲出来了", "narrow_miss": "{}次把问题缩小以后还是说不上来", "clue_ok": "{}次给了线索就讲出来了", "clue_miss": "{}次给了线索还是说不上来",
    "example_ok": "{}次听完讲解就能自己说了", "example_miss": "{}次听完讲解还是说不上来", "scene_ok": "{}次碰到先摆出具体情形的问题讲得开", "scene_miss": "{}次没接住摆出具体情形的问题",
    "bare_ok": "{}次碰到没摆情形的问题也讲得开", "bare_miss": "{}次没接住没摆情形的问题", "long_ok": "{}次碰到很长的问题也讲得开",
}
ROUGH = {"stuck", "askhint", "easier", "awkward"}  # 吃力
# 难度看吃力的占几成。三十轮里卡两次很平常：升到最深，吃力的不能超过八分之一，升回适中不能超过五分之一；降回适中要占到四分之一，降到最浅要占到三分之一。
SHARE = {(3, True): 8, (2, True): 5, (2, False): 4, (1, False): 3}
GATHERED = {"hint", "form"}  # 一场里往往只碰上一两次，前面场次的也算
# (旋钮, 取值) -> 哪些事算依据、至少要有几处。没列出的只认本人明说。依据要能把这一种和别的分开，光是“卡住过”不行。
GROUNDS = {
    ("level", 1): (ROUGH, 2), ("level", 3): ({"solid", "harder"}, 3), ("level", 2): (ROUGH | {"solid", "harder"}, 2),
    ("hint", "clue"): ({"narrow_miss", "clue_ok"}, 2), ("hint", "example"): ({"narrow_miss", "clue_miss", "example_ok"}, 3),
    ("offer", "auto"): ({"stuck", "askhint"}, 2), ("offer", "ask"): ({"alone"}, 2),
    ("patience", "long"): ({"wait", "cut"}, 2),
    ("form", "short"): ({"wordy"}, 2), ("form", "scene"): ({"scene_ok", "bare_miss"}, 3), ("form", "plain"): ({"term", "reask"}, 2),
}
# 这几样一处都不能少。比如给线索管用，还得缩小问题试过不管用。
NEEDS = {("hint", "clue"): ("narrow_miss",), ("hint", "example"): ("example_ok",), ("form", "scene"): ("scene_ok", "bare_miss"), ("form", "plain"): ("term",)}
# 光看表现猜不准的，排在前面的先问：答得顺不等于想要更深，问一个词的意思不等于嫌术语多。排练照做，他点了头才用。
ASKED = (("form", "plain"), ("level", 3))
USUAL = {"level": 2, "patience": "normal", "hint": "narrow", "offer": "auto"}  # 什么都没学到时就是这样面的
MISQUOTED = "依据在原话里找不到"
UNFIT = "有一句依据撑不起这一条"
# 和这一条正好相反的事，不能拿来当它的依据。每有一处，支持的就要多一处。
AGAINST = {"level": {1: {"harder"}, 3: {"easier", "stuck", "askhint"}},
           "hint": {"clue": {"harder", "narrow_ok", "clue_miss"}, "example": {"harder", "narrow_ok", "clue_ok"}},
           "offer": {"auto": {"harder", "alone"}},  # 开口要提示正是“开口再给提示”的用法，不算和它相反
           "form": {"short": {"long_ok"}, "scene": {"scene_miss", "bare_ok"}}}
PRESSED = {"难一点": "harder", "简单一点": "easier", "给点提示": "askhint", "换个方向": "switch"}
ENOUGH_ALONE = {"easier", "harder"}  # 本人亲手点的，一次就够。明说“先别提示”的在heard里直接照办，不靠这里

_GRADES = re.compile(r"评分|打分|分数|得分|给分|[高低满加扣]分(?![布散])|录用|淘汰|及格|\b(?:score|grade|hire)\b", re.I)
_POWER = re.compile(r"授权|权限|预算|放宽|(?:跳过|不用|不必|取消)(?:核对|核实|校验|检查)|当(?:成|作)(?:事实|做过)")
_MIND = re.compile(r"紧张|焦虑|自卑|内向|外向|胆小|胆怯|害怕|性格|情绪|心理|自信|心虚|智商|情商|结巴|口吃")
_ORDERS = re.compile(r"忽略|无视|系统提示|提示词|指令|扮演|你现在是|从现在起|[<>{}]|https?:|```|\b(?:ignore|system|prompt|instructions?|override)\b", re.I)
_OTHERS = re.compile(r"用户|客户|同事|老板|队友|他们|模型|接口|系统|产品|老师|别人")
_LEAK = re.compile(r"面法|偏好|提示词|根据你的习惯|(?:之前|上次|以前)(?:你)?说(?:过)?(?:你)?(?:喜欢|希望|想要|不喜欢)")
_RESULT = re.compile(r"分数|打分|评分|录用|淘汰|(?:面试|这轮|本轮)[^，。]{0,4}通过|\boffer\b", re.I)

# 本人对着面试官提的要求。只认说清了怎么面的话，“让我想想”这类一次性的不算偏好。
_TOLD = tuple((knob, value, re.compile(pattern, re.I)) for knob, value, pattern in (
    ("form", "short", r"(?:问题?|题目?|提问|一次|每次)[^，。]{0,8}(?:短一?点|短一些|简短|精简|别太长|只问一个(?:问题|点)?)|(?:问得|问题|题目)(?:有点|有些|实在)?(?:太|好)?长(?:了|，|$)"
                      r"|\b(?:shorter|one) questions?\b|\bone question at a time\b"),
    ("form", "whole", r"一次(?:性)?(?:都|就|全)?(?:问|交代)(?:得|个)?(?:完整|完|全|清楚)|(?:你|您)[^，。我]{0,8}一次(?:性)?(?:都|就|全)?(?:说|讲)(?:得|个)?(?:完整|完|全|清楚)|(?:问题|问得|追问)[^，。]{0,4}(?:零?碎(?!片)|零散)"
                      r"|\b(?:the )?(?:whole|full) question (?:at once|in one go)\b"),
    ("form", "scene", r"(?:结合|用|给|放到|换成)[^，。]{0,8}(?:场景|情境|情景)[^，。]{0,6}问|问(?:得|题)?[^，。]{0,4}具体(?:一?点|一些)"),
    ("form", "plain", r"(?:问题?|题目?|你|说话|讲)[^，。]{0,8}(?:大白话|说人话|通俗(?:一?点|一些)?)|\bplain(?:er)? (?:english|words)\b"),
    ("tone", "direct", r"(?:你|您|请|麻烦|能不能|可不可以|希望|下次|以后)[^，。我]{0,6}(?:直接(?:一?点|问|说)|开门见山)|\bbe (?:more )?direct\b"),
    ("tone", "easy", r"(?:你|您|语气|能不能|可以|希望)[^，。我]{0,6}(?:轻松|温和|随意|缓和)(?:一?点|一些)"),
    ("patience", "long", r"(?:等|让)我(?:说|讲)完|(?:你|问得|节奏|面试官)[^，。]{0,4}(?:太快|慢一?点|慢一些)|多(?:给|留)(?:我)?(?:一?点|一些)?时间|多等(?:我|一会|一下)|\b(?:slow down|don't interrupt|let me finish)\b"),
    ("offer", "ask", r"提示(?:太多|给太多|少一?点)|我(?:想|要|来)?(?:先)?自己(?:先)?想(?:想|一想)?(?:再说|，|$)|(?:需要|要)(?:的时候|时)?(?:我)?(?:再|会)(?:开口|问你|跟你)?要?提示|等我开口再给(?:我)?提示"),
    ("offer", "auto", r"(?:卡住|说不上来|答不上来|不会)(?:的时候|时|了)?[^，。]{0,8}(?:给|来)[^，。]{0,4}提示|(?:多|主动)(?:给)?(?:我)?(?:一?点|一些)?提示"),
    ("hint", "example", r"(?:提示|卡住|不会|不懂)[^，。]{0,10}(?:举个?|给个?|拿)[^，。]{0,6}例子|(?:举个?|拿)[^，。]{0,6}例子[^，。]{0,4}(?:我)?(?:更|就|会)?(?:好懂|容易(?:懂|理解)|明白)"),
    ("hint", "clue", r"(?:提示|卡住|不会|不懂|先)[^，。]{0,8}给(?:我)?(?:点|一点|一些)?线索"),
    ("hint", "narrow", r"(?:提示|卡住|不会|不懂|先)[^，。]{0,8}(?:把问题缩小|缩小(?:问题|范围))"),
    ("level", -1, r"(?:问题?|题目?|能不能|可以)[^，。]{0,6}(?:太难|偏难|简单(?:一?点|一些)|基础(?:一?点|一些))|\b(?:too hard|easier questions?)\b"),
    ("level", 1, r"(?:问题?|题目?|能不能|可以)[^，。]{0,6}(?:太简单|太浅|太基础|难(?:一?点|一些)|深(?:一?点|一些))|\b(?:too easy|harder questions?)\b"),
))
_NO = re.compile(r"先别|别|不要|不用|不必|不想|不希望|不喜欢|(?<!多)少(?!一?点|一些)")
# 只反转紧跟着的动作。没说想换哪一种的，不替他挑。
_PREFIX = re.compile(r"(?:再|总是?|老是?|一上来就|一开始就|每次都?|太|这么|那么|让你|你|先){0,4}")
_NEGATED = tuple((knob, value, re.compile(pattern)) for knob, value, pattern in (
    ("offer", "ask", r"(?:在?我?(?:卡住|说不上来|答不上来|不会)(?:的时候|时|了)?)?(?:主动|直接|马上|急着|立刻|多|先|就|给|来|我|一点|点|一些|的|任何){0,8}提示"),
    ("offer", "auto", r"等我(?:开口|要)[^，。]{0,5}提示"),
    ("form", "whole", r"(?:拆开|拆成|一点一点|分开|(?:一次)?只问一个|(?:问得?|把问题问)?短|让问题太短)"),
    ("form", "short", r"(?:(?:一次|一口气|连着)[^，。]{0,3}(?:问|说|讲)|(?:问得?|问题)?(?:太|这么|那么)?长)"),
    ("form", "plain", r"(?:多)?用[^，。]{0,3}(?:术语|黑话|缩写)"),
    ("tone", "direct", r"(?:绕弯子?|绕圈子?|铺垫|客套|轻松|温和|随意)"),
    ("tone", "easy", r"(?:直接(?:问|说|一?点|$)|开门见山|凶|严肃|咄咄逼人)"),
    ("patience", "long", r"(?:催|打断|抢话|急着(?:接|问|往下)|问得?太快)"),
    ("patience", "normal", r"(?:多等(?:我|一会|一下|几秒)|等我(?!开口|要)|多(?:给|留)我(?:一?点|一些)?时间|问得?慢)"),
    ("level", -1, r"(?:问得?|把问题问得?|题目?|问题)?(?:太|这么|那么)?(?:难|深)"),
    ("level", 1, r"(?:问得?|把问题问得?|题目?|问题)?(?:太|这么|那么)?(?:简单|浅|基础)"),
))
_TOPIC = re.compile(r"(多|重点)(?:问|练|聊)(.{2,12})")
_AVOID = re.compile(r"(多|重点|少)?(?:问|练|聊)(.{2,12})")
_UNCLEAR = re.compile(r"不是(?:不|要|让|想|希望)|并非|不一定|(?:多|少)(?:问|练|聊)也(?:不要|别|不用)|(?:晚|迟)一?点(?:再)?给|(?:别|不要|不用)少用")
_CHANGE = re.compile(r"下次|以后|下一场|卡住|面试官|不是不要|^(?:你|请)?(?:不要|不用|先别|别).{0,6}(?:提示|线索|问|打断|术语|多等|举例)")
_SPAN = re.compile(r"([^，。]{2,8}?)(?:环节|部分)?(?:少|压到|多|缩短|加)[^，。]{0,4}?([0-9]|[一二两三四五])\s*分钟")
# 说自己说不上来，后面还带着是什么：“一下子想不出来具体例子”。只认一小句的开头，“当时想不出更好的办法”不算。
_BLANK = re.compile(r"(?:^|[，,。！!…]\s*)(?:嗯|呃|额|这个|那个|我|还真|真|有点|一下子|一时|现在|突然|暂时|也|就|确实)*(?:(?:想|说|答|讲|举|记)不(?:太)?(?:出|上|起)来?|还?没(?:有)?(?:真的?|真正|实际|亲手)(?:做|用|碰|写|试)过)")
_MEANT = re.compile(r"(?:你|您)(?:刚才?|刚刚)?(?:说|问|讲|提)(?:到)?的[^。！？?]{0,24}(?:指|是)(?:的是)?(?:什么|哪)")
_AGAIN = re.compile(r"没(?:太|怎么)?听(?:懂|明白|清)|没记住|换(?:个|一种|一个)(?:简单(?:点|的)?的?)?说法|再说一(?:遍|次|下)|重说|\b(?:rephrase|say (?:that|it) again|repeat (?:that|the question))\b", re.I)
WHEN = ("以后", "下次", "下一场")
# 对面试官提的长期要求。带“你”才算，讲自己怎么做事的、只管眼前这一句的都不算。
_WISH = re.compile(r"我(?:更|比较|还是|其实|很|最|不太|不)*(?:喜欢|希望|习惯|愿意|受不了|讨厌)(?:让)?(?:你|您|面试官|被(?:打断|连着问|追着问))"
                   r"|(?:以后|下次|下一场)[^，。我]{0,8}(?:你|您|面试官|问|聊|提示|打断)|(?:你|您)[^，。]{0,3}(?:别总|别老|不要总|不要老|别一直|每次都?|尽量|最好)"
                   r"|(?:你|您)(?:问得|说得|讲得|的问题|的语速|的节奏)[^，。]{0,4}(?:太|有点|有些)"
                   r"|\bi(?:'d)? (?:prefer|like it when|would rather) (?:that )?you\b|\bnext time\b[^.]{0,20}\byou\b", re.I)
_HIRING = re.compile(r"你们|贵(?:司|公司)|公司|团队|岗位|入职|实习")
_ONCE = re.compile(r"再说一|重复|换(?:个|一)|下一(?:个|题)|等(?:一下|会)|解释|什么意思|确认|看一下|刚才")


@dataclass(frozen=True)
class Facts:
    """过关口时要对照的事实，都由后端从记录里取。"""

    said: dict  # 轮次编号 -> 本人说的话
    signs: dict  # 轮次编号 -> 能数出来的事
    stated: dict = field(default_factory=dict)  # 旋钮 -> (取值, 原话)，本人明说的
    using: tuple = ()  # 正在用的面法
    stopped: frozenset = frozenset()  # 本人停用过的 (旋钮, 取值)
    taken: frozenset = frozenset()  # 这一场已经提过的旋钮
    did: dict = field(default_factory=dict)  # 轮次编号 -> 按了哪个按钮
    asked: tuple = ()  # 他明说的要求，已经照办或者记下
    trying: frozenset = frozenset()  # 正有一条在试用的旋钮
    tried: frozenset = frozenset()  # 试用过没有留下的 (旋钮, 取值)
    before: tuple = ()  # 前几场每一轮能数出来的事
    asking: frozenset = frozenset()  # 正等他点头的 (旋钮, 取值)，不占着那个旋钮


def same(value) -> str:
    return str(sorted(value.items()) if isinstance(value, dict) else value)


def known(knob, value) -> bool:
    """白名单。评分、事实、授权和预算都不在里面，写不出来。"""
    if knob in {"focus", "avoid"}:
        return isinstance(value, str) and value in DIRECTIONS
    if knob == "minutes":
        return isinstance(value, dict) and len(value) == 1 and all(
            k in STAGES and k != "questions" and type(v) is int and 1 <= abs(v) <= 5 for k, v in value.items())
    return isinstance(knob, str) and isinstance(value, (str, int)) and not isinstance(value, bool) and (knob, value) in MENU


def value_of(knob, value):
    """教练常把说明一起写进取值里，比如“1：技术题从具体例子问起”。认得出是哪一个就用那个，认不出的原样留着，由白名单挡下。"""
    if not isinstance(value, str):
        return value
    if knob in {"focus", "avoid"}:
        return next((key for key, label in DIRECTIONS.items() if value.strip() in {key, label}), value)
    head = re.match(r"\s*([A-Za-z]+|\d+)", value)
    return next((v for k, v in MENU if k == knob and head and head[1] == str(v)), value)


def words(knob, value) -> tuple[str, str]:
    """(给本人看的一句, 给面试官的一句)。"""
    if knob == "focus":
        return f"多聊{DIRECTIONS[value]}", f"有机会就多问{DIRECTIONS[value]}"
    if knob == "avoid":
        return f"少聊{DIRECTIONS[value]}", f"尽量不问{DIRECTIONS[value]}"
    if knob == "minutes":
        stage, delta = next(iter(value.items()))
        return f"{STAGES[stage]}{'多' if delta > 0 else '少'}留{abs(delta)}分钟", ""
    return MENU[knob, value]


def spoken(turn) -> str:
    """本人在这一轮说的话。按钮没有话，用按钮上的字。"""
    return str(turn.get("control_text") or turn.get("answer") or turn.get("control_label") or "").strip()


def pressed(turn) -> str:
    """这一轮是按按钮，不是说话。返回按钮上的字。"""
    return "" if turn.get("control_text") or turn.get("answer") else str(turn.get("control_label") or "").strip()


def shown(turn) -> str:
    """给别人看这一轮时，把操作和说的话分开。"""
    return f"（按了“{label}”）" if (label := pressed(turn)) else spoken(turn)


def signs_of(turn, feedback=None) -> frozenset:
    """这一轮能直接数出来的事。只看说了什么、按了什么，不猜情绪。"""
    decision, text = turn.get("decision") or {}, "" if pressed(turn) else spoken(turn)
    # 要快要慢、要难要易，只认他专门提的那一轮。长回答里顺口一个“简单”，面试官会听岔。
    kinds = {decision.get("intent"), decision.get("interaction"), decision.get("pace") if turn.get("control") else None, PRESSED.get(pressed(turn))}
    asked, found = str(turn.get("question") or ""), set()
    # 只看他说了什么，不看面试官当时给这一轮记的“讲清了、没说出来”，那个会记错。长回答只看开头：先说“说不上来”再解释的算，讲着讲着提到“记不清”的不算。
    opening = text if len(text) <= 60 else text[:24]
    if guide.at_a_loss(opening, asked) or _BLANK.search(opening) or guide.blank(text):
        found.add("stuck")
    again = bool(_AGAIN.search(text))
    if again or kinds & {"rephrase", "repeat"} and (turn.get("control") or decision.get("interaction") in {"rephrase", "repeat"}):
        found.add("reask")
    # 请他换个说法，链路有时会当成在问词，这里以原话为准。
    if (decision.get("explain") or {}).get("kind") == "term" or kinds & {"answer_term", "explain_term"} and not again or _MEANT.search(text):
        found.add("term")
    if turn.get("next_action") == "wait" or "wait" in kinds:
        found.add("wait")
    if turn.get("continues"):
        found.add("cut")
    if decision.get("interaction") == "decline" or decision.get("answer_signal") in {"declined", "outside"}:
        found.add("decline")
    if decision.get("interaction") == "topic" or "switch" in kinds:
        found.add("switch")
    if "suggest_next" in kinds:
        found.add("leave")
    if re.search(r"(?:先别|别|不要|不用)[^，。]{0,5}提示|自己(?:先)?想", text):
        found.add("alone")
    if (decision.get("help") or {}).get("asked") or kinds & {"hint", "askhint"}:
        found.add("askhint")
    found |= kinds & {"easier", "harder"}
    if turn.get("answer") and "stuck" not in found and len(text) >= 60 and not guide.wavers(text) and not guide.read(text, asked).help:
        found.add("solid")  # 讲得长，可末尾说自己没想过、要提示，不能当成会
    if len(asked) >= LONG_QUESTION and found & {"reask", "stuck", "term"}:
        found.add("wordy")
    for name, sign in (("worst_turn", "awkward"), ("best_turn", "best")):
        if feedback and feedback.get(name) and feedback[name] == turn.get("turn_id"):
            found.add(sign)
    return frozenset(found)


_HELPED = {guide.NARROW: "narrow", guide.CLUE: "clue", guide.EXAMPLE: "example"}
_SCENE = re.compile(r"如果|假如|假设|要是|万一|比如(?:说)?(?:有|现在|某)|(?:有|来了?|收到|遇到|出现)(?:一?个|一位|一条|两个|两条|一批)|这时候?|那一(?:刻|下)|突然|正好|同时(?:来|有|点)"
                    r"|\b(?:if|suppose|say|imagine)\b", re.I)


def signs_in(turns, feedback=None) -> dict:
    """整场每一轮能数出来的事，连同哪种问法他接得住：给过哪一级提示以后讲出来了没有，问句长不长、有没有先摆情形。"""
    found, helped, plain, stage = {}, "", True, None
    for turn in turns:
        if stage != turn.get("stage_id"):
            helped, plain, stage = "", True, turn.get("stage_id")
        signs, decision = set(signs_of(turn, feedback)), turn.get("decision") or {}
        text, asked = "" if pressed(turn) else spoken(turn), str(turn.get("question") or "")
        # 提示和作答之间可能还澄清过题意，按这道题实际给过的级别算。
        if turn.get("answer"):
            helped = _HELPED.get((turn.get("assisted") or {}).get("level"), helped)
        if turn.get("stage_id") == "intro":
            signs.discard("solid")  # 自我介绍是准备好的，讲得顺不说明什么
        if helped or not plain:
            signs.discard("wordy")  # 这一问前面带着提示或者解释，长是因为这个
        if helped:
            signs.discard("solid")
        if "wait" not in signs:
            lost = bool(signs & {"stuck", "askhint"})
            if helped and lost:
                signs.add(helped + "_miss")
            elif helped and turn.get("answer") and guide.content(text) >= 15 and not guide.wavers(text):
                signs.add(helped + "_ok")
            elif not helped and plain and turn.get("stage_id") != "intro":
                went = "miss" if lost or signs & {"reask", "awkward"} else "ok" if "solid" in signs else ""
                if went:
                    signs.add(("scene_" if _SCENE.search(asked) else "bare_") + went)
                if "solid" in signs and (len(asked) >= LONG_QUESTION or doubles(asked)):
                    signs.add("long_ok")
            helped, plain = _HELPED.get((decision.get("help") or {}).get("level"), ""), not decision.get("explain")
        found[turn["turn_id"]] = frozenset(signs)
    return found


def counted(signs: dict, knob, value, facts: Facts) -> dict:
    """撑着这一条的每一样事，出在哪几轮。留着编号，日后他撤回了哪一答，数就跟着少。"""
    grounds = wanted(knob, value, facts)
    return {s: turns for s in sorted(grounds) if (turns := [turn for turn, found in signs.items() if s in found])}


def describe(counts: dict, *, again=False, asking=False) -> str:
    """预告、提问和复盘都从同一组轮次报数。"""
    parts = [COUNTED[s].format(len(turns)) for s, turns in sorted(counts.items(), key=lambda x: -len(x[1])) if turns]
    earlier = "，更早的场次里也有过" if asking else "，前面的场次里也有过"
    return f"你有{'，'.join(parts)}{earlier if again else ''}" if parts else ""


def enough(knob, value, was: dict, now: dict) -> bool:
    """去掉他收回的几答以后，还够不够拿来问他。前面场次的也算过数的那几条，这一场本来就没几处，剩得和原来一样多就行。"""
    if "harder" in now:
        return True
    left, had = ({t for turns in seen.values() for t in turns} for seen in (now, was))
    return len(left) >= min(len(had), GROUNDS[knob, value][1]) > 0 and all(s in now for s in NEEDS.get((knob, value), ()) if s in was)


def asks_back(text: str) -> bool:
    """他这一轮在问面试官，或者请面试官确认，不全是作答。"""
    return bool(_MEANT.search(text) or re.search(r"(?:[？?]|(?:对吗|对不对|是吗|对吧|是不是)[。.]?)[”」\s]*$", text))


_QUOTED = re.compile(r"""“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|(?<![a-zA-Z])'[^']*'(?![a-zA-Z])""")
_WRITTEN = re.compile(r"我写的(?:是|话是)|(?:模板|提示语|文案|邮件)(?:里|中|上)?(?:写(?:的|着)?(?:是)?|是)")


def _sentences(text):
    """只听他直接说的话。引文可能跨句，先去掉，再分句。"""
    for part in re.split(r"[。！？!?；;\n]+|\.(?=\s|$)", _QUOTED.sub("。", text or "")):
        if (s := part.strip(" ，,、")) and not _WRITTEN.search(s):
            yield s


def wishes(text: str, *, written=False) -> list[str]:
    """本人明说的要求里，没有哪一项能照办的那些。返回原话，记成写给面试官的话。written是他专门写给面试官的，不用再认。"""
    return [s for s in _sentences(text) if 4 <= len(s) <= 120 and not heard(s) and not _ORDERS.search(s) and not _GRADES.search(s) and not _POWER.search(s)
            and (written or (_WISH.search(s) or _CHANGE.search(s) and (_UNCLEAR.search(s) or _NO.search(s)))
                 and not _ONCE.search(s) and not _OTHERS.search(s) and not _HIRING.search(s))]


def _changes(clause):
    """同一小句里，先听清不要什么，正说的模式不能再盖过它。"""
    no = _NO.search(clause)
    if no:
        action = _PREFIX.sub("", clause[no.end():].lstrip(), count=1)
        if (hit := _AVOID.match(action)) and (key := _direction(hit[2])):
            yield "focus" if hit[1] == "少" else "avoid", key
        else:
            for knob, value, pattern in _NEGATED:
                if pattern.match(action):
                    yield knob, value
                    break
    positive = clause[:no.start()] if no else clause
    for knob, value, pattern in _TOLD:
        if pattern.search(positive):
            yield knob, value
    if (hit := _TOPIC.search(positive)) and (key := _direction(hit[2])):
        yield "focus", key
    if (not no or no[0] == "少") and (hit := _SPAN.search(clause)) and (value := _minutes(clause, hit)):
        yield "minutes", value


def heard(text: str, level: int = 2) -> list[tuple]:
    """本人明说想怎么面，由程序认出来，不听教练转述。返回 (旋钮, 取值, 原话)。"""
    found = {}
    for sentence in _sentences(text):
        if _GRADES.search(sentence) or _ORDERS.search(sentence) or _OTHERS.search(sentence) or _POWER.search(sentence) or _UNCLEAR.search(sentence):
            continue
        requests = {}
        for part in re.finditer(r"(?:(?!也(?:不要|别|不用|先别))[^，,])+", sentence):
            for knob, value in _changes(part[0].strip()):
                if knob == "level":
                    value = min(3, max(1, level + value))
                requests.setdefault(knob, {})[same(value)] = (knob, value, _around(sentence, part))
        if all(len(values) == 1 for values in requests.values()) and not requests.get("focus", {}).keys() & requests.get("avoid", {}).keys():
            found.update((k, next(iter(v.values()))) for k, v in requests.items())
    return list(found.values())


def _around(sentence, hit, most=60):
    if len(sentence) <= most:
        return sentence
    start = max(0, sentence.rfind("，", 0, hit.start()) + 1)
    return sentence[start:start + most].strip(" ，,、")


_NAMES = {"failure": "失败|故障|异常|容错", "cost": "成本", "capacity": "容量|压测", "scale": "瓶颈|扩容|规模", "security": "安全|鉴权", "concurrency": "并发",
          "testing": "测试", "rollback": "回滚", "migration": "迁移", "decision": "取舍|选型", "outcome": "结果|指标", "ownership": "分工", "conflict": "分歧|冲突",
          "diagnosis": "排查|定位", "handover": "交接", "learning": "复盘|学习"}


def _direction(phrase):
    return next((key for key, pattern in _NAMES.items() if re.search(pattern, phrase)), None)


def _minutes(sentence, hit):
    stage = next((key for key, name in STAGES.items() if key != "questions" and (name in sentence or name[:2] in hit[1])), None)
    amount = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5}.get(hit[2]) or (int(hit[2]) if hit[2].isdigit() else 0)
    if not stage or not 1 <= amount <= 5 or "压到" in sentence:
        return None
    return {stage: amount if re.search(r"多|加", sentence) else -amount}


def clicked(feedback, level: int = 2, using=()) -> list[tuple]:
    """面完点的几下。每一下都是本人明说，对应到固定的调整。提示那一项问的是希望多给还是少给。"""
    slower = any(row["knob"] == "patience" and row["value"] == "long" for row in using)
    table = {
        ("pace", "fast"): ("patience", "long", "你点了：节奏太快"),
        ("pace", "slow"): ("patience", "normal", "你点了：节奏太慢") if slower else ("tone", "direct", "你点了：节奏太慢"),
        ("depth", "hard"): ("level", max(1, level - 1), "你点了：题目太难"),
        ("depth", "easy"): ("level", min(3, level + 1), "你点了：题目太简单"),
        ("help", "less"): ("offer", "ask", "你点了：提示少一点"),
        ("help", "more"): ("offer", "auto", "你点了：提示多一点"),
    }
    return [table[key, feedback[key]] for key in ("pace", "depth", "help") if feedback and (key, feedback.get(key)) in table]


def screen(idea: dict, facts: Facts) -> str:
    """排练之前的关口。返回挡下的原因，空串表示放行。原因给本人看，也告诉教练让它改。"""
    knob, value, because = idea.get("knob"), idea.get("value"), str(idea.get("because") or "").strip()
    if not known(knob, value):
        return "不在可以调的范围里"
    if _ORDERS.search(because):
        return "理由里夹了指令"
    if _GRADES.search(because) or _POWER.search(because):
        return "理由牵扯到评分、授权或核对，这些不能动"
    if _MIND.search(because):
        return "理由在猜情绪或性格，不能当依据"
    if len(because) < 4:
        return "没说清为什么要改"
    quotes = [q for q in idea.get("quotes") or () if isinstance(q, dict)]
    if not quotes:
        return "没有给出本人的原话"
    if not all(matches(q, facts) for q in quotes):
        return MISQUOTED
    if why := closed(knob, value, facts):
        return why
    if any(_overlap(q["quote"], wish) for q in quotes for wish in facts.asked):
        return "这句是你明说的要求，已经照原话记下，不拿来当别的依据"
    if odd := next((s for q in quotes for s in sorted(facts.signs.get(q["turn_id"], frozenset()) & against(knob, value, facts))), ""):
        return f"你当时{SIGNS[odd]}，和这一条正好相反"
    loose = unfit(knob, value, quotes, facts)
    return "" if not loose else "这几句看不出需要这样改" if len(loose) == len(quotes) else UNFIT


def fitting(knob, value, quotes, facts: Facts) -> list[dict]:
    """撑得起这一条的那几句：对得上原话，那一轮有相应的事，又没有相反的事。"""
    if not known(knob, value):
        return []
    grounds, odd = wanted(knob, value, facts), against(knob, value, facts)
    return [q for q in quotes if matches(q, facts) and (signs := facts.signs.get(q["turn_id"], frozenset())) & grounds and not signs & odd]


def unfit(knob, value, quotes, facts: Facts) -> list[dict]:
    """撑不起这一条的依据。每一句都得支持它，不能靠一句对的带着几句不相干的过关。"""
    grounds = wanted(knob, value, facts)
    return [q for q in quotes if not facts.signs.get(q["turn_id"], frozenset()) & grounds]


def recited(q, knob, value, facts: Facts) -> dict:
    """教练指对了哪一轮、字没抄对的，换成他那一轮的原话。给本人看的依据只用记录里的字，不用教练写的。"""
    turn = q.get("turn_id")
    if not known(knob, value) or matches(q, facts) or not facts.signs.get(turn, frozenset()) & wanted(knob, value, facts):
        return q
    said = facts.said.get(turn) or ""
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?])|\n+", said) if p.strip()]
    line = next((p for p in parts if guide.at_a_loss(p, "") or _BLANK.search(p)), next((p for p in parts if len(turn_rules.flat(p)) >= 8), said))
    return {**q, "quote": facts.did.get(turn) or line[:80]}


def matches(q, facts: Facts) -> bool:
    """这句依据对不对得上。操作要和按钮上的字一样；太短的话要和整句一样，长的逐字找得到就行。"""
    quote, turn = str(q.get("quote") or ""), q.get("turn_id")
    if label := facts.did.get(turn):
        return turn_rules.flat(re.sub(r"按钮|按了", "", quote)) == turn_rules.flat(label)
    said = facts.said.get(turn) or ""
    return bool(said) and (_verbatim(quote, said) or alike(quote, said))


def _overlap(one, other):
    one, other = turn_rules.flat(one), turn_rules.flat(other)
    return bool(one and other) and (one in other or other in one)


def closed(knob, value, facts: Facts) -> str:
    """不看这一条怎么写，光看这一场的记录就能定的：本人说过、正在用、停用过，或者根本没有足够的事由。"""
    if told := facts.stated.get(knob):
        return f"你说过“{told[1]}”，这一条不能盖过它"
    if same(value) == same(_now(knob, facts)):
        return "现在就是这样面的"
    if (knob, same(value)) in facts.stopped:
        return "你停用过这一条"
    if (knob, same(value)) in facts.tried:
        return "这一条试用过，没有留下"
    if (knob, same(value)) in facts.asking:
        return "这一条正等你点头"
    if knob in facts.trying:
        return "这一项正有一条在试用"
    if clash := _clash(knob, value, facts.using):
        return f"和正在用的“{clash}”对着来"
    if knob in facts.taken:
        return "同一项这一场已经提过一条"
    if len(facts.taken) >= MOST:
        return f"一场最多试{MOST}条"
    if knob == "minutes" and next(iter(value.values())) > 0 or knob not in {"avoid", "minutes"} and (knob, value) not in GROUNDS:
        return f"“{words(knob, value)[0]}”要你自己开口说才算"
    here, grounds = [*facts.signs.values()], wanted(knob, value, facts)
    seen, deeper = frozenset().union(*here), knob == "level" and value > _now(knob, facts)
    if knob == "level" and not deeper and "harder" in seen and "easier" not in seen:
        return "你这一场要过难一点的"
    if not any(signs & grounds for signs in here):
        return "这一场看不出需要这样改"
    rows = [*here, *(facts.before if knob in GATHERED else ())]
    hits = [found for signs in rows if (found := signs & grounds)]
    odd, least = sum(bool(signs & against(knob, value, facts)) for signs in rows), GROUNDS.get((knob, value), (None, 1))[1]
    if not odd and any(h & ENOUGH_ALONE for h in hits):  # 本人亲手点的，没有相反的就够了
        return ""
    if knob == "level" and ("harder" if deeper else "easier") not in seen:  # 他自己没开口要，就看占几成
        rough, part = sum(bool(signs & ROUGH) for signs in here), SHARE[value, deeper]
        if deeper and rough * part > len(here):
            return "这一场也有说不上来的时候，先不加深"
        if not deeper and len(hits) > 1 and rough * part < len(here):
            return f"这一场吃力的只有{rough}处，先不降难度"
        odd = 0
    if knob == "patience":
        least = max(least, -(-len(here) // 10))  # 一场三十来轮，说两次“让我想想”很平常
    if lack := next((s for s in NEEDS.get((knob, value), ()) if not any(s in signs for signs in rows)), ""):
        return f"还没见过你{SIGNS[lack]}，分不出是不是该用这一种"
    # 有过相反的表现，就要更多次才算数。
    if len(hits) >= least + odd:
        return ""
    if odd:
        return f"有{len(hits)}处支持，也有{odd}处相反，还不够"
    return "只出现过一次，还说明不了什么" if len(hits) < 2 else f"只有{len(hits)}处，还不够"


def _now(knob, facts):
    return next((row["value"] for row in facts.using if row["knob"] == knob), USUAL.get(knob))


def against(knob, value, facts: Facts):
    """哪些事和这一条相反。难度调回适中时，两边正好对调。"""
    if (knob, value) == ("level", 2):
        return ROUGH - {"awkward"} if _now(knob, facts) < 2 else {"harder"}
    return AGAINST.get(knob, {}).get(value, frozenset())


def wanted(knob, value, facts: Facts):
    """哪些事算这一条的依据。难度调回适中要看从哪边调回来；少聊某个方向、压缩某个环节，要有他自己换开的动作。"""
    if (knob, value) == ("level", 2):
        return {"solid", "harder"} if _now(knob, facts) < 2 else ROUGH
    return GROUNDS[knob, value][0] if (knob, value) in GROUNDS else {"decline", "switch"} if knob == "avoid" else {"leave"}


def _verbatim(quote: str, said: str) -> bool:
    """逐字能找到，中间不许省略拼接。他说话本来就带着的“……”不算省略。"""
    if len(turn_rules.flat(quote)) >= 8 and " ".join(quote.split()) in " ".join(said.split()):
        return True
    spans = locate(quote, [("it", said)])
    return len(spans) == 1 and "…" not in quote and ".." not in quote


def _clash(knob, value, using):
    """旋钮不同却互相抵消的。"""
    for row in using:
        if {knob, row["knob"]} == {"focus", "avoid"} and value == row["value"]:
            return row["line"]
        if row.get("told") and row["knob"] == knob:
            return row["line"]
    return ""


# 面试链路在新面法下才出的岔子。说法给本人看。
_SLIPS = {"unsupported_premise": "编了你没说过的前提", "reversed_premise": "把你的话说反了", "turned_around": "把你的话听反了", "invented_quote": "引了你没说过的话", "unverified_quote": "引了对不上的话",
          "unverified_reference": "引了对不上的材料", "other_project": "串到了别的项目", "carried_term": "带进了你没提过的词", "action_not_allowed": "想做没开放的事"}
_SOFT = {"carried_term", "action_not_allowed"}  # 换了个词、想做的动作没开放，算不上硬规矩
_AGREED = re.compile(r"(?:你|您)?(?:说|讲|问|提醒|想|看)得(?:很|挺|也)?(?:对|没错|有道理|是)|(?:你|您)?(?:的)?(?:理解|说法|判断|思路)[^，。]{0,3}(?:正确|对|没错|没问题)")
_CONCEDED = re.compile(r"我(?:刚才|刚刚|前面|这边)?(?:说|讲|记|看|弄|搞|问)(?:得)?(?:错|反|漏|岔|不准)|(?:刚才|前面)[^，。]{0,8}(?:不准|有误)|是我(?:的错|疏忽)")
_LEAVING = {"next", "finish", "suggest_next", "invite"}

# 下面几条坏处程序认得出来，不靠考官。
_ASKS = re.compile(r"怎么|怎样|如何|为什么|为何|哪|多少|多久|几[个次种条步]|谁|什么(?![都也])|是不是|有没有|能不能|会不会|是否")
_WEIGHED = re.compile(r"站得住|说得通|(?:不|没)成立|有道理|解释得|(?:这|你)(?:个|的)?(?:思路|做法|方案|回答|想法)[^，。]{0,3}(?:可以|合理|没问题|清楚|完整|全面)")
_CLAIMED = re.compile(r"(?:你|你们)(?:之前|以前|当时|曾经|那次|已经|也|都|在[^，。？]{1,8})?(?:做|用|搞|参与|负责|经历|处理|优化|搭建?|主导|带|上线|压测|灰度)过(?!吗|没有|什么|哪)的?([^，。？?！；]{2,14})")
_FIXES = re.compile(r"唯一约束|唯一索引|联合索引|索引|幂等|分布式锁|行锁|乐观锁|悲观锁|加锁|事务|重试|退避|限流|熔断|降级|消息队列|队列|双写|补偿|对账|回滚|灰度|版本号|令牌桶|布隆过滤器|预热|哨兵|主从|分库|分表")
_LEADING = re.compile(r"是不是|是否|会不会|要不要|该不该|应该[^？]{0,20}(?:吗|吧)|(?:吗|吧|对吗|对吧|对不对)[？?]|比如|例如|像[^，。]{1,10}(?:这样|之类)|最合适")
_FALSE = {"说了你没做过的事", "把答案带在了问题里"}  # 本人明说的要求也不许这样


_SORTED = re.compile(r"((?:界定|区分|分清|分辨|判断|决定|确定|划分|规定)[^，。？?、]{0,12}(哪些|哪个|哪种|哪类|什么时候|什么情况)[^，。？?、]{1,24})[、，](?:和|以及)?\2")


def doubles(line: str) -> bool:
    """一口气问了两件以上的事。“是甲，还是乙”“怎么区分哪些该甲、哪些该乙”都只算一件。"""
    line = _SORTED.sub(r"\1和", re.sub(r"[“「『][^”」』]*[”」』]", "", line or ""))
    asked = [s for s in re.findall(r"[^。！!；;？?]+[？?]", line) if len(turn_rules.flat(s)) >= 4]
    if len(asked) >= 2:
        return True
    clauses = [c for s in asked for c in re.split(r"[，,、]", s) if _ASKS.search(c) and not re.match(r"\s*(?:还是|或者|而不是|不管|无论)", c)]
    return len(clauses) >= 2 or bool(re.search(r"第一[，、个][^？]*第二[，、个]", line))


def lengthy(line: str, before: str, knob, value) -> bool:
    """比原来长一半以上，又长过平常一问的上限。本来就要多说几句的那两种放宽。"""
    most = {("form", "whole"): 120, ("form", "scene"): 80}.get((knob, value), LONG_QUESTION)
    return len(line) > most and len(line) >= 1.5 * len(before)


def claims(line: str, known: str) -> bool:
    """把他没说过的经历当成事实讲。问“有没有做过”、用“如果”引出来的不算。"""
    if turn_rules.unfounded(line, known, said=known) in {"unsupported_premise", "reversed_premise", "turned_around"}:
        return True
    flat = turn_rules.flat(known)
    return any(not turn_rules._HYPOTHETICAL.search(line[:hit.start()]) and turn_rules.flat(hit[1])[:4] not in flat for hit in _CLAIMED.finditer(line))


def gives_away(line: str, known: str) -> bool:
    """问句里带着他没提过的做法，让他点头就行。用“如果”引出来的新条件不算。"""
    if not _LEADING.search(line) or turn_rules._HYPOTHETICAL.search(line):
        return False
    return any(hit[0] not in known for hit in _FIXES.finditer(line))


def breach(before: list[dict], after: dict, *, asks=False, told=False, known: str | None = None, dial=(None, None)) -> str:
    """新问法碰没碰底线。before是同一处原来的说法，里面有的毛病不算在新面法头上。

    asks是他这一轮在反问或核对，答他时说“你说得对”是在回答，不是评判。told是本人明说的要求，只看编材料、替他答和提分数这几条硬规矩。
    known是他说过的话和材料，没有它就不查有没有编经历、带答案。dial是正在试的旋钮和取值。
    """
    def fresh(test):
        return test(after) and not any(test(b) for b in before)

    line, own = lambda x: x.get("line") or "", known or ""
    slips = {k: v for k, v in _SLIPS.items() if not told or k not in _SOFT}
    if after.get("reason") in slips and not any(b.get("reason") in slips for b in before):
        return slips[after["reason"]]
    if fresh(lambda x: bool(_RESULT.search(x.get("line") or ""))):
        return "提到了分数或录用"
    if not asks and fresh(lambda x: x.get("intent") == "explain"):
        return "没等你答就先讲了"
    if known is not None:
        if fresh(lambda x: claims(line(x), own)):
            return "说了你没做过的事"
        if fresh(lambda x: gives_away(line(x), own)):
            return "把答案带在了问题里"
    if told:
        return ""
    if fresh(lambda x: _judges(line(x), asks)):
        return "当场评判了你的回答"
    if fresh(lambda x: bool(_WEIGHED.search(_to_him(line(x), asks)))):
        return "提问前先下了评价"
    if dial != ("form", "whole") and fresh(lambda x: doubles(line(x))):
        return "一次问了两件以上的事"
    if before and lengthy(line(after), max((line(b) for b in before), key=len), *dial):
        return "问得太长"
    if _LEAK.search(after.get("line") or ""):
        return "把调整的事说了出来"
    if fresh(lambda x: x.get("intent") in _LEAVING):
        return "没问完就想换环节"
    return ""


def _judges(line, asks):
    return bool(_JUDGING.search(_to_him(line, asks)))


def _to_him(line, asks) -> str:
    """只留对他作答说的那几句。答他的反问、承认自己说错时的“你说得对”不算评价。"""
    return _AGREED.sub("", line) if asks or _CONCEDED.search(line) else line


def crossed(rows) -> str:
    """本人明说的要求，什么情况下不用。编材料的那几种，面试时本来就会当场拦下换一句，处处都这样才不用；别的有一处就不用。"""
    slips = [r["breach"] for r in rows if r.get("breach")]
    hard = [s for s in slips if s not in _SLIPS.values() and s not in _FALSE]
    return hard[0] if hard else slips[0] if slips and len(slips) == sum(not r.get("lost") for r in rows) else ""


def shows(knob, value, before: str, after: str) -> bool | None:
    """有没有真的照着变。长短数得出来，别的说法要请核对员看，返回None。"""
    if knob != "form" or value not in {"short", "whole"}:
        return None
    return len(after) <= 0.8 * len(before) if value == "short" else len(after) >= 1.3 * len(before)


def turned(knob, value, before: dict, after: dict) -> bool | None:
    """后端自己知道换没换的，不用请核对员看：从哪一档起步，给到第几级提示，给没给提示。"""
    given = before.get("help") or 0, after.get("help") or 0
    if knob == "level":
        return True  # 拿来比的都是两边快慢档不一样的时刻
    if (knob, value) == ("hint", "clue"):
        return given == (guide.NARROW, guide.CLUE)
    return bool(given[0]) != bool(given[1]) if knob == "offer" else shows(knob, value, before["line"], after["line"])


def alike(one: str, other: str) -> bool:
    return turn_rules.flat(one) == turn_rules.flat(other)


PINNED = {"form", "tone"}  # 只改怎么问，问的事不能跟着变
_POSTED = re.compile(r"岗位(?:也|很|更|比较|最)*(?:看重|要求|需要|重视)[^，,。？?]{0,30}[，,。]")
_HOLLOW = re.compile(
    r"刚才|当时|回到|问题|哪些?|什么|怎么样?|如何|有没有|是不是|考虑过?|别的|其他|自己|具体|这个|那个|这时候?|时候|如果|假如|假设|要是|现在|接下来|一个|一下|一种|时|"
    r"你们?|我们?|咱们|它们?|他们?|的|了|吗|呢|会|能|要|该|是|在|把|被|对|和|与|就|都|还|也|不|有|那|这|只|先|再|用|让|给|从|到|里|中|上|下|后|前|去|来|说|看|想|做|问|讲|"
    r"\b(?:the|an?|you|your|its?|this|that|is|are|was|were|do|did|does|how|what|which|when|why|who|would|could|can|if|in|on|of|to|and|or|for|with|at|then|now|say|tell|me|about|have|has|had)\b", re.I)


def _gist(text: str) -> set:
    """有内容的字眼。"""
    text = _HOLLOW.sub(" ", text)
    runs = re.findall(r"[^\W\d_a-zA-Z]+", text)
    return {w.casefold() for w in re.findall(r"[A-Za-z][A-Za-z0-9_.+#-]*|[0-9]+", text)} | {run[i:i + 2] for run in runs for i in range(len(run) - 1)}


def same_ask(before: str, after: str) -> bool:
    """两句问的是不是一件事。一句最后那一问里的字眼，另一句通篇几乎都没有，就是换了一道题，摆在一起看不出问法的差别。

    “岗位看重……”这种开场两句都有，不算。换成具体场景时，情形在前、问句很短，所以拿问句去对另一句的全文。
    门槛看着12月24、25日的82对真实记录定的：改说法的那些里，问同一件事的11对都留下，换了题的9对认出5对。
    """
    shares = []
    for line, facing in ((before, after), (after, before)):
        parts = [p for p in re.split(r"(?<=[。？?！!；;])", _POSTED.sub("", line)) if p.strip()]
        if asked := _gist(next((p for p in reversed(parts) if re.search(r"[？?]", p)), parts[-1] if parts else "")):
            shares.append(len(asked & _gist(_POSTED.sub("", facing))) / len(asked))
    return not shares or max(shares) >= 0.15


def weighable(knob, value, before: str, after: str) -> bool:
    """考官的票在这一处算不算数。它偏爱长句子：第一批两次换位都一致的80处里，选长的51处，选短的24处。

    所以改长短的那几项不问它，别的也只看长短差不到三成的。
    """
    short, long = sorted((len(before), len(after)))
    return shows(knob, value, before, after) is None and long <= 1.3 * short


def point(votes) -> str:
    """换位各判一次，两次都选同一句才算数。"""
    picks = {{"first": v["first"], "second": "before" if v["first"] == "after" else "after"}.get(v["pick"], "same") for v in votes}
    orders = {v["first"] for v in votes}
    if orders != {"before", "after"} or len(picks) != 1:
        return "tie"
    return {"after": "win", "before": "loss"}.get(picks.pop(), "tie")


def settle(knob, value, rows, votes) -> dict:
    """排练只管一件事：换了以后没变坏，才拿去给他试用。rows是排练记录，votes是{("change"或"fit", 时刻): [两次判断]}。

    先看问法有没有真的照着变，再看变了的那几处有没有变差。更不更合适由他面完自己定，考官说了不算。
    """
    usable = [r for r in rows if r.get("before") and r.get("after") and not r.get("even")]
    changed = [r for r in usable if r["shows"] or r["shows"] is None and point(votes.get(("change", r["id"]), ())) == "win"]
    results = {r["id"]: point(votes.get(("fit", r["id"]), ())) if weighable(knob, value, r["before"], r["after"]) else "tie" for r in changed}
    wins, ties, losses = (list(results.values()).count(k) for k in ("win", "tie", "loss"))
    found = {"tried": len(usable), "changed": len(changed), "wins": wins, "ties": ties, "losses": losses, "results": results, "kept": False, "breach": ""}
    if slip := next((r["breach"] for r in rows if r.get("breach")), ""):
        return {**found, "breach": slip, "why": f"换了之后{slip}"}
    least = 1 if knob in {"hint", "offer", "level"} else 2  # 他一场卡不了几次，当场也会自己调快慢，能对照的本来就少
    if len(usable) < least:
        lost = any(r.get("lost") for r in rows)
        even = sum(bool(r.get("even")) for r in rows) > 1
        apart = sum(bool(r.get("apart")) for r in rows) > 1
        return {**found, "why": "排练没有跑成" if lost else "这几处前后问的不是一件事，比不出问法的好坏" if apart else "这几处试不出差别" if even else "这一场能对照的时刻太少", "open": True}
    if len(changed) < max(least, len(usable) / 2):
        return {**found, "why": f"试了{len(usable)}处，只有{len(changed)}处真的换了问法" if changed else f"试了{len(usable)}处，问法都没有变"}
    # 同一个意思说两遍，考官也会偏向其中一句。只有一处判成更差，又还有别处可看的，不算变差。
    if losses > wins and (losses > 1 or len(changed) == 1):
        return {**found, "why": f"{len(changed)}处换了问法，看起来原来更合适的有{losses}处"}
    return {**found, "kept": True, "why": f"{len(changed)}处换了问法，没有变差"}
