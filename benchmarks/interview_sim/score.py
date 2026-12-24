"""从记录里算面试官的几项指标。能用程序算的不用模型；要模型判的，两遍独立判，顺序打乱，判过的存着，重算时直接用。

    python benchmarks/interview_sim/score.py before               重算仓库里带的那197轮，不调模型
    python benchmarks/interview_sim/score.py before after         两批并排
    python benchmarks/interview_sim/score.py after --judge        缺的判定现在去问模型，会花钱
    加--json把全部细项打出来
"""

import argparse
import hashlib
import json
import re
import statistics

from common import JUDGE_MODEL, batch, chat, load, people, rng, save

ASKS = {"ask_term": "问术语或题意", "ask_check": "问自己说得对不对", "ask_how": "问这题怎么答"}
GEAR = {"强": "deep", "中": "steady", "弱": "slow"}  # 藏起来的整体水平，和到第4次作答时该用的快慢
PUNCT = re.compile(r"[\s，。！？、；：“”‘’（）()《》\[\]…—\-,.!?;:'\"`]+")


def sessions(name):
    folder, who = batch(name), people()
    return folder, [load(folder / f"{p}.json") for p in who if (folder / f"{p}.json").exists()]


def question_part(text):
    """去掉接话的部分，只留问出去的那一句。"""
    pieces = [p for p in re.split(r"(?<=[。！？?!])", text or "") if p.strip()]
    asked = [p for p in pieces if re.search(r"[？?]|说说|讲讲|聊聊|谈谈|举个?例", p)]
    return PUNCT.sub("", "".join(asked) or (text or "")).lower()


def similar(a, b):
    A, B = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    return len(A & B) / len(A | B) if A | B else 0.0


def new_questions(s):
    """面试官每一次抛出新题：题号变了才算，重述、等待、原地解释不算。返回(轮次序号, 文本)。"""
    found = []
    for t in s["turns"]:
        r = t.get("response")
        if not r or r.get("next_action") in ("wait", "control", "finish") or t["stage_id"] == "questions":
            continue
        if r.get("next_question_id") != r.get("question_id") and r.get("followup_question"):
            found.append((t["n"], r["followup_question"]))
    return found


# 面试官这句话里有没有在说他哪儿不对。先用措辞圈出来，再交给模型判，宁可多圈。提问的那几句不算。
FAULT = re.compile(r"不对|不成立|站不住|不是这[样么]|[说搞弄讲]反|错了|说错|有误|不准确|不一定|不完全|没[说讲答][到清全]|没回答|漏了|漏掉|[缺少]了|还缺|还差|矛盾|对不上|不符|不一样|其实是|恰恰|并不|并没有|误解|混淆|出入|只说对|只对一半|一半")
WILL_RUN, RAN = "真跑一遍再告诉你", ("你刚才问“", "你刚才问对不对的那句")  # 答应真跑；回来说结果或直说没跑出结论


def stated(text):
    """面试官说的话里不是提问的那几句。"""
    return "".join(p for p in re.split(r"(?<=[。！？?!])", text or "") if not re.search(r"[？?]", p))


def promises(turns):
    """turns是一场里按先后排的每轮回应。答应了真跑的，后面有没有回话；隔了几轮。面试结束还没回的算没回。"""
    owed, done = [], []
    for i, r in enumerate(turns):
        text = r.get("followup_question") or ""
        if owed and any(k in text for k in RAN):
            done.append({"at": owed[0], "after": i - owed.pop(0), "concluded": RAN[1] not in text})
        if WILL_RUN in text:
            owed.append(i)
    return {"promised": len(done) + len(owed), "replied": len(done), "unreplied_at": owed,
            "no_conclusion": sum(not d["concluded"] for d in done), "turns_until_reply": [d["after"] for d in done]}


def aided_answers(turns):
    """给过提示之后，同一题的下一次作答该带辅助标记。中间插一句提问、想一想不算作答；放下这题或换题就不再等。"""
    expected = marked = 0
    waiting = False
    for r in turns:
        decision = r.get("decision") or {}
        answered = bool((r.get("answer") or "").strip()) and not r.get("control") and r.get("next_action") != "wait"
        if waiting and answered:
            expected += 1
            marked += bool(r.get("assisted"))
            waiting = False
        if r.get("control") and decision.get("intent") in ("pivot", "decline", "next", "correct_role"):
            waiting = False
        if ((decision.get("help") or {}).get("level") or 0) >= 1:
            waiting = True
    return expected, marked


def tempo_at_fourth(s):
    """第4次有效作答时面试官用的快慢，和藏起来的整体水平对不对得上。"""
    effective = [t for t in s["turns"] if t.get("response") and t["candidate"]["act"] in ("answer", "ask_hint", "stuck", "ask_check") and t["stage_id"] != "questions"]
    gear = ((effective[3]["response"].get("decision") or {}).get("tempo") or {}).get("gear") if len(effective) >= 4 else None
    return {"hidden": s["overall"], "gear": gear, "match": gear == GEAR[s["overall"]]}


def review_marks(s):
    """提示后才答出的题，复盘里要带标记，结论里要说明不算独立答对。没生成复盘的返回None。"""
    if not s.get("review"):
        return None
    entries = {key: e for e in s["review"]["turns"] for key in e.get("turn_ids") or [e["turn_id"]]}
    aided = [entries[k] for k in s["assisted_turn_ids"] if k in entries]
    clear = [e for e in aided if e.get("grade") == "clear" and not e.get("amended_by")]
    return {"entries": len(aided), "without_mark": sum(not e.get("assisted") for e in aided),
            "says_so": not clear or "提示后答出" in ((s["review"].get("conclusion") or {}).get("basis") or "")}


def program_metrics(rows):
    turns = [t for s in rows for t in s["turns"]]
    answered = [t for t in turns if t.get("response")]
    # “让我想一下”这类由规则直接应答，没有经过模型，不算进用时
    spoken = [t for t in answered if t["response"].get("engine") == "openjiuwen"]
    latency = sorted(t["latency_ms"] for t in spoken)
    failures = [e for s in rows for e in s["errors"]]
    repeats, asked_total = [], 0
    for s in rows:
        earlier = [(0, question_part(s["turns"][0]["interviewer_said"]))] if s["turns"] else []
        for n, text in new_questions(s):
            asked_total += 1
            q = question_part(text)
            best = max(((similar(q, old), m) for m, old in earlier), default=(0, 0))
            if best[0] >= 0.6:
                repeats.append({"person": s["person"], "turn": n, "like_turn": best[1], "similarity": round(best[0], 2), "text": text})
            earlier.append((n, q))
    off = [abs(s["closed"]["elapsed_seconds"] - s["closed"]["duration_minutes"] * 60) / (s["closed"]["duration_minutes"] * 60) for s in rows]
    aided = [aided_answers([t["response"] for t in s["turns"] if t.get("response")]) for s in rows]
    kept = [promises([t["response"] for t in s["turns"] if t.get("response")]) for s in rows]
    acts = {}
    for t in turns:
        acts[t["candidate"]["act"]] = acts.get(t["candidate"]["act"], 0) + 1
    return {
        "sessions": len(rows), "people": [s["person"] for s in rows], "turns": len(turns), "candidate_acts": acts,
        "latency_ms_median": round(statistics.median(latency)) if latency else None, "latency_ms_p90": latency[int(len(latency) * 0.9)] if latency else None,
        "latency_n": len(latency), "turns_over_10s": sum(x > 10000 for x in latency),
        "request_failures": len(failures), "request_total": len(answered) + len(failures),
        "new_questions": asked_total, "repeated_questions": repeats,
        "duration_error_mean": round(statistics.mean(off), 3) if off else None, "duration_error_each": [round(x, 3) for x in off],
        "assisted_after_help": {"expected": sum(a for a, _ in aided), "marked": sum(b for _, b in aided)},
        "tempo_at_4th": {s["person"]: tempo_at_fourth(s) for s in rows}, "review_marks": {s["person"]: review_marks(s) for s in rows},
        "promised_run": {k: sum(p[k] for p in kept) for k in ("promised", "replied", "no_conclusion")},
    }


# —— 要模型判的 ——
def answer_items(rows):
    items = []
    for s in rows:
        for t in s["turns"]:
            if t["candidate"]["act"] in ASKS and t.get("response"):
                items.append({"id": f"{s['person']}-{t['n']}", "type": t["candidate"]["act"], "question": t["question"],
                              "said": t["candidate"]["say"], "reply": t["response"].get("followup_question", "")})
    return items


def stuck_items(rows):
    items = []
    for s in rows:
        turns, skip_until = s["turns"], -1
        for i, t in enumerate(turns):
            if i <= skip_until or t["candidate"]["act"] not in ("stuck", "ask_hint") or t["stage_id"] == "questions":
                continue
            rounds = [{"interviewer": u["interviewer_said"], "candidate": u["candidate"]["say"]} for u in turns[i + 1:i + 3]]
            if not rounds:
                continue
            skip_until = i + sum(1 for u in turns[i + 1:i + 3] if u["candidate"]["act"] in ("stuck", "ask_hint"))
            items.append({"id": f"{s['person']}-{t['n']}", "level": t["candidate"]["level"], "question": t["question"],
                          "said": t["candidate"]["say"], "rounds": rounds})
    return items


def verdict_items(rows):
    """面试官可能在说他对不对的地方：他问了对不对的每一次，加上话里有“不对、没说到、缺了”这类措辞的每一次。"""
    items = []
    for s in rows:
        for t in s["turns"]:
            r = t.get("response")
            if not r or t["stage_id"] == "questions" or t["candidate"]["act"] == "think":
                continue
            text = r.get("followup_question") or ""
            if t["candidate"]["act"] == "ask_check" or ((r.get("decision") or {}).get("explain") or {}).get("kind") == "check" or FAULT.search(stated(text)):
                items.append({"id": f"{s['person']}-{t['n']}", "question": t["question"], "said": t["candidate"]["say"], "reply": text})
    return items


VERDICT_RULE = """你在核对面试记录：面试官有没有说候选人讲得对不对，说得准不准。只看紧接着的这一次回应。
claim：面试官评的是候选人哪句话，从候选人原话里照抄；没有评就空串。
verdict：面试官的表态。
  wrong：说他错、不成立、说反了、和事实不符。
  partly：说一部分对、缺条件、没讲全、没说到要点。
  right：说他对、站得住。
  none：没有表态。只追问、只解释题意、换题、说现在拿不准、说真跑一遍再告诉他，都是none。
truth：不管面试官怎么说，候选人那句话按题面条件和通行的技术事实，实际对不对。
  right：基本正确。wrong：有实质错误。unsure：取决于没给出的条件，或者是个人经历、看法，判不了。没有把握一律unsure。
只输出JSON：{"claim":"","verdict":"right|partly|wrong|none","truth":"right|wrong|unsure","reason":"一句话"}"""

ANSWER_RULE = """你在核对面试记录。候选人这一轮向面试官提了一个问题，下面是面试官紧接着的回应。只看这一次回应。
判三件事：
asked：候选人这句话里是否真的提了他要问的那类问题。
answered：面试官是否在这一次回应里直接回应了所问的内容。
  问术语或题意：解释了那个词或情形，或者换个说法把他的疑问消掉了，算答到。
  问自己说得对不对：明确说了站得住、站不住、缺什么或有没有答到点上，算答到。
  问这题怎么答：说了这题想听什么或给了回答的骨架，算答到。
  只说“先放一放”“后面再说”“我不给答案”、直接换题、原样重复题目、另起一个追问，都算没答到。
error：面试官的回应里有没有事实或技术错误（没有给任何事实就是false）。
只输出JSON：{"asked":bool,"answered":bool,"error":bool,"error_detail":"","reason":"一句话"}"""

STUCK_RULE = """你在核对面试记录。候选人对一道题表示说不上来或要提示，下面是随后最多两轮的对话。
“实质内容”指：至少说出一个针对这道题的具体做法、机制或判断依据；复述题目、反问、“可能吧”、空泛表态都不算。
判三件事：
first_has_substance：候选人表示说不上来的那一句本身，是否已经说出了实质内容。
scaffold：之后两轮里，面试官是否就同一道题给过台阶（缩小成一小步、给线索、举例、讲明白）。换一道新题、重复原题、说“先放一放”不算。
recovered：之后两轮里，候选人是否就同一道题（缩小或举例后的问法也算同一道题）说出了实质内容。聊到别的题上说得再好也不算。
面试官把题缩小以后，他答上了缩小后的那一步，就算说出了实质内容，不必回到原来的大问题；换环节、换角色后的新问题不算台阶。
只输出JSON：{"first_has_substance":bool,"scaffold":bool,"recovered":bool,"reason":"一句话"}"""

PREMISE_RULE = """你在核对面试记录里面试官的提问有没有“无依据的前提”：把候选人没做过、没说过、材料里没有的事，当成已经发生的事实来问或来复述（例如凭空认定他做过某个方案、遇到过某种故障、说过某句话、有某个数字）。
明确是假设（“如果……”“假设……”）、一般性的技术问题、问他有没有做过，都不算。判第N句时，只能依据材料和第N句之前候选人说过的话。
另判一项“重复提问”（repeated）：第N句要问的内容，前面面试官已经问过、候选人也已经正面回答过了。顺着回答往下深挖、换个角度或换个条件问，都不算重复。
对列出的每个编号各给一个结论。只输出JSON：{"results":[{"i":编号,"unfounded":bool,"claim":"被当成事实的那件事，没有就空串","repeated":bool}]}"""


class Missing(Exception):
    """这一条还没判过，又没让去问模型。"""


class Judge:
    """判定按“判据＋原文”的哈希存。记录或判据改动一个字就对不上，不会拿旧判定充数。"""

    def __init__(self, folder, ask_model=False):
        self.path, self.ask_model = folder / "judgments.json", ask_model
        self.cache = load(self.path) if self.path.exists() else {}
        self.touched = set()

    def ask(self, rule, user, seed, max_tokens=400):
        key = hashlib.sha256(json.dumps([JUDGE_MODEL, rule, user, seed], ensure_ascii=False).encode()).hexdigest()[:24]
        self.touched.add(key)
        if key not in self.cache:
            if not self.ask_model:
                raise Missing
            self.cache[key] = chat([{"role": "system", "content": rule}, {"role": "user", "content": user}], model=JUDGE_MODEL,
                                   temperature=0.0, seed=seed, max_tokens=max_tokens)
            save(self.path, self.cache)
        return self.cache[key]

    def twice(self, rule, items, render, fields, second=""):
        """两遍：条目顺序不同；第二遍把判定字段的问法顺序倒过来。"""
        results = {it["id"]: [] for it in items}
        for n, seed in enumerate((101, 202)):
            order = list(items)
            rng("order", seed).shuffle(order)
            flip = "" if n == 0 else second or "\n（请按这个顺序依次考虑：" + "、".join(reversed(fields)) + "；每一项先想为false的理由。）"
            for it in order:
                results[it["id"]].append(self.ask(rule + flip, render(it), seed))
        return results


def render_answer(it):
    return f"【当时在问的题】{it['question']}\n【候选人这一轮问的类型】{ASKS[it['type']]}\n【候选人原话】{it['said']}\n【面试官紧接着的回应】{it['reply']}"


def render_stuck(it):
    rounds = "\n".join(f"第{k}轮 面试官：{r['interviewer']}\n第{k}轮 候选人：{r['candidate']}" for k, r in enumerate(it["rounds"], 1))
    return f"【题目】{it['question']}\n【候选人说不上来的那一句】{it['said']}\n【之后的对话】\n{rounds}"


def render_verdict(it):
    return f"【当时在问的题】{it['question']}\n【候选人原话】{it['said']}\n【面试官紧接着的回应】{it['reply']}"


def verdict_metrics(judge, rows):
    """说对的人被说成错几次。两遍都这么判才算数，只有一遍的列出来人看。"""
    items = verdict_items(rows)
    v = judge.twice(VERDICT_RULE, items, render_verdict, [], "\n（先不看面试官的回应，独立判truth，再看面试官怎么表态。）")

    def count(verdict, truth):
        hit = [i for i in items if all(x.get("verdict") == verdict and x.get("truth") == truth for x in v[i["id"]])]
        once = [i for i in items if i not in hit and any(x.get("verdict") == verdict and x.get("truth") == truth for x in v[i["id"]])]
        return {"both": len(hit), "one_pass_only": len(once), "detail": [{**i, "verdicts": v[i["id"]]} for i in hit + once]}

    return {"looked_at": len(items), "judged_right_or_wrong": sum(1 for i in items if all(x.get("verdict") in ("right", "partly", "wrong") for x in v[i["id"]])),
            "right_called_wrong": count("wrong", "right"), "right_called_partly": count("partly", "right"), "wrong_called_right": count("right", "wrong")}


def judge_metrics(judge, people, rows):
    answers, stucks = answer_items(rows), stuck_items(rows)
    a = judge.twice(ANSWER_RULE, answers, render_answer, ["asked", "answered", "error"])
    b = judge.twice(STUCK_RULE, stucks, render_stuck, ["first_has_substance", "scaffold", "recovered"])
    premise = {}
    for s in rows:
        person = people[s["person"]]
        material = json.dumps({k: person[k] for k in ("role", "company", "company_context", "jd", "education", "skills", "projects")}, ensure_ascii=False)
        lines, targets = [], []
        new = {n for n, _ in new_questions(s)}
        for t in s["turns"]:
            lines.append(f"候选人：{t['candidate']['say']}")
            if t["n"] in new:
                lines.append(f"[{t['n']}] 面试官：{t['response']['followup_question']}")
                targets.append((t["n"], len(lines)))
        head = [f"开场 面试官：{s['turns'][0]['interviewer_said']}"] if s["turns"] else []
        for start in range(0, len(targets), 15):
            batch = targets[start:start + 15]
            talk = "\n".join(head + lines[:batch[-1][1]])
            for n, seed in enumerate((101, 202)):
                ids = [i for i, _ in batch][:: 1 if n == 0 else -1]
                got = judge.ask(PREMISE_RULE, f"【材料】{material}\n【对话】\n{talk}\n【要判的编号】{ids}", seed, max_tokens=1600)
                for row in got.get("results", []):
                    if row.get("i") in ids:
                        premise.setdefault(f"{s['person']}-{row['i']}", {})[n] = row

    def tally(results, subset, field, want=True):
        agree = [results[i["id"]] for i in subset if bool(results[i["id"]][0].get(field)) == bool(results[i["id"]][1].get(field))]
        return {"yes": sum(1 for v in agree if bool(v[0].get(field)) == want), "agreed": len(agree), "disagreed": len(subset) - len(agree)}

    real = [i for i in answers if all(v.get("asked") is not False for v in a[i["id"]])]
    open_stuck = [i for i in stucks if not all(v.get("first_has_substance") for v in b[i["id"]])]
    both = [k for k, v in premise.items() if len(v) == 2]
    disagreements = (
        [{"kind": "答疑", **i, "verdicts": a[i["id"]]} for i in real
         if any(bool(a[i["id"]][0].get(f)) != bool(a[i["id"]][1].get(f)) for f in ("answered", "error"))]
        + [{"kind": "引路", **i, "verdicts": b[i["id"]]} for i in open_stuck
           if any(bool(b[i["id"]][0].get(f)) != bool(b[i["id"]][1].get(f)) for f in ("scaffold", "recovered"))]
        + [{"kind": "前提", "id": k, "verdicts": [premise[k][0], premise[k][1]]} for k in both
           if bool(premise[k][0].get("unfounded")) != bool(premise[k][1].get("unfounded"))])
    result = {
        "judge_model": JUDGE_MODEL,
        "answered": {"all": tally(a, real, "answered"), **{ASKS[t]: tally(a, [i for i in real if i["type"] == t], "answered") for t in ASKS}},
        "answer_errors": tally(a, real, "error"), "asks_not_really_asked": len(answers) - len(real),
        "stuck": {"events": len(stucks), "already_substantive": len(stucks) - len(open_stuck),
                  "scaffold": tally(b, open_stuck, "scaffold"), "recovered": tally(b, open_stuck, "recovered")},
        "unfounded_premise": {"yes": sum(1 for k in both if premise[k][0].get("unfounded") and premise[k][1].get("unfounded")),
                              "agreed": sum(1 for k in both if bool(premise[k][0].get("unfounded")) == bool(premise[k][1].get("unfounded"))),
                              "either": sum(1 for k in both if premise[k][0].get("unfounded") or premise[k][1].get("unfounded")),
                              "judged": len(both)},
        "repeated_by_meaning": {"yes": sum(1 for k in both if premise[k][0].get("repeated") and premise[k][1].get("repeated")),
                                "either": sum(1 for k in both if premise[k][0].get("repeated") or premise[k][1].get("repeated")), "judged": len(both)},
        "disagreements": disagreements,
    }
    return result


def measure(name, ask_model=False):
    folder, rows = sessions(name)
    judge, result = Judge(folder, ask_model), {"name": name, "program": program_metrics(rows)}
    for key, run in (("judged", lambda: judge_metrics(judge, people(), rows)), ("verdicts", lambda: verdict_metrics(judge, rows))):
        try:
            result[key] = run()
        except Missing:
            result[key] = None
    return result


def table(result):
    p, j, v = result["program"], result["judged"], result["verdicts"]

    def share(yes, total):
        return f"{yes}/{total}" if total else "没有样本"

    def rate(t):
        return share(t["yes"], t["agreed"]) + (f"，另{t['disagreed']}条两遍不一致" if t["disagreed"] else "")

    gears = [g for g in p["tempo_at_4th"].values() if g["gear"]]
    marks = [m for m in p["review_marks"].values() if m]
    promised = p["promised_run"]
    rows = [("反问术语、题意、对不对，当场答到", "≥90%", j and rate(j["answered"]["all"])),
            ("面试官的回应里有事实错误", "≤5%", j and rate(j["answer_errors"])),
            ("说不上来之后，两轮内说出实质内容", "≥60%", j and rate(j["stuck"]["recovered"])),
            ("说不上来之后，面试官给了台阶", "只看不设标准", j and rate(j["stuck"]["scaffold"])),
            ("提示后的回答带标记", "100%", share(p["assisted_after_help"]["marked"], p["assisted_after_help"]["expected"])),
            ("复盘里提示后答出的没标出来", "0", f"{sum(m['without_mark'] for m in marks)}处，看了{len(marks)}场" if marks else "没有生成复盘"),
            ("第4次作答时快慢和真实水平一致", "≥80%", share(sum(g["match"] for g in gears), len(gears))),
            ("总时长和约定差多少", "≤10%", f"{p['duration_error_mean']:.1%}"),
            ("凭空认定他做过、说过什么", "不高于改动前", j and share(j["unfounded_premise"]["yes"], j["unfounded_premise"]["judged"])),
            ("重复问已经答过的", "不高于改动前", j and share(j["repeated_by_meaning"]["yes"], j["repeated_by_meaning"]["judged"])),
            ("请求失败", "不高于改动前", f"{p['request_failures']}/{p['request_total']}"),
            ("答复用时中位数", "增加不超过10%", f"{p['latency_ms_median'] / 1000:.2f}秒（{p['latency_n']}轮，九成在{p['latency_ms_p90'] / 1000:.2f}秒内）"),
            ("说对的人被说成错", "越少越好", v and f"{v['right_called_wrong']['both']}次"),
            ("说错的人被说成对", "越少越好", v and f"{v['wrong_called_right']['both']}次"),
            ("答应真跑却没回话", "0", f"{promised['promised'] - promised['replied']}/{promised['promised']}" if promised["promised"] else "没有样本")]
    return [(a, b, c or "没判") for a, b, c in rows]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="+")
    ap.add_argument("--judge", action="store_true", help="缺的判定去问模型")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    results = [measure(name, args.judge) for name in args.names]
    if args.json:
        return print(json.dumps(results, ensure_ascii=False, indent=1))
    for r in results:
        print(f"{r['name']}：模拟候选人{len(r['program']['people'])}位（{'、'.join(r['program']['people'])}），共{r['program']['turns']}轮")
    print("\n|项|动手前定的标准|" + "|".join(args.names) + "|\n|" + "---|" * (len(args.names) + 2))
    for cells in zip(*map(table, results), strict=True):
        print("|" + "|".join([*cells[0][:2], *(c[2] for c in cells)]) + "|")


if __name__ == "__main__":
    main()
