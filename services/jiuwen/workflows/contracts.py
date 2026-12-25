"""执行链契约：请求输入与结构化输出模型。

向后兼容约束：question/assessment 的请求字段与输出字段必须保持与最初版本
一致（后端 jobs.py 直接透传本服务响应）；新增字段一律可选并提供默认值。
授权与结构校验由图内 validate 节点承担（workflows/graphs.py），本模块只做序列化。
"""

import json
import os
import re
import time
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

from context.contract import CaseFile

PROMPT_VERSION = "b02-91"
SCHEMA_VERSION = "b02-43"
ENGINE_NAME = "openjiuwen"
Uncertainty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class EvidenceInput(BaseModel):
    """单条授权证据；excerpt 来自后端授权快照，不可信内容不进入指令。

    path 上限与后端快照的仓库相对路径兼容（Record.id 为 uuid4 hex=32 字符）。
    """

    id: str = Field(min_length=1, max_length=64)
    path: str = Field(min_length=1, max_length=500)
    excerpt: str = Field(max_length=3000)
    source_type: Literal[
        "self_declared",
        "repository",
        "unknown",
        "question_rubric",
        "workbench_run",
        "job_posting",
        "example",
        "search_summary",
    ] = "unknown"
    repository_role: Literal["user_project", "reference_project"] | None = None


class Budget(BaseModel):
    """单次执行预算；上限防止模型经多次工具调用绕过约束。"""

    max_tool_calls: int = Field(default=8, ge=1, le=16)
    total_timeout_s: int = Field(default=150, ge=10, le=300)


class CandidateAction(BaseModel):
    """策略侧提供的候选行动；本服务只提案，不执行。"""

    action: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=1000)
    track: str = Field(default="", max_length=64)
    eligible: StrictBool = False
    estimated_cost: dict[str, int | None] = Field(default_factory=dict)


class RunComparison(BaseModel):
    """由应用从冻结预测和实际回执生成，禁止模型填写。"""

    model_config = ConfigDict(extra="forbid")
    receipt_id: str = Field(min_length=1, max_length=64)
    predicted: Literal["pass", "fail", "unknown"]
    observed: Literal["pass", "fail", "unknown"]


class Request(BaseModel):
    """openJiuwen 服务请求。mission/session/revision/trace_id 由后端填充。"""

    request_id: str = Field(default="", max_length=64)
    purpose: Literal["question", "assessment", "interview_turn", "action", "stage_plan",
                     "stage_dialogue", "live_turn", "session_notes", "episode_review", "practice_compare", "coding_help", "receipt_followup", "session_feedback"] = "question"
    mode: Literal["interview", "training"] = "interview"
    live_medium: Literal["text", "voice", "video"] = "text"
    prior_refocus: StrictBool = False
    interpret_exchange: StrictBool = False
    # 业务侧按本轮原话放行的发言类型。空表示不限制。
    allowed_exchanges: list[str] = Field(default_factory=list, max_length=16)
    exchange_schema: Literal["v2", "v3"] = "v2"
    allow_question_replay: StrictBool = False
    # 他答完又问的那一句。面试官先答它，再接着他的回答往下问。
    aside: str = Field(default="", max_length=400)
    # 他话里带着问句，词面定不下来是不是在问面试官。让面试官先找出他还等着回的那一句，回了它再往下问。
    listen: StrictBool = False
    # 他的话停在问句上，确定是在等回话。这里是他可能在问的几类，面试官从中选，不能说他没有在问。
    awaiting: list[Literal["题意", "对不对", "做法", "词义", "提要求", "公司"]] = Field(default_factory=list, max_length=6)
    # 学到的、或他当场说过的问法。放在最后交给面试官，和通用的句长、问几点冲突时按这一条。
    manner: str = Field(default="", max_length=900)
    # 顺带判断这次讲得清不清楚，只用来调整后面的快慢和难度，不是评分。
    read_answer: StrictBool = False
    answer: str = Field(default="", max_length=10000)
    question: str = Field(default="", max_length=1500)
    claim: str = Field(max_length=5000)
    evidence: list[EvidenceInput] = Field(min_length=1, max_length=8)
    history: list[str] = Field(default_factory=list, max_length=12)
    prior_verdict: Literal["supported", "contradicted", "insufficient"] | None = None
    prior_snapshot: str = Field(default="", max_length=160)
    run_snapshot: str = Field(default="", max_length=160)
    run_comparison: RunComparison | None = None
    propose_rule: StrictBool = False
    inspect_retry: StrictBool = False
    check_failure_mode: StrictBool = False
    mission_id: str = Field(default="", max_length=64)
    session_id: str = Field(default="", max_length=64)
    revision: str = Field(default="", max_length=64)
    trace_id: str = Field(default="", max_length=64)
    budget: Budget = Field(default_factory=Budget)
    candidates: list[CandidateAction] = Field(default_factory=list, max_length=10)
    # 本轮案卷清单。带了它，材料和前文都要过一遍案卷才交给模型。
    casefile: CaseFile | None = None


class Question(BaseModel):
    """提问输出；引用必须是检索子任务实际读取过的授权证据。"""

    question: str = Field(min_length=5, max_length=1500)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)
    uncertainty: Uncertainty


class Assessment(BaseModel):
    """评估输出；仅输出可追溯的模型判断，不生成能力总分。"""

    summary: str = Field(min_length=5, max_length=2000)
    verdict: Literal["supported", "contradicted", "insufficient"]
    evidence_ids: list[str] = Field(min_length=1, max_length=8)
    strengths: list[str] = Field(max_length=10)
    gaps: list[str] = Field(max_length=10)
    next_step: str = Field(max_length=1000)
    uncertainty: Uncertainty

    @field_validator("next_step")
    @classmethod
    def validate_next_step(cls, value: str) -> str:
        """允许明确空建议；非空建议仍须是有内容的完整文本。"""
        if value and (not value.strip() or len(value) < 5):
            raise ValueError("next_step 必须为空字符串或至少五字符的有效建议")
        return value


class TurnDecision(BaseModel):
    retained_quote: str = Field(max_length=2000, description="候选人仍坚持的技术原话；撤回或无技术断言时留空")
    next_action: Literal["wait", "clarify", "challenge", "advance"]
    previous_change: Literal["none", "retract", "confirm", "unresolved"]
    change_reason: str = Field(max_length=1000, description="对照原判、版本和实战观察给出理由")


class InterviewTurn(Assessment, TurnDecision):
    """在同一次生成中记录动作与回场复核。"""


class SpokenClaim(BaseModel):
    retained_quote: str = Field(max_length=2000, description="当前仍主张的那一句，忽略紧随其后的反问、否认和他人引文")


class InterviewOpening(Assessment):
    retained_quote: str = SpokenClaim.model_fields["retained_quote"]
    readiness: Literal["speaking", "oral_only", "practice_permitted", "unspecified"]
    feasible_outputs: list[str] = Field(max_length=2, description="只列当前入口与给定输入仍可能产生的不同可观察结果，结果唯一列一项，没有具体预测则留空")
    evidence_state: Literal["target_unclear", "resolved", "runnable_gap", "needs_explanation"]
    change_reason: str = Field(max_length=1000)


RETRY_CONFLICTS = {
    ("响应丢失或超时后重试", "认定未提交或认为重发就能解决"): "retry",
    ("同任务同请求号但内容不同", "当成重放或必须合并"): "ignore_payload",
    ("跨任务复用编号", "当成重放或必须合并"): "global_id",
    ("更换编号而内容不变", "当成重放或必须合并"): "fingerprint_only",
    ("冲突后的存储状态", "用最后一次指纹覆盖"): "overwrite",
}


class RetryOpening(InterviewOpening):
    """只定位本人当前解释中值得核实的重试条件，不替候选人选择题目答案。"""

    readiness: Literal["unspecified", "speaking", "oral_only", "practice_permitted"] = Field(
        description="已提交的普通答案用unspecified。只有本人明确要求继续思考、尚未说完才选speaking；其余两项须有明确意愿。"
    )
    retry_condition: Literal[
        "没有通用重试主张", "响应丢失或超时后重试", "跨任务复用编号", "冲突后的存储状态",
        "更换编号而内容不变", "同任务同请求号但内容不同",
    ] = Field(description="以本人直接比较的两个对象为准。任务边界、请求号、内容、冲突后保存策略和应答丢失分别对应不同条件。")
    retry_belief: Literal[
        "没说明或仅引用他人", "无法断定提交状态", "认定未提交或认为重发就能解决",
        "当成重放或必须合并", "拒绝冲突", "接收为新请求",
    ] = Field(description="记录本人主张的去重决定或返回结果。把两次请求算作一次、把后者当作重复或复用先前结果，都属于重放或合并。只说拒绝冲突则选拒绝冲突。")
    retry_retention: Literal["没说明或仅引用他人", "保留第一次指纹", "用最后一次指纹覆盖"] = Field(
        description="仅记录本人明确主张冲突发生后如何保存指纹。返回上次的响应并不说明保存了哪次指纹。"
    )


class RuleOpening(InterviewOpening):
    """复述用户已表达的规则，留空时沿用普通追问。"""
    rule_expression: str = Field(max_length=180, description="只复述候选人承诺的算法，以x为唯一参数写Python返回表达式。没有完整规则则留空。")
    rule_summary: str = Field(max_length=120, description="忠实复述同一规则的一句中文陈述，不补入源码中才有的条件。不确定时留空。")


class SpokenOpening(InterviewOpening, SpokenClaim):
    """Extract the final spoken referent before drafting a follow-up."""
    model_config = {"title": "InterviewOpening"}


class InterviewObservation(Assessment):
    retained_quote: str = Field(max_length=2000)
    next_action: Literal["wait", "clarify", "challenge", "advance"]
    change_reason: str = Field(max_length=1000, description="写旧主张的条件、候选人预期与回执实得结果；此字段先于比较")
    prior_claim_test: Literal["no_receipt", "supports_claim", "refutes_claim", "inconclusive"] = Field(description="比较候选人的预期与实得，不比较面试官的原判：符合为supports_claim，不符为refutes_claim，无法区分为inconclusive")


class ReceiptFollowup(BaseModel):
    """回执已有真实输出。只需判断候选人现在需要哪种验证。"""

    focus: Literal["trace", "boundary", "scope", "reproduce", "wait", "advance"]
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class StagePlan(BaseModel):
    """仅建议一个最值得深挖的环节，时长和可选范围由业务层决定。"""

    focus: str = Field(min_length=1, max_length=32)
    anchor: str = Field(min_length=1, max_length=80, description="从所引材料逐字复制一段值得追问的短语，不得改写或拼接。")
    lens: Literal["ownership", "verification", "tradeoff", "failure", "transfer"]
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class EmployerQuestion(BaseModel):
    """只定位反问主题和招聘原文，不让模型替雇主作出承诺。"""

    intent: Literal["ask_employer", "thinking", "withdraw", "no_questions"]
    employer_topic: Literal["team_size", "hiring", "onboarding", "mentoring", "assessment", "tool_outcome", "retrieval_quality", "service_quality", "technical_process", "work", "pay", "oncall", "collaboration", "growth", "other"]
    employer_kind: Literal["fact", "example"] = Field(description="只有明确要求模拟个人建议或假设才选example。")
    employer_quote: str = Field(max_length=160, description="仅从role材料的jd字段或company材料里逐字引用能回答此问题的原句。没有就留空。")
    employer_reply: str = Field(default="", description="employer_quote留空时，对他说的一两句话，三十到六十字。先直说这点你不清楚。他问的是做事的方法，就用常见的做法是开头讲一句通行做法；问的是人数、薪资这类事实，就给一个真去面试时能问出实情的具体问法，用‘真去面试时’开头，不说‘建议’。")
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class SessionNotes(BaseModel):
    """复盘只引用已选的原答或重答，模型不生成分数或运行结果。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    strength: str = Field(min_length=2, max_length=260)
    priority: str = Field(min_length=2, max_length=260)
    next_step: str = Field(min_length=2, max_length=260)
    example: str = Field(min_length=2, max_length=350)
    evidence_ids: list[str] = Field(min_length=1, max_length=2)


class EpisodeReview(BaseModel):
    """先定位要重讲的原题及确有帮助的后文，再说证据和可操作的练法。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: str = Field(description="先选要重讲的原题。原答:动作，或者原答>后文:动作。")
    transfer_check: Literal["mechanism", "cause", "timing", "scope", "ownership", "comparison", "direct"] | None = Field(
        description="advance把后文移入原答前，最应核实的关系。其他动作选null。"
    )
    strength_at: str | None = Field(description="独立选择一处本人说清楚的细节；没有则为null。")
    strength: str | None = Field(min_length=2, max_length=260, description="用你开头，直接说那句话让哪件事清楚了；没有则为null。")
    priority: str = Field(min_length=2, max_length=150, description="只针对选中的原题。你答清了哪一点，或原问题与这句话差在哪个具体条件？")
    effect: str = Field(min_length=2, max_length=150, description="指出一个有区分力的细节，它能说明什么？不扩大范围，不揣测动机。")
    next_step: str = Field(min_length=2, max_length=120, description="一句短练法，指出哪一步应提前或保留。确实还缺事实时只问一句，不列选项，不代写。")


_Comment = Annotated[str, StringConstraints(max_length=90)]
_Advice = Annotated[str, StringConstraints(max_length=120)]


class TurnNote(BaseModel):
    """一道题的讲评。先判这一问本身能不能算，再对着原题看他说到了什么，最后才评。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    told: str = Field(max_length=400, description="六十字内：他对q给出的回答是什么。几次回答合起来看，后来说对的算数。有code时顺着走一遍，写明和实际执行合不合。")
    lacks: str = Field(max_length=200, description="q里没得到回应或答错了的那几个字，逐字抄自q。都回应了就留空。")
    at: str = Field(description="最能回答原题的那一次的位置。行号如t3，同一题第二次回答如t3v2，长答可细到段号如t3s2。")
    fault: Literal["none", "bad_question", "role_fix", "only_asked"] = Field(description="bad_question是面试官问错了：预设了本人没说过的事、把两个项目串在一起、或错怪本人答偏。role_fix是这句话只在更正分工，没有回答问题。only_asked是整段都在反问面试官，自己什么都没答。其余为none。")
    premise: str = Field(max_length=60, description="fault为bad_question时，从题目里逐字摘出问错的那几个字；否则留空。")
    grade: Literal["clear", "partial", "missing", "unsure"] = Field(description="clear讲清了题目要的判断，partial讲了一部分但缺关键一步，missing没有回应题目要求，unsure本人明确表示不知道、没做过或拒谈。")
    skill: Literal["programming-api", "llm-structured-output", "tools-mcp", "state-memory-context", "rag", "permissions-recovery", "eval-evidence", "cost-observability"] = Field(description="这一问主要考察的技能域。编程与API基础programming-api，LLM与结构化输出llm-structured-output，工具调用与MCP权限tools-mcp，状态记忆与上下文state-memory-context，RAG检索rag，幂等执行与故障恢复permissions-recovery，AI评测与防污染审计eval-evidence，成本账本与可观测性cost-observability。")
    note: str = Field(max_length=60, description="用“你”开头的一句完整话，二十字左右，说清答到了什么或缺了哪一步。不打分。")


class GapCheck(BaseModel):
    """一条缺口要放到最前面之前，拿回原题、原话和依据里核对。先找他说过没有，再下判断。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    told: str = Field(max_length=400, description="六十字内：先不看缺口，他对q给出的回答是什么。有code时顺着走一遍，写明和实际执行合不合。")
    need: str = Field(max_length=200, description="缺口说他没回应的，是q里哪几个字，逐字抄自q。q没问到缺口说的事就留空。")
    by: str = Field(max_length=200, description="他回应need的那一句，逐字抄自原话a，一个字不改，四十字内；need留空时抄他回应q的那一句。先从t开头的行里找，没有再看c开头的行。找不到就留空。")
    where: str = Field(description="by所在的位置。by留空时选他的原话里最接近这条缺口的一处，一处都沾不上就选none。")
    verdict: Literal["stands", "said", "unfair"] = Field(description="said是by那一句已经回应了need。unfair是q没要这一点，或者缺口和code、原话对不上。by留空、而need不空，就选stands。")
    grade: Literal["clear", "partial", "missing", "unsure"] = Field(description="只看原题，他这道题总的答到什么程度。clear讲清了，partial缺关键一步，missing没回应，unsure说不知道。")
    reason: str = Field(max_length=60, description="用“你”开头的一句完整话，说给他本人听：他哪里已经说到了，或者确实还差哪一步。")
    advice: Literal["ok", "wrong", "none"] = Field(description="练法、要点和示范说法里讲到代码的话，照着code一步步推。都推得出来选ok，有一句推不出来或对不上选wrong，没讲到代码选none。")


class FeedbackPoint(BaseModel):
    """最该补的缺口，或确实答得好的地方。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    at: str = Field(description="最能代表这一处的原答位置。")
    kind: Literal["gap", "keep"]
    note: _Advice = Field(description="gap写具体缺了什么，keep写好在哪一点。一句完整话，用“你”。")
    practice: _Advice = Field(description="gap写今晚就能做完的一个动作：查哪条、跑什么、写下哪句。keep填沿用方法。一句完整话。")
    know: str = Field(max_length=100, description="gap写这道题要懂的知识点，一两句，只写通用且确定正确的技术事实。keep留空。")
    say: str = Field(max_length=110, description="gap写下次可以怎么说，用“我”开头，两句内。只用本人说过的事实。这一问没答出来或答偏时，以“我会”或“我的理解是”开头讲思路，不说做过什么。keep留空。")
    variant: str = Field(max_length=80, description="gap写一个追问：沿用原题的对象和考点，只改一个条件。keep留空。")


class SessionFeedback(BaseModel):
    """逐轮讲评与最该补的几处。模型只选已读原话的位置。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    turns: list[TurnNote] = Field(min_length=1, max_length=40, description="按面试顺序，每道题一项，一道不漏。同一道题答了几次也只写一项。")
    points: list[FeedbackPoint] = Field(default_factory=list, max_length=5, description="gap最多3处，keep最多2处，按重要性排列。没有值得说的就给空列表。")

class PracticeComparison(BaseModel):
    """只比较两份经本人选定的原答，不写回历史事实。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    opportunity: Literal["parallel", "guided", "different"]
    before_ref: str = Field(description="此前回答里最有关的一段，以“上次”开头")
    after_ref: str = Field(description="本次回答里的对应段，以“这次”开头")
    observation: str = Field(min_length=2, max_length=260, description="用简短中文比较两次实际回答，建议不超过100字。")
    next_question: str = Field(min_length=2, max_length=130, description="中文面试追问，只问一句，建议不超过30字。")
    evidence_ids: list[str] = Field(min_length=2, max_length=2)


class LiveTurn(BaseModel):
    """通话所需的即时回应。答题评价独立于下一句，不能据此记分。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # 他还等着你回的那一句，照抄原话，和他问的是哪一类。先找到它，回应才不会漏。只有话里带问句时才让模型写。
    waiting: str = ""
    asks: str = ""
    action: Literal[
        "ask", "rephrase", "repeat", "explain_term", "topic_a", "topic_b", "observe", "new_evidence", "tradeoff", "counterexample", "repair", "restore", "reconcile", "pivot",
        "next", "invite", "oral", "wait", "finish", "suggest_next", "explain", "hint",
    ]
    clarity: str = ""
    basis_quote: str = ""
    # 先回应他的那句。只有他在问、或者说不上来时才让模型写。
    reply: str = ""
    # 换环节时先接住他刚讲的那件事。只有开放了next才让模型写。
    bridge: str = ""
    line: str
    evidence_ids: list[str] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def speaks(self):
        """他问想听哪方面时，reply常常已经把话说全，line留空就行。两句都空，或者收尾、等待这类动作没有话，才算没说成。"""
        if len(self.line) < 2 and (len(self.reply) < 2 or self.action in {"finish", "wait", "suggest_next", "invite", "oral"}):
            raise ValueError("这一轮没有说话")
        return self

    @field_validator("line")
    @classmethod
    def brief(cls, value: str) -> str:
        """限的是说出来要多久：汉字算一，英文一词算二。按字符数，英文二十来个词就会让整轮作废。"""
        if len(re.findall(r"[一-鿿]", value)) + 2 * len(re.findall(r"[A-Za-z0-9]+", value)) > 140:
            raise ValueError("一句话说得太长")
        return value


# 他在问、说不上来，或想换个快慢难易。这一轮不考他，先接住，再把题递回去。
GUIDE_ACTIONS = ("explain", "hint", "slower", "easier", "harder")
CLARITY = ("讲得具体", "只说了大概", "几乎没说")
# 他那一句在问什么。头一个是没有在等你回。
ASKS = ("没有在问", "题意", "对不对", "做法", "词义", "提要求", "公司")


class GuideTurn(BaseModel):
    """答疑和引路：reply先回应他，line再递回去一问。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["explain", "hint", "slower", "easier", "harder"]
    heard: Literal["只在提问", "说不上来", "已经作答", "作答后又问", "想换快慢或难易"]
    # 原题的答案卡在哪一步。只用来定住提示的方向，不外传也不落库。
    key: str = ""
    reply: str = ""
    # 他听完提示会说出的那句话。先写它再写问句，问出来的才答得上。只在生成时用，不外传也不落库。
    expect: str = ""
    line: str = Field(max_length=200)
    evidence_ids: list[str] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def speaks(self):
        """答完请他接着讲就行，line可以留空。两句都空才算没说成。"""
        if max(len(self.line), len(self.reply)) < 2:
            raise ValueError("这一轮没有说话")
        return self


# 一次解码选一个候选人行为，控制、已答两类互斥。与主持人的下一步动作分开。
EXCHANGE_LABELS = {
    "控制_只问指哪项经历或范围": "scope",
    "控制_只要原题原样再听": "repeat",
    "控制_只求解释含义或换说法": "rephrase",
    "控制_还在思考等待续说": "wait",
    "控制_仅更正本人分工": "role",
    "控制_仅更正题设或之前一句话": "amend",
    "控制_明确拒谈或不属于本人": "decline",
    "控制_仅询问招聘方": "ask_employer",
    "控制_本人要求换题": "topic",
    "已答_给出判断做法或实际经历": "answer",
    "已答_更正本人分工并给出具体做法": "role_answer",
    "已答_更正后给出具体处理": "amend_answer",
    "已答_另问术语或题意": "answer_term",
    "已答_另问招聘方": "answer_employer",
}


class InquiryTurn(LiveTurn):
    """专业追问先标明观察与待确认点。两个辅助项只用于本次生成，不写入候选人经历。"""

    basis: Literal[
        "thinking", "clarification", "declined", "unknown", "outside",
        "settled", "proposal", "correction", "evidence", "claim", "off_target",
    ]
    observed: str = Field(min_length=1, description="原答中可核对的现象，保留条件、先后、否定或假设。约12字。")

    @staticmethod
    def moves(actions, prior_refocus=False):
        """列出本轮允许的回答类型与动作组合，供生成和校验共用。"""
        moves = {}
        for action in actions:
            if action == "wait":
                reasons = ("thinking",)
            elif action in {"rephrase", "repeat", "explain_term", "suggest_next", "explain"}:
                reasons = ("clarification",)
            elif action == "hint":
                reasons = ("unknown",)
            elif action == "new_evidence":
                reasons = ("evidence", "correction")
            elif action == "pivot":
                reasons = ("declined", "outside", "unknown", "settled", "evidence", "correction", "proposal", "claim")
                if prior_refocus or not {"observe", "restore"}.intersection(actions):
                    reasons += ("off_target",)
            elif action in {"next", "finish", "oral"}:
                reasons = ("settled",)
            elif action in {"observe", "counterexample", "tradeoff", "restore", "repair", "reconcile", "invite"}:
                reasons = ("evidence", "proposal", "correction", "claim")
                if not prior_refocus and action in {"observe", "restore"}:
                    reasons += ("off_target",)
            else:
                continue
            for basis in reasons:
                source = "candidate_asks" if basis == "clarification" else basis
                moves[f"{source}.{action}"] = (basis, action)
        return moves


class ConditionTurn(InquiryTurn):
    """文字面或反例后的高要求追问，单独标明尚未确定的条件。"""

    open_point: str = Field(min_length=1, description="题设中还没覆盖的一步。回答已足够、未参与或拒谈则明说。")


class PremiseTurn(InquiryTurn):
    """提问前区分已发生的操作、待确认的前提和假设。该判断只在本轮有效。"""

    open_point: Literal["已知操作的细节", "验证尚未确认的前提", "明确标为假设的推演", "控制或转场"]


def guiding(actions):
    """只剩答疑、引路或换快慢时，用单独的短格式。"""
    offered = set(actions) - {"stop"}
    return bool(offered) and offered <= set(GUIDE_ACTIONS)


def live_contract(actions, medium="text"):
    """反例后保留待核对条件，常规文字轮次采用前提类型，通话不加额外字段。"""
    if guiding(actions):
        return GuideTurn
    if "pivot" not in actions:
        return LiveTurn
    if "restore" in actions:
        return ConditionTurn
    return PremiseTurn if medium == "text" else InquiryTurn


class StageDialogue(BaseModel):
    """先分清话轮归属、依据和待核实问题。是否可邀请由场次决定。"""

    intent: Literal["answer", "propose_test", "thinking", "withdraw", "clarify_question", "oral_only", "correct", "ask_employer"] = Field(
        description="只判定本轮发言。已经提出实验用propose_test，主动要求等待用thinking，明确撤销且暂无替代才用withdraw。谈及新方向仍是answer。"
    )
    anchor: str = Field(max_length=240, description="从本轮回答逐字摘取本人最终认可的一个最短关键片段。改口时只摘更正后的说法。保留否定、范围和数字，无主张填空。")
    need: Literal["scope", "mechanism", "measurement", "contrast", "reconcile", "runnable", "resolved", "none"] = Field(
        description="只按当前提问判定。已回答所问的机制和失效原因选resolved，不追问无关的实现细节。本人同一范围的前后说法仍不相容才选reconcile，并引用对应statement记录。可直接用训练题检验选runnable。"
    )
    link: Literal["independent", "continues", "addressed"] = Field(
        description="本轮是否回应材料里的前序疑点。没有对应材料选independent，只有已具体答清才选addressed。"
    )
    next_step: str = Field(min_length=2, max_length=650, description="直接对话。追问只用一个短问句，不换行、不追加问题。")
    reason: str = Field(min_length=2, max_length=220, description="对面前的人说你想核实什么。以‘你’或‘我’开头，避免第三人称评语。")
    summary: str = Field(min_length=2, max_length=400)
    unresolved: str = Field(max_length=240)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class PracticeTransition(StageDialogue):
    """只在紧接着有实战环节时，询问哪项已开放的训练能直接核对本人说法。"""

    exercise: str = Field(max_length=160, description="独立选择下一环节。本人说到的具体操作、失效条件和候选任务的公开场景直接对应时填任务ID。即使本题已经答完也要选择。仅领域相近则用keep。")


class FailureReview(StageDialogue):
    """仅用于明确询问机制失效条件的题面。每段都来自本次作答。"""

    trigger_quote: str = Field(max_length=140, description="失效的具体触发条件，逐字摘本轮原话，没讲就留空。")
    effect_quote: str = Field(max_length=140, description="这一条件导致的可观察后果，逐字摘不同片段，没有就留空。")
    check_quote: str = Field(max_length=140, description="本人给出的具体复现、对照或核对方法，逐字摘不同片段。仅有结果数字时留空。")


class FailureTransition(FailureReview, PracticeTransition):
    """核对当前失效条件时，也可提议下一环节已开放的训练题。"""


def dialogue_contract(check_failure_mode: bool, has_exercises: bool) -> type[StageDialogue]:
    if check_failure_mode:
        return FailureTransition if has_exercises else FailureReview
    return PracticeTransition if has_exercises else StageDialogue


class CodingHelp(BaseModel):
    """只返回待审核的方案，应用和执行均由候选人决定。"""

    explanation: str = Field(min_length=2, max_length=1200)
    proposed_code: str = Field(max_length=12000)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class ActionProposal(BaseModel):
    """下一行动提案；无证据或无候选时必须显式给 stop 并说明理由。"""

    action: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=5, max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=8)
    uncertainty: Uncertainty = "需要更多材料才能给出确定建议"


def duty_clauses(utterance: str) -> dict[str, str]:
    """仅为本轮原话编短号。模型选择位置，不能重写或拼接本人的分工。"""
    chunks = [s.strip() for s in re.split(r"[，。；！？\n,;!?]", utterance) if 2 <= len(s.strip()) <= 240]
    return {f"d{index}": clause for index, clause in enumerate(chunks[-16:], 1)}


def workflow_inputs(request: Request) -> dict[str, Any]:
    """请求序列化为图输入（扁平 state 键）；校验在图内 validate 节点执行。"""

    candidates = [item.model_dump() for item in request.candidates]
    if request.purpose == "live_turn" and request.allow_question_replay and any(
        item.action == "rephrase" and item.eligible for item in request.candidates
    ):
        # 重播是澄清的本地执行方式。只传许可，不把未播出的原题交给生成器。
        for item in candidates:
            if item["action"] == "rephrase" and item["eligible"]:
                item.update(action="repeat", detail="仅限本人明确要求原样重听。由系统恢复本题。")
        candidates.append({"action": "explain_term", "eligible": True, "detail": "澄清本人询问的项目范围、题意或术语，不猜测未播出的题设。"})
    return {
        "request_id": request.request_id,
        "purpose": request.purpose,
        "mode": request.mode,
        "live_medium": request.live_medium,
        "prior_refocus": request.prior_refocus,
        "allowed_exchanges": request.allowed_exchanges,
        **({"aside": request.aside} if request.aside and request.purpose == "live_turn" else {}),
        **({"manner": request.manner} if request.manner and request.purpose == "live_turn" else {}),
        "claim": request.claim,
        "answer": request.answer,
        **({"duty_options": json.dumps(duty_clauses(request.answer), ensure_ascii=False)}
           if request.interpret_exchange and request.purpose == "live_turn" else {}),
        "question": request.question,
        "evidence": [item.model_dump() for item in request.evidence],
        "history": request.history,
        "prior_verdict": request.prior_verdict or "",
        "prior_snapshot": request.prior_snapshot,
        "run_snapshot": request.run_snapshot,
        "run_comparison": request.run_comparison.model_dump() if request.run_comparison else {},
        "receipt_ids": [item.id for item in request.evidence if item.source_type == "workbench_run"],
        "candidates": candidates,
        "max_tool_calls": request.budget.max_tool_calls,
        **({"casefile": request.casefile.model_dump() if request.casefile else {}} if request.purpose == "live_turn" else {}),
    }


def on_bailian(base: str) -> bool:
    """接的是不是百炼北京地域，经网关转过去的也算。"""
    gateway = os.environ.get("DASHSCOPE_URL", "").strip().rstrip("/")
    return urlsplit(base).hostname == "dashscope.aliyuncs.com" or bool(gateway and base.startswith(gateway + "/"))


def takes_switches(base: str) -> bool:
    """能不能关掉思考、按格式约束输出。不认识的地址不加这些参数，免得请求被拒。
    /compatible-mode/是百炼自己的路径，国际站和转给它的网关也用，忘了填DASHSCOPE_URL时靠它认。认不出，模型会先想几千字再答，一句话要等上一分钟。"""
    at = urlsplit(base)
    return at.hostname == "api.siliconflow.cn" or "/compatible-mode/" in at.path + "/" or on_bailian(base)


def stronger_model(setting: str) -> str:
    """要回他的话、面完细看时用的型号。填了按填的；没填时只在百炼上换成实测更贴着原话的那个，别家没有这个型号，返回空串，沿用MODEL。"""
    return os.getenv(setting, "").strip() or ("qwen3.7-plus-2026-05-26" if on_bailian(os.getenv("BASE_URL", "")) else "")


def generation_model(request: Request) -> str:
    """只读取部署方的可选模型配置。普通回合、控制指令和未开通的场景继续用默认模型。"""
    if request.purpose in {"episode_review", "practice_compare", "session_notes", "session_feedback"}:
        configured = stronger_model("STUDIO_REVIEW_MODEL")
    elif request.purpose == "live_turn" and (request.aside or request.listen or any(
            c.action in {"pivot", *GUIDE_ACTIONS} and c.eligible for c in request.candidates)):
        configured = stronger_model("STUDIO_PROBE_MODEL")  # 要回他的话时，也用强一些的模型
    else:
        configured = ""
    return configured or os.getenv("MODEL", "test")


def response_envelope(request: Request, started_at: float) -> dict[str, Any]:
    """输出信封：版本与用量可观测字段；status 沿用历史枚举。"""

    return {
        "engine": ENGINE_NAME,
        "sdk_version": _sdk_version(),
        "model": generation_model(request),
        "status": "generated_unverified",
        "prompt_version": {"episode_review": "episode_review-v24", "practice_compare": "practice-compare-v8", "session_feedback": "session-feedback-v3"}.get(request.purpose, PROMPT_VERSION),
        "schema_version": {"episode_review": "episode_review-v12", "practice_compare": "practice-compare-v3", "session_feedback": "session-feedback-v3"}.get(request.purpose, SCHEMA_VERSION),
        "trace_id": request.trace_id,
        "request_id": request.request_id,
        "usage": {"elapsed_ms": int((time.monotonic() - started_at) * 1000)},
    }


def _sdk_version() -> str:
    """SDK 导入伴随大量日志注册，延迟到响应装配时执行并静默。"""

    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        from openjiuwen import __version__

        return __version__
