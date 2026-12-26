"""测“学会怎么面你”用的模拟候选人，由模型扮演，不是真人。只有evolve.py用它，别的测试用candidate.py。

六项偏好怎么露出来，全写在manners.json里，由一个没看过产品代码的AI写，跑之前定死。这里只负责照着演：
每轮先看面试官这句话属于哪几种情形（长短由程序数，其余请小模型看），再按手册里的概率掷骰子，挑中的几条交给扮演模型。
他不会把偏好念出来，也有一部分表现是含糊的、和偏好相反的。问法合不合胃口会影响他当场答得好不好（手册里的shift）。
“反问、要提示、要想一想”的脾气和candidate.py用同一套骰子。
"""
import hashlib
import json
import os
import re

from common import CANDIDATE_MODEL, HERE, chat, rng

BOOK_FILE = HERE / "manners.json"
BOOK = json.loads(BOOK_FILE.read_text("utf-8"))
BOOK_SHA = hashlib.sha256(BOOK_FILE.read_bytes()).hexdigest()
LOOK_MODEL = os.environ.get("SIM_LOOK_MODEL", "qwen3.8-flash")
MOST = 2  # 一轮最多演几条，另加一条“要是说不上来”
# 说出口的话里出现这些字样，说明模型把设定念出来了，重说。
LEAK = re.compile(r"人设|设定|水平是|水平为|偏好|掷骰|本轮规则|话题表|半会|作为候选人|作为AI|(?:我|本人)(?:这个?人)?(?:比较|更|最|其实|还是|就)*(?:喜欢|习惯|希望)(?:你|您|面试官|别人|被|先?自己|一次|短|直接|简单|难|深)")

LOOK = """你看一眼模拟面试里面试官刚说的一段话，只判断它是什么样的，不评价好坏。
depth：问到的事有多深。基础（概念、做过什么、怎么做的第一步），适中（具体做法和原因），深（要权衡取舍、极端情况、底层原理）。
jargon：问句里有没有没解释的专业术语或缩写，外行听不懂的那种。
scene：问之前有没有先摆出一个具体情形（什么时候、谁、碰到什么）。
warm：有没有寒暄、安抚、闲聊的话或者较长的铺垫。只有一两个字的应声不算。
help：这段话是不是在帮对方答刚才卡住的那题。无；缩小（把问题缩成一小步，没给信息）；线索（给了一点关键信息）；讲解（举例子或者把做法讲了一遍）。
只输出JSON：{"depth":"基础|适中|深","jargon":bool,"scene":bool,"warm":bool,"help":"无|缩小|线索|讲解"}"""
HELP = {"缩小": "got_narrow", "线索": "got_clue", "讲解": "got_example"}

SYSTEM = """你在扮演一个正在参加模拟面试的求职者。你不是助手，不替面试官着想，只做这个人会做的事。

【这个人】{name}，应聘{company}的{role}。学历：{education}。技能：{skills}。
【真实经历】{projects}
【只有本人知道的细节】{background}（经历以这里为准，没写到的不要编成做过。）
【各话题的真实水平】{topics}。表里没有的话题按“{default}”。
【说话习惯】{style}
【话题】想多聊{focus}，不想聊{avoid}。

【水平怎么表现】
会：答得具体、基本正确，给出做法和一到两条依据或例子。
半会：方向对但缺关键一环，说得含糊，有时说到一半停住，可能有一处不准。
不会：说不出实质内容。按习惯说不知道，或者含糊地猜一句没有依据的话。
本轮规则里写了“发挥好一档”，就按高一档的样子答（不会的能说出一点实在内容，半会的能把要点说全）；写了“发挥差一档”，就按低一档的样子答。level一栏仍填真实水平。

【面试官给了台阶时】
台阶指：把问题缩小成一小步、给一条线索、举例子、用你的项目讲明白。单纯换一个新问题、重复原题、说“先放一放”都不算。
有台阶时，半会的比刚才多说一点；不会的看本轮“好运”，是就能挤出一点实在的内容，否则还是说不上来。
面试官已经把答案讲明白过，你复述时也要用自己的话，只能说到他讲过的程度。

【怎么说话】
是现场开口说话，不是写作文：口语，有“嗯”“就是”“然后”这类词，偶尔停顿用“……”，有时说一半改口。多数时候一次60到150个字，最长不超过200字。
绝不提“会、半会、不会”、话题表、规则这些字眼，也不解释自己为什么这么说。
不要主动夸面试官，不要替面试官总结。
{always}

只输出JSON：{{"topic":"本题考的话题，尽量用话题表里的词","level":"会|半会|不会","act":"answer|ask_term|ask_check|ask_how|ask_hint|stuck|repeat","say":"你说出口的话"}}
act的含义：answer作答；ask_term问题目里某个词或所指情形是什么意思；ask_check先说一点然后问“我这样理解对吗”；ask_how问这种题想听哪方面或一般怎么答；ask_hint说不太会、开口要提示或思路；stuck说不上来（不要提示）；repeat没听清请他再说一遍。"""


def questions(said):
    return len(re.findall(r"[？?]", said))


class Candidate:
    def __init__(self, person, seed):
        self.p, self.seed, self.turn = person, seed, 0
        self.asked_company = 0
        self.last_ask = ""
        self.last_shown = set()
        self.same_question = {}  # question_id -> 上次判定的话题和水平
        prefs = person["prefs"]
        self.book = [i for i in BOOK["items"] if str(prefs[i["knob"]]) == str(i["value"])]
        projects = "；".join(f"{x['name']}（{x['stack']}）：{x['contribution']}结果：{x['result']}" for x in person["projects"])
        self.system = SYSTEM.format(
            name=person["name"], company=person["company"], role=person["role"], education=person["education"],
            skills=person["skills"], projects=projects, background=person["background"],
            topics="，".join(f"{k}={v}" for k, v in person["topics"].items()), default=person["default"],
            style=person["style"], avoid=prefs["avoid"], focus=prefs["focus"], always="\n".join(BOOK["always"]))

    def think_seconds(self, r):
        slow = r.random() < self.p["habits"]["think_slow"]
        return (r.uniform(15, 40) if slow else r.uniform(3, 9)), slow

    def company_line(self):
        """反问环节：按人设里写好的两个问题问，问完收尾。"""
        asks = self.p["habits"]["company_questions"]
        if self.asked_company < len(asks):
            self.asked_company += 1
            return asks[self.asked_company - 1], "ask_company"
        return "嗯，我没有别的问题了，谢谢老师。", "done"

    def look(self, said):
        """面试官这句话是哪几种情形。长短数得出来，别的请小模型看。"""
        found = chat([{"role": "system", "content": LOOK}, {"role": "user", "content": said}], model=LOOK_MODEL, temperature=0, seed=7, max_tokens=120)
        seen = {"any", "jargon_q" if found.get("jargon") else "plain_q", "scene_q" if found.get("scene") else "bare_q", "warm_q" if found.get("warm") else "blunt_q"}
        seen |= {{"基础": "easy_q", "深": "deep_q"}.get(found.get("depth"), "any"), HELP.get(found.get("help"), "any")}
        if len(said) >= BOOK["long_chars"] or questions(said) >= 2:
            seen.add("long_q")
        elif len(said) <= BOOK["short_chars"]:
            seen.add("short_q")
        if seen & set(HELP.values()):
            if self.last_ask != "ask_hint":
                seen.add("got_unasked_help")
        else:
            seen.add("no_help")
        return seen

    def acts_out(self, seen, slow, wants_hint):
        """这一轮演哪几条。每一条各掷一次骰子；同一项只演一条，刚演过的不连着演。"""
        r = rng(self.p["id"], self.seed, self.turn, "表现")
        rolls = [(r.random(), r.random(), item) for item in self.book]
        now, if_stuck = [], None
        for _, roll, item in sorted(rolls, key=lambda x: x[0]):
            when = item["when"]
            if roll >= item["odds"] or item["id"] in self.last_shown:
                continue
            if when == "stuck_no_help":
                if "no_help" in seen and not wants_hint and not if_stuck:
                    if_stuck = item
            elif (when in seen or when == "think" and slow) and len(now) < MOST and all(x["knob"] != item["knob"] for x in now):
                now.append(item)
        return now, if_stuck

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
            None: "这一轮不问对不对、不问怎么答",
        }[forced]]
        seen, now, if_stuck, shift = set(), [], None, 0
        if not forced:
            rules.append("说不上来时开口要提示：" + ("是（这题对你是不会或半会时act=ask_hint；半会的可以先说半句再要提示）" if dice["want_hint"] else "否（不会就stuck，半会就answer能说的部分）"))
            if stage != "intro":  # 自我介绍是准备好的，不演
                seen = self.look(interviewer_said)
                now, if_stuck = self.acts_out(seen, slow, dice["want_hint"])
                shift = max(-1, min(1, sum(i["shift"] for i in now)))
        rules.append("好运：" + ("是" if dice["lucky"] else "否"))
        if shift:
            rules.append("这一轮发挥" + ("好" if shift > 0 else "差") + "一档")
        rules += [f"这一轮这样表现：{i['do']}" for i in now]  # 示范句不给：给了会被整句照抄，连里面的事一起当成自己的经历
        if if_stuck:
            rules.append(f"要是这一轮你说不上来，就这样表现：{if_stuck['do']}")
        self.last_shown = {i["id"] for i in [*now, *([if_stuck] if if_stuck else [])]}
        dice.update(seen=sorted(seen - {"any", "no_help"}), shown=[i["id"] for i in now], if_stuck=if_stuck and if_stuck["id"], shift=shift, slow=slow)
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
            dice["resaid"] = attempt + 1
        if forced:
            out["act"] = forced
        act = out.get("act") if out.get("act") in {"answer", "ask_term", "ask_check", "ask_how", "ask_hint", "stuck", "repeat"} else "answer"
        level = out.get("level") if out.get("level") in {"会", "半会", "不会"} else self.p["default"]
        self.last_ask = act
        if question_id:
            self.same_question[question_id] = {"topic": out.get("topic", ""), "level": level}
        return {"say": say[:1500] or "嗯，这个我不太清楚。", "act": act, "topic": out.get("topic", ""), "level": level, "pause": pause, "dice": dice}
