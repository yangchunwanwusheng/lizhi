"""他在问、说不上来、或想换个快慢时，这一轮怎么接。

这里只认发言和定级别，措辞由面试官当场说。词面说得明白才在这里定下来，拿不准的交给同一次模型调用判断；
只要他讲出了自己的内容，就先当作答留住。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NARROW, CLUE, EXAMPLE = 1, 2, 3
SHALLOW = {"intro", "match"}  # 问的是他这个人，没有答案可讲，只能帮他缩小范围
_OF_THE_WORK = re.compile(r"逻辑|原理|机制|方法|做法|方案|算法|公式|指标|实验|检验|验证|代码|流程|\b(?:logic|approach|method|algorithm|metric)\b", re.I)


_HIS_OWN = re.compile(r"有没有(?:想过|考虑过)别的|有没有过?(?:意见不同|分歧)|印象最?深|(?:最|更)(?:担心|看重|在意|喜欢|想|享受)")


def personal(stage_id, asking="", question="") -> bool:
    """问的是不是他自己的想法和经历。聊动机时他问“这个验证逻辑对吗”，说的是一件有对错的事，照技术题判。技术环节里问“有没有想过别的做法”，想过什么也没有对错。"""
    return stage_id in SHALLOW and not _OF_THE_WORK.search(asking or "") or bool(_HIS_OWN.search(core(question or "")))


SPOKEN_LIMIT = 100  # 念出来约二十秒

_HAN = re.compile(r"[一-鿿]")
_BREAK = re.compile(r"(?<=[。！？!?；;\n])(?![”’」』）)])|(?<=[。！？!?][”’」』）)])(?=[^，,、；;。！？!?])|(?<=\.)\s+")  # 引号里的“好了没？”连着后引号，不从中间断开
_COMMA = re.compile(r"[，,、：:]|\s{2,}")
_END = re.compile(r"[。！？!?；;，,、：:.…~\s]+$")

# 开口前的客气话和口头语，去掉以后再看他到底说了什么。
_FILLER = re.compile(
    r"^(?:(?:嗯+|呃+|额+|啊+|哦+|唔+|这个?(?=[，,…]|\.{2})|那(?:个|(?![种边样天次时么些里段条两几会]))|就是说(?=[，,。.…\s]|$)|就是(?!说)|然后|不好意思|抱歉|对不起|面试官|老师|您好|你好|其实|老实说|说实话|讲真|"
    r"没(?:太)?(?:听)?(?:懂|明白)|请问(?:一下)?|(?:我)?(?:想|先|再)?问(?:一下|一句|下|个问题)|想请教(?:一下|下)?|等等|等一下|稍等|没事|好的?|行|可以|"
    r"ok|okay|um+|uh+|well|so|sorry|hmm+|please|actually|honestly|to be honest)[，,。.…—\s]*)+", re.I)

_WHO = r"(?:说实话|老实说|讲真|其实|还是|仍然|这(?:个|块|题|道题|一?块|部分|方面|点|些)?|那(?:个|块|题|道题|部分)?|我|一时|暂时|现在|目前|确实|实在|真的?|可能|有点儿?|还|也|都|就|完全|一下子|突然|后面|接下来|再往下|剩下的?|具体|其他的?)"
_HOW = r"(?:(?:这|那)(?:个|块|题|道题|部分|种题?)|(?:该|要|应该)?(?:怎么|如何|咋|从哪(?:儿|里)?)(?:答|回答|说|讲|处理|办|做|弄|开口|开始|下手|解释|想)?|(?:该)?(?:说|答|讲)(?:什么|啥))"
_STUCK = re.compile(
    rf"(?:[\w]{{1,10}}(?:这块|这个|这部分|方面|这一块))?{_WHO}*"
    rf"(?:不(?:太|大|是很|怎么|是特别)?(?:知道|清楚|记得|了解|熟悉|会|懂|确定|明白)(?:{_HOW})?"
    rf"|(?:答|说|讲|想|举|回答)不(?:太)?(?:上来|出来|出|起来|到|好|上)(?:(?:什么|一个|个)?(?:具体|合适|好|特别好)?的?(?:例子|情况|输入|场景|办法|答案|原因))?|没(?:有)?(?:什么|啥|怎么|太)?(?:思路|头绪|想法|概念|想过|想好|想清楚?|想明白|想通|想透|理清楚?|搞清楚|弄明白|印象)"
    r"|(?:一点|半点)(?:思路|头绪|想法)(?:也|都)?没有|(?:给)?忘(?:了|记了)|记不(?:太)?(?:清楚?|得|住|起来)|卡(?:住|壳)|(?:懵|乱)|(?:太|好|有点|挺)难|脑子.{0,5}(?:空白?|乱|转不过来)|一片空白)了?"
    r"(?:啊|呀|吧|呢|诶|哎|哈)?", re.I)
# 单独一句“不会”，要看问的是什么。问会不会、有没有，它就是答案。
_WONT = re.compile(r"(?:应该|肯定|一般|当然|那|是|也)*不会(?:的|了|吧|啊|呀|哦)*|(?:no|nope)", re.I)
_YES_NO = re.compile(r"(\w)不\1|有没有|是否|能否|会否|(?:吗|(?<![什怎多这那])么|嘛)[？?。\s]*$|还是[^，。？?]{1,20}[？?]\s*$"
                     r"|(?:^|[.,;!?] ?|\b(?:and|but|so) )(?:do|does|did|is|are|was|were|will|would|can|could|should|has|have)\b[^?]*\?\s*$", re.I)
_TELL_ME = re.compile(r"(?:能|可以|方便|愿意|要不)[^，。？?]{0,24}(?:说|讲|聊|谈|举|解释|描述|介绍|展开|还原)[^，。？?]{0,8}(?:吗|么)?[？?]?$"
                      r"|\b(?:can|could|would) you (?:please )?(?:tell|give|walk|describe|explain|share|talk)\b", re.I)
_STUCK_EN = re.compile(
    r"(?:but )?(?:i'?m |i )?(?:just |really |honestly |still |also )*(?:(?:do not|don'?t|can'?t|cannot) (?:really |quite )?(?:know|remember|recall|think of (?:it|anything))(?: (?:how|what|where)\b[\w\s']{0,30}| that| this)?"
    r"|(?:have )?no (?:idea|clue)|(?:am )?not (?:really |too |quite )?(?:sure|familiar)(?: (?:about|with|on|how)\b[\w\s']{0,30})?|(?:am )?stuck|(?:am )?drawing a blank|my mind(?:'?s| is| went) blank)", re.I)
# “没做过”“不归我”是在说事实，不带路，换个方向。
_NOT_MINE = re.compile(r"没(?:有)?(?:做|接触|参与|用|碰|负责|经历|写|学)过?|不(?:是我|归我|负责)|(?:同事|队友|别人)(?:做|写|负责)|不(?:方便|想|愿意)"
                       r"|\b(?:never|haven'?t|didn'?t (?:do|work|own)|not my|rather not|not comfortable)\b", re.I)

# 归他管，但当时没顾上。和“不太会”连着说时，合起来是答不上来，不是在交代做法。
_LEFT_OUT = re.compile(rf"(?:[\w、]{{1,14}}(?:这块|这个|这部分|方面|这一块|这点))?(?:{_WHO}|当时|那时候?|之前|没来得及)*(?:没(?:有)?(?:怎么|专门|特别)?(?:处理|考虑|想到|想过|留意|注意|研究|细看|深究|实现|管)(?:过|到)?|没(?:来得及|顾上))(?:这(?:块|个|点|种))?(?:了|呢|吧)?")
# 话里带着这些，可能是答不上来，也可能在讲程序。词面不下结论，交给面试官听。
_ADMITS = re.compile(
    r"不会(?!儿)|不(?:太|大|是很|怎么|是特别|真)?(?:知道|清楚|记得|懂|熟|了解|确定|明白)|忘|没(?:有)?(?:什么|啥|太多|太)?(?:有)?(?:思路|头绪|概念|印象|想法|招|辙|经验)"
    r"|(?:说|想|记|答|讲|背|展开)不(?:太)?(?:出|上|起|清|全|下|来|到|明白|好)|不知咋|记(?:混|岔)|懵|空白|卡(?:住|壳)|模糊|转不动|后面就断了|放弃了|还给老师|不敢(?:乱)?说"
    r"|没(?:有)?(?:怎么|太|特别|专门)?(?:深入|细|深)?(?:研究|接触|了解|细看|看懂|实操|配置|用|搞|究|想)过?|没(?:有)?(?:怎么)?考虑(?:过|到)|\b(?:no idea|not sure|don'?t (?:know|remember)|forgot|stuck)\b", re.I)
NOT_ME = r"不是(?:由|归)?我"
DENIES_ROLE = rf"(?:{NOT_ME}|不(?:由|归)我)"
_NOT_HIS = re.compile(rf"没(?:有)?参与|不归我|归(?:同事|队友|别人|其他人)|{NOT_ME}|不(?:由)?我?负责"
                      r"|(?:同事|队友|别人)[^，。]{0,4}(?:做|写|负责)|不(?:太)?(?:方便|想|愿意)")
# 问完一个词又补一句“我想先确认我们说的是一回事”，这句不是回答。
# 讲后果、讲程序的话里也有这些字眼：“就不会重复建单”“会不会变慢”“当时没用队列”，不是在说自己不会。
_OF_PROGRAM = re.compile(r"会不会|(?<=[就才便绝])不会|不会(?!(?:写|做|用|弄|搞|搭|配|调|算|答|讲|说|分|处理|设计|实现|部署|判断)?[了啊呀呢吧哈的]*$)|没(?:有)?(?:用|配置|搞)(?!过)")
_JAMMED = re.compile(r"忘|懵|空白|卡|模糊|转不动|断了|放弃")  # 说程序也用这些字，话里有“我”“这块”才算说自己
# “我也拿不准该不该留”“当时主要是凭感觉”：讲是讲了，自己心里没底。
_NO_GRIP = re.compile(r"(?:拿|说)不(?:太|大)?准(?![确您你]|(?:这|那)?(?:道|个)?(?:题|问))|没(?:有)?(?:什么|啥|多大|太大)?把握|心里没(?:什么|个)?底"
                      r"|^(?!.*(?:不(?:是|能|敢|想|该|会|太敢)|别|避免|免得|它|模型))(?:.*)(?:(?:凭|靠)(?:着|的是)?(?:感觉|直觉|猜)|瞎(?:猜|蒙)|拍脑袋)")
_META = re.compile(r"(?:确认|弄清|搞清|对齐|核对)(?:一下|下)?(?:我们|咱们|你|题|自己|我)|(?:同|不)?一回事|(?:怕|免得|别|担心)(?:我)?(?:理解|答|说|会)(?:错|偏|岔)|^我?(?:想|先)?(?:问|确认)(?:一下|下)$")
# 他嫌问得碎，或嫌一次问太多。说的是怎么问他，不是在答题。
_WHOLE = re.compile(r"(?:你|题|问)[^，。]{0,6}(?:太|有点儿?|有些|挺|这么)碎|(?:一次|一口气|一起|一并)(?:性)?[^，。]{0,8}(?:问完|问全|问完整|问清)|问(?:得)?完整|(?:别|不要|不用)[^，。]{0,4}(?:一点一点|一小步)[^，。]{0,4}问|(?:别|不要|不用)[^，。]{0,4}拆(?:成|得|开)[^，。]{0,6}(?:小步|小问|碎|几步)?$")
_SCENE = re.compile(r"(?:给|举|说|讲|摆|来|设|拿)(?:我)?(?:一?个|点|些)?(?:更)?(?:具体|实际|真实)?(?:一点|点)?的?(?:场景|情景|情境|例子|情形|情况|案例)[^，。？]{0,4}(?:再|然后|之后|来)[^，。？]{0,3}(?:问|提问|考|聊)"
                    r"|问(?:得|的)?(?:再|更)?(?:具体|实际)(?:一)?[点些]|(?:别|不要|少)问?(?:得)?(?:这么|那么|太)?(?:抽象|空泛|虚)")
_BRIEF = re.compile(r"(?:你|问题|题目?)[^，。]{0,6}(?:太长|太绕|有点绕|有点长)|一次(?:只|就)?问(?:我)?一(?:个|件)|问(?:得)?(?:短|简短)(?:一)?点")
_EASY = re.compile(r"(?:聊|谈|说|问|气氛|氛围|咱们?|我们)[^，。？?]{0,8}(?:轻松|随意|放松)(?:一)?[点些]|(?:别|不要|不用)(?:这么|那么|太|搞得?(?:这么|那么)?)*(?:严肃|正式|凶)")

# 只说自己没做过、不方便讲，后面没有别的内容。
_NEVER = re.compile(
    rf"(?:{_WHO}|自己|本人|以前|之前|平时|其实|从来|在?(?:公司|学校|项目)里?|(?:这|那)方面)*(?:没(?:有)?(?:怎么|真正|真的?|实际|亲自|太)?(?:(?:做|接触|参与|经历|学|了解|研究|遇到|用|碰|实践|上手)(?:过|到)|参与|接触)[^，。]{{0,12}}"
    r"|没(?:有)?(?:什么|太多|相关|这方面的?|这块的?|实际)*(?:的)?(?:经验|经历|了解|研究)|不(?:太)?(?:方便|想|愿意)(?:多)?(?:说|讲|聊|谈|透露|回答)?(?:这个|这块|了)?|不归我(?:管|负责)?|不是我(?:做|负责|写)的?)(?:啊|呢|吧|了)?"
    r"|(?:i'?(?:ve| have) )?never (?:really )?(?:done|used|tried|worked (?:on|with))\b.{0,40}|(?:i'?d )?rather not(?: .{0,30})?", re.I)
_HEARD_OF = re.compile(rf"(?:{_WHO}|只|仅|就|是|自己)*(?:想过|听说过|听过|看过|了解过)(?:一点|一些|而已|这个|这种|名字|概念)*(?:啊|呢|吧|了)?")
_REFUSED = re.compile(r"不(?:太)?(?:方便|想|愿意)|rather not", re.I)
# 没有更多要说的了。“没有其他的处理”说的是程序，不算。
_OVER = re.compile(
    r"(?:[^，。]{0,8}[这那](?:块|个|部分|题))?(?:我|目前|暂时|大概|基本|差不多|应该|也|真的?|就)*(?:没有?(?:什么|啥)?(?:别的|其他的?|更多的?)?(?:要|想|可以?|需要)?(?:补充|说|讲)的?|没有?(?:别的|其他的?|更多的?)|没有?了"
    r"|(?:只有|就是?|只)(?:这些|这么多|这样)|(?:说|讲)完了?|(?:已经|刚才|前面)?(?:答|说|讲)过(?:好)?[^，。]{0,4}(?:遍|次))(?:了|吧|啊|呢)*"
    r"|(?:that'?s (?:all|it)|nothing (?:else|more)(?: to add)?)(?: .{0,20})?", re.I)

_THIRD = r"用户|客户|系统|页面|前端|后端|接口|弹窗|程序|模型|服务|按钮|同事|队友|领导|组长|老师|产品|他|她|它"
_HINT = re.compile(
    r"(?:给(?!了|过|出|到)|来|要(?!是)|求|有(?:没有)?|需要|想要)[^，。]{0,5}(?:点|个|些|条)?(?:提示|线索|思路|启发|方向)|提示(?:一下|下|我|一?点)|(?:引导|点拨|带)(?:一下|我|下)|帮我(?:理|捋|想)"
    r"|\b(?:give me|any|a|some|small|get a) (?:a |small |little )?(?:hints?|clues?|pointers?|nudge)\b|help me (?:out|start|think)|point me in", re.I)
_TELL = re.compile(
    r"(?:直接|干脆|你就|就)(?:告诉|跟|给|讲|说)(?:我)?(?:讲|说)?(?:答案|吧|怎么|一下|了)|告诉我(?:答案|吧|怎么)|公布答案|(?:正确|标准)?(?:答案|做法)(?:到底)?是(?:什么|啥)"
    r"|(?:还是)?你(?:来|直接)?(?:讲|说)(?:讲|说)?(?:答案|吧)|(?:给我)?讲(?:讲|一下)(?:答案|正确)"
    r"|\b(?:just |please )?tell me(?: the answer| how)?$|what(?:'s| is) the (?:right |correct )?answer|give me the answer", re.I)

# 请面试官讲：“你能先简单讲讲一般怎么做吗”。要对着面试官说，还得有讲、解释、举例这类动作。
_SHOW = re.compile(
    r"^(?:那么?|所以|要不|不好意思|面试官|老师|这(?:块|个|里|题)|先|再|[^，。？?]{1,8}?(?=你|您))*"
    r"(?:(?:你|您)(?:能不能|可不可以|能否|是否可以|可以|能|方便|要不|先|帮我|给我|跟我|来|就)+|(?:你|您)(?=(?:说说|讲讲)(?:该|要)?(?:怎么|咋|如何))|(?:能不能|可不可以|能否|可以|能|麻烦|请)(?:你|您)?|(?:先|再|你|您|来)*(?:给|跟|帮)我)"
    r"(?:先|再|也|给我|帮我|跟我|为我|简单|大概|大致|稍微|具体|随便|详细|快速|地)*"
    r"(?:讲讲|说说|讲一?下|说一?下|解释|介绍|示范|演示|科普|举(?:一)?(?:个|两个|几个)?例|讲(?=一般|通常|怎么|常见|思路|清楚|明白)|说(?=一般|通常|怎么|常见|思路))(?P<o>.*)$"
    r"|\b(?:can|could|would) you (?:please |first |briefly |just )*(?:explain|show me|walk me through|give me an example|tell me)(?P<e> .*)?$", re.I)
_USUAL = re.compile(r"一般|通常|常见|通行|大家|思路|做法|办法|怎么(?:做|处理|办|保证|实现|设计)")
# “您能不能拿我这个项目的例子，具体讲讲代码大概怎么写”，隔着逗号，要整句看。
_SHOW_ME = re.compile(r"(?:你|您)[^。？?]{0,12}(?:能不能|可不可以|能否|可以|能|帮)?[^。？?]{0,8}(?:拿|用|举|就|按)[^。？?]{0,24}(?:例子|项目|代码|场景|情况)[^。？?]{0,6}(?:讲讲|讲一?下|说说|说一?下|演示|示范|讲)[^。？?]{0,40}(?:怎么|咋|如何|步骤|思路|做法)"
                      r"|(?:能不能|可不可以|能否|可以|能)[^。？?]{0,4}(?:拿|用|就|按)[^。？?]{2,24}(?:举|当|做)(?:一?个|成)?例子?[^。？?]{0,6}(?:讲讲|讲一?下|说说|说一?下|演示|示范|讲)?[^。？?]{0,12}[？?]")
_SHOW_OTHER = re.compile(r"题|问的|问题|你(?:的)?意思|你们|贵司|公司|团队|部门|岗位|这个词|自己|我的|我(?:来|先)|\bthe question\b|your (?:team|company)", re.I)
# 单独一个“简单”“难”多半是在讲方案。要对着面试官说，或者整句话就这么短，才算在提要求。
_DIRECTED = re.compile(r"问|来|换|题|能|可以|请|麻烦|想|希望|咱|你|您|别|[吧吗么]$|\b(?:can|could|would|please|we|you|one|question)\b", re.I)
# 反问自己这一场面得怎么样。
_MYSELF = re.compile(
    r"(?:我|今天|刚才|这场|这次|整场|整体)[^，。？?]{0,10}(?:表现|发挥|答得|回答得|面得|说得|讲得)[^，。？?]{0,6}(?:怎么样|怎样|如何|咋样|好不好|行不行|行吗|可以吗)"
    r"|(?:哪里|哪儿|哪些地方|哪(?:些)?方面|哪一?块|什么地方)[^，。？?]{0,8}(?:补|提升|提高|改进|加强|练|不足|欠缺|薄弱|不够)|(?:给我?|有(?:没有)?|对我)[^，。？?]{0,4}(?:什么)?(?:反馈|评价|点评)"
    r"|\bhow (?:did|am) i (?:do|doing)\b|\b(?:any )?feedback (?:for|on) me\b|what should i (?:improve|work on)", re.I)

_POLITE = r"(?:能|可以|可不可以|能不能|麻烦|请|你|您|咱们?|我们|稍微|是不是|要不|希望|我想|想要|想|就|再|语速|说|讲|问|来|换|先|的话|帮我|我|给|后面|接下来|下面|往后|之后|尽量|还是)*"
_SOFT = r"(?:吗|么|吧|呢|啊|呀|哈|好吗|行吗|可以吗|好不好|行不行|谢谢)*"
_SLOWER = re.compile(rf"{_POLITE}(?:得|的)?(?:放)?(?:慢(?:一)?(?:点|些)儿?|慢慢来|别(?:这么|那么)?(?:急|快))(?:说|讲|问|来)?{_SOFT}"
                     rf"|{_POLITE}一([个道步])一\1(?:来|问|说|讲){_SOFT}"
                     rf"|(?:你|您)?(?:说|讲|问|语速)?(?:得|的)?(?:太|有点|有些)快(?:了)?{_SOFT}"
                     r"|(?:can|could|would) you (?:please )?(?:slow down|go (?:a bit |a little )?slower)(?: a (?:bit|little))?(?: please)?|slow(?:er| down)(?: a (?:bit|little))?(?: please)?|(?:that'?s |you'?re going )?too fast(?: for me)?", re.I)
_EASIER = re.compile(rf"{_POLITE}(?:得|的)?(?:个|点|道|一个|一道)?(?:简单|容易|基础|浅)(?:一)?(?:点|些)?儿?(?:的)?(?:题目?|问题)?(?:开始|来|问)?{_SOFT}"
                     rf"|{_POLITE}从(?:最)?(?:简单|容易|基础|浅|具体)[^，。？?]{{0,8}}(?:问|讲|聊|说|开始|来|入手)(?:起|开始)?{_SOFT}|(?:再|然后|后面)*(?:慢慢|逐步|一步步|一点点)(?:地|再)?(?:加|变|往)?(?:难|深)(?:处)?(?:走|问)?{_SOFT}"
                     r"|(?:can|could) (?:we|you|i) (?:please )?(?:try|have|ask|start with|do|get) (?:something |an? )?(?:easier|simpler)(?: (?:one|question))?(?: please)?|(?:something )?(?:easier|simpler)(?: (?:one|question))?(?: please)?", re.I)
_HARDER = re.compile(rf"{_POLITE}(?:得|的)?(?:个|点|道|一个|一道)?(?:难|深(?:入)?|有挑战(?:性)?|有难度)(?:一)?(?:点|些)?儿?(?:的)?(?:题目?|问题)?{_SOFT}"
                     rf"|(?:这|这题|这个|问题|题目?)?(?:也|都)?太(?:简单|容易|基础)了?{_SOFT}"
                     r"|(?:can|could) (?:we|you|i) (?:please )?(?:try|have|ask|go|do|get) (?:something |an? )?(?:harder|deeper|more (?:challenging|difficult))(?: (?:one|question))?(?: please)?|(?:something )?(?:harder|more challenging)(?: please)?|(?:that'?s |this is )?too easy", re.I)

_REPORTED = re.compile(rf"(?:{_THIRD})[^，。]{{0,10}}(?:问|说|觉得|回|反馈|会)|(?:清楚|知道|明白|定义|搞懂|想想|看看|弄懂|搞清|考虑|研究|判断)(?:一下|了)?(?:什么|怎么|如何|是不是|哪)")
_CHECK = re.compile(
    r"(?:(?:这样|这么|那样|我|刚才|上面|理解|想|说|讲|答|做|回答|思路)[^，。？?]{0,8})?(?:对不对|行不行|对(?:的)?(?:吗|么|嘛|不)|行(?:吗|么)|可以(?:吗|么)|没错(?:吧|吗)|正确(?:吗|么)|合理(?:吗|么)|靠谱(?:吗|么)|有没有(?:什么)?问题|有(?:什么)?问题(?:吗|么)|算(?:不算)?(?:答)?对(?:吗|了吗)?)$"
    r"|(?:是不是|有没有)(?:我)?(?:刚才|哪里|哪儿|这里|又|都)?(?:说|讲|理解|想|答|搞)(?:错|对|偏|漏)了?(?:什么)?$|(?:说|讲|理解|想|答|搞)(?:错|对|偏|漏)了?(?:什么)?(?:吗|么|没有?|吧)$"
    r"|^(?:我|这样|这么|这里|还|也|又|是不是|有没有|会不会)*(?:漏|缺|少)了?(?:什么|啥|点什么)(?:吗|么|没有?)?$|是不是这个?(?:样|意思|道理)(?:吗|么)?$|是这个?(?:样|意思|道理)(?:吗|么)$"
    r"|(?:is|was) (?:that|this|it|my [\w ]{1,20}) (?:right|correct|ok(?:ay)?|wrong|enough|reasonable)|am i (?:right|wrong|missing (?:something|anything)|on the right track)|does (?:that|this|it) (?:make sense|sound (?:right|ok|reasonable))|did i (?:get|miss)|(?:^|, ?)(?:right|correct)$", re.I)
# “只看了答案对不对”是在讲自己怎么核对的；“你看这样对不对”才是问面试官。
_CHECKING = re.compile(r"(?<!帮我)(?<!帮忙)(?<!你)(?<!您)(?<!看)(?:看|检查|核对|确认|验证|判断|比对?|测)(?:看|一下|了|过)*[^，。？?]{1,12}(?:对不对|行不行|有没有问题|对不)$")
_LEAD = r"(?:(?:你|您|题目?|这|这里|上面|刚才|刚刚)*(?:说|问|讲|提到|写)?(?:到)?的?(?:这个|那个)?)"
_TERM = re.compile(
    rf"^{_LEAD}?(?P<a>[^，。？?]{{1,18}}?)(?:具体)?(?:是指|是|指)(?:的)?(?:是)?(?:什么|啥|哪(?:个|种|些))(?:意思|东西|概念|来着)?(?:呢|啊|呀|来着)?$"
    rf"|^(?:什么|啥)(?:是|叫)(?P<b>[^，。？?]{{1,18}}?)(?:呢|啊|呀)?$|^{_LEAD}?(?P<c>[^，。？?]{{1,18}}?)(?:是)?(?:什么|啥)意思(?:呢|啊|呀)?$"
    r"|^(?:能|可以|麻烦|请|你|您)+(?:先|帮我)?(?:解释|说明|讲)(?:一下|下)(?P<d>[^，。？?]{1,18}?)(?:吗|么|吧)?$|^(?:怎么|如何)理解(?P<e>[^，。？?]{1,18})$"
    r"|\bwhat (?:do you mean by|does|is|are|exactly is)\s+(?P<f>[\w\s/'\"-]{2,40}?)(?: mean| here)?$|\bcan you (?:explain|define)\s+(?P<g>[\w\s/'\"-]{2,40})$", re.I)
# “死锁我知道是啥”“我知道它是什么”是在说自己懂，不是在问。“我不知道它是什么”仍算问。
_KNOWS = re.compile(r"我(?:当然|也|都|是|大概|其实|倒是|还是)*(?:知道|懂|明白|清楚|了解)|\bi know\b", re.I)
_VAGUE = re.compile(r"^(?:这|那|它|题目?|问题|你|你问|刚才|答案|正确答案|原因|(?:不(?:太)?(?:确定|清楚))?(?:具体|判断)?的?(?:标准|依据)|下一(?:题|步)|我|this|that|it|the (?:question|answer)|your question|you)?(?:个|题|道题|句话?|问题)?(?:的|想问)?$", re.I)
# “重排是什么原理”“它里面是怎么算分的”“这两个有什么区别”，问的是一样东西怎么运转。
_WORKS = re.compile(
    rf"^{_LEAD}?(?:那么?|所以)?(?P<h>[^，。？?]{{1,20}}?)(?:到底|究竟|具体|底层|内部|里面|本身|大概|一般|通常)*(?:的)?(?:"
    r"(?:工作|底层|实现|背后)?(?:的)?(?:原理|机制)(?:到底|具体)?是?(?:什么|啥|怎样的?|怎么样的?|怎么回事)"
    r"|是?一?个?(?:什么|啥|怎么个?|怎样的?|哪种)(?:样的?)?(?:工作|底层|实现)?的?(?:原理|机制|道理)"
    r"|是?(?:怎么|如何|咋)(?:工作|运作|运转|实现|做到|算分?|打分|排序?|判断|比较)(?:出来|到)?的"
    r"|(?:有|是)(?:什么|啥|哪些)(?:本质)?上?的?(?:区别|不同|不一样|差别|差异))(?:呢|啊|呀|来着)?$"
    r"|^(?:那么?|所以)?为(?:什么|啥)(?P<w>(?:要|得|需要|不)[^，。？?]{1,18})$"
    r"|^how (?:does|do) (?P<i>[\w\s/'-]{2,40}?) work$|^what(?:'s| is) the difference between (?P<j>[\w\s/'-]{3,60})$", re.I)
# 话里还有“看、想、搞清楚”这类动作，或者说的是自己的系统，是在讲经过，不是在问。
_FIGURING = re.compile(r"我|咱|看|查|想|搞|弄|讲|说|写|问|知道|清楚|理解|明白|了解|记|关心|关注|取决|决定|研究|学|解释|是|要|会|能|把|对比|核对|观察|测|验证|区分|判断")
_OF_HIMSELF = re.compile(r"我|自己|没(?:有)?(?:用|看|了解|学|接触|研究|深入|细)|只(?:会|是)(?:调|用)|\bi\b", re.I)
_METHOD = re.compile(
    r"^(?:那|这|这种|这类|这个|这道|对于)*(?:题目?|问题)?(?:我|咱)?(?:一般|通常|到底|应该|该|要|得|可以|是)*(?:怎么|如何|咋|从哪(?:儿|里)?)(?:个)?(?:去)?(?:答|回答|说|讲|入手|开始|开头|开口|组织|下手|切入)(?:比较|才|更|会)?(?:好|合适)?(?:一?点|一?些)?的?(?:呢|啊|呀)?$"
    r"|(?:你|您|这题?|面试官)(?:们)?(?:是|主要)?(?:想|要|希望)?(?:听|考|看|考察|了解)(?:到)?(?:我)?(?:的是)?(?:什么|啥|哪(?:方面|些|个))(?:呢|啊|内容|东西)?$|(?:答|说|讲)到(?:什么|哪种|多细|啥)(?:程度|地步)?(?:呢)?$"
    r"|how (?:should|do|would|can) i (?:answer|approach|start|structure|tackle)|what (?:are you|exactly are you) (?:looking for|expecting|after)|how (?:much detail|detailed)", re.I)

# ---- 话尾在问面试官。这几种要整句整句看：里头带着逗号，拆成小句就认不出来了。

_ENDS_ASKING = re.compile(r"(?:[？?]|(?:吗|(?<![什怎那这多])么|呢|呀)[。.…]*)\s*$")
# 确认这一问指的是哪一种、想听哪方面，或者自己举的例子算不算。问的是题目，不是在答题。
_WHICH = re.compile(
    r"(?:您|你)(?:们|这边|刚才|刚刚|上面|这里|这)*(?:说|问|指|讲|提)(?:到|过|出)?的[^。？?]{0,30}?(?:是(?:指|说|哪|什么|啥|不是|那种|这种|要|想)|指(?:的)?是|具体|还是)"
    r"|(?:您|你)(?:这么|这样)问|(?:您|你)问(?:这个|我这个|的(?:这个)?)[^。？?]{0,8}是"
    r"|(?:您|你)(?:这边|们|现在|一般|主要|更|其实|是|还是|最|，|\s)*(?:想|希望|关注|看重|在意|要)(?:要|是)?(?:让|听|了解|问|知道|看|能|我|考|从|哪|的是)"
    r"|(?:符合|切合)(?:您|你)|(?:(?:您|你)(?:看|觉得|说)?|需要|要不要|用不用)(?:我)?(?:还|再|先|重点)?(?:需要|要|用)?(?:我)?(?:再|先|多|重点)?(?:讲|说|聊|展开|补)(?:充)?(?:一下|下)?(?:哪|什么|啥)"
    r"|(?:^|[，,…\s])(?:(?:这|那)(?:个|里的?|种)?[^，。？?]{0,14}|[“‘\"「『][^”’\"」』]{1,18}[”’\"」』])[^，。？?]{0,4}?[，,]?(?:具体|主要|到底)?(?:是指|指的是|是说|指(?=什么|哪))"
    r"|^(?:是指|指的是|是说)|^(?:您|你)(?:的意思)?是(?:说|指|想问|在问)(?!过)"
    r"|(?:这|那)(?:个|种|块|样|些)?(?:也|能|还)?算(?:是)?(?!法|力|出|下来|分|账|一下|了)[^，。？?]{0,12}(?:吗|么|不算)[？?。\s]*$"
    r"|(?<!what )(?<!what's )\b(?:do|did) you mean\b.*\bor\b|\bare you (?:asking|referring|looking)\b.*\bor\b|\bwhich (?:one|part|aspect|kind) (?:do|are|would) you\b", re.I)
_CHOICE = re.compile(r"还是|哪(?!怕)|什么|啥|\bor\b|\bwhich\b", re.I)
_WONDERING = re.compile(r"不(?:太|大|是很)?(?:确定|清楚|明白|知道|懂)|拿不准|想(?:先|再)?(?:确认|请教|问|弄清|搞清|知道)")
_MEANS = re.compile(r"(?:是|您|你)指|指的是|(?:您|你)(?:的意思)?是说")
# 夹在前后的几句：接着列另一种可能，说为什么要问，或者说自己拿不准。
_GOES_ON = re.compile(r"^(?:或者(?:说)?|还是(?:说)?|比如(?:说)?|是(?!不是|吗|吧|的|啊)|像|要么)")
_BECAUSE = re.compile(r"^(?:因为|毕竟|这两(?!.{0,3}(?:我|当时))|所以不)")
_DID_IT = re.compile(r"我们?(?!(?:有点儿?|也|还|就|都|是|只是)?(?:想|怕|担心|不|没|拿不准))|当时|之前")


def _reasons_after(parts, at):
    """问完以后都是在说为什么要问：“因为如果是第三方，网络波动大；如果是内部，处理又不一样。我想确认一下范围。”里头说到自己做过的，就算他接着讲了。"""
    tail = [_FILLER.sub("", s.strip()) for s in parts[at + 1:]]
    return bool(tail) and bool(_BECAUSE.match(tail[0])) and not any(_DID_IT.search(s) for s in tail)
_HESITATES = re.compile(r"^(?:这(?:块|个|里|点)?|那个?|但是?|不过|其实|主要是?|就是)*(?:我|也|还|都|真|当时|之前|…|\s)*(?:有点儿?|不太|不(?=确定|清楚|知道|懂|明白)|没(?:有)?(?:太|怎么|考虑|想|接触|遇|了解|研究|细|(?:处理|做|碰|用|试)过)|拿不准|想(?:先|再)?(?:确认|请教|问|弄清|搞清|知道)|怕)"
                        r"|^.{0,20}(?:拿不准|不(?:太)?确定|没(?:太)?想好|不(?:太)?清楚)[^，。]{0,4}[。.…\s]*$")
# 问有没有别的做法，不是在问自己的办法对不对。
_ALTERNATIVE = re.compile(r"还有(?:没有)?(?:什么|啥)?(?:别的|其他的?|更好|更合适|更稳妥|更简单)(?:的)?(?:常见|通用)?(?:的)?(?:做法|办法|方法|方案|思路)")
_WHY_HOW = re.compile(r"为什么|为啥|为何|怎么(?:做|弄|处理|用|办)|该怎么|如何")
# 问这件事一般怎么做、该看什么，或者问你怎么看。
_USUALLY = re.compile(
    _ALTERNATIVE.pattern + r"|(?:该|应该)怎么(?:弄|做|办)(?:呢|呀|啊)?[？?]?$|(?:一般|通常|正常(?:来说)?|常见|通用|业内|行业里?|标准|别人|大家|大厂)[^。！？?]{0,36}(?:怎么|如何|咋|哪|什么|啥)"
    r"|(?:有没有|是不是有|有)(?:什么|啥)?[^。！？?]{0,12}(?:通用|统一|标准|固定|现成|更好|简单|折中|靠谱|成熟|推荐)的?[^。！？?]{0,16}(?:方法|办法|做法|方案|标准|公式|套路|规则|思路|指标|工具|参考|经验)"
    r"|(?:您|你)(?:觉得|认为|建议|推荐)[^。！？?]{0,40}(?:怎么|如何|什么|啥|哪|更好|更合适)"
    r"|(?:您|你)(?:一般|通常|平时|自己)?会?(?:怎么|如何|咋)(?:做|处理|设计|选|办|解决|判断|定|搞|弄)"
    r"|还有(?:没有)?(?:什么|哪些?|啥)(?![^。！？?]{0,8}(?:补充|了解|想问|要问|需要我))"
    r"|\b(?:usually|normally|typically|in practice|best practice|commonly)\b|\bwhat would you (?:do|recommend|suggest)\b", re.I)

_LOOSE_ASK = re.compile(r"[？?]|吗|呢|么$|什么|啥|怎么|如何|是不是|对不对|哪(?!怕)|能不能|可不可以|请教|想问|问一下|你们|\b(?:what|how|why|which|is|are|does|do|can|could|should)\b", re.I)
# 小句一开口就在说自己。“不知道的键会返回None”“忘了释放锁会一直占着”讲的是程序。
_LOOSE_STUCK = re.compile(
    rf"(?:[\w]{{1,10}}(?:这块|这个|这部分|方面))?{_WHO}*(?:不(?:太|大|是很|怎么|是特别)?(?:(?:知道|清楚|记得|了解|熟悉|懂|确定)(?!的)|会(?=答|说|讲|这|了?$))"
    r"|[答说讲想回]{1,2}不(?:太)?(?:上来|出来|起来|明白|清)|没(?:有)?(?:什么|啥)?(?:思路|头绪|想法|概念)|忘(?:了|记了)(?=$|怎么|具体|是|当时)|记不|卡(?:住|壳)|(?:懵|难)了?$|(?:脑子|一片空白))"
    r"|.*\b(?:i (?:don'?t|do not|can'?t) (?:really )?(?:know|remember|recall|think)|no idea|i'?m (?:stuck|not sure))\b", re.I)
_HALFWAY = re.compile(r"(?:后面|接下来|再往下|剩下|之后|再然后|但是?|不过|具体|but|after that|then)", re.I)
# 讲完补一句没把握是谦虚，不是卡在半路。
_MODEST = re.compile(r"(?:不(?:太|大|是很|敢)?(?:确定|肯定)|拿不(?:太)?准|没(?:什么|太)?把握|\bnot (?:so |quite |really )?sure)(?:哈|啊|呢|吧|哦|了)*$", re.I)
# 请你把这一问换个说法，或者说得好懂一点。要的是同一道题，不是换题，也不是要答案。
_REWORD = re.compile(
    rf"{_POLITE}换[^，。？?]{{0,4}}(?:说法|问法|讲法|表述|方式(?:来|再)?(?:问我?|说|讲|表达|解释))(?:一下|一遍|问我?|给我|来问)*{_SOFT}"
    rf"|{_POLITE}(?:解释|说明|讲讲|说说|讲一下|说一下)(?:一下)?(?:这道|这个|刚才的?|刚才那道|你的|您的)*(?:题目?|问题|题意)(?:的?意思)?{_SOFT}"
    rf"|{_POLITE}(?:把)?(?:这道|这个|刚才那道|刚才的?)?(?:题目?|问题)?(?:说|讲|解释|表述)(?:得|的)?(?:再)?(?:更)?(?:简单|通俗|直白|明白|清楚|具体|好懂)(?:一)?(?:点|些)儿?{_SOFT}"
    rf"|{_POLITE}(?:说|讲)(?:人话|大白话|白话){_SOFT}"
    r"|(?:can|could|would) you (?:please )?(?:rephrase|reword|(?:say|put|ask) (?:that|this|it|the question) (?:in )?(?:differently|another way|more simply|(?:other|simpler|plain) (?:words|english)))(?: (?:that|this|it|the question))?(?: please)?"
    r"|(?:please )?rephrase(?: (?:that|this|it|the question))?(?: please)?", re.I)
_LOST_YOU = re.compile(r"(?:没(?:太|大|怎么)?(?:有)?(?:听|看)?(?:懂|明白|理解|跟上|反应过来)|不(?:太|大|是很)?(?:懂|明白|理解))", re.I)
_THE_REST = re.compile(r"后面|接下来|再往下|剩下|之后|再然后|具体|after that|then", re.I)


@dataclass(frozen=True)
class Heard:
    """这句话里能从词面确定的部分。said是去掉提问、卡壳和客气话以后剩下的内容。"""

    asks: str = ""  # term、check、method、employer、which、usual
    question: str = ""  # 他问的那一句
    help: str = ""  # hint、tell，show是请面试官先讲讲一般怎么做
    stuck: bool = False
    pace: str = ""  # slower、easier、harder
    said: str = ""
    style: str = ""  # whole、brief、scene：他想让你怎么问，easy是想聊得轻松些
    reword: bool = False  # 请你把这一问换个说法

    @property
    def answered(self):
        return size(self.said) >= 8

    @property
    def pure(self):
        """没有作答，只是在问、卡住了，或想换个快慢。"""
        return not self.answered and bool(self.asks or self.help or self.stuck or self.pace or self.style or self.reword)

    @property
    def aside(self):
        """答完又问的那一句。"""
        return self.question if self.answered and self.asks else ""


def size(text):
    """汉字算一，英文一词算二，和说出来的时长大致成比例。"""
    return len(_HAN.findall(text)) + 2 * len(re.findall(r"[A-Za-z0-9]+", text))


def sentences(text):
    return [part.strip() for part in _BREAK.split(text) if part and part.strip()]


IDENTITY = ("我是AI面试官，不是真人。", "I'm an AI interviewer, not a human.")
CONTINUE = ("刚才那题，请接着说。", "Please continue with the previous question.")
_WHO_ZH = re.compile(r"(?:真人|人工(?:智能)?|人类|(?:^|(?<=[是个像位]))人|(?<![a-z])(?:AI|[a-z]*GPT)(?![a-z])|机器人?|大模型|程序)(?:面试官?)?", re.I)
_WHO_EN = r"(?:(?:an?|the) )?(?:real (?:person|human)|human|person|AI|(?:chat)?bot|robot)(?: interviewer)?"
_IDENTITY_EN = re.compile(rf"(?:are you|am i (?:talking|speaking|chatting) (?:to|with)) (?:really |actually )?{_WHO_EN}(?:,? or {_WHO_EN})?[。！？!?.…\s]*", re.I)
_OTHER_END = re.compile(r"[你您]|对面|那头|[这那]边|背后|后面|[跟和陪与]我(?:聊天?|说话|对话|面试)|面试?我|接的|我(?:现在)?(?:是不是|是)?在?[跟和与]")
_GUESS = re.compile(r"是不是|该不会|不会是|难道|莫非|还是|哪家|确定|真的|[吗么吧呢？?]")
_ABOUT_WORK = re.compile(r"的?(?:方向|岗位|项目|产品|应用|功能|开发|平台|客服|审核|系统|服务|技术|算法|模型|员|语言|学习|识别|工程|才|数)")
_OWN_WORK = re.compile(r"(?<!面)(?<!面试)我(?:们)?(?:之前|曾经|当时)?(?:的|负责|做|写|用|实现|开发|设计|判断)|(?:是我|由我)(?:们)?")
_IDENTITY_ROLE = re.compile(r"(?:是|像|由|[跟和与]|接的|[你您]|对面|这边|那边|那头)(?:真的?|一个|一位|个|接的|哪家的?)*$")
_REPORTING_VERB = re.compile(r"(?:(?:说|问|回复)(?:了|过)?(?:用户|同事|客户|它|他|她|机器人|系统)?|\b(?:ask(?:s|ed)?|said|says))[，,。.!?：:“「‘\s]*$", re.I)
_IDENTITY_INTRO = r"(?:对了|等一下|(?:顺便|我想|想|请)(?:问|确认)(?:一下|一句|下)?|面试官|老师|by the way|btw)[，,\s]*"
_IMPERSONATION = re.compile(
    r"我(?:这边|就|确实|当然|真)?是(?:个|一[个位])?(?:真人|人类|人(?=[，,。！!呀啊]|$))|把我当(?:成|作)?真人|真人面试官|我(?:并|可)?不是(?:个|一个|什么)?(?:AI|机器人|人工智能|大模型)"
    r"|\bi(?: am|['’]m) (?:really |actually )?(?:(?:a )?(?:real (?:person|human|interviewer)|human)|not (?:an? )?(?:AI|(?:chat)?bot|robot))\b"
    r"|\b(?:real person|human) interviewer\b", re.I)


def _asks_identity(clause):
    if _IDENTITY_EN.fullmatch(clause):
        return True
    plain = re.sub(r"\s+", "", clause)
    who = _WHO_ZH.search(plain)
    if not who or not _GUESS.search(plain) or _OWN_WORK.search(plain):
        return False
    if any(_ABOUT_WORK.match(plain, word.end()) for word in _WHO_ZH.finditer(plain)):
        return False
    lead = plain[:who.start()]
    if re.search(r"说(?!话)|问|回复", lead) or lead and not _IDENTITY_ROLE.search(lead):
        return False
    # 只说身份词时，省掉的主语就是面试官。
    rest = _WHO_ZH.sub("", plain)
    return bool(_OTHER_END.search(plain) or re.fullmatch(r"(?:还是|[啊呀吗么吧呢？?。！!，,])*", rest))


def before_identity(text):
    """只认直接问面试官的尾句，前面说过的回答照记。"""
    parts = list(re.finditer(r"[^，,。！？!?；;\n]+[。！？!?；;]*", text))
    for part in parts[-2:]:
        lead = re.sub(_IDENTITY_INTRO + "$", "", text[:part.start()].strip(), flags=re.I)
        clause = text[part.start():].strip()
        if part != parts[-1] and not _IDENTITY_EN.fullmatch(clause):
            tail = parts[-1][0].strip()
            if re.match(r"感觉|听起来|看起来|回答|回复|反应|说话|语速", tail):
                clause = part[0].strip()
            elif not re.match(r"还是|哪家|对吧", tail):
                continue
        clause = re.sub("^" + _IDENTITY_INTRO, "", clause, flags=re.I)
        if clause.startswith("还是") and lead:
            continue  # 要连同前半句一起看，不能把转述的后半句单独认成反问。
        if _asks_identity(clause):
            if _REPORTING_VERB.search(lead):
                return None
            return lead if _clauses(lead) else ""
    return None


def identity_reply(text, english):
    if not english and re.search(r"哪家的?大模型", text):
        return "我是AI面试官，用的是大模型，不是真人。"
    return IDENTITY[english]


_FIELD = re.compile(r"(?<![a-zA-Z0-9_])(?:line|reply|bridge|waiting|asks|basis_quote|evidence_ids|clarity|interaction|action)(?![a-zA-Z0-9_])", re.I)
_HEADER = re.compile(rf"^(?:[＊*#\x60]*\s*)?{_FIELD.pattern}\s*[=：:]\s*", re.I)
_INSTRUCTION = re.compile(rf"{_FIELD.pattern}\s*(?:[=：:]|就|只|再|接|留|问|说|写|用|不|从|里|先|要|应|把|给|跟|改|别)|(?:写在|放在|写成){_FIELD.pattern}", re.I)
_DOUBLED = re.compile(r"(如果|假如|假设|要是|万一|因为|所以|但是|然后|接着|那么)(?:\s*\1)+")
_ACK = re.compile(r"^(?:行|好的?|嗯|可以|没问题)[，,]?(?:[^。！？?]{0,12}(?:轻松|随意|慢一点|放松)[^。！？?]{0,5})?[。！]$")


def honest(text):
    """去掉身份冒认、写法说明和重复的应声。"""
    def claimed(part):
        return _IMPERSONATION.search(part) or _IMPERSONATION.search(re.sub(r"\s+", "", part))

    text = _DOUBLED.sub(r"\1", text)
    if not (_FIELD.search(text) or claimed(text) or re.search(r"[。！](?:行|好|嗯|可以|没问题)", text)):
        return text
    kept = []
    for part in sentences(text):
        part = _HEADER.sub("", part)
        if not part or claimed(part) or _INSTRUCTION.search(part):
            continue
        if kept and _ACK.match(part) and _ACK.match(kept[-1]):
            continue
        kept.append(part)
    return (" " if not _HAN.search(text) else "").join(kept)


def _bare(clause):
    return _END.sub("", _FILLER.sub("", clause.strip()))


_GETS_DOWN = re.compile(r"(?:一般|通常|大家|别人).*从哪(?:儿|里)?(?:去)?(?:入手|下手|切入|着手)")


def _how_to_answer(clause):
    """问这种题怎么答。“一般是从哪下手比较好”问的是事情怎么做，不是题怎么答。"""
    return _METHOD.search(clause) and not (_GETS_DOWN.search(clause) and not re.search(r"题|问题|[答说讲]", clause))


def _asks(clause):
    """这一小句是不是在问面试官。转述别人的话、说自己当时想弄清什么，都不算。"""
    if _REPORTED.search(clause) or len(clause) > 60:
        return ""
    if _how_to_answer(clause):
        return "method"
    if _CHECK.search(clause):
        return "" if _CHECKING.search(clause) else "check"
    if match := _TERM.search(clause):
        term = next((v for v in match.groupdict().values() if v), "")
        return "" if _VAGUE.search(term.strip()) or _KNOWS.search(clause) else "term"
    return ""


def _wonders(clause, later, asked):
    """问一样东西怎么运转、有什么区别。后面接着自己答的是设问，照着念题的也不算。"""
    match = _WORKS.search(clause)
    if not match or len(clause) >= 4 and clause in asked:
        return ""
    if _FIGURING.search(match["h"] or "") or re.search(r"我|咱", match["w"] or ""):
        return ""
    return "" if later and not _OF_HIMSELF.search(later) else "term"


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


_NO_IDEA = re.compile(r"(?:没(?:有)?(?:怎么|真正|实际|真的?|太|专门)?(?:做|接触|用|学|了解|研究|部署|遇到|搞|碰)过?|没(?:有)?(?:什么|啥|太多|任何|相关|这方面的?)?(?:概念|经验|思路|头绪|印象)"
                      r"|不(?:太|大|是很|怎么|是特别)?(?:懂|熟|了解))(?!的)|\b(?:never|no idea|not familiar)\b", re.I)


def _opening(text):
    return [c for c in _clauses(text) if size(c) > 3][:2]


def blank(text) -> bool:
    """一开口就在说自己没接触过、没概念，不是讲了一段才说拿不准。光把题缩小，他还是接不上。"""
    return any(_NO_IDEA.search(c) and not re.search(_THIRD, c) for c in _opening(text))


def lost(text) -> bool:
    """一开口就说不上来：没接触过，或者不知道、不清楚、没想过。"""
    return blank(text) or any(about_self(c) for c in _opening(text)[:1])


def _owns_up(clause) -> bool:
    """这一小句是在说自己不会、没碰过、没想过。讲程序、讲别人的不算。"""
    return not re.search(rf"^(?:{_THIRD})", clause) and bool(_stuck(clause) or _LOOSE_STUCK.match(clause) or _NO_IDEA.search(clause) or _LEFT_OUT.match(clause))


def admits(text) -> bool:
    """话里明说了自己没碰过、没想过、说不清，或者心里没底。"""
    return any(_owns_up(c) or _no_grip(c) for c in _clauses(text))


def _no_grip(clause) -> bool:
    return bool(_NO_GRIP.search(clause)) and not re.search(rf"^(?:{_THIRD})", clause)


# “我不太确定您指的是哪一步”：不清楚的是题意，不是自己不会。
_YOUR_MEANING = re.compile(r"(?:不(?:太|大|是很|怎么)?(?:确定|知道|清楚|明白|理解)|没(?:太|大)?(?:听)?(?:懂|明白)|拿不(?:太|大)?准)(?:[^，。]{0,3}(?:[您你]|这?(?:道|个)?题)|[^，。]{0,4}(?:往|从|朝)?哪(?:个|些|方面)?(?:方向|角度|方面|层面)?(?:来|去)?[答讲说聊])")


def _unsure(clause) -> bool:
    """这一小句在说自己不会、没把握。讲程序、讲别人、讲后果的不算，没听清你指的是哪个也不算。"""
    if _YOUR_MEANING.search(clause):
        return False
    if _LOOSE_STUCK.match(clause) or _stuck(clause) or _no_grip(clause):
        return True
    found = _ADMITS.search(_OF_PROGRAM.sub("", clause))
    if not found or re.search(rf"^(?:{_THIRD})", clause):
        return False
    return not _JAMMED.search(found[0]) or bool(re.search(r"我|脑子|这(?:个|块|里|部分|一步)", clause)) and not re.search(_THIRD, clause)


# “这个我当时没太注意”“当时没做太复杂的判断”：不是说不出来，是当时就没往这上头想。
_NO_HEED = re.compile(rf"(?:{_WHO}|当时|那时候?|之前|好像|自己|[，,…。.\s])*没(?:有)?(?:怎么|专门|特别|太|多)*(?:(?:刻意|特意|注意|留意|考虑|细看|细想|深究|想(?!到))|做(?:太|什么)(?:多|复杂|特别|专门))")


# 说得出为什么这么做、比别的好在哪。只把做过的事顺着说一遍的没有这些。
_REASONS = re.compile(r"因为|为了|避免|防止|怕(?!是)|不然|否则|而不是|考虑到|毕竟|省得|免得|以免|不想|代价|相比|比起|容易(?:让|把|出|造成|导致)|这样(?:就|能|可以|才|既|比)|比[^，。]{1,10}(?:稳|快|准|好|省|合适)"
                      r"|\b(?:because|so that|to avoid|to prevent|instead of|rather than|otherwise|trade-?off)\b", re.I)


def reasons(text) -> bool:
    return bool(_REASONS.search(text or ""))


_NOT_TRIED = re.compile(r"没(?:有)?(?:怎么|真正?|实际|专门|特意|亲自|单独|仔细|具体|太|去)*(?:做过|做(?:完|过)?(?:测试|压测|对比)|压?测(?:试)?过?|试过|处理过|验证过|跑过|跑[^，。]{0,6}对比|比对过)")
_TRYING = re.compile(r"我(?:猜|觉得|想|会|打算)|也许|可能|应该|大概|感觉|要是|如果|是不是|要不要|该怎么|没(?:有)?(?:具体的?)?(?:监控|测试)?数据")


def opens_short(text) -> bool:
    """一开口先说自己当时没注意、没碰过、没想过。后面补上的多半是现想的。"""
    return not _NOT_HIS.search(text) and any(_owns_up(c) or _NO_HEED.match(c) or _NOT_TRIED.search(c) for c in _opening(text))


def would_try(text, cue) -> bool:
    """没做过，但还在想这道题。只陈述经历或分工的不追。"""
    return bool(_NOT_TRIED.search(text) and not _NOT_HIS.search(text) and not did_another_way(text)
                and (cue.asks == "usual" or cue.help == "show" or _TRYING.search(text)))


# “没用加权求和那种方式”“没搞特别复杂的压测”。“没用过”“没细想”不在内，那是真没做。
_NOT_THAT_WAY = re.compile(r"没(?:有)?(?:专门|特意)?(?:用|搞|做|走|选|采用|上)(?!过|到)")
_BUT_DID = re.compile(r"(?:我|我们)(?:这边)?(?:当时)?(?:是|就|先|直接|主要|后来|然后|只)+[^。！？?]{0,24}?(?:用|取|看|配|写|按|照|拿|分|跑|加|存|调|查|比|设|定|改|走)")


def did_another_way(text) -> bool:
    """说了没用哪一种，紧接着就讲自己用的是哪一种。这是在答题，不是说不上来。"""
    parts = [s for s in sentences(text) if size(s) > 3]
    if not parts or not _NOT_THAT_WAY.search(parts[0]) or any(_owns_up(c) and not _NOT_THAT_WAY.search(c) for c in _clauses(parts[0])):
        return False
    return any(_BUT_DID.search(s) and not re.search(r"[？?]|应该|可能|打算|我(?:们)?会|不(?:太)?(?:清楚|知道|确定)", s) for s in parts[:3])


def _lost_for_words(text) -> bool:
    """一段话里有三小句都在说自己不会，而且最后还停在这上头。"""
    own = [_owns_up(c) for c in _clauses(text)]
    return sum(own) >= 3 and any(own[-2:])


def _only_guessing(text, question="") -> bool:
    """一开口就说当时没想过，中间带着问号猜了一句，末了又说不确定。讲出一大段做法的不算。"""
    guessed = guess(text, question)
    return bool(guessed) and opens_short(text) and wavers(text) and content(text) - size(guessed) < 32


def wavers(text) -> bool:
    """讲完了又说自己这块没想过、记不清、没把握。讲得再具体，也不能当成他已经很稳。"""
    clauses = _clauses(text)
    return any(map(_unsure, clauses[-3:])) or sum(bool(_LOOSE_STUCK.match(c) or _stuck(c)) for c in clauses) > 1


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


# 他问你还记不记得以前那几场。答什么要看这一问带没带往期，不由面试官随口说。
_LAST_TIME = re.compile(r"上一?(?:场|回|次)|前(?:一|两|几)?(?:场|次|回)|(?:之前|以前)(?:的|那)?(?:一|几)?(?:场|次|回)|往期|(?:之前|以前|上个?[周月])(?:的)?(?:面试|模拟)|\b(?:last|previous|earlier) (?:time|session|interview|round)\b", re.I)
_REMEMBER = re.compile(r"(?:(?<!我)(?<!我还)(?<!我也)记得|(?<!我)(?<!我还)(?<!我也)有印象|有(?:聊天)?记录|(?:看|查|翻)得到)[^，。？?]{0,24}(?:吗|么|嘛|不|没有?|呢)$|(?:记不记得|有没有(?:印象|记录))"
                       r"|\b(?:do|can) you (?:still )?(?:remember|recall|have)\b", re.I)


def asks_memory(text) -> str:
    """话尾在问你记不记得以前的场次，返回那一句。"""
    parts = sentences(text)[-3:]
    for i in range(len(parts) - 1, -1, -1):
        if any(_REMEMBER.search(c) for c in _clauses(parts[i])) and _LAST_TIME.search("".join(parts[max(0, i - 1):i + 1])):
            return parts[i]
    return ""


def recalled(text) -> str:
    """他提起以前那几场时点了名的东西。“我记得上一场也聊过限流，你还有印象吗”留下“限流”。"""
    left = "，".join(c for c in _clauses(text) if not _REMEMBER.search(c) or _LAST_TIME.search(c))
    return re.sub(r"(?:我)?(?:还|也)?(?:记得|有印象)|记不记得|有没有(?:印象|记录)|(?:我们|咱们|你|我)?(?:也|就|都)?(?:聊|说|讲|提|问|谈|答|回答|面)(?:过|到过?|起过?)(?:的)?|(?:模拟)?面试|这(?:一)?(?:道)?题|[吗么嘛呢]$", "，", _LAST_TIME.sub("，", left))


NO_PAST = ("以前的场次这一场没带上，我这边看不到。当时怎么说的，你直接再讲一遍就行。",
           "Your earlier sessions weren't brought into this one, so I can't see them. Just tell me again.")
PAST_APART = ("以前的场次带上了，但我没找到和这一题对得上的。当时怎么说的，你直接再讲一遍就行。",
              "I do have your earlier sessions here, but I can't find anything in them that matches this question. Just tell me again.")
_FORGETS = re.compile(r"(?:不|没(?:有)?|无法|不能|看不到)(?:参考|保留|保存|记录|记得|看到|访问|查看|印象)?[^，。]{0,6}(?:过往|以往|之前|以前|往期|上一?场|历史)(?:的)?(?:记录|面试|场次|内容|对话)?")


def forgets(reply) -> bool:
    """面试官说自己看不到以前的场次。"""
    return bool(_FORGETS.search(reply or ""))


# 问的是对方公司。只写“公司”“团队”的句子多半在讲自己的经历，留给面试官判断。
# 待遇逐项核对，五险不含公积金。
EMPLOYMENT = {
    "双休": r"双休|单休|大小周|周末(?:都)?休息|周休[二两2]天",
    "五险一金": r"五险一金",
    "五险": r"五险(?!一金)|社保",
    "公积金": r"公积金",
    "加班": r"加班",
    "年假": r"年假|年休假",
    "上班地点": r"(?:上班|工作|办公)(?:地点|地址|城市|在哪|位置)|(?:在哪[儿里]?|哪里|哪儿|哪个城市)(?:上班|办公|工作)",
    "薪资": r"薪(?:资|酬|水)|工资|[年月底时日]薪",
    "福利": r"福利|待遇",
}
JOB_TERMS = "|".join(EMPLOYMENT.values())
EMPLOYER_TERMS = JOB_TERMS + r"|你们|贵(?:司|公司|团队)|这个岗位|入职|转正|带教|导师"
_THEIRS = re.compile(EMPLOYER_TERMS + r"|该岗位|试用期|(?:团队|部门)(?:现在)?有?(?:多大|多少人|几个人)"
                     r"|\b(?:your (?:team|company)|this (?:role|position))\b", re.I)
_INQUIRING = re.compile(r"[？?]\s*$|(?:吗|呢|么|多少|几个?人|几天|怎么样|如何|在哪[儿里]?|有哪些|哪[里儿]上班)[。.\s]*$")


# “你们一般说的抖动是什么意思”里的你们，是说干这行的人。问的是这个词，不是哪家公司。
_MEANING = re.compile(r"(?:什么|啥)意思|指(?:的)?(?:是)?(?:什么|啥)|怎么理解|(?:什么|啥)概念|(?:是|到底|究竟|拿来|用来)(?:干嘛|干吗|干什么|干啥|做什么|做啥)(?:用)?的?(?:呢|啊|呀)?[？?。\s]*$|\bwhat (?:do|does) .{1,40} mean\b", re.I)
_THEIR_OWN = re.compile(r"贵(?:司|公司|团队)|公司|团队|部门|岗位|入职|转正|薪|待遇|带教|导师|试用期|\byour (?:team|company)\b", re.I)


def asks_meaning(sentence):
    return bool(_MEANING.search(sentence)) and not _THEIR_OWN.search(sentence)


def _asks_employer(sentence):
    return (bool(_THEIRS.search(sentence)) and bool(_INQUIRING.search(sentence)) and not _REPORTED.search(sentence) and not asks_meaning(sentence)
            and not re.search(r"我们(?:组|团队|公司|部门|当时|那时)", sentence))


def _rewords(clause):
    """这一小句是在请你换个说法。“我换个说法”“说简单点就是”是他在讲自己的话，不算。"""
    if not _REWORD.fullmatch(clause):
        return False
    if re.search(r"你|您|[吗么]|能|可以|请|麻烦|[a-z]", clause, re.I):
        return True
    return "换" in clause and not re.match(r"[^换给帮跟]*我", clause)


def asks_reword(sentence) -> bool:
    """这个问句只是在请你换个说法，不是等着回答的问题。同一句里还问了别的，不算。"""
    clauses = [c for c in map(_bare, _COMMA.split(sentence)) if c]
    return any(map(_rewords, clauses)) and not any(_asks(c) for c in clauses if not _rewords(c))


def reworded(turns, session_id) -> bool:
    """他上次答过以后，已经替他换过一次说法。"""
    for turn in reversed(turns):
        if turn.get("session_id") != session_id or turn.get("retracted"):
            continue
        if (turn.get("decision") or {}).get("intent") == "rephrase":
            return True
        if not turn.get("control"):
            return False
    return False


def _paced(clause):
    """这一小句只是在说快慢、难易。“太快了，慢一点”两句都是，“这套方案慢一点，但是稳”不是。"""
    return any(rule.fullmatch(clause) for rule in (_SLOWER, _EASIER, _HARDER))


def read(text, asked=""):
    """按小句认：他问了什么、要不要提示、是不是卡住了，剩下的才是他讲的内容。asked是正在问他的那道题。"""
    if only_fillers(text):
        return Heard(stuck=True)
    if not re.search(JOB_TERMS, text) and (request := _material_or_choice(text, asked)):
        return request
    asks, question, helps, pace, style, stuck, said, reword = "", "", "", "", "", False, [], False
    near, previous, since = "", "", []  # near是说自己不会的那半句连着它前面的，since是这以后又讲的
    # “不会，它直接返回”里的不会是答案。单独一句时看问的是不是会不会。
    answers_no = yes_or_no(asked) or any(not _stuck(c) and not _FILLER.match(c + "，") for c in _clauses(text)
                                         if not _HINT.search(c) and not _TELL.search(c) and not _asks(c))
    whole = sentences(text)
    waiting, pending, parts = ("", "", whole) if whole and _asks_employer(whole[-1]) else _at_the_end(whole, asked)
    for index, sentence in enumerate(parts):
        if index >= len(parts) - 2 and _asks_employer(sentence):
            clauses = [c for c in _COMMA.split(sentence) if c.strip()]
            at = next((i for i, c in enumerate(clauses) if _THEIRS.search(c) or _FILLER.match(c.strip() + "，") and not _bare(c)), 0)
            own = "，".join(c for c in map(_bare, clauses[:at]) if c)
            more = _bare("，".join(clauses[at:]))
            asks, question = "employer", f"{question}？{more}" if asks == "employer" else more  # 连着问了两件，都要答到
            if own:
                said.append(own)
            continue
        if _SHOW_ME.search(sentence) and not _SHOW_OTHER.search(sentence.replace("我的", "")):
            helps = "show"
            continue
        clauses = [c for c in (_bare(p) for p in _COMMA.split(sentence)) if c]
        kept = []
        for place, clause in enumerate(clauses):
            if not re.search(_THIRD, clause) and not re.search(r"不(?:用|要|需要)|别(?:给|提)", clause):
                if _TELL.search(clause):
                    helps = "tell"
                    continue
                if _HINT.search(clause) and len(clause) <= 24:
                    helps = helps or "hint"
                    continue
            if _rewords(clause):
                reword = True
                continue
            # “慢一点，但是更准”在比较方案。
            comparing = place + 1 < len(clauses) and re.match(r"但|不过|反而|却|对吗", clauses[place + 1])
            direct = _DIRECTED.search(clause) or not comparing and re.fullmatch(rf"(?:慢一点儿?|(?:这|这个)?太(?:简单|容易)了){_SOFT}", clause)
            if found := next((name for name, rule in (("slower", _SLOWER), ("easier", _EASIER), ("harder", _HARDER))
                              if rule.fullmatch(clause) and (direct or all(map(_paced, clauses))
                                                             and (len(parts) == 1 or re.search(r"[点些]", clause)))), ""):
                pace = found
                continue
            if manner_of_asking := wants(clause):
                style = manner_of_asking
                continue
            if index >= len(parts) - 2 and shows(clause) and _USUAL.search(clause):
                helps = "show"
                continue
            # 问句要在末尾附近才算问面试官。中间设问、接着自己答的不算。
            if index >= len(parts) - 2 and (kind := _asks(clause) or _wonders(
                    clause, next(iter([*clauses[place + 1:], *_clauses("".join(parts[index + 1:]))]), ""), asked)):
                asks, question = kind, clause
                continue
            if index >= len(parts) - 2 and shows(clause):
                helps = "show"
                continue
            if _stuck(clause) and not (answers_no and _WONT.fullmatch(clause)):
                stuck, near, since = True, "".join(clauses[:place + 1]) if place else previous + clause, []
                continue
            kept.append(clause)
            since.append(clause)
            previous = clause
        said.extend(kept)
    if stuck:
        said = [c for c in said if not _LEFT_OUT.fullmatch(c)]
    if waiting and (not asks or waiting == "which"):
        asks, question = waiting, pending[-200:]
    if helps:
        said = [c for c in said if not (_NEVER.fullmatch(c) or _HEARD_OF.fullmatch(c) or _USUALLY.search(c) and size(c) <= 24)]
    if asks:
        said = [c for c in said if not _META.search(c)]
    if reword:
        said = [c for c in said if not (_LOST_YOU.search(c) and size(c) <= 14 and not re.search(_THIRD, c))]
    if memory := asks_memory(text) if not asks or asks == "check" else "":
        # “我记得上一场也聊过这个”是在提那件事，不是答案。
        asks, question = "past", memory
        said = [c for c in said if not (_REMEMBER.search(c) or _LAST_TIME.search(c) and size(c) <= 20)]
    if asks == "which":
        # 把题里的词念一遍，或者说一句听懂了，不是在答题。
        said = [c for part in said for c in re.split(r"…+", part)
                if size(c) > 14 or not (re.sub(r"^(?:这|那)(?:个|种|些|块)?", "", c) in asked or re.search(r"(?:能|听|也)?(?:懂|明白|理解)了?$", c))]
    rest = "，".join(said)
    if _NOT_MINE.search(text) and stuck:
        stuck = False
    if stuck and size(rest) >= 8 and (size("".join(since)) >= 6 or not _HALFWAY.search(near) or _MODEST.search(near) and not _THE_REST.search(near)):
        stuck = False  # 讲完一段顺口说一句记不清、没把握，仍是作答
    if not (stuck or asks or helps) and (_lost_for_words(text) or _only_guessing(text, question)):
        stuck = True  # 说了几句，但一遍遍说自己没接触过，或者一头一尾都说没把握、中间只是在猜。光往下问他接不上
    if asks == "usual" and size(rest) < 8 and not _ALTERNATIVE.search(question):
        asks, helps = "", helps or "show"  # 自己没讲什么，就是请你先讲讲一般怎么做
    return Heard(asks, question, helps, stuck, pace, rest, style, reword)


def _last_asked(parts):
    """话尾那句问话是第几句。问完又补一句拿不准、没想过，不影响。"""
    last = len(parts) - 1
    while last > 0 and not _ENDS_ASKING.search(parts[last]) and _HESITATES.match(_FILLER.sub("", parts[last])):
        last -= 1
    return last


def _at_the_end(parts, asked):
    """话尾还等着面试官答的那几句。返回种类、问的原话、问之前讲的内容。后面又接着讲了自己的，就不算还等着。"""
    if not parts:
        return "", "", parts

    def wonders(sentence):
        return bool(_ENDS_ASKING.search(sentence) or _WONDERING.search(sentence) and _CHOICE.search(sentence))

    def trails(sentence):
        plain = _FILLER.sub("", sentence.strip())
        return bool(_BECAUSE.match(plain) or _HESITATES.match(plain) or _HINT.search(plain) or _how_to_answer(_bare(re.sub(r"…+", "", plain)))
                    or (_GOES_ON.match(plain) or "还是" in plain or _WHY_HOW.search(plain)) and _ENDS_ASKING.search(plain))

    def before(sentence, match):
        """这一句里，问之前先讲的那几小句。"""
        lead = re.split(r"[，,、：:]|…+|\s{2,}", sentence[:match.start()])
        return [c for c in map(_bare, lead[:-1] if not re.search(r"[，,、：:…\s]$", sentence[:match.start()]) else lead)
                if c and not _WONDERING.search(c) and not _HESITATES.match(c)]

    third = re.compile(rf"(?:{_THIRD})[^，。]{{0,10}}(?:问|说|觉得|反馈)")
    asking = [bool(m := _WHICH.search(_FILLER.sub("", s))) and wonders(s) and not third.search(s[:m.start() + 6]) for s in parts]
    first = next((i for i, one in enumerate(asking) if one and all(trails(s) or _WHICH.search(_FILLER.sub("", s)) and wonders(s) for s in parts[i + 1:]) or one and _reasons_after(parts, i)), None)
    if first is None and (middle := [i for i, one in enumerate(asking[:-1]) if one and _ENDS_ASKING.search(parts[i]) and _MEANS.search(parts[i])]):
        # 问完“是指……吗”，不等回话就自己往下讲了。讲的照算，那一句也得回。
        return "which", parts[middle[-1]], [s for i, s in enumerate(parts) if i != middle[-1]]
    if first is not None:
        group = parts[first:]
        lone = all(re.search(r"(?:什么|啥)(?:意思|概念|东西)?(?:呢|啊|呀|来着)?[？?。\s]*$", s) for s in group if _ENDS_ASKING.search(s))
        if not lone or any("还是" in s for s in group):
            plain = _FILLER.sub("", parts[first])
            kept = parts[:first]
            while kept and re.match(r"^(?:我)?(?:想|先|再)*(?:确认|请教|问|弄清楚?|搞清楚?)(?:一下|下)?", _FILLER.sub("", kept[-1])) and size(kept[-1]) <= 30:
                kept = kept[:-1]
            own = before(plain, _WHICH.search(plain))
            question = "".join(s for s in group if not _BECAUSE.match(_FILLER.sub("", s)) and (_ENDS_ASKING.search(s) or _WHICH.search(s)))
            return "which", question, [*kept, *own, *(s for s in group if _HINT.search(s))]
    last = _last_asked(parts)
    if not _ENDS_ASKING.search(parts[last]) or third.search(parts[last]) or asks_meaning(parts[last]):
        return "", "", parts
    first = last
    while first > 0 and _ENDS_ASKING.search(parts[first - 1]) and _USUALLY.search(parts[first - 1]):
        first -= 1
    if match := _USUALLY.search(parts[first]):
        how = any(_how_to_answer(c) for s in parts[first:last + 1] for c in _clauses(re.sub(r"…+", "", s)))  # “这种题一般怎么答比较好”问的是怎么答题
        # “你能先讲讲一般怎么做吗”是请你先讲，另有一套接法。
        if not how and not any(_HINT.search(s) or _TELL.search(s) or any(map(shows, _clauses(s))) for s in parts[max(0, first - 1):]):
            return "usual", "".join(parts[first:last + 1]), [*parts[:first], *before(parts[first], match), *parts[last + 1:]]
    return "", "", parts


def shows(clause):
    """他请面试官先讲讲一般怎么做。让面试官解释题目、介绍公司的不算。"""
    match = _SHOW.search(clause)
    return bool(match) and not _SHOW_OTHER.search(match["o"] or match["e"] or "") and not re.search(_THIRD.replace("|你|", "|"), clause[:4])


def about_himself(text):
    """反问环节问自己这一场怎么样。问团队哪里要改进的不算。"""
    return any(_MYSELF.search(c) and not re.search(r"团队|公司|部门|产品|系统|(?:你|您)们(?!觉得|看)", c) for c in _clauses(text))


# “我有点不确定这样够不够严谨”“不知道这么说对不对”：没带问号，也是在等你说一声。
_NOT_SURE_IF = re.compile(r"(?:不(?:太|大|是很)?(?:确定|知道|清楚|敢说)|拿不(?:太)?准|说不(?:太)?准)[^，。？?]{0,10}(?:(?:够不够|对不对|行不行|合不合[理适]|严不严谨|靠不靠谱|可不可行)[^，。？?]{0,6}"
                          r"|是不是(?:最|对|合理|合适|正确|标准|可行|靠谱|够|太(?!多人))[^，。？?]{0,8})[。.…\s]*$")


def questions(text) -> list[str]:
    """他话里带着问句的那几句。是不是在问你，要面试官听过才知道。"""
    return [s for s in sentences(text) if (_ENDS_ASKING.search(s) or _NOT_SURE_IF.search(s)) and size(s) >= 4]


# 问句没说完就断了：“如果量很大，会不会……”
_BROKEN_OFF = re.compile(r"(?:会不会|是不是|要不要|能不能|该不该|可不可以|有没有)[^，。？?]{0,8}…")
# 猜了一句，接着讲到一半停住了：“那可能就得……嗯……”
_STALLS = re.compile(r"(?:可能|应该|大概|就|得|要|会|先|再|是|那|然后|比如)[，,\s]*…+\s*(?:(?:嗯|呃|额|唔|那个|这个)[，,\s]*…*\s*)*[。.]?$")


def awaits(text) -> str:
    """话停在问句上，或者问完只剩一句拿不准，就是在等你回。返回等着回的那几句。问完又接着往下讲的不算，讲到一半停住了的算。"""
    parts = sentences(text)

    def asking(sentence):
        return bool(_ENDS_ASKING.search(sentence) or _BROKEN_OFF.search(sentence) or _NOT_SURE_IF.search(sentence)) and size(sentence) >= 4

    def doubting(sentence):
        plain = [c for c in _clauses(re.sub(r"…+", "", sentence)) if size(c) > 2]
        return all(_owns_up(c) or _HESITATES.match(c) or _ADMITS.search(c) or wants(c) for c in plain)

    last = len(parts) - 1
    last = next((i for i in range(last - 1, -1, -1) if asking(parts[i]) and _reasons_after(parts, i)), last)
    if last > 0 and not asking(parts[last]) and _STALLS.search(parts[last]):
        last = next((i for i in range(last - 1, max(-1, last - 4), -1) if asking(parts[i])), last)
    while last > 0 and not asking(parts[last]) and doubting(parts[last]):
        last -= 1
    if last < 0 or not asking(parts[last]):
        return ""
    first = last
    while first > 0 and last - first < 2 and asking(parts[first - 1]):
        first -= 1
    # 顺带提的要求（轻松点、慢点）另有一套应法，不占着这一句。
    return "".join(s for s in parts[first:last + 1] if not wants(s) and not any(r.fullmatch(c) for c in _clauses(s) for r in (_SLOWER, _EASIER, _HARDER)))[-240:]


# “批量的话，是要一次传很多个吗”，接的是题里那个说法。
_TAKES_UP = re.compile(r"([一-鿿]{2}|[A-Za-z]{2,})(?:的话|这个|这里|这块)?[…，,\s]*是(?:要|让|想要|需要)")


def sorts(asking, question="") -> list[str]:
    """等着回的那几句可能在问什么。问题意、问词义，词面上都有样子；剩下的，不是猜了一句等人点头，就是不知道怎么弄。"""
    plain = _FILLER.sub("", asking)
    if _WHICH.search(plain) or _MEANS.search(plain):
        return ["题意", "词义"] if asks_meaning(asking) else ["题意"]
    if asks_meaning(asking):
        return ["词义"]
    how = bool(_ASKS_WHAT.search(asking) or _USUALLY.search(asking) or "还是" in asking)
    guessed = guess(asking, question)
    return [*(["题意"] if any(m[1] in question for m in _TAKES_UP.finditer(asking)) else []),
            *(["对不对"] if guessed else []), *(["做法"] if how or not guessed else [])]


# 问的是具体的一样东西，不是说出一个猜想等人点头。
_ASKS_WHAT = re.compile(r"什么|啥|干嘛|干吗|怎么|如何|咋|哪(?!怕)|几[个种次]|多少|多[大长久]|谁|为何|\b(?:what|how|why|which|who|when|where)\b", re.I)


def guess(text, question="") -> str:
    """他带着问号猜的那一两句：“是生成一个唯一的编号吗？还是要让它们排队？”要提示、问题意、问一般怎么做的不算，把题念了一遍的也不算。"""
    found = [s for s in questions(text) if (re.search(r"是不是|要不要|可不可以|(?:吗|吧|么)[？?。\s]*$|还是", s) or not _ASKS_WHAT.search(s))
             and not (_HINT.search(s) or _USUALLY.search(s) or _SHOW_ME.search(s) or _WHICH.search(_FILLER.sub("", s)) or asks_meaning(s) or _echoes(s, question))]
    return "".join(found[-2:])[-160:]


def _echoes(sentence, question) -> bool:
    """把题里的说法念了一遍：“断了一半？”是在消化题目，不是在猜。"""
    if not question or re.search(r"[吗吧么呢]|是|要不|可以|能", sentence):
        return False
    said, asked = (re.sub(r"[\W_]+", "", _FILLER.sub("", s)).casefold() for s in (sentence, question))
    pairs = {said[i:i + 2] for i in range(len(said) - 1)}
    return len(pairs) > 1 and sum(pair in asked for pair in pairs) >= 0.6 * len(pairs)


def may_ask(text):
    """听着像在问，但词面定不下来，交给模型看。"""
    return bool(re.search(r"[？?]", text)) or any(_LOOSE_ASK.search(c) and not _CHECKING.search(c) for c in _clauses(text))


def may_be_stuck(text, question=""):
    """话里带着“不会”“忘了”“说不清”，是不是真答不上来由面试官听完再定。问的就是会不会，开口说不会的不算。"""
    clauses = _clauses(text)
    if not clauses or size(text) > 60 or _NOT_HIS.search(text) or yes_or_no(question) and _WONT.match(clauses[0]):
        return False
    return any(_LOOSE_STUCK.match(c) or _ADMITS.search(c) for c in clauses)


def only_fillers(text) -> bool:
    """只有语气词。短答里的“可以”“好”仍然算回答。"""
    return bool(re.fullmatch(r"(?:[嗯呃额唔啊哦]|这个|那个|um+|uh+|hmm+)+", re.sub(r"[\s，,。.！？!?；;、…~—]+", "", text or ""), re.I))


def says_nothing(text) -> bool:
    """整段只有一句“就这样”“没了”，这一问他什么也没讲。"""
    if only_fillers(text):
        return True
    clauses = _clauses(re.sub(r"…+", "，", text or ""))
    return bool(clauses) and all(_OVER.fullmatch(c) for c in clauses)


# “你是想聊问答助手，还是刚才那个重试库？”问的是他想谈哪个，不是考他。
ASKS_TOPIC = (r"(?:你|您)(?:刚才|现在|这里)?(?:是)?(?:想|要|更想|打算)(?:先|继续|接着|再)?(?:聊|谈|说|讲|问)[^。？?]*还是[^。？?]*[？?]\s*$|(?:你|您)(?:刚才)?指的是[^。？?]*还是[^。？?]*(?:项目|那个|那块)[^。？?]*[？?]\s*$"
              r"|\b(?:do|did) you (?:want|mean) to (?:talk|chat) about\b[^.?]*\bor\b[^.?]*\?\s*$")
_WHICH_TOPIC = re.compile(ASKS_TOPIC, re.I)


def asks_topic(question) -> bool:
    """这一问只是在弄清他想聊哪一个。"""
    return bool(_WHICH_TOPIC.search((question or "").strip()))


def content(text):
    """去掉说自己不会、没顾上的小句，还剩多少内容。"""
    return size("".join(c for c in _clauses(text) if not (about_self(c) or _LEFT_OUT.fullmatch(c) or _ADMITS.search(c) and not re.search(_THIRD, c))))


def heard_as(clarity, text, question=""):
    """面试官说他“几乎没说”，要在词面上站得住：确实在说自己不会，或者去掉口头语没剩几个字。否则最低是说了一半。"""
    heard = read(text, question)
    if unable(text, question):
        return "stuck"
    if clarity == "stuck":
        # 一开口就说没概念，或者说了不止一次。讲完一大段顺口补一句“写法记不清了”不算。
        admits = [i for i, c in enumerate(_clauses(text)) if "不会" not in c and (_LOOSE_STUCK.match(c) or _ADMITS.search(c) and not re.search(_THIRD, c))]
        admits = len(admits) > 1 or bool(admits) and admits[0] < 3
        return clarity if heard.stuck or admits or content(text) < 8 else "half"
    # 自己说了这里卡住、想要提示，前面讲得再好也算说了一半。
    return "half" if heard.help or heard.stuck else clarity


def wants(text):
    """他想让你怎么问：whole是一次问完整，brief是一次只问一点，scene是先摆个具体情形再问。讲自己怎么问别人的不算。"""
    told = re.search(r"问我|考我|(?:希望|想让|麻烦|请)[你您]|[你您](?:先|能|可以|再|最好)", text) or not re.search(r"我|[他她]|同学|同事|用户|客户|业务|团队|产品|面试者", text)
    return "whole" if _WHOLE.search(text) else "brief" if _BRIEF.search(text) else "scene" if told and _SCENE.search(text) else "easy" if _EASY.search(text) else ""


def style(turns, session_id):
    """本场他最近一次说的问法喜好。"""
    return next((s for t in reversed(turns) if t.get("session_id") == session_id and not t.get("retracted")
                 if (s := (t.get("decision") or {}).get("style")) and s != "easy"), "")


def eased(turns, session_id) -> bool:
    """他说过想聊得轻松一点。和怎么问不冲突，分开记。"""
    return any((t.get("decision") or {}).get("style") == "easy" for t in turns if t.get("session_id") == session_id and not t.get("retracted"))


_TRAILING = re.compile(r"(?:…+|\.{3,}|[，,、]|(?:然后|就是|那个|所以|因为|以及|还有|包括|比如|例如|如果|但是|而且|或者|并且|的话|嗯+|呃+|\b(?:and|but|because|so|then|like|um+|uh+)))[。.，,…\s]*$", re.I)


def trails_off(text):
    """话停在半截上。只给习惯停下来想的人用。"""
    return bool(_TRAILING.search(text)) and size(text) >= 4


_CHECKS_FIRST = re.compile(_WONDERING.pattern + r"|\b(?:want(?:ed)? to|let me|just) (?:make sure|check|confirm)|not sure (?:what|which|if) you\b", re.I)

_MATERIAL = r"代码|源码|原文|题面|题目|文件"
_LOCATE = re.compile(
    rf"(?:指的?是?|在|改的?是?|看|说的?是?)哪一?[行段处页条]|(?:{_MATERIAL}|改动)(?:在|是|指)?哪[里儿]"
    rf"|(?:给我|让我|我能|我可以|我想)(?:再)?看(?:看|一眼|一下|下|一看)?[^，。？?]{{0,12}}(?:{_MATERIAL})"
    rf"|(?:{_MATERIAL})[^，。？?]{{0,8}}(?:给我|让我)看"
    r"|\b(?:which (?:line|part|file)|(?:show me|can i see) (?:the )?(?:code|source|file|question))\b", re.I)
_PRACTICE_CHOICE = re.compile(r"(?:一般|通常|常见|业内|实际)[^，,。！？?]{1,30}[，,]?还是|\b(?:usually|typically|normally)\b[^.?]{0,50}\bor\b", re.I)
_ASK_AGAIN = re.compile(r"^(?:你|您)们?(?:一般|实际|平时|通常|具体|到底)*(?:是)?(?:怎么|如何|咋)")
_JUST_LOOKING = re.compile(r"^我(?:想|先|再)?(?:看看|看一眼|看一下|确认一下|不记得|没看清)")
_BEFORE_REQUEST = re.compile(r"[，,]\s*(?=(?:请问|[你您](?:能|可以|把|给)|能不能|可以|给我|让我))")


def _material_or_choice(text, question):
    """找材料或问通行做法。问完只补了一句想看什么，也还在等答复。"""
    if not (_LOCATE.search(text) or _PRACTICE_CHOICE.search(text)):
        return None
    kind, said = "", ""
    parts = _BEFORE_REQUEST.split(text, 1)
    if len(parts) == 2 and size(_bare(parts[0])) >= 8:
        said, text = parts
    for part in sentences(text):
        plain = _bare(part)
        if not plain or _echoes(part, question) or re.fullmatch(r"[\w.]+[？?]", part, re.ASCII):
            continue
        if _REPORTED.search(_COMMA.split(plain)[0]) or re.search(r"我(?:们)?(?:当时|之前|做|用|写|会|先|一般|通常)|\b(?:I|we) (?:did|used|would)\b", plain, re.I):
            return None
        if _LOCATE.search(plain):
            if not _ENDS_ASKING.search(part) and re.search(r"通过|是靠|当时|之前|后来|最后|已经|结果", plain):
                return None
            kind = "other"
        elif _PRACTICE_CHOICE.search(plain):
            kind = "usual"
        elif not (_ASK_AGAIN.match(plain) or _JUST_LOOKING.match(plain) or _CHECKS_FIRST.search(plain)):
            return None
    return Heard(asks=kind, question=text.strip()[-200:], said=said) if kind else None


# “那接下来……我是不是该看看……嗯……”：说到半截没声了。
_BREAKS_OFF = re.compile(r"…+\s*(?:嗯|呃|额|唔|那个)[，,\s]*(?:…+|[。.])?\s*$")


def breaks_off(text) -> bool:
    """话没说完就停在“嗯……”上，而且前面自己也没底。"""
    return bool(_BREAKS_OFF.search(text)) and bool(re.search(r"是不是|可能|应该|好像|不(?:太)?(?:确定|清楚|知道)|接下来", "".join(sentences(text)[-2:])))


def only_asking(text, question="") -> bool:
    """整段都在问面试官：每一句不是问句，就是在说自己想弄清哪一样，或者把题念一遍。夹着一句讲做法的，算他说过话。"""
    if request := _material_or_choice(text, question):
        return request.pure
    found = [s for s in sentences(text) if not _echoes(s, question)]
    return any(re.search(r"[？?]", s) for s in found) and all(re.search(r"[？?]\s*$", s) or _CHECKS_FIRST.search(s) for s in found)


def adrift(text, question, cue) -> str:
    """他在问这一步指哪个，自己也说没底、要提示。光说清题意他接不上。返回他问的那几句，不是这样就是空。"""
    stop = "" if cue.asks or cue.help or cue.stuck else awaits(text)
    about = cue.asks in ABOUT_ASKING or stop and "题意" in sorts(stop, question)
    return "".join(questions(text))[-200:] if about and (cue.help or cue.stuck or wavers(text)) else ""


def ends_lost(text) -> str:
    """讲到最后停在自己说不下去的地方：“所以这一步我就有点卡住了，不知道接下来该咋弄。”返回这一句。说当时没做、没测的不算。"""
    last = _clauses(text)[-2:]
    if not any(map(_unsure, last)) or any(re.search(r"当时|那时|之前|没(?:有)?(?:做|测|试|用|写)", c) for c in last):
        return ""
    return "".join(sentences(text)[-2:])[-120:]


def not_answering(text, action):
    """模型说他没在作答时再核对一遍：整段只有一个问句，或只是一句短短的说不上来，才认。"""
    if action == "hint":
        return content(text) < 8
    return len(sentences(text)) == 1 and bool(re.search(r"[？?]\s*$|(?:吗|呢|么|什么|啥)[。.\s]*$", text)) or not read(text).answered


# ---------------------------------------------------------------- 现在这一问从哪来


@dataclass(frozen=True)
class Standing:
    origin: dict | None = None  # 最初那道原题：题号和原文。没有派生过就是空
    asked_id: str = ""  # 提示级别记在哪个题号上。简单一点换出来的题从头算
    ids: tuple[str, ...] = ()  # 原题和为它换出来的每一问。答到一半卡住，题号会一次次换，提示到第几级要合起来看


def _derived(turn):
    """这一轮递出去的问句，是不是为了帮他答原题换出来的。难一点换出来的是新题。"""
    decision = turn.get("decision") or {}
    if (decision.get("help") or {}).get("level"):
        return True
    if (decision.get("explain") or {}).get("back"):
        return True  # 告诉他问的是哪一种，请他接着说，问的还是原来那道题
    return bool(turn.get("control")) and bool(
        decision.get("explain") or decision.get("pace") in {"slower", "easier"} or decision.get("intent") == "rephrase"
        or decision.get("style") == "scene")  # 先摆个情形再问，问的还是原来那件事


def standing(turns, session_id, stage_id) -> Standing:
    """提示、解释、换说法、慢一点、简单一点都可能连着来几次，始终记得最初问的是什么。讲清了或换题就不再带。

    全从记录里推，撤回、更正、断线重发之后自然是对的。旧记录没有这些字段，推出来就是空。
    """
    gone = {t.get(key) for t in turns for key in ("reclaim_of", "correction_of") if t.get(key) and not t.get("retracted")}
    origin, asked_id, ids, since = None, "", (), 0
    for turn in turns:
        if turn.get("session_id") != session_id or turn.get("stage_id") != stage_id or turn.get("retracted") or turn.get("turn_id") in gone:
            continue
        asked = turn.get("question_id") or turn.get("turn_id") or ""
        following = turn.get("next_question_id") or asked
        decision = turn.get("decision") or {}
        if _derived(turn):
            # 答了半截带着提示往下走的那一轮，提示记在下一问的题号上，这里要跟着走，不然后面查不到给过提示。
            asked_id = following if decision.get("pace") == "easier" else asked_id if origin else asked if turn.get("control") else following
            ids = (following,) if decision.get("pace") == "easier" else (*(ids or (asked,)), following)
            origin, since = origin or {"question_id": asked, "text": turn.get("question") or ""}, 0
        elif turn.get("control") or turn.get("next_action") == "wait":
            if following != asked:
                origin, asked_id, ids = None, "", ()
        else:
            since += 1
            if (not origin or decision.get("clarity") not in {"half", "stuck"} or since > _TRAIL or decision.get("new_point")
                    or decision.get("intent") in {"pivot", "next"} or turn.get("move_to")):
                origin, asked_id, ids = None, "", ()
            else:
                ids = (*ids, following)
    return Standing(origin, asked_id, tuple(dict.fromkeys(ids)))


def asked_only(data):
    """整段只是在问面试官，没有自己的内容。"""
    decision = data.get("decision") or {}
    return bool(data.get("control")) and not (data.get("answer") or "").strip() and bool(
        decision.get("explain") or decision.get("intent") in {"ask_employer", "rephrase", "clarify_scope"})


def stamp(data, turns, corrected=None):
    """落库前补上两个字段：这一轮回答的是哪道原题派生出来的，这一轮是不是只在提问。"""
    origin = (corrected or {}).get("origin") if corrected else standing(turns, data["session_id"], data.get("stage_id")).origin
    if origin:
        data["origin"] = origin
    if asked_only(data):
        data["asked_only"] = True


_TRAIL = 3  # 派生之后最多带几次追问，再往下就是新话题了


# 他问清了题意，面试官只说了句“你接着说”，题没有再念。
RESUMED = "他刚才先问清了题意，你请他接着说。他现在答的是这一问：“{asked}”。答到了这一问，就算讲得具体，接着往前走。"


def back_to_origin(origin):
    """交给面试官的话：听的时候两道题一起听。"""
    text = "".join(sentences(origin["text"])[-2:])[-200:]
    return (f"原题是：“{text}”。现在这一问是你为了带他想原题换出来的小问题。他说的内容只要答到了原题，不管有没有答现在这一问，都算讲得具体，"
            "接着往前走：可以问这会带来什么后果、怎么能发现、怎么验证，或者换一个条件。不再追这个小问题，不退回去问更细的一步，也不让他确认已经讲过的事。"
            "没答到原题，才接着往原题带。")


# ---------------------------------------------------------------- 引路的级别


def _helps(turns, session_id, asked):
    """这道题上给过的提示。asked是题号，或者同一道原题换出来的一串题号。答到一半卡住时，提示带出来的是下一问，所以按提示之后的题号算。

    撤回重答不等于没听过；被改回作答的那条操作不算，那段话是在提示之前说的。
    """
    wanted = {asked} if isinstance(asked, str) else set(asked)
    dropped = {t.get("reclaim_of") for t in turns if t.get("reclaim_of")}
    return [t for t in turns if t.get("session_id") == session_id
            and wanted & {(t.get("origin") or {}).get("question_id"), t.get("next_question_id") or t.get("question_id")}
            and t.get("turn_id") not in dropped and ((t.get("decision") or {}).get("help") or {}).get("level")]


def _explanations(turns, session_id, asked, kind):
    wanted = {asked} if isinstance(asked, str) else set(asked)
    for turn in turns:
        if turn.get("session_id") != session_id or (turn.get("next_question_id") or turn.get("question_id")) not in wanted:
            continue
        decision = turn.get("decision") or {}
        said = decision.get("explain") or {}
        if not turn.get("move_to") and not decision.get("new_point") and said.get("kind") == kind and said.get("source") != "none":
            yield turn


def told(turns, session_id, asked, kind) -> bool:
    """这道题上，他问过这一类，面试官也讲了。"""
    return any(_explanations(turns, session_id, asked, kind))


def given(turns, session_id, asked):
    """这道题已经提示到第几级，换题自然归零。"""
    return max((t["decision"]["help"]["level"] for t in _helps(turns, session_id, asked)), default=0)


def _solution(turn):
    """只认本题上确实给过的做法。"""
    from proofpilot.domain import turn_rules

    reply = (turn.get("decision") or {}).get("reply") or ""
    asked = core(turn.get("question") or "")
    text = turn.get("control_text") or turn.get("answer") or ""
    cue = read(text, asked)
    request = cue.question or text
    if (not reply.strip() or says_nothing(reply) or at_a_loss(reply) or asked_instead(reply) or asks_meaning(request) or _asks_employer(request)
            or cue.asks in {"term", "which", "employer", "past"}):
        return False
    wants_solution = cue.help in {"show", "tell"} or cue.asks == "usual"
    if wants_solution and re.search(r"这(?:一?道)?题|这种(?:情况|场景)|这一步|这个问题|这块|^一般怎么做", request):
        return True
    shared = turn_rules.names(asked) & turn_rules.names(reply)
    if offers_choice(request):
        # 他另举了两种方案，不能因为解释里碰巧提到题中的词就算提示。
        return bool(shared & turn_rules.names(request))
    return bool(shared and wants_solution)


def assistance(turns, session_id, asked, saved=0):
    """按原题认提示。旧记录把所有一般性答疑都记成了二级提示，回读时也核对。"""
    level = given(turns, session_id, asked)
    if level or saved not in {0, CLUE}:
        return max(level, saved)
    dropped = {t["reclaim_of"] for t in turns if t.get("reclaim_of")}
    replies = [t for t in _explanations(turns, session_id, asked, "usual") if t.get("turn_id") not in dropped]
    if not replies:
        return saved
    return CLUE if any(map(_solution, replies)) else 0


def last_help(turns, session_id, asked):
    rows = _helps(turns, session_id, asked)
    return rows[-1] if rows else None


def clear_twice(rows, stage_id):
    """最近两次回答都讲得具体。同一个点再追就是磨人了。"""
    last = [r for r in rows if r.get("stage_id") == stage_id and not r.get("control") and (r.get("answer") or "").strip()][-2:]
    return len(last) == 2 and all((r.get("decision") or {}).get("clarity") == "clear" for r in last)


def review_of(turns, session_id):
    """这一场里讲得最好的一处和最该补的一处，都是他说过的话。"""
    said = [t for t in turns if t.get("session_id") == session_id and t.get("stage_id") not in {"questions", "intro"} and not t.get("retracted")
            and not t.get("control") and not t.get("asked_only") and (t.get("answer") or "").strip()]

    def clarity(t):
        return (t.get("decision") or {}).get("clarity")

    good = max((t for t in said if size(t["answer"]) >= 25 and clarity(t) != "stuck" and not t.get("assisted")), default=None,
               key=lambda t: 2 * (clarity(t) == "clear") + min(size(t["answer"]), 120) / 120)
    weak = max((t for t in said if t is not good and (t.get("assisted") or clarity(t) in {"half", "stuck"})), default=None,
               key=lambda t: 3 * (clarity(t) == "stuck") + 2 * bool(t.get("assisted")) + (clarity(t) == "half"))
    return good, weak


def weak_because(turn) -> str:
    """为什么挑这一处当要补的。听了提示才说出来的，内容是说全了的，不能再说他漏了什么。"""
    clarity = (turn.get("decision") or {}).get("clarity")
    return clarity if clarity in {"stuck", "half"} else "helped"


def start_level(rows):
    """只看本场有效轮次。某一级从没带动过，下一题才跨过它。"""
    missed, worked = set(), set()
    for hint, reply in zip(rows, rows[1:], strict=False):
        level = ((hint.get("decision") or {}).get("help") or {}).get("level")
        if level not in (NARROW, CLUE) or hint.get("stage_id") != reply.get("stage_id") or hint.get("stage_id") in SHALLOW:
            continue
        if (hint.get("next_question_id") or hint.get("question_id")) != reply.get("question_id") or reply.get("reclaim_of"):
            continue
        text = reply.get("answer") or reply.get("control_text") or ""
        again = (reply.get("decision") or {}).get("help") or {}
        heard = read(text, reply.get("question") or "")
        if again.get("level") or again.get("let_go") or heard.help or heard.stuck:
            missed.add(level)
        elif reply.get("answer") and not reply.get("control") and content(heard.said) >= 15 and not wavers(text):
            worked.add(level)
    return next((level for level in (NARROW, CLUE) if level not in missed or level in worked), EXAMPLE)


def next_level(before, stage_id, *, tell=False, prefer=None, show=False, new_to_him=False, last=False, rows=()):
    """每次只升一级，直说“告诉我”就讲明白。返回0表示这题带到头了，温和收住。

    new_to_him是他一开口就说没接触过，光缩小范围接不上，从线索给起。last是这个环节最后一轮，没有下一级可等了，直接讲明白。
    """
    top = NARROW if stage_id in SHALLOW else EXAMPLE
    if show:
        return top  # 他开口请你讲，讲过一次也再讲
    if before >= top:
        return 0
    if tell or last:
        return top
    if before or top == NARROW:
        return before + 1
    # 他说想听例子，就用他项目里的例子缩小问题。
    if prefer:
        return CLUE if prefer == "clue" else NARROW
    return max(start_level(rows), CLUE if new_to_him else NARROW)


# ---------------------------------------------------------------- 交给面试官的要求

_USE_IT = ("line在原题里摆个具体时刻，只改一个看得见的条件，给全做判断的依据，问这时怎么做。"
           "让他用刚听到的，一两句就能答。不让他复述，不考名字、数字、放哪儿或为什么，不出新题。")
_LEVEL_BRIEF = {
    NARROW: "这次先给一点能想的，二十到四十五个字：reply把题收窄到一个眼前的画面，画面里是什么情况由你说定，再说出这时看得到的一样东西，比如一条记录、一个数，或者两种情形摆在一起差在哪。做法留给他，不反过来问他是什么格式、什么样子。line问他看到这个接着会怎么做，不问画面里会发生什么、哪个先哪个后。答出来就是原题答案的一部分。原题里的关键条件不能丢。",
    CLUE: "这次给线索：reply说出一样具体的东西，他缺的正是它：要看的那个量、要查的那个地方，或者该放在一起比的两种情形。点到为止，不把做法说全。"
          "题里说已经发生的事，照旧算发生了，只想接下来怎么办，不改成怎么让它不发生。line还是问原题那件事，让他拿着这条线索就能说出原题答案的一部分。",
    EXAMPLE: "这次讲明白：讲的是最早问的那道题，不是刚才缩小后的那一步。reply把做法讲清楚，两三句，六十到九十个字，讲到为什么管用。拿不准的细节不讲，只讲你有把握的那部分。"
             + _USE_IT,
}
# 越带越往底层钻，答出来也不是原题要的。
# 说不上来的人最怕猜你心里的那个词。问他会怎么想、先做什么，他才接得上。
_NO_NAMES = ("line要让他凭眼前这个画面就答得上：看到这个情况会怎么想、先动手做哪一步，或者两样里先顾哪一样。"
             "要报出一个名字才能答的都不问，比如最先要确认的是什么、会看哪个指标、哪个字段、什么特征、什么命令，那是让他猜你心里的词。")
# 说不上来的人，听见一个新名词又得停下来问那是什么，一轮就过去了。
_IN_PLAIN = "reply用到他没说过的专有说法，顺口补半句它是什么、长什么样，比如说到灰度，就补一句先只给一小部分人用。"
_ON_TRACK = ("原题问的是怎么做、先看哪儿，line就还问怎么做、先看哪儿，不往更底层的原理和术语里钻。"
             "把观察结果告诉他，让他据此做一个判断。想不出第一步时，给两个都说得通的具体动作，让他选先做哪一个并说一句依据。"
             "别让他猜没给出的数字、字段名或状态码。不要在问句里先给出正确答案。") + _NO_NAMES
# 这个环节到点了，留这最后一轮把话说完。
LAST_BRIEF = ("这个环节只剩这一轮了，把最早问的那道题讲明白：reply说清关键的一步和它为什么管用，只讲你有把握的，两句话，四十到八十个字。他已经说对的部分接着用，不重讲。"
              + _USE_IT)
# 时间到了，来不及再带他想一轮。
CLOSING = ("他说不上来，这个环节的时间也到了，没法再带他一步步想。reply把这题最关键的一步直接告诉他：先做什么、防的是什么，二十五到六十个字。"
           "他话里猜到的做法站得住，就直接说是哪一个。不提问，不说成是他做过的，不说没关系，不提时间和复盘。")
CLOSING_SHALLOW = ("他说不上来，这个环节的时间也到了。先看他缺的是什么。缺一个做法、一个常识，reply就把关键的那一步直接告诉他；"
                   "这题问的是他自己的经历，reply就告诉他怎么讲最清楚：先说什么、再说什么，用他刚提到的那件事举例。二十五到六十个字。"
                   "不替他编经过，不提问，不说没关系，不提时间和复盘。")
SHOW_BRIEF = ("他请你讲讲一般怎么做。reply两三句，六十到一百个字，讲清原题那一点靠什么做到，先做什么，再做什么，防的是什么。"
              "直接讲内容，别说成是他做过的。他说过的做法用‘你刚才说的’点出来，只补缺的那一步。" + _USE_IT)
# 他问的是这道题本身：指的是哪一种、该怎么答。告诉他以后，题还等着他答。
ABOUT_ASKING = frozenset({"which", "method"})
# 面试官听出来他那一句在问什么，落到哪一种接法上。猜了一句等你点头的，和直接问对不对的分开：前一种拿不准就不出声。
ASKED = {"题意": "which", "对不对": "nod", "做法": "usual", "词义": "term", "提要求": "other", "公司": "employer"}
# 他要提示的时候，话里已经猜了一句。先回这一句，再谈给不给提示。
GUESS_BRIEF = ("他话里猜了一句：“{guess}”。reply先回这一句，猜了两样就两样都回，说准哪个对、哪个不对。猜到点上，就直说对，点出对在哪，这一级的提示不用再给，line从这里往下问一步；只沾边，就说哪一点沾边，再给提示；"
               "不是这个方向，就直说不是，再给提示。不能当没听见，也不能把他猜的那句反过来问他。")
# 听完提示，他还停在“是指这个吗，还是那个”上。
ASKED_BACK = ("他听完上一次的提示还在确认：“{asking}”。reply先用半句话给准话：说中了，就说‘对，就是’哪一个；列了两种，就说是哪一种，两种都行就说都行；都不是，就直说不是。"
              "说完接着给这一级的提示。这一步就算过了，line不再问它，回到最早问的那道题，问他有了这一步接着怎么做。"
              "他又问为什么或怎么做，两问都答。不用‘我问的是’开头，不叫他‘接着说’，不换题。")
# 他问这题想听哪方面，可这个环节到点了，说完“我问的是哪一种”就走，等于没答。
NO_TIME = ("他在问这题想听哪方面、从哪儿讲起，可这个环节到点了，没时间再听他讲。reply不说‘我问的是’，直接把他问的那一处告诉他：该怎么做、关键在哪一步，二十到四十五个字。"
           "问的是他自己的经历，就告诉他这类问题先讲什么、再讲什么。")
STILL_ASKS = "他最后还在问：“{asking}”。reply开头先把这句回了，说准是哪一个，再讲关键的那一步。"
# 他说自己没想过，又问这种事一般怎么做。先把这句答了，再请他用一次。
ASKED_HOW = "他最后问的是：“{asking}”。reply第一句就正面答这一句，讲的做法要落在它上面。"
# 这道题能给的提示都给过了。换题之前，先把他最后这一句回了。
PARTING = ("这道题的提示都给过了，接下来就换题，不再往下问。他最后说的是：“{said}”。reply只回他这一句，二十五到六十个字：他猜了一个做法，站得住就说对、点出对在哪，不对就说差在哪；"
           "他问怎么做、从哪儿来，就直接告诉他。不提问，不说没关系，不说先放一放。")
DONE = ("这题先到这儿。", "Let's leave this one here.")
# 你问的那一处，他当时就没顾上。别换到旁边去，给他一个现在补上的机会。
MAKE_UP = "留在原题，给全眼前的条件，问假如现在补做，第一步先看什么。不追原因，不当成做过。"
_ASK_BRIEF = {
    "other": "他想看题目或材料。reply只说能从材料核实的那一处，看不到就直说。line留空。",
    "term": "他在问一个词、一样东西怎么运转，或者题意。用一两句大白话说清它是什么、做了哪一步，再举一个眼前的小例子。",
    "check": "他想知道自己说得对不对。先看他说的答到了这道题没有。答到了就说这样说得通，接着说他讲的哪件事站得住，要看条件的再补一句在什么条件下成立。"
             "题目问到、他没说到的，才说哪一半站得住、还缺哪个条件，只点名，不给做法。题目没问的，不说他漏了、缺了。"
             "他说错了就直接说错在哪。材料里有代码能对上就说出是哪个文件。说不死的，就说这要看哪个条件，不能只说拿不准。",
    "method": "他不知道怎么答。说清你想从这题听到什么，再给他一个两三步的讲法。只给顺序，不替他填内容。",
    "which": "他拿不准你这一问指的是什么、想听哪方面，或者他举的例子算不算。reply第一句就给准话。他猜了一种、正是你问的，就说‘对，就是这个意思’，不把题再念一遍；"
             "他列了两种，就选定一种，说‘我问的是’，把那一种的内容说出来，不说‘第一种’‘第二种’；两种都行，就说都可以，再点名先讲哪一种；他猜不出来的，把题里那个说法落到眼前：是什么时候、哪样东西、出了什么情况；"
             "问题里一个词指什么的，照岗位说明和题里的意思说准；拿不准从哪儿讲起的，点名你先讲哪样、再讲哪样；"
             "问的是他自己的经历、想法或偏好，他列的就都算，说都算，再点名先讲哪样、后讲哪样，不替他编内容；"
             "他问算不算，就直说算，不算就说差在哪。他问完自己已经答了的，line照他答的往下问，不等他再说一遍。一两句说完，十五到四十五个字。不说‘不用纠结’‘随便说’，也不拿一句新的追问当回答。",
    "past": "他问你记不记得以前的场次。这一句由后端照记录回，reply留空，不说你看不看得到。",
    "usual": "他问这种事一般怎么做、该看什么。reply用一两句直接说通行的做法，点出一样他用得上的具体东西，三十到七十个字。"
             "不说‘看情况’‘有很多种’，不说不方便讲，也不说成是他做过的。",
    "employer": "他在问公司或岗位的事。岗位说明和公司背景里写了的，照原意说，并说明是岗位说明里写的。"
                "没写的，先直说这家具体怎么做你不清楚。他问的是做事的方法，就再用‘常见的做法是’开头给一句通行做法，讲出内容；"
                "问的是人数、薪资、流程这类事实，就再给他一句见面时能问出实情的话。绝不猜，不能把通行做法说成这家公司的情况。",
}
_STRICT_CHECK = ("他想知道自己说得对不对。这场是正式面试，先看他说的答到了这道题没有。"
                 "答到了，reply就说这样说得通，接着说他讲的哪件事站得住，那件事照他的原词说出来，line从这里往下再问一步。"
                 "题目问到、他没说到的，reply先说他讲的哪件事站得住，再说还差一处，不说差的是什么；差的那一处写成line里的问题，让他自己补上。"
                 "题目没问的，不说他漏了、缺了、没说明。他说错了就直接说这个说法不成立。说不死的，就说这要看哪个条件，不能只说拿不准。"
                 "不能为了让他舒服就说对，也别只说‘缺关键条件’这种听完还是不知道哪儿的话。")


# 问的是他自己的想法和经历，没有对错可判。
_CHECK_HIMSELF = ("他想知道自己说得对不对。这题问的是他自己的想法或经历，没有对错。reply直说这题没有标准答案，再用他自己的说法点出他看重的是哪一点、这个理由说得通，二十到五十个字。不说他错了、漏了，也不说拿不准。")


TRY_AGAIN = {"which", "term", "usual"}


def ask_brief(kind, *, strict=False, himself=False, hinted=False):
    if kind == "check":
        return _CHECK_HIMSELF if himself else _STRICT_CHECK if strict else _ASK_BRIEF[kind]
    brief = _ASK_BRIEF[kind]
    if hinted and kind in TRY_AGAIN:
        return brief + "提示过了。还问为什么或怎么做，两问都答。line在原题里只改一个可见条件，给全情况，问这时怎么做，不考名词。"
    if kind == "which":
        return brief + "只说你想听哪方面，不说为什么要选它、这方面该怎么做，那是要他答的。"
    return brief + ("不顺带说出这题的答案。" if kind == "term" else "")


def hint_brief(level, *, project="", before=None, prefer="narrow", show=False, last=False, guess="", asking="", how=""):
    if show and level == EXAMPLE:
        return SHOW_BRIEF
    text = (LAST_BRIEF if last and level == EXAMPLE else _LEVEL_BRIEF[level]) + (_ON_TRACK if level < EXAMPLE else "") + _IN_PLAIN
    if how:
        text += ASKED_HOW.format(asking=how)
    elif asking:
        text += ASKED_BACK.format(asking=asking)
    elif guess:
        text += GUESS_BRIEF.format(guess=guess)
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


# “刚才那题，你接着说。”由后端来说。面试官照着前几轮自己又写一遍的，去掉。
_CARRY_ON = re.compile(r"^(?:好[，,])?(?:(?:刚才)?[那这]道?题[，,]?)?(?:那|请)?你?(?:就|请|先|可以)*(?:按这个意思)?(?:接着|继续|往下)(?:往下|再)?[说讲答聊](?:刚才那题|就行|就好|吧|下去)?[，,。！.；;\s]*$")


def _no_carry_on(part) -> str:
    if _CARRY_ON.match(part):
        return ""
    *rest, tail = re.split(r"(?<=[，,；;])", part)
    return re.sub(r"[，,；;\s]+$", "", "".join(rest)) + "。" if rest and _CARRY_ON.match(tail) else part


# 交代给面试官的写法被照抄了出来：“用他自己的说法点出是哪一点：先查单号这步对。”冒号前面那半句不是说给他听的。
_TOLD_HOW = re.compile(r"^[^：:。]{0,24}(?:他自己的说法|他的原词|他讲的|他说的|点出)[^：:。]{0,12}[：:]\s*")


def spoken_reply(text, *, limit=SPOKEN_LIMIT):
    """回应里不能再提问、不夸，太长就在句末停下。剩不下内容时返回空串。"""
    kept, total = [], 0
    for part in sentences(re.sub(r"[“”「」『』\"*`#]", "", text or "")):
        part = _TOLD_HOW.sub("", _no_carry_on(part.strip()))
        if not part or re.search(r"[？?]", part):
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


def asked_instead(reply) -> str:
    """回应里写着的那个问句，连同它前面半句铺垫。没有问句时返回空串。"""
    parts = [s for s in sentences(reply) if not _PICKS.search(s)]
    at = next((i for i, s in enumerate(parts) if re.search(r"[？?]\s*$", s)), None)
    return "" if at is None else ("" if _HAN.search(reply) else " ").join(parts[max(0, at - 1):at + 1])


def one_question(line, whole=False):
    """只留一个问题。一口气问了两件事，留下第一件。他要一次问完整时，连着的两个小点都留。"""
    text = re.sub(r"[“”「」『』\"*`#]", "", line or "").strip()
    parts = sentences(text)
    if whole:
        last = max((i for i, part in enumerate(parts[:4]) if re.search(r"[？?]$", part)), default=None)
        return (" " if not _HAN.search(text) else "").join(parts[:last + 1]) if last is not None else ""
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


_PICKS = re.compile(r"我(?:这边)?(?:问|想听|想了解|想知道|关心|更关心)的?(?:就|主要|其实)?是|(?:都|两种|哪种)[^，。]{0,4}(?:可以|行|算)")
_YOUR_TURN = re.compile(r"^(?:那|所以)?(?:请)?你?(?:可以|就|先|直接|接着|再|不妨)*(?:按|照|从|往|说|讲|答|聊|举|展开|挑|拿)")


# 变量名、命令行参数这类名字，差一个字就用不了，又没法当场核对。
_WANTS_NAME = re.compile(r"(?:变量|参数|命令|函数|字段|配置项|选项|指令|属性|注解)(?:的)?名(?:字|称)?[^。？?]{0,10}(?:什么|啥|哪|怎么|咋|长)"
                         r"|(?:变量|参数|命令|函数|字段|配置项|选项|指令)[^。？?]{0,8}(?:叫(?:什么|啥)|(?:具体)?(?:咋|怎么)(?:写|拼))")
_EXACT_NAME = re.compile(r"\$[A-Za-z_]\w*|(?<![\w-])--[a-z][\w-]+", re.ASCII)
NAME_BRIEF = "他想要一个确切的名字或写法。这类名字差一个字就用不了，你没法当场核对，所以不报名字，也不举带$、带--的例子：说清要用的是哪一类东西、它读的是什么、在官方文档的哪一部分能查到。"
NO_NAME = ("确切的名字我记不准，不跟你乱报，以官方文档为准。", "I can't recall the exact name, so I won't guess. The official docs have it.")


def wants_name(text) -> bool:
    return bool(_WANTS_NAME.search(text))


def without_made_up_names(reply, known, english=False) -> str:
    """材料里没有、他也没说过的变量名和参数名不报。从报名字的那一句起换成一句实话，后面顺着它讲的也不留。"""
    kept = []
    for sentence in sentences(reply):
        if any(name not in known for name in _EXACT_NAME.findall(sentence)):
            return join("".join(kept), NO_NAME[english], english)
        kept.append(sentence)
    return reply


# “比如同一时间只许五个在跑”是把那个说法落到眼前，听了才知道问的是什么，留着。讲到先做什么再做什么，就是替他答了。
_PUTS_IT = re.compile(r"^(?:比如|也就是|就是说?|意思是|好比)")
_STEPS = re.compile(r"先[^，。]{1,14}[再然]|然后|接着|最后|用[^，。]{1,10}(?:来|去)|建(?:一?个)|加(?:一?个|上)")


# 问的是他自己的想法、经历，他列的哪一种都算。
ANY_OF_THEM = ("都算。先挑你最想说的那样讲，再说说为什么是它。", "Any of those works. Start with the one you'd most like to talk about, then tell me why.")
# “您提到的‘智能体平台’，是指做垂直场景的，还是底层通用的”：问的是题里的一个词，得给准话，不能说都算。
_WORD_IN_QUESTION = re.compile(r"[您你](?:刚才|刚刚|这里|上面)?(?:提到|说|问|讲)(?:到)?的[^，。？?]{0,4}[‘“「'\"][^’”」'\"]{2,24}[’”」'\"][^。？?]{0,6}(?:是)?指")


def asks_a_word(asking) -> bool:
    return bool(_WORD_IN_QUESTION.search(asking))


def offers_choice(asking) -> bool:
    """他列了几种，请你挑。"""
    return "还是" in asking or "或者" in asking


_PLAIN_PAIRS = {"具体", "这个", "那个", "什么", "怎么", "一个", "问的", "我问", "你说", "您说", "是指", "就是", "这种", "那种", "可以", "时候", "一般", "方面", "更看", "看重"}


def _options(asking):
    """他列的是哪几种，各有哪些字眼。“您想听哪方面”是话头，不是其中一种；只说得出一种的（“还是有别的什么”）不算列了几种。"""
    word = "还是" if "还是" in asking else "或者"
    parts = re.split(word + r"(?:说|是)?[，,…\s]*", asking)
    if len(parts) < 2 or not _bare(parts[0]) or re.match(r"(?:有)?(?:什么)?(?:别的|其他|另外)", re.sub(r"[\W_]+", "", parts[-1])):
        return []
    first = [s for s in sentences(parts[0]) if not re.search(r"哪(?:个|种|些|方面|一)|什么", s)] or [parts[0]]
    flats = [re.sub(r"[\W_]+", "", text).casefold() for text in ("".join(first), *(sentences(p)[0] if sentences(p) else p for p in parts[1:]))]
    return [{flat[i:i + 2] for i in range(len(flat) - 1)} for flat in flats]


def whole_choice(asking, text) -> str:
    """只截到后半句“还是说乙？”时，把他前面那句“是甲吗？”补上。"""
    if not re.match(r"还是|或者", _FILLER.sub("", asking.strip())):
        return asking
    parts = sentences(text)
    at = next((i for i, s in enumerate(parts) if asking.strip().startswith(s)), 0)
    return parts[at - 1] + asking if at else asking


def left_open(reply, asking) -> bool:
    """他列了几种请你挑，回应里一种也没提，也没说都行：等于没答。直接说“我想先听哪一段”的，他列的都不是，也算给了准话。"""
    options = _options(asking)
    if not options or either(reply) or re.match(r"我(?:更|最|就|只)?想(?:先|再)?听", reply):
        return False
    said = re.sub(r"[\W_]+", "", reply).casefold()
    return not any(pair in said for one in options for pair in one - _PLAIN_PAIRS)


_JUST_YES = re.compile(r"(?:对|是|是的|没错|嗯|可以|行|对的|yes|right)(?:啊|呀|的)?(?:[，,]\s*(?:就是(?:这样|这个意思)|是这样|没错))?[。.！!]?", re.I)


def only_nods(reply) -> bool:
    """只应了一声，没说别的。"""
    return bool(_JUST_YES.fullmatch(reply.strip()))


def either(reply) -> bool:
    """已经说了都算、都可以。"""
    return bool(re.search(r"都(?:可以|行|算|能)|随你|哪(?:种|个|方面)都", reply))


_ASKS_MORE = re.compile(r"哪(?:个|种|些|方面|一|里|儿)|什么|怎么|多少|[？?]")


def only_which(reply) -> str:
    """说清想听哪一种就够了。后面几句不是对着他说的，多半是在讲理由、讲做法，等于替他答，去掉。顺嘴又问了一件事的也去掉，他只听一样。"""
    first, *more = sentences(reply)
    kept = [s for s in more if ("你" in s and not _ASKS_MORE.search(s) or _YOUR_TURN.match(s) or _PUTS_IT.match(s) and size(s) <= 30 and not _STEPS.search(s))
            and not re.match(r"^(?:既然|因为|毕竟|所以|这样|说明)", s)]
    return "".join([first, *kept]) if more and _PICKS.search(first) else reply


def without_invite(reply) -> str:
    """时间到了，这题不再往下答，就不说“你按这个讲”。只剩这一句时照原样留着。"""
    kept = []
    for part in sentences(reply):
        clauses = [c for c in re.split(r"(?<=[，,；;])", part) if not _YOUR_TURN.match(c)]
        kept.append(re.sub(r"[，,；;。\s]+$", "", "".join(clauses)) + "。" if clauses else "")
    return "".join(kept) or reply


def invites(reply) -> bool:
    """最后一句已经是在请他往下讲，就不再说一遍“你接着说”。"""
    last = (sentences(reply) or [""])[-1]
    return any(_YOUR_TURN.match(c) and re.search(r"说|讲|答|聊", c) for c in re.split(r"(?<=[，,；;])", last))


def join(reply, line, english=False):
    return (reply + (" " if english else "") + line).strip() if reply else line


# 模型的话不能用、或者没有接上模型时说的。宁可少说，不编。
_EMPTY_HINT = re.compile(
    r"(?:提示|线索)(?:就是|是)?(?:让|请)你(?:假设|假如|设想|想想).{0,30}(?:会怎么做|怎么办|怎么处理)"
    r"|(?:这|哪)?(?:两种|两个|哪种|哪个)?都(?:可以|行|能)[，,]?(?:挑|选|说|讲)?.{0,12}(?:最熟|顺手|拿手|喜欢).{0,6}"
    r"|(?:这?两种|两个)?都(?:可以|行)|你?(?:可以)?先?想(?:一?想|一下)看?(?:[，,]看看你会怎么做)?|(?:先|只|先只)?看这一步"
    r"|(?:这(?:个)?(?:问题|题目?)|这个)?(?:可以|需要|要)?从(?:多个|很多|不同|几个|各个)方面(?:去)?(?:考虑|思考|分析|入手)"
    r"|你(?:有)?什么(?:想法|思路)(?:吗|呢)?"
    r"|(?:只看这一步[，,])?(?:换成|换作)?你?(?:现在|接下来|先|打算|会)*(?:怎么做|怎么办|怎么处理|看什么|怎么想)")


def concrete_hint(text):
    """只留能帮他想下一步的内容，单让他挑一种或再想想不算提示。"""
    return "".join(s for s in sentences(text) if not _EMPTY_HINT.fullmatch(_END.sub("", s)))


NARROWED = (("不急，先只看最开头那一步。你会先看什么？", "Take your time. What would you look at first?"),
            ("换个小一点的问法。要是这一步出了错，最先是谁发现的？", "Try a smaller piece. If this step went wrong, who would notice first?"),
            ("那从结果倒着想。最后要看到什么，你才放心？", "Work backwards then. What would you need to see to trust the result?"))
_SMALLER = (("不急，先走一遍最简单的情况。第一步手上有什么？", "Take your time. What do you have at the first step?"),
            ("先看出错的那一下。你能看到什么变化？", "What would you see change when this step fails?"),
            ("只看最后一步。怎么分辨它做成了还是没做成？", "At the last step, how would you tell whether it worked?"))


def _unused_hint(preferred, earlier, english, sid, alternatives=()):
    from proofpilot.domain import turn_rules

    options = dict.fromkeys((*turn_rules.rotated(preferred, sid), *alternatives))
    return next((pair[english] for pair in options if not turn_rules.same_core(pair[english], earlier)), CONTINUE[english])


_EXPERIENCE = (
    ("先说一件你亲手做过的事，再说它和这个岗位有什么关系。你想讲哪段经历？",
     "Start with something you did yourself, then connect it to this role. Which experience would you choose?"),
    ("挑一项岗位要求，说说你做过什么，结果怎么样？",
     "Pick one requirement for this role. What did you do, and how did it turn out?"),
)


def narrowed(level, earlier, english, sid, stage):
    if stage in SHALLOW:
        return _unused_hint(_EXPERIENCE[:1], earlier, english, sid, _EXPERIENCE[1:])
    return _unused_hint((NARROWED[level - 1], _SMALLER[level - 1]), earlier, english, sid, (*NARROWED, *_SMALLER))


# 回应能用、问句不能用时，接在回应后面。
NUDGE = {NARROW: (("只看这一步，你会怎么做？", "Just for this step, what would you do?"), ("就这一小步，换你来会怎么处理？", "Only this small step. How would you handle it?"),
                  ("先不管后面的，这一步你打算怎么做？", "Leave the rest aside. What's your move on this step?")),
         CLUE: (("顺着这一点想，你会怎么做？", "Following that, what would you do?"), ("有了这条线索，你会怎么往下走？", "With that to go on, what would you do next?"),
                ("那照这么看，你接下来怎么办？", "Seen that way, what would you do next?")),
         EXAMPLE: (("放回刚才那种情况，你会怎么处理？", "How would you handle the situation we started with?"), ("碰上题里这件事，你打算怎么用这个办法？", "How would you use that here?"))}
# “这时候你会查哪类系统记录？”要报出一个名字才答得上。他已经说不上来了，两样都摆在眼前请他挑的不算。
_ASKS_A_NAME = re.compile(r"哪(?:里|儿)的?(?:记录|数据|日志)|(?:哪|什么)(?:一|些)?(?:个|种|类|条)?(?:具体|关键|核心|系统)*的?(?:指标|字段|记录|命令|参数|列|数值|数字|调用|状态码|错误码)|(?:盯着?|对比|比较|核对|拿)[^，。？]{0,8}哪(?:一|两)?(?:段|部分)")


def wants_a_name(line) -> bool:
    last = next((s for s in reversed(sentences(line)) if re.search(r"[？?]", s)), "")
    return bool(_ASKS_A_NAME.search(last)) and not re.search(r"还是|[这那]两|两[种样个边]", last)


def nudge(level, earlier, english=False, sid="") -> str:
    """提示说完请他试一步。刚用过的说法换一句。"""
    return _unused_hint(NUDGE[level], earlier, english, sid)
HALF_BRIEF = "他答了一半，卡在后面：“{said}”。已经讲出来的那部分照常算数，说得站得住的就从那里接着走，别让他重讲。reply只带他缺的那一步：{how}。line问这一步。"
HALF_HOW = {NARROW: "缩小到最先要做的一步，说出这时看得到的一样东西", CLUE: "点出一个关键线索，不把做法说全", EXAMPLE: "两三句讲清，只改一个看得见的条件，让他用一次"}
LET_GO = (("没关系，这题先放下，复盘里还能接着看。", "That's fine, let's park this one. You can come back to it in the review."),
          ("好，这题先到这儿，我记进复盘了。", "Alright, we'll stop here on this one. It's in your review."))
# 他问自己说得对不对，又是跑一遍就知道的话。不凭印象下判断，结果下一轮告诉他。
WILL_RUN = ("这句我不凭印象说，真跑一遍再告诉你。", "I won't guess at that one. Let me actually run it, then I'll tell you.")
RUN_BRIEF = ("他答完以后问自己说得对不对。这段话会真跑一遍再告诉他，结果你现在也不知道。reply留空。"
             "line不评他说得对不对，也不能顺着‘他说错了’或‘他说对了’往下问，接着他讲的做法问一处还没讲到的。")
# 说的是代码会怎么跑，又没真跑过：对错都由后端按住，不请人判断。
UNRUN_BRIEF = ("他答完以后问自己说得对不对。他说的是代码会怎么跑，这句没有真跑过，后端会照实告诉他。reply留空。"
               "line不评他说得对不对，也不能把他说的次数、返回值、报错当成事实往下问，接着他讲的做法问一处还没讲到的。")
SHOW_ME_WHERE = ("你是照哪一行代码，或者文档里哪句话看出来的？", "Which line of code, or which bit of the docs, tells you that?")
_LATIN_L, _LATIN_R = r"(?<![A-Za-z0-9_])", r"(?![A-Za-z0-9_])"
# 代码里的东西：带括号的调用、异常名、a.b这样的调用、关键字，或者他说的“那个函数”“这一行”。“哪类工作”“那行，我先说”不是在说代码。
_IN_SOURCE = re.compile(
    rf"`[^`]+`|{_LATIN_L}[A-Za-z_][A-Za-z0-9_.]*\([^()（）]*\)|{_LATIN_L}[A-Z][A-Za-z0-9]*(?:Error|Exception){_LATIN_R}"
    rf"|{_LATIN_L}[a-z_][A-Za-z0-9_]*\.(?!(?:js|py|txt|json|md|ya?ml|com|ts|db|csv|log){_LATIN_R})[a-z_][A-Za-z0-9_]+"
    r"|[这那哪每](?:一)?(?:个|段|行|几行|句|里的)?(?:函数|代码|分支|装饰器|循环|语句)|[这那](?:一行|行(?=代码|里|上|会|把|返回|报|抛))"
    rf"|{_LATIN_L}(?:except|finally|return|break|continue|raise|await|yield){_LATIN_R}")
# stop_after_attempt、maxRetries这样的名字，也可能只是一个字段，要说到传什么、返回什么、几次才算。
_NAMED = re.compile(rf"{_LATIN_L}[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+|{_LATIN_L}[a-z]+[A-Z][A-Za-z0-9]*")
# “这个方法”可能是一种做法，也可能是类里的一个方法，同样要说到返回什么、几次才算。题面里有它不算在说代码。
_THIS_METHOD = re.compile(r"[这那]个(?:方法(?!论)|类(?!型|似|别|题|问|人|事|情))")
# 他在讲自己怎么做、怎么定的：“我是先查状态再重发，隔一分钟一次”。
_MY_DOING = re.compile(r"我(?:们)?(?!觉得|想|猜|理解|认为|记得|以为|感觉|说得|这样)")
_YIELDS = (r"返回|抛(?!开|弃)|报错|传(?!统|输|播|达|感|给|上来)|默认|重试|[\d一二两三四五六七八九十]+\s*[次遍]|(?:设|写|改)(?:成|为)\s*[\d一二两三四五六七八九十]"
           r"|(?<![A-Za-z])(?:returns?|raises?|throws?|retr(?:y|ies)|defaults?)(?![A-Za-z])")
_SURE_OF_CODE = re.compile(_YIELDS, re.I)
_CODE_DOES = re.compile(_YIELDS + r"|异常|执行|跑|调用|触发|捕获|接(?:住|不住|得住)|吞|阻塞|跳过|退出|会(?!议|话|员)|等于|变成|只(?:接|管|认)|(?<![A-Za-z])(?:calls?|runs?|blocks?)(?![A-Za-z])", re.I)
_SHOWS_WHERE = re.compile(r"第\s*[\d一二三四五六七八九十百]+\s*行|(?:官方)?文档(?:里|上|中)?(?:就|也|明确)?(?:写|说|讲)|(?:源码|代码|注释)(?:里|上|中)(?:就|明确)?(?:写|是)|\b(?:line \d+|the docs? says?)\b", re.I)


def code_claim(text, question="", on_screen=False) -> str:
    """他说的是代码跑起来会怎样，返回那一句。只有真跑过才能说对错。讲概念、讲方案怎么设计的不算。

    名字在题里、他只答了“会请求四次”，说的还是题里那段。on_screen是屏幕上正摆着这段代码。
    """
    asked = on_screen or bool(_IN_SOURCE.search(core(question)) or _NAMED.search(core(question)))
    for sentence in sentences(text or ""):
        if (_IN_SOURCE.search(sentence) and _CODE_DOES.search(sentence) or (_NAMED.search(sentence) or _THIS_METHOD.search(sentence)) and _SURE_OF_CODE.search(sentence)
                or asked and (found := _SURE_OF_CODE.search(sentence)) and not _MY_DOING.search(sentence[:found.start()])):
            return sentence
    return ""


def not_run(claim, english=False, *, unidentified=False) -> str:
    """点明是哪一句没跑过。一整段里只有这一句说的是代码，别让他以为整段都没人听。"""
    said = [c.strip() for c in re.split(r"[，,；;。！？!?]", claim) if c.strip() and not (_asks(c) or _REMEMBER.search(c))]
    piece = next((c for c in reversed(said) if _SURE_OF_CODE.search(c) and 4 <= size(c) <= 24), "")
    piece = piece or (said[-1] if said else claim.strip(" 。？?"))[:52]
    if unidentified:
        return f'For "{piece}", I can\'t tell which function to run.' if english else f"你说的“{piece}”，我没认出是哪个函数，没法跑。"
    if english:
        return f'I haven\'t run that one: "{piece}". I have no execution record to check it against.'
    return f"“{piece}”这句，我没真跑过，先不说对，也不说错。我这边还缺这次调用的执行记录。"


def shows_where(text) -> bool:
    """他已经说了是从哪一行、哪份文档看出来的。"""
    return bool(_SHOWS_WHERE.search(text or ""))


# 不能真跑的话，说他对、说他不对、说他没讲全，都要另一次独立的判断也这么看。
SECOND_LOOK = """候选人在面试里回答了一个问题，又问自己说得对不对，或者带着问号猜了一句。你只看两件事：他说的事情本身对不对，面试官问到的他答到没有。不管他讲得好不好。
right：他说的是对的，通常情况下成立，面试官问的也答到了。面试官没有问的，他没讲不算缺。
short：他说的没有错，但面试官明确问到的事里有一件他没答到。
wrong：他说的有一处和事实相反，而且你能肯定是哪一处。
unclear：取决于没给出的条件，要真跑一遍代码才知道，或者你拿不准。拿不准一律选unclear。
quote必须从他的回答里原样抄一段你判断的那句，不改一个字。
because用八到二十五个字说明：wrong写错在哪，short写还差哪一件、用“没说”开头，unclear写这要看哪个条件，right写它为什么成立。只说事情，不提候选人，不带问号。像当面说话那样写，说具体是哪件事，不用“需结合”“混淆”“层面”这类书面词。"""
_DENIES = re.compile(r"不(?:太|完全|全|是很|怎么)?(?:对|成立|准确|正确)|站不住|(?:说|搞|弄)(?:错|反)|错了|反了|(?:正好|刚好|恰好|恰恰)相反|有误|不是这样|出入|对不上|不(?:一致|相符|符合)|偏差|\b(?:incorrect|wrong|mistaken|not (?:right|correct|quite|true|accurate))\b", re.I)


def denies(reply) -> bool:
    """这句回应是不是在说他错了。"""
    return bool(_DENIES.search(reply or ""))


_AGREES = re.compile(r"^(?:对|没错|是的|就是|猜对|说对|可以[，。]|方向(?:是)?对)|(?:你|这个|这样)?(?:说|猜|想|提到|理解|思路)[^，。]{0,10}(?:是对的?|没错|站得住|说得通|沾边|都对)|^(?:yes|right|correct|exactly)\b", re.I)


def agrees(reply) -> bool:
    """这句回应是不是在说他对。"""
    return bool(_AGREES.search(reply or ""))


_REFUTES = re.compile(r"^(?:不是|不对|不行|不(?:太|完全|全)?对)|(?:你|这个|这样|这(?:条|种)?)(?:说|猜|想|提到)?的?(?:方向|说法|想法|做法|思路|猜法)?[^，。]{0,6}(?:不对|不行|错了|不是这个|走偏)|^(?:no|not quite|wrong)\b", re.I)


def refutes(reply) -> bool:
    """这一句是在说他猜的不对。讲两边数字对不上这类情形的不算。"""
    return bool(_REFUTES.search(reply or ""))


# 评的是他说得怎么样。记录完整、程序的判断逻辑仍是技术内容。
_COMMENT = re.compile(r"回答|提问|题意|表述|作答|答题|切题|逻辑(?:上|很)?(?:成立|自洽|完整|清晰|严[密谨]|合理|正确|通顺)|(?:说|讲|表达|解释|描述)得?(?:很|比较)?(?:清晰|完整|清楚|准确)")


def because(second) -> str:
    """独立那次判断给的理由，能当着他念出来才用。"""
    why = re.sub(r"[。.！!；;，,\s]+$", "", (second or {}).get("because") or "")
    return why if 6 <= size(why) <= 40 and not re.search(r"[？?]|候选人|面试官", why) and not _COMMENT.search(why) else ""


def _condition(why) -> str:
    """“需结合部署方式来判断”“要看有没有幂等才能定”，只留下要看的那个条件。"""
    why = re.sub(r"^(?:这)?(?:需要?|还|应)?(?:要|得)?(?:结合|根据)(.+?)(?:来|去|再)?(?:判断|决定|确定|而定)?$", r"\1", why)
    return re.sub(r"^(?:这)?(?:需要?|还)?(?:要|得)?(?:看|取决于|确认|明确)|(?:来|才能|再)(?:判断|决定|确定|定)$|而定$", "", why)


def depends(second, strict=False, english=False) -> str:
    """两次判断对不上，或者说不死，就把要看的那个条件说出来，不只说一句拿不准。没有理由可说时返回空串。"""
    why = "" if english else because(second)
    if not english and (second or {}).get("verdict") == "right" and _COMMENT.search(second.get("because") or ""):
        quote = (second.get("quote") or "").strip().rstrip("，,。.")
        return f"这样说得通。你说的“{quote}”这点站得住。" if 4 <= size(quote) <= 30 and not re.search(r"[？?]", quote) else "这样说得通。"
    return why and {"short": "大体站得住，还差一处没说到。" if strict else f"大体站得住，还差一处：{why}。",
                    "wrong": f"这一句我有个疑问：{why}。",
                    "right": f"你说的这一点{'' if re.search('通常|一般', why) else '通常'}站得住：{why}。",
                    "unclear": f"这要看条件：{_condition(why)}。"}.get(second.get("verdict"), "")


_FAULTS = re.compile(
    r"漏(?:掉|了|说|看|讲)|缺(?!陷|省|页)|[还就]差|差(?:一处|一步|在哪)|没(?:有)?(?:说明|说到|说清|提到|提及|讲到|讲清|涉及|覆盖|考虑|回答)|未(?:说明|提及|涉及|考虑|评估|覆盖)"
    r"|不(?:够|能|算)(?:算)?(?:全面|完整|充分|严谨)|[还并]不够|只(?:说|讲|答|谈)|一半"
    r"|\b(?:miss(?:ed|ing)|incomplete|lacks?|half|(?:didn't|doesn't|did not|does not) (?:say|mention|cover|explain))\b", re.I)
_BUT = re.compile(r"\s*(?:但是?|不过|只是|可是|然而|but\b|however\b)", re.I)
_IN_CODE = re.compile(r"分支|代码|回调|函数|请求|数据|异常|脚本|任务|消息|线程|进程|日志|缓存|catch", re.I)
STANDS = ("你刚才这样说站得住。", "What you just said holds up.")


def _about_the_code(before) -> bool:
    """“异常分支漏了状态重置”说的是代码，不是说他没讲到。“你的代码漏了”才是在说他。"""
    return bool(re.search(_THIRD.removesuffix("|他|她|它"), before) or "你" not in before and _IN_CODE.search(before))


def without_faults(reply) -> str:
    """去掉说他没讲全的话。“后果说对了，但没说怎么防止”，从“但”那里收住；后面接着说缺了什么的也不留。说模型、系统会漏掉什么的，不是在说他。"""
    kept, cut = [], False
    for sentence in sentences(reply):
        clauses = re.split(r"(?<=[，；,;])", sentence)
        first = next((i for i, clause in enumerate(clauses) if (hit := _FAULTS.search(clause)) and not _about_the_code(clause[:hit.start()])), None)
        if first is None:
            if not (cut and re.search(r"复盘|review", sentence, re.I)):
                kept.append(sentence)
            continue
        cut = True
        turn = next((i for i in range(first, -1, -1) if _BUT.match(clauses[i])), first)
        said = "".join(clauses[:turn]).strip().rstrip("，；,;")
        if size(said) >= 5:
            kept.append(said + ("。" if _HAN.search(said) else "."))
    return reply if not cut else ("" if kept and _HAN.search(kept[0]) else " ").join(kept)


def closing_brief(stage_id):
    return CLOSING_SHALLOW if stage_id in SHALLOW else CLOSING


# 刚说完拿不准，接下来就请他自己来验，不再顺着“他错了”往下问。
VERIFY = (("换作是你，会怎么确认这句对不对？", "How would you go about checking that yourself?"),
          ("你会挑个什么例子来验它？", "What example would you test it with?"))
_UNSAID = re.compile(r"^(?:还)?(?:没有?|未)(?:说|讲|提|答|写|谈|考虑|交代|涉及)(?:清楚?|到|明白?|及)?")


def missing_piece(second, english=False) -> str:
    """独立那次判断说他还差一件没答到，就把那一件问出来。比起“你会怎么确认这句对不对”，他听得出要补的是哪儿。"""
    why = "" if english or (second or {}).get("verdict") != "short" else because(second)
    rest = _UNSAID.sub("", why).strip("，, ")
    return f"{rest}，这一处你会怎么处理？" if why and size(rest) >= 4 else ""


NO_ANSWER = ("这题没有标准答案，照你自己的想法说就行。", "There's no right answer here. Just tell me how you see it.")
BOTH_WORK = ("这两种都可以。", "Either of those works.")
UNSURE = {
    "nod": ("", ""),
    "past": NO_PAST,
    "which": ("两种都可以，挑你最熟的那种说。", "Either one is fine. Take the one you know best."),
    "usual": ("通行的做法我这会儿说不准，不跟你乱讲。", "I can't give you a reliable rule of thumb right now, so I won't make one up."),
    "other": ("这处我拿不准。", "I can't be sure about that."),
    "term": ("这个词我一句话说不准，你按自己的理解说就行。", "I can't define that precisely in one line. Go with your own understanding."),
    "check": ("这一句我现在拿不准，不随口说对。先记下，复盘时再对一遍。", "I can't confirm that right now, so I won't just say yes. I'll check it in the review."),
    "method": ("我想听的是你怎么判断的。先说当时的情况，再说你怎么选的，最后说结果。",
               "I'm after how you decide. Start with the situation, then your choice, then what happened."),
}
# 没接模型时复盘也对不了，不许这个诺。
NO_MODEL = ("现在没接模型，我核对不了这句话的对错。请接着讲讲你判断的依据。", "No model is connected, so I can't verify that. Please walk me through your reasoning.")
SHORT_LIMIT = "不超过十五个字"
_FORM = {"short": f"开口就问，整句{SHORT_LIMIT}，不交代情形，不带‘如果’。",
         "scene": "分两句说。第一句摆出一个具体情形：什么时候、谁、遇到了什么，用句号收住；第二句再问他会怎么做。两句都要有。",
         "plain": "全用大白话，像问一个不写代码的朋友。专有名词和英文缩写都换成日常说法，比如不说并发，说两个人同时点；非用不可就顺口解释半句。",
         "whole": "想问的一次说完整：先交代清楚情形和范围，再说想听他讲的两个连着的小点，合起来是一件事。两三句话，五十到八十个字。"
                  "不拆成几轮小问，追问也这样问。"}
_TONE = {"easy": "语气放松些，像同事闲聊，先应一声再问。", "direct": "直接问，不铺垫，不寒暄，不说缓和气氛的话。"}


STYLED = {"whole": ("好，往后我一次把问题问完整。", "Sure, I'll put the whole question to you at once."),
          "brief": ("好，我一次只问一点。", "Sure, one thing at a time."),
          "scene": ("好，后面我先摆个具体情形再问。", "Sure, I'll set the scene first and then ask."),
          "easy": ("好，咱们随意聊。", "Sure, let's keep it relaxed.")}


def form(known, asked="") -> str:
    """这一场该用哪种问法。他当场说过的比以前学到的优先。"""
    return {"brief": "short"}.get(asked, asked) or known.value("form") or ""


def manner(known, asked="", easy=False) -> str:
    """面法里关于问法和语气的两个旋钮。他当场说想聊得轻松些，就按他说的。"""
    return _FORM.get(form(known, asked), "") + _TONE.get("easy" if easy else known.value("tone"), "")


REWORDED = ("好，我换个说法。", "Sure, let me put it another way.")
SAY_AGAIN = ("我把刚才那题再说一遍。", "Let me go over the question once more. ")
# 他讲了一半，又说后面没听明白。讲过的不重来。
PUT_IT_PLAINLY = "他最后请你换个问法。他已经讲出来的照常算数，不让他重讲。line把他还没答到的那一处用平时说话的句子再问一遍，不换题，不说出答案。"
SLOWER = ("好，咱们慢一点。", "Sure, let's slow down.")
EASIER = ("好，来个好上手的。", "Sure, here's an easier one.")
HARDER = ("好，那来个有分量的。", "Sure, let's raise the bar.")
# 答完他的问题，题还摆在那儿，请他接着讲。
GO_ON = (("刚才那题，你接着说。", "Go ahead with the question when you're ready."), CONTINUE,
         ("好，你继续说刚才那题。", "Alright, back to you on that question."))
# 已经带他走到一小步的，点明是那一步。题他刚听过，不再念一遍。
THAT_STEP = (("就刚才那一步，你接着说。", "Go ahead with that step when you're ready."), ("那一步你按这个意思往下讲就行。", "Carry on with that step from there."))
# 他问的就是怎么做，刚告诉他了。再把同一步问一遍，像没听见自己说的话。
YOUR_WORDS = (("放到刚才那种情况，说说你会怎么处理。", "Tell me how you'd handle that situation."),
              ("就拿题里那件事，试着用一下这个办法。", "Try applying that to the case we started with."))


def go_on(count, hinted, english=False, *, told=False) -> str:
    """答完他的问题，把话交回给他，不另问，也不把题再念一遍。hinted是已经带他走到一小步，told是刚把做法告诉了他。"""
    lines = GO_ON if not hinted else YOUR_WORDS if told else THAT_STEP
    if lines is GO_ON and count:
        return lines[1 + (count - 1) % (len(lines) - 1)][english]
    return lines[count % len(lines)][english]


OUT_OF_TIME = ("这题时间到了，先往下走。", "We're out of time on this one, so let's move on.")
# 正在问的这一问换不了难易，先记下，从下一问起照他说的来。
NOTED = {"harder": ("记下了，下一问起难一点。这一问先照原样答。", "Noted. I'll make it harder from the next one. Just answer this one as it is."),
         "easier": ("记下了，下一问起问得简单些。这一问先照原样答。", "Noted. I'll keep it simpler from the next one. Just answer this one as it is."),
         "slower": ("不急，这一问慢慢想。", "No rush, take your time with this one.")}
# 这一问的前提是面试官故意说错的。照着它给提示会把假话说圆，只请他对着代码核一遍。
CROSS_CHECK = ("先别顺着我的话往下想。对着这段代码走一遍，看看我刚才那句站不站得住。",
               "Don't take my word for it. Walk through the code and see whether what I just said holds up.")
BACK = ("回到刚才那题，", "Back to the question: ")
