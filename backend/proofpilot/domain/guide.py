"""他在问、说不上来、或想换个快慢时，这一轮怎么接。

这里只认发言和定级别，措辞由面试官当场说。词面说得明白才在这里定下来，拿不准的交给同一次模型调用判断；
只要他讲出了自己的内容，就先当作答留住。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NARROW, CLUE, EXAMPLE = 1, 2, 3
LEVELS = {"narrow": NARROW, "clue": CLUE, "example": EXAMPLE}
SHALLOW = {"intro", "match"}  # 问的是他这个人，没有答案可讲，只能帮他缩小范围
SPOKEN_LIMIT = 100  # 念出来约二十秒

_HAN = re.compile(r"[一-鿿]")
_BREAK = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)\s+")
_COMMA = re.compile(r"[，,、：:]|\s{2,}")
_END = re.compile(r"[。！？!?；;，,、：:.…~\s]+$")

# 开口前的客气话和口头语，去掉以后再看他到底说了什么。
_FILLER = re.compile(
    r"^(?:(?:嗯+|呃+|额+|啊+|哦+|唔+|那个?|就是(?!说)|然后|不好意思|抱歉|对不起|面试官|老师|您好|你好|其实|老实说|说实话|讲真|"
    r"没(?:太)?(?:听)?(?:懂|明白)|请问(?:一下)?|(?:我)?(?:想|先|再)?问(?:一下|一句|下|个问题)|想请教(?:一下|下)?|等等|等一下|稍等|没事|好的?|行|可以|"
    r"ok|okay|um+|uh+|well|so|sorry|hmm+|please|actually|honestly|to be honest)[，,。.\s]*)+", re.I)

_WHO = r"(?:还是|仍然|这(?:个|块|题|道题|一?块|部分|方面|点|些)?|那(?:个|块|题|道题|部分)?|我|一时|暂时|现在|目前|确实|实在|真的?|可能|有点儿?|还|也|都|就|完全|一下子|突然|后面|接下来|再往下|剩下的?|具体|其他的?)"
_HOW = r"(?:(?:这|那)(?:个|块|题|道题|部分|种题?)|(?:该|要|应该)?(?:怎么|如何|咋|从哪(?:儿|里)?)(?:答|回答|说|讲|处理|办|做|弄|开口|开始|下手|解释|想)?|(?:该)?(?:说|答|讲)(?:什么|啥))"
_STUCK = re.compile(
    rf"(?:[\w]{{1,10}}(?:这块|这个|这部分|方面|这一块))?{_WHO}*"
    rf"(?:不(?:太|大|是很|怎么|是特别)?(?:知道|清楚|记得|了解|熟悉|会|懂|确定|明白)(?:{_HOW})?"
    rf"|(?:答|说|讲|想|回答)不(?:太)?(?:上来|出来|出|起来|到|好|上)|没(?:有)?(?:什么|啥)?(?:思路|头绪|想法|概念|想过|想好|印象)"
    r"|(?:给)?忘(?:了|记了)|记不(?:太)?(?:清楚?|得|住|起来)|卡(?:住|壳)|(?:懵|乱)|(?:太|好|有点|挺)难|脑子.{0,5}(?:空白?|乱|转不过来)|一片空白)了?"
    r"(?:啊|呀|吧|呢|诶|哎|哈)?", re.I)
# 单独一句“不会”，要看问的是什么。问会不会、有没有，它就是答案。
_WONT = re.compile(r"(?:应该|肯定|一般|当然|那|是|也)*不会(?:的|了|吧|啊|呀|哦)*|(?:no|nope)", re.I)
_YES_NO = re.compile(r"(\w)不\1|有没有|是否|能否|会否|(?:吗|么|嘛)[？?。\s]*$|还是[^，。？?]{1,20}[？?]\s*$"
                     r"|(?:^|[.,;!?] ?|\b(?:and|but|so) )(?:do|does|did|is|are|was|were|will|would|can|could|should|has|have)\b[^?]*\?\s*$", re.I)
_TELL_ME = re.compile(r"(?:能|可以|方便|愿意|要不)[^，。？?]{0,24}(?:说|讲|聊|谈|举|解释|描述|介绍|展开|还原)[^，。？?]{0,8}(?:吗|么)?[？?]?$"
                      r"|\b(?:can|could|would) you (?:please )?(?:tell|give|walk|describe|explain|share|talk)\b", re.I)
_STUCK_EN = re.compile(
    r"(?:but )?(?:i'?m |i )?(?:just |really |honestly |still |also )*(?:(?:do not|don'?t|can'?t|cannot) (?:really |quite )?(?:know|remember|recall|think of (?:it|anything))(?: (?:how|what|where)\b[\w\s']{0,30}| that| this)?"
    r"|(?:have )?no (?:idea|clue)|(?:am )?not (?:really |too |quite )?(?:sure|familiar)(?: (?:about|with|on|how)\b[\w\s']{0,30})?|(?:am )?stuck|(?:am )?drawing a blank|my mind(?:'?s| is| went) blank)", re.I)
# “没做过”“不归我”是在说事实，不带路，换个方向。
_NOT_MINE = re.compile(r"没(?:有)?(?:做|接触|参与|用|碰|负责|经历|写|学)过?|不(?:是我|归我|负责)|(?:同事|队友|别人)(?:做|写|负责)|不(?:方便|想|愿意)"
                       r"|\b(?:never|haven'?t|didn'?t (?:do|work|own)|not my|rather not|not comfortable)\b", re.I)

# 只说自己没做过、不方便讲，后面没有别的内容。
_NEVER = re.compile(
    rf"(?:{_WHO}|自己|本人|以前|之前|平时|其实|从来|在?(?:公司|学校|项目)里?|(?:这|那)方面)*(?:没(?:有)?(?:怎么|真正|实际|亲自|太)?(?:(?:做|接触|参与|经历|学|了解|研究|遇到|用|碰)(?:过|到)|参与|接触)[^，。]{{0,12}}"
    r"|没(?:有)?(?:什么|太多|相关|这方面的?|这块的?|实际)*(?:的)?(?:经验|经历|了解|研究)|不(?:太)?(?:方便|想|愿意)(?:多)?(?:说|讲|聊|谈|透露|回答)?(?:这个|这块|了)?|不归我(?:管|负责)?|不是我(?:做|负责|写)的?)(?:啊|呢|吧|了)?"
    r"|(?:i'?(?:ve| have) )?never (?:really )?(?:done|used|tried|worked (?:on|with))\b.{0,40}|(?:i'?d )?rather not(?: .{0,30})?", re.I)
_REFUSED = re.compile(r"不(?:太)?(?:方便|想|愿意)|rather not", re.I)
# 没有更多要说的了。“没有其他的处理”说的是程序，不算。
_OVER = re.compile(
    r"(?:[^，。]{0,8}[这那](?:块|个|部分|题))?(?:我|目前|暂时|大概|基本|差不多|应该|也|真的?|就)*(?:没有?(?:什么|啥)?(?:别的|其他的?|更多的?)?(?:要|想|可以?|需要)?(?:补充|说|讲)的?|没有?(?:别的|其他的?|更多的?)|没有?了"
    r"|(?:只有|就是?|只)(?:这些|这么多|这样)|(?:说|讲)完了?|(?:已经|刚才|前面)?(?:答|说|讲)过(?:好)?[^，。]{0,4}(?:遍|次))(?:了|吧|啊|呢)*"
    r"|(?:that'?s (?:all|it)|nothing (?:else|more)(?: to add)?)(?: .{0,20})?", re.I)

_THIRD = r"用户|客户|系统|页面|前端|后端|接口|弹窗|程序|模型|服务|按钮|同事|队友|领导|组长|老师|产品|他|她|它"
_HINT = re.compile(
    r"(?:给|来|要|求|有(?:没有)?|需要|想要)[^，。]{0,5}(?:点|个|些|条)?(?:提示|线索|思路|启发|方向)|提示(?:一下|下|我|一?点)|(?:引导|点拨|带)(?:一下|我|下)|帮我(?:理|捋|想)"
    r"|\b(?:give me|any|a|some|small|get a) (?:a |small |little )?(?:hints?|clues?|pointers?|nudge)\b|help me (?:out|start|think)|point me in", re.I)
_TELL = re.compile(
    r"(?:直接|干脆|你就|就)(?:告诉|跟|给|讲|说)(?:我)?(?:讲|说)?(?:答案|吧|怎么|一下|了)|告诉我(?:答案|吧|怎么)|公布答案|(?:正确|标准)?(?:答案|做法)(?:到底)?是(?:什么|啥)"
    r"|(?:还是)?你(?:来|直接)?(?:讲|说)(?:讲|说)?(?:答案|吧)|(?:给我)?讲(?:讲|一下)(?:答案|正确)"
    r"|\b(?:just |please )?tell me(?: the answer| how)?$|what(?:'s| is) the (?:right |correct )?answer|give me the answer", re.I)

_POLITE = r"(?:能|可以|可不可以|能不能|麻烦|请|你|您|咱们?|我们|稍微|是不是|要不|希望|我想|想|就|再|语速|说|讲|问|来|换|先|的话|帮我|我|给)*"
_SOFT = r"(?:吗|么|吧|呢|啊|呀|哈|好吗|行吗|可以吗|好不好|行不行|谢谢)*"
_SLOWER = re.compile(rf"{_POLITE}(?:得|的)?(?:放)?(?:慢(?:一)?(?:点|些)儿?|慢慢来|别(?:这么|那么)?(?:急|快))(?:说|讲|问|来)?{_SOFT}"
                     rf"|(?:你|您)?(?:说|讲|问|语速)?(?:得|的)?(?:太|有点|有些)快(?:了)?{_SOFT}"
                     r"|(?:can|could|would) you (?:please )?(?:slow down|go (?:a bit |a little )?slower)(?: a (?:bit|little))?(?: please)?|slow(?:er| down)(?: a (?:bit|little))?(?: please)?|(?:that'?s |you'?re going )?too fast(?: for me)?", re.I)
_EASIER = re.compile(rf"{_POLITE}(?:个|点|道|一个|一道)?(?:简单|容易|基础)(?:一)?(?:点|些)?儿?(?:的)?(?:题目?|问题)?(?:开始|来|问)?{_SOFT}"
                     r"|(?:can|could) (?:we|you|i) (?:please )?(?:try|have|ask|start with|do|get) (?:something |an? )?(?:easier|simpler)(?: (?:one|question))?(?: please)?|(?:something )?(?:easier|simpler)(?: (?:one|question))?(?: please)?", re.I)
_HARDER = re.compile(rf"{_POLITE}(?:个|点|道|一个|一道)?(?:难|深(?:入)?|有挑战(?:性)?|有难度)(?:一)?(?:点|些)?儿?(?:的)?(?:题目?|问题)?{_SOFT}"
                     rf"|(?:这|这题|这个|问题|题目?)?(?:也|都)?太(?:简单|容易|基础)了?{_SOFT}"
                     r"|(?:can|could) (?:we|you|i) (?:please )?(?:try|have|ask|go|do|get) (?:something |an? )?(?:harder|deeper|more (?:challenging|difficult))(?: (?:one|question))?(?: please)?|(?:something )?(?:harder|more challenging)(?: please)?|(?:that'?s |this is )?too easy", re.I)

_REPORTED = re.compile(rf"(?:{_THIRD})[^，。]{{0,10}}(?:问|说|觉得|回|反馈|会)|(?:清楚|知道|明白|定义|搞懂|想想|看看|弄懂|搞清|考虑|研究|判断)(?:一下|了)?(?:什么|怎么|如何|是不是|哪)")
_CHECK = re.compile(
    r"(?:(?:这样|这么|那样|我|刚才|上面|理解|想|说|讲|答|做|回答|思路)[^，。？?]{0,8})?(?:对不对|行不行|对(?:的)?(?:吗|么|嘛|不)|行(?:吗|么)|可以(?:吗|么)|没错(?:吧|吗)|正确(?:吗|么)|合理(?:吗|么)|靠谱(?:吗|么)|有(?:没有)?(?:什么)?问题(?:吗|么)?|算(?:不算)?(?:答)?对(?:吗|了吗)?)$"
    r"|(?:我)?(?:是不是|有没有)?(?:说|讲|理解|想|答|搞)(?:错|对|偏|漏)了?(?:什么)?(?:吗|么|没有?|吧)?$|(?:还)?(?:漏|缺|少)了?(?:什么|啥|点什么)(?:吗|么|没有?)?$|是(?:不是)?这个?(?:样|意思|道理)(?:吗|么)?$"
    r"|(?:is|was) (?:that|this|it|my [\w ]{1,20}) (?:right|correct|ok(?:ay)?|wrong|enough|reasonable)|am i (?:right|wrong|missing (?:something|anything)|on the right track)|does (?:that|this|it) (?:make sense|sound (?:right|ok|reasonable))|did i (?:get|miss)|(?:^|, ?)(?:right|correct)$", re.I)
# “只看了答案对不对”是在讲自己怎么核对的；“你看这样对不对”才是问面试官。
_CHECKING = re.compile(r"(?<!帮我)(?<!帮忙)(?<!你)(?<!您)(?<!看)(?:看|检查|核对|确认|验证|判断|比对?|测)(?:看|一下|了|过)*[^，。？?]{1,12}(?:对不对|行不行|有没有问题|对不)$")
_LEAD = r"(?:(?:你|您|题目?|这|这里|上面|刚才|刚刚)*(?:说|问|讲|提到|写)?(?:到)?的?(?:这个|那个)?)"
_TERM = re.compile(
    rf"^{_LEAD}?(?P<a>[^，。？?]{{1,18}}?)(?:具体)?(?:是|指)(?:的)?(?:是)?(?:什么|啥|哪(?:个|种|些))(?:意思|东西|概念|来着)?(?:呢|啊|呀|来着)?$"
    rf"|^(?:什么|啥)(?:是|叫)(?P<b>[^，。？?]{{1,18}}?)(?:呢|啊|呀)?$|^{_LEAD}?(?P<c>[^，。？?]{{1,18}}?)(?:是)?(?:什么|啥)意思(?:呢|啊|呀)?$"
    r"|^(?:能|可以|麻烦|请|你|您)+(?:先|帮我)?(?:解释|说明|讲)(?:一下|下)(?P<d>[^，。？?]{1,18}?)(?:吗|么|吧)?$|^(?:怎么|如何)理解(?P<e>[^，。？?]{1,18})$"
    r"|\bwhat (?:do you mean by|does|is|are|exactly is)\s+(?P<f>[\w\s/'\"-]{2,40}?)(?: mean| here)?$|\bcan you (?:explain|define)\s+(?P<g>[\w\s/'\"-]{2,40})$", re.I)
_VAGUE = re.compile(r"^(?:这|那|它|题目?|问题|你|你问|刚才|答案|正确答案|原因|下一(?:题|步)|我|this|that|it|the (?:question|answer)|your question|you)?(?:个|题|道题|句话?|问题)?(?:的|想问)?$", re.I)
_METHOD = re.compile(
    r"^(?:那|这|这种|这类|这个|这道|对于)*(?:题目?|问题)?(?:我|咱)?(?:一般|通常|到底|应该|该|要|得|可以)*(?:怎么|如何|咋|从哪(?:儿|里)?)(?:个)?(?:去)?(?:答|回答|说|讲|入手|开始|开头|开口|组织|下手|切入)(?:比较好|才好|呢|啊|呀|好)?$"
    r"|(?:你|您|这题?|面试官)(?:们)?(?:是|主要)?(?:想|要|希望)?(?:听|考|看|考察|了解)(?:到)?(?:我)?(?:的是)?(?:什么|啥|哪(?:方面|些|个))(?:呢|啊|内容|东西)?$|(?:答|说|讲)到(?:什么|哪种|多细|啥)(?:程度|地步)?(?:呢)?$"
    r"|how (?:should|do|would|can) i (?:answer|approach|start|structure|tackle)|what (?:are you|exactly are you) (?:looking for|expecting|after)|how (?:much detail|detailed)", re.I)

_LOOSE_ASK = re.compile(r"[？?]|吗|呢|么$|什么|啥|怎么|如何|是不是|对不对|哪(?!怕)|能不能|可不可以|请教|想问|问一下|你们|\b(?:what|how|why|which|is|are|does|do|can|could|should)\b", re.I)
# 小句一开口就在说自己。“不知道的键会返回None”“忘了释放锁会一直占着”讲的是程序。
_LOOSE_STUCK = re.compile(
    rf"(?:[\w]{{1,10}}(?:这块|这个|这部分|方面))?{_WHO}*(?:不(?:太|大|是很|怎么|是特别)?(?:(?:知道|清楚|记得|了解|熟悉|懂|确定)(?!的)|会(?=答|说|讲|这|了?$))"
    r"|[答说讲想回]{1,2}不(?:太)?(?:上来|出来|起来|明白|清)|没(?:有)?(?:什么|啥)?(?:思路|头绪|想法|概念)|忘(?:了|记了)(?=$|怎么|具体|是|当时)|记不|卡(?:住|壳)|(?:懵|难)了?$|(?:脑子|一片空白))"
    r"|.*\b(?:i (?:don'?t|do not|can'?t) (?:really )?(?:know|remember|recall|think)|no idea|i'?m (?:stuck|not sure))\b", re.I)
_HALFWAY = re.compile(r"(?:后面|接下来|再往下|剩下|之后|再然后|但是?|不过|具体|but|after that|then)", re.I)


@dataclass(frozen=True)
class Heard:
    """这句话里能从词面确定的部分。said是去掉提问、卡壳和客气话以后剩下的内容。"""

    asks: str = ""  # term、check、method、employer
    question: str = ""  # 他问的那一句
    help: str = ""  # hint、tell
    stuck: bool = False
    pace: str = ""  # slower、easier、harder
    said: str = ""

    @property
    def answered(self):
        return size(self.said) >= 8

    @property
    def pure(self):
        """没有作答，只是在问、卡住了，或想换个快慢。"""
        return not self.answered and bool(self.asks or self.help or self.stuck or self.pace)

    @property
    def aside(self):
        """答完又问的那一句。"""
        return self.question if self.answered and self.asks else ""


def size(text):
    """汉字算一，英文一词算二，和说出来的时长大致成比例。"""
    return len(_HAN.findall(text)) + 2 * len(re.findall(r"[A-Za-z0-9]+", text))


def sentences(text):
    return [part.strip() for part in _BREAK.split(text) if part and part.strip()]


def _bare(clause):
    return _END.sub("", _FILLER.sub("", clause.strip()))


def _asks(clause):
    """这一小句是不是在问面试官。转述别人的话、说自己当时想弄清什么，都不算。"""
    if _REPORTED.search(clause) or len(clause) > 60:
        return ""
    if _METHOD.search(clause):
        return "method"
    if _CHECK.search(clause):
        return "" if _CHECKING.search(clause) else "check"
    if match := _TERM.search(clause):
        term = next((v for v in match.groupdict().values() if v), "")
        return "" if _VAGUE.search(term.strip()) else "term"
    return ""


def _stuck(clause):
    return bool(_STUCK.fullmatch(clause) or _STUCK_EN.fullmatch(clause))


def _clauses(text):
    return [c for c in (_bare(p) for s in sentences(text) for p in _COMMA.split(s)) if c]


def yes_or_no(question):
    """问的是会不会、有没有、是不是。“能举个例子说说吗”是请他讲，不算。"""
    return bool(_YES_NO.search(question.strip())) and not _TELL_ME.search(question.strip())


def unable(text, question=""):
    """整段只是在说自己不会、不知道、没做过、不想讲。带着任何别的内容都算作答。"""
    clauses = _clauses(text)
    if not clauses or yes_or_no(question) and any(_WONT.fullmatch(c) for c in clauses):
        return False
    return all(_stuck(c) or _NEVER.fullmatch(c) or re.fullmatch(r"(?:不好意思|抱歉|对不起|sorry)", c, re.I) for c in clauses)


def nothing_more(text, question=""):
    """本人没有更多可说的了：整段都是不会、没做过，或最后一句说明讲完了。"""
    clauses = _clauses(text)
    if len(clauses) == 1 and yes_or_no(question) and re.fullmatch(r"没有?(?:别的|其他的?|了)?", clauses[0]):
        return False  # 问的就是有没有
    return bool(clauses) and (bool(_OVER.fullmatch(clauses[-1])) or unable(text, question) and not _REFUSED.search(text))


def about_self(clause):
    """这一小句是在说自己不知道、没做过，不是在讲程序或别人。"""
    clause = _bare(clause)
    return bool(_stuck(clause) or _LOOSE_STUCK.match(clause) or _NEVER.match(clause))


def at_a_loss(text, question=""):
    """有一小句在说自己说不上来，后面接着试着讲的也算。拿“不会”当答案的、说完原因接“所以”往下讲做法的不算。"""
    if re.search(r"[，,。.；;]\s*(?:所以|因此|so\b)", text, re.I):
        return False
    clauses = _clauses(text)
    denies = yes_or_no(question) or len(clauses) > 1
    return any(about_self(c) and not (denies and _WONT.fullmatch(c)) for c in clauses)


# 问的是对方公司。只写“公司”“团队”的句子多半在讲自己的经历，留给面试官判断。
_THEIRS = re.compile(r"你们|贵(?:司|公司|团队)|(?:这个|该)岗位|入职|转正|薪(?:资|酬|水)|待遇|带教|导师|试用期"
                     r"|\b(?:your (?:team|company)|this (?:role|position))\b", re.I)
_INQUIRING = re.compile(r"[？?]\s*$|(?:吗|呢|么|多少|几个?人|怎么样|如何)[。.\s]*$")


def _asks_employer(sentence):
    return (bool(_THEIRS.search(sentence)) and bool(_INQUIRING.search(sentence)) and not _REPORTED.search(sentence)
            and not re.search(r"我们(?:组|团队|公司|部门|当时|那时)", sentence))


def read(text, asked=""):
    """按小句认：他问了什么、要不要提示、是不是卡住了，剩下的才是他讲的内容。asked是正在问他的那道题。"""
    asks, question, helps, pace, stuck, said = "", "", "", "", False, []
    # “不会，它直接返回”里的不会是答案。单独一句时看问的是不是会不会。
    answers_no = yes_or_no(asked) or any(not _stuck(c) and not _FILLER.match(c + "，") for c in _clauses(text)
                                         if not _HINT.search(c) and not _TELL.search(c) and not _asks(c))
    parts = sentences(text)
    for index, sentence in enumerate(parts):
        if index >= len(parts) - 2 and _asks_employer(sentence):
            clauses = [c for c in _COMMA.split(sentence) if c.strip()]
            at = next((i for i, c in enumerate(clauses) if _THEIRS.search(c) or _FILLER.match(c.strip() + "，") and not _bare(c)), 0)
            own = "，".join(c for c in map(_bare, clauses[:at]) if c)
            asks, question = "employer", _bare("，".join(clauses[at:]))
            if own:
                said.append(own)
            continue
        clauses = [c for c in (_bare(p) for p in _COMMA.split(sentence)) if c]
        kept = []
        for clause in clauses:
            if not re.search(_THIRD, clause) and not re.search(r"不(?:用|要|需要)|别(?:给|提)", clause):
                if _TELL.search(clause):
                    helps = "tell"
                    continue
                if _HINT.search(clause) and len(clause) <= 24:
                    helps = helps or "hint"
                    continue
            if found := next((name for name, rule in (("slower", _SLOWER), ("easier", _EASIER), ("harder", _HARDER))
                              if rule.fullmatch(clause)), ""):
                pace = found
                continue
            # 问句要在末尾附近才算问面试官。中间设问、接着自己答的不算。
            if index >= len(parts) - 2 and (kind := _asks(clause)):
                asks, question = kind, clause
                continue
            if _stuck(clause) and not (answers_no and _WONT.fullmatch(clause)):
                stuck = True
                continue
            kept.append(clause)
        said.extend(kept)
    rest = "，".join(said)
    if _NOT_MINE.search(text) and stuck:
        stuck = False
    if stuck and size(rest) >= 8 and not _HALFWAY.search(text):
        stuck = False  # 讲完一段顺口说一句记不清，仍是作答
    return Heard(asks, question, helps, stuck, pace, rest)


def may_ask(text):
    """听着像在问，但词面定不下来，交给模型看。"""
    return bool(re.search(r"[？?]", text)) or any(_LOOSE_ASK.search(c) and not _CHECKING.search(c) for c in _clauses(text))


def may_be_stuck(text):
    return any(_LOOSE_STUCK.match(c) for c in _clauses(text)) and not _NOT_MINE.search(text) and size(text) <= 60


_TRAILING = re.compile(r"(?:…+|\.{3,}|[，,、]|(?:然后|就是|那个|所以|因为|以及|还有|包括|比如|例如|如果|但是|而且|或者|并且|的话|嗯+|呃+|\b(?:and|but|because|so|then|like|um+|uh+)))[。.，,…\s]*$", re.I)


def trails_off(text):
    """话停在半截上。只给习惯停下来想的人用。"""
    return bool(_TRAILING.search(text)) and size(text) >= 4


def not_answering(text, action):
    """模型说他没在作答时再核对一遍：整段只有一个问句，或只是一句短短的说不上来，才认。"""
    if action == "hint":
        return size("".join(c for c in _clauses(text) if not about_self(c))) < 8
    return len(sentences(text)) == 1 and bool(re.search(r"[？?]\s*$|(?:吗|呢|么|什么|啥)[。.\s]*$", text)) or not read(text).answered


# ---------------------------------------------------------------- 引路的级别


def _helps(turns, session_id, question_id):
    """这道题上给过的提示。答到一半卡住时，提示带出来的是下一问，所以按提示之后的题号算。撤回重答不等于没听过；被改回作答的那条操作不算，那段话是在提示之前说的。"""
    dropped = {t.get("reclaim_of") for t in turns if t.get("reclaim_of")}
    return [t for t in turns if t.get("session_id") == session_id
            and (t.get("next_question_id") or t.get("question_id")) == question_id and t.get("turn_id") not in dropped and ((t.get("decision") or {}).get("help") or {}).get("level")]


def given(turns, session_id, question_id):
    """这道题已经提示到第几级，换题自然归零。"""
    return max((t["decision"]["help"]["level"] for t in _helps(turns, session_id, question_id)), default=0)


def last_help(turns, session_id, question_id):
    rows = _helps(turns, session_id, question_id)
    return rows[-1] if rows else None


def next_level(before, stage_id, *, tell=False, prefer="narrow"):
    """每次只升一级，直说“告诉我”就讲明白。返回0表示这题带到头了，温和收住。"""
    top = NARROW if stage_id in SHALLOW else EXAMPLE
    if before >= top:
        return 0
    if tell:
        return top
    first = min(LEVELS.get(prefer, NARROW) if prefer != "example" else NARROW, top)
    return max(before + 1, first)


# ---------------------------------------------------------------- 交给面试官的要求

_LEVEL_BRIEF = {
    NARROW: "这次只缩小范围：reply把题收窄到其中一个眼前的画面，说清先不用管什么。不给方法，不透露答案，连字段、约束、机制的名字都不提。line只问这个画面里他一看就能说出来的一件事。",
    CLUE: "这次给线索：reply给一个关键线索或对照，点到为止，不把做法说全。line顺着线索问。",
    EXAMPLE: "这次讲明白：reply把这题的做法讲清楚，两三句，六十到九十个字，讲到为什么管用。"
             "line换一个身边的小场景，用同样的办法就能解，请他自己试一次。不能问reply里刚说过的，也不能更难。",
}
_ASK_BRIEF = {
    "term": "他在问一个词或题意。用一句大白话说清是什么，再举一个眼前的小例子。不顺带说出这题的答案。",
    "check": "他想知道自己说得对不对。先说哪一半站得住，再说在什么条件下才成立，或者还缺哪个条件。"
             "他说错了就直接说错在哪。材料里有代码能对上就说出是哪个文件。拿不准就直说拿不准。缺的那一块只点名，不给做法。",
    "method": "他不知道怎么答。说清你想从这题听到什么，再给他一个两三步的讲法。只给顺序，不替他填内容。",
    "employer": "他在问公司或岗位的事。岗位说明和公司背景里写了的，照原意说，并说明是岗位说明里写的。"
                "没写的就直说你不知道，再给他一句见面时能问出实情的话。绝不猜，不拿行业惯例当这家公司的情况。",
}
_STRICT_CHECK = ("他想知道自己说得对不对。这场是正式面试：reply点出他哪一半站得住，用他自己的说法讲，再说还差一处，不说差的是什么。"
                 "他说错了就直接说这个说法不成立。不能为了让他舒服就说对，也别只说‘缺关键条件’这种听完还是不知道哪儿的话。"
                 "line就问差的那一处，让他自己补上。")


def ask_brief(kind, *, strict=False):
    return _STRICT_CHECK if strict and kind == "check" else _ASK_BRIEF[kind]


def hint_brief(level, *, project="", before=None, prefer="narrow"):
    text = _LEVEL_BRIEF[level]
    if project and prefer == "example" and level < EXAMPLE:
        text += f"打比方时用「{project}」里他写明做过的事，他听自己的东西更容易想起来。"
    if level == EXAMPLE and project:
        text += f"能用「{project}」里他写明做过的事来讲就用它，讲的是换作你会怎么做，不能说成他当时就是这么做的。"
    if before:
        text += f"你刚才已经提示过：“{before}”。这次往前走一步，别重复。"
    return text


# ---------------------------------------------------------------- 说出口之前

_PRAISE = re.compile(r"(?:这|你)?(?:是)?(?:个|一个)?(?:很|非常|特别)?好(?:的)?(?:问题|想法)|问得好|(?:很|非常|真|太)(?:好|棒|不错)|不错|没关系的|加油|别紧张"
                     r"|\b(?:good|great|excellent|nice) (?:question|point|job|answer)\b", re.I)
_BARE_YES = re.compile(r"^(?:对|是|没错|正确|可以|对的|是的|yes|right|correct)[，,。！!. ]*(?:你?(?:说|讲|答)得(?:很)?对)?[。！!.]*$", re.I)


def spoken_reply(text, *, limit=SPOKEN_LIMIT):
    """回应里不能再提问、不夸，太长就在句末停下。剩不下内容时返回空串。"""
    kept, total = [], 0
    for part in sentences(re.sub(r"[“”「」『』\"*`#]", "", text or "")):
        part = part.strip()
        if re.search(r"[？?]", part):
            continue
        part = re.sub(r"^[，,\s]+", "", part)
        if _PRAISE.search(part):
            pieces = [p for p in re.split(r"(?<=[，,])", part) if not _PRAISE.search(p)]
            part = "".join(pieces).strip()
            if size(part) < 6:
                continue
        if kept and total + size(part) > limit:
            break
        kept.append(part)
        total += size(part)
    joined = (" " if kept and not _HAN.search(kept[0]) else "").join(kept).strip().rstrip("，,；;")
    if joined and joined[-1] not in "。！？.!?":
        joined += "。" if _HAN.search(joined) else "."
    return "" if size(joined) < 4 or _BARE_YES.fullmatch(joined) else joined


def one_question(line):
    """只留一个问题。一口气问了两件事，留下第一件。"""
    text = re.sub(r"[“”「」『』\"*`#]", "", line or "").strip()
    parts = sentences(text)
    first = next((i for i, part in enumerate(parts) if re.search(r"[？?]$", part)), None)
    if first is None:
        return ""
    lead = parts[max(0, first - 1):first] if first and size(parts[first - 1]) <= 30 else []
    return (" " if not _HAN.search(text) else "").join([*lead, parts[first]])


def core(question):
    """题面前头可能带着接话或上一次的提示，递回去时只说题目本身。"""
    parts = sentences(question)
    asked = [p for p in parts if re.search(r"[？?]$", p)]
    return asked[-1] if asked else (parts[-1] if parts else question)


def join(reply, line, english=False):
    return (reply + (" " if english else "") + line).strip() if reply else line


# 模型的话不能用、或者没有接上模型时说的。宁可少说，不编。
NARROWED = (("不急，先只看最开头那一步。你会先看什么？", "Let's take just the first step. What would you look at first?"),
            ("换个小一点的问法。要是这一步出了错，最先是谁发现的？", "Try a smaller piece. If this step went wrong, who would notice first?"),
            ("那从结果倒着想。最后要看到什么，你才放心？", "Work backwards then. What would you need to see to trust the result?"))
# 回应能用、问句不能用时，接在回应后面。
NUDGE = {NARROW: ("只看这一步，你会先看什么？", "Just for this step, what would you look at first?"),
         CLUE: ("顺着这一点想，你会怎么做？", "Following that, what would you do?"),
         EXAMPLE: ("换你来说一遍，你会先做哪一步？", "In your own words, which step comes first?")}
HALF_BRIEF = "他说到一半卡住了：“{said}”。他已经讲出来的那部分照常算数。先用reply把剩下的{how}，再用line问这一步，别让他重讲前半段。"
HALF_HOW = {NARROW: "缩小到最先要做的一步，不给方法", CLUE: "点出一个关键线索，不把做法说全", EXAMPLE: "讲清楚，两三句说完，然后换个条件请他试"}
LET_GO = (("没关系，这题先放下，复盘里还能接着看。", "That's fine, let's park this one. You can come back to it in the review."),
          ("好，这题先到这儿，我记进复盘了。", "Alright, we'll stop here on this one. It's in your review."))
UNSURE = {
    "term": ("这个词我一句话说不准，你按自己的理解说就行。", "I can't define that precisely in one line. Go with your own understanding."),
    "check": ("这一句我现在拿不准，不随口说对。先记下，复盘时再对一遍。", "I can't confirm that right now, so I won't just say yes. I'll check it in the review."),
    "method": ("我想听的是你怎么判断的。先说当时的情况，再说你怎么选的，最后说结果。",
               "I'm after how you decide. Start with the situation, then your choice, then what happened."),
}
_FORM = {"short": "问句短一点，不超过十八个字，一次只说一句。", "scene": "先用一句话摆出一个具体情形，再问。",
         "plain": "用大白话问，不用术语和缩写，非用不可就顺口解释半句。"}
_TONE = {"easy": "语气放松些，像同事闲聊，先应一声再问。", "direct": "直接问，不铺垫，不寒暄，不说缓和气氛的话。"}


def manner(known) -> str:
    """面法里关于问法和语气的两个旋钮。"""
    return _FORM.get(known.value("form"), "") + _TONE.get(known.value("tone"), "")


SLOWER = ("好，咱们慢一点。", "Sure, let's slow down.")
EASIER = ("好，来个好上手的。", "Sure, here's an easier one.")
HARDER = ("好，那来个有分量的。", "Sure, let's raise the bar.")
BACK = ("回到刚才那题，", "Back to the question: ")
