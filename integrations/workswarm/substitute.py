"""离线替身：假装成模型和候选人，按写好的台词回答。只用来看流程，不代表真实模型的水平。"""

ANSWERS = ["超时以后会再试，一直超时的话一共调4次。", "只在超时的时候重试，参数错误只调一次。", "上线前用40笔测试单验证过。"]
QUESTIONS = ["支付失败自动重试，这段你是怎么做的？", "哪些情况会重试，哪些不会？", "上线前你怎么确认它没问题？"]
LONG = {"function": "call_pay", "kind": "code"}
CLAIMS = {
    "一共调4次": {**LONG, "when": "tries == 3 and raised == 'TimeoutError'", "expect": "count(\"client.post\") == 4",
              "examples": [{"raises": {"client.post": "TimeoutError"}}]},
    "参数错误只调一次": {**LONG, "when": "tries == 3 and raised == 'ValueError'", "expect": "count(\"client.post\") == 1",
                 "examples": [{"raises": {"client.post": "ValueError"}}]},
    "上线前用40笔测试单验证过": {"kind": "text", "source": "上线前用40笔测试单验证过", "agrees": True},
}


def reply(role, prompt):
    """role是编排脚本里的标签，prompt是这个角色收到的全文。"""
    if role == "interviewer":
        asked = sum(prompt.count(q) for q in QUESTIONS)
        return {"kind": "question", "say": QUESTIONS[asked]} if asked < len(QUESTIONS) else {"kind": "finish", "say": ""}
    if role == "candidate":
        return next((a for q, a in zip(QUESTIONS, ANSWERS) if q in prompt), "没有听懂，能换个说法吗？")
    if role == "practice":
        return "一共最多调3次，第一次也算在里面。"
    if role == "checker":
        turn = prompt[prompt.index('"turn"'):prompt.index('"runs"')]
        return {"claims": [{"said": said, **row} for said, row in CLAIMS.items() if said in turn]}
    if role == "reviewer":
        quotes = ["超时以后会再试", "只在超时的时候重试", "用40笔测试单验证过"]
        return {
            "items": [{"n": n, "score": s, "quote": q, "reason": r} for n, (s, q, r) in enumerate(
                zip((2, 4, 3), quotes, ("说到了重试，但次数和代码对不上", "说清了哪些不重试", "有验证，没有说看了什么")), 1)],
            "point": "把“一共调几次”说准，第一次也要算进去。", "practice": "一直超时的话，一共会调几次？从循环走几圈想起。",
            "retest": "要是把重试改成每次多等一会儿，哪一行要动？",
        }
    raise KeyError(role)


def answer(role, prompt):
    """编排脚本要的样子：用户的话放在said里。"""
    said = reply(role, prompt)
    return {"said": said} if isinstance(said, str) else said
