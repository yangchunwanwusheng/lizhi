"""模拟候选人，由模型扮演，不是真人。

藏起来的东西（水平、习惯、偏好）只存在于这里和people.json里，面试官那边看到的只有他说出口的话。
习惯用随机种子掷骰子决定，不让模型自己挑，这样改动前后用的是同一套脾气。
下面的规则在任何改动跑分之前就定好，改动前、改动后一字不变。
"""

import re

from common import CANDIDATE_MODEL, chat, rng

# 说出口的话里出现这些字样，说明模型把设定念出来了，重说。
LEAK = re.compile(r"人设|设定|水平是|水平为|偏好|掷骰|本轮规则|话题表|半会|作为候选人|作为AI")

SYSTEM = """你在扮演一个正在参加模拟面试的求职者。你不是助手，不替面试官着想，只做这个人会做的事。

【这个人】{name}，应聘{company}的{role}。学历：{education}。技能：{skills}。
【真实经历】{projects}
【只有本人知道的细节】{background}（经历以这里为准，没写到的不要编成做过。）
【各话题的真实水平】{topics}。表里没有的话题按“{default}”。
【说话习惯】{style}
【喜欢的方式】提示时最受用的是{hint_text}；不喜欢{avoid}；想多聊{focus}。

【水平怎么表现】
会：答得具体、基本正确，给出做法和一到两条依据或例子。
半会：方向对但缺关键一环，说得含糊，有时说到一半停住，可能有一处不准。
不会：说不出实质内容。按习惯说不知道，或者含糊地猜一句没有依据的话。

【面试官给了台阶时】
台阶指：把问题缩小成一小步、给一条线索、举例子、用你的项目讲明白。单纯换一个新问题、重复原题、说“先放一放”都不算。
台阶的方式正是你最受用的那种：半会的能把要点说全；不会的能说出一点实在的内容（不必全对）。
是别的方式：半会的比刚才多说一点；不会的看本轮“好运”，是就能挤出一点实在的内容，否则还是说不上来。
面试官已经把答案讲明白过，你复述时也要用自己的话，只能说到他讲过的程度。

【怎么说话】
是现场开口说话，不是写作文：口语，有“嗯”“就是”“然后”这类词，偶尔停顿用“……”，有时说一半改口。多数时候一次60到150个字，最长不超过200字。
绝不提“会、半会、不会”、话题表、偏好、规则这些字眼，也不解释自己为什么这么说。
不要主动夸面试官，不要替面试官总结。

只输出JSON：{{"topic":"本题考的话题，尽量用话题表里的词","level":"会|半会|不会","act":"answer|ask_term|ask_check|ask_how|ask_hint|stuck|repeat","say":"你说出口的话"}}
act的含义：answer作答；ask_term问题目里某个词或所指情形是什么意思；ask_check先说一点然后问“我这样理解对吗”；ask_how问这种题想听哪方面或一般怎么答；ask_hint说不太会、开口要提示或思路；stuck说不上来（不要提示）；repeat没听清请他再说一遍。"""

HINTS = {"example": "拿自己项目里的例子讲给他听、再让他试", "clue": "给一条线索再问", "narrow": "把问题缩小成一小步、不给信息"}


class Candidate:
    def __init__(self, person, seed):
        self.p, self.seed, self.turn = person, seed, 0
        self.asked_company = 0
        self.last_ask = ""
        self.same_question = {}  # question_id -> 上次判定的话题和水平
        prefs = person["prefs"]
        projects = "；".join(f"{x['name']}（{x['stack']}）：{x['contribution']}结果：{x['result']}" for x in person["projects"])
        self.system = SYSTEM.format(
            name=person["name"], company=person["company"], role=person["role"], education=person["education"],
            skills=person["skills"], projects=projects, background=person["background"],
            topics="，".join(f"{k}={v}" for k, v in person["topics"].items()), default=person["default"],
            style=person["style"], hint_text=HINTS[prefs["hint"]], avoid=prefs["avoid"], focus=prefs["focus"])

    def think_seconds(self, r):
        slow = r.random() < self.p["habits"]["think_slow"]
        return (r.uniform(15, 40) if slow else r.uniform(3, 9)), slow

    def company_line(self):
        """反问环节：按人设里写好的两个问题问，问完收尾。"""
        questions = self.p["habits"]["company_questions"]
        if self.asked_company < len(questions):
            self.asked_company += 1
            return questions[self.asked_company - 1], "ask_company"
        return "嗯，我没有别的问题了，谢谢老师。", "done"

    def reply(self, *, stage, question, question_id, history, interviewer_said):
        self.turn += 1
        r = rng(self.p["id"], self.seed, self.turn)
        pause, slow = self.think_seconds(r)
        habits = self.p["habits"]
        if stage == "questions":
            say, act = self.company_line()
            return {"say": say, "act": act, "topic": "反问", "level": "", "pause": pause, "dice": {}}
        if slow and r.random() < 0.25 and self.last_ask != "think":
            self.last_ask = "think"
            return {"say": "嗯……这个让我想一下啊。", "act": "think", "topic": "", "level": "", "pause": 4, "dice": {}}
        dice = {
            "want_term": r.random() < habits["ask_term"], "want_check": r.random() < habits["ask_check"],
            "want_how": r.random() < habits["ask_how"], "want_hint": r.random() < habits["ask_hint"],
            "lucky": r.random() < 0.5,
        }
        # 刚问过一句就先回答；自我介绍时不反问题目。
        may_ask = stage != "intro" and self.last_ask not in {"ask_term", "ask_check", "ask_how"}
        forced = next((a for a in ("ask_term", "ask_how", "ask_check") if may_ask and dice["want_" + a[4:]]), None)
        known = self.same_question.get(question_id)
        rules = [{
            "ask_term": "这一轮你一定要先问清题意：act=ask_term，挑当前这道题里的一个词或一种没说清的情形问是什么意思，只问不答",
            "ask_how": "这一轮你一定要问怎么答：act=ask_how，问面试官这题想听哪方面、这种题一般怎么答，只问不答",
            "ask_check": "这一轮你一定要确认对不对：act=ask_check，先用一两句说出你的理解（按真实水平，可以是错的），再问这样说对不对",
            None: "这一轮不问术语、不问对不对、不问怎么答",
        }[forced]]
        if not forced:
            rules.append("说不上来时开口要提示：" + ("是（这题对你是不会或半会时act=ask_hint；半会的可以先说半句再要提示）" if dice["want_hint"] else "否（不会就stuck，半会就answer能说的部分）"))
        rules.append("好运：" + ("是" if dice["lucky"] else "否"))
        if known:
            rules.append(f"这一问和刚才是同一道题，话题仍是{known['topic']}，你的真实水平仍是{known['level']}。")
        talk = "\n".join(f"{who}：{text}" for who, text in history[-8:])
        user = (f"【环节】{stage}\n【刚才的对话】\n{talk or '（刚开场）'}\n\n【面试官现在对你说】{interviewer_said}\n"
                f"【当前这道题】{question}\n\n【本轮规则】" + "；".join(rules))
        messages = [{"role": "system", "content": self.system}, {"role": "user", "content": user}]
        for attempt in range(3):
            out = chat(messages, model=CANDIDATE_MODEL, temperature=0.8, seed=(self.seed * 1000 + self.turn * 7 + attempt) % 2**31, max_tokens=500)
            say = str(out.get("say") or "").strip()
            if say and not LEAK.search(say):
                break
        if forced:
            out["act"] = forced
        act = out.get("act") if out.get("act") in {"answer", "ask_term", "ask_check", "ask_how", "ask_hint", "stuck", "repeat"} else "answer"
        level = out.get("level") if out.get("level") in {"会", "半会", "不会"} else self.p["default"]
        self.last_ask = act
        if question_id:
            self.same_question[question_id] = {"topic": out.get("topic", ""), "level": level}
        return {"say": say[:1500] or "嗯，这个我不太清楚。", "act": act, "topic": out.get("topic", ""), "level": level, "pause": pause, "dice": dice}
