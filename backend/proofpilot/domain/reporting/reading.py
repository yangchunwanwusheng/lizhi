"""整场精读由有效答、已核原话和独立教学例子组成。不得将示范写成用户经历。"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from proofpilot.domain import interview_catalog, interview_policy
from proofpilot.domain.candidate_materials import disclaimer, personal_scope
from proofpilot.domain.interview_timeline import answer_positions
from proofpilot.domain.reporting import questions
from proofpilot.domain.reporting.session_evidence import claim_drafts, evidence_paths


@dataclass(frozen=True)
class Lesson:
    """把可操作的短答与不同约束下的示范放在同一处。"""

    title: str
    reason: str
    short: str
    detail: str
    variant: str
    solution: str


LESSONS = {
    "scope": Lesson(
        "先划清分工，再说你亲自核对了什么",
        "听者需要分清哪些结果是你亲眼核对的，哪些仍要依赖队友或接口约定。",
        "我会先交代自己负责的步骤，再举一次输入和我能观察到的结果。其他环节由谁负责，我会单独说明。",
        "比如只负责页面时，可以说清提示来自哪个状态、怎样核对这次请求的结果。若负责调度，可以说明任务如何领取、失败怎样记录。没有亲自验证的保证，留给相关同事确认。",
        "如果面试官接着追问一个你没有实现的模块呢？",
        "先说明分工，再说清你与它交换的输入和输出、自己验证过的边界，以及哪条约定还需要核实。",
    ),
    "page": Lesson(
        "页面超时，订单可能已经创建",
        "服务端可能已保存订单，只是响应丢了。此时再点一次，用户可能收到两笔订单。",
        "我会先提示结果待确认，保留请求编号查状态，确认前不引导用户重复提交。",
        "页面能确认的只是没有收到响应。我会保留原编号，暂时禁用重复提交，用原编号查询。查不到也可能是数据还没同步。只有确认服务端支持同编号去重，才考虑用原编号重试。",
        "付款后页面卡住，连状态查询也超时了，怎么办？",
        "先显示“支付结果确认中”，保留原支付单号，稍后再查。仍不确定时给出订单查询或人工核对入口，避免发起第二笔付款。",
    ),
    "server": Lesson(
        "重试前，先核对第一次写入的结果",
        "调用方可能在事务提交后才超时。两个并发请求也可能同时通过一次查询。",
        "我会让同一业务请求复用一个编号，用持久化约束防止重复写入，再按编号返回原结果。",
        "先界定编号的作用域和请求内容。相同编号、相同内容才复用结果，内容不同就拒绝。处理中断时从持久化记录恢复，查不到可信结果就保留待确认状态。",
        "已经保存订单，发消息前进程却退出了，重启后怎么找回来？",
        "可以把订单和待发送事件放进同一事务。重启后按事件记录补发，消费端用事件编号去重。这需要承担额外存储和清理成本。",
    ),
    "artifact": Lesson(
        "把“显示成功”与“交付物可用”分开核对",
        "截图可能来自上次运行，也可能只表示任务已受理。它不能单独证明本次产物内容正确。",
        "我会按本次任务编号找到产物，打开它核对日期、字段和一条已知结果。",
        "先定义交付标准，再从独立位置按任务编号取回文件。检查是否可打开、数据区间和关键列是否正确，抽一条已知结果比对。只有提示或截图时，先标记待核实。",
        "邮件服务显示发送成功，能说收件人已经收到吗？",
        "先查状态代表已提交、已接收还是已送达。只有受理编号时只能确认服务收到了请求，送达仍要查投递回执。",
    ),
    "retrieval": Lesson(
        "先找出证据在哪一步丢失",
        "搜到同名函数也可能是另一个版本。单看最终答案，分不清召回、排序和引用出了什么问题。",
        "我会锁定项目和版本，标出应命中的原文，分别检查候选集、前五条和最终引文。",
        "把失败问题和一条相近正例放在一起。候选里没有原文，就查切分和召回；候选中有、排序后没有，就查排序。原文已入选却引用错了，再检查生成时的证据编号。",
        "新旧版本都有同名接口，旧版排名更高，怎么处理？",
        "先按授权和目标版本过滤，再在该范围排序。找不到新版依据就明确未核实，不用旧版补齐。",
    ),
    "decision": Lesson(
        "把自己的选择和判断依据放在一起",
        "团队最终采用的方案，未必就是你本人作出的决定。面试官还需要知道你能独立核实哪一步。",
        "我会先说清我负责的步骤，再用一次具体的输入、动作和可观察结果解释取舍。",
        "可以从一次选择切入。比如比较两个实现时，我会固定相同的输入，记录输出是否一致，再比较延迟。若没有留存实测记录，就说明验证方法，不替团队补写结果。",
        "如果被追问具体提升了多少，但没留下数字呢？",
        "说清比较对象、测量方法和数据在哪里。手头没有记录就保留未知，区分当时观察到的现象和计划再做的验证。",
    ),
    "test": Lesson(
        "用一个能区分两种实现的输入说明判断",
        "普通样例可能让两种实现都通过。选择会改变结果的边界，才知道检查能排除哪一种错误。",
        "我会先写下预期，再用边界输入运行同一版本，逐项比较预期和实际输出。",
        "先把题目的条件翻译成可以检查的规则。同时保留一个正常样例和一个只改动一项条件的反例。若执行失败或版本不一致，先解决环境问题，暂时不评价实现。",
        "两个实现都能处理非空列表，怎么验证空输入？",
        "先根据接口约定确定空输入应返回什么，再运行空列表和单元素列表。实际返回和约定不同才指出具体分支。",
    ),
    "recovery": Lesson(
        "让恢复动作有一条能找回的记录",
        "进程退出会丢失内存状态。想知道哪些任务需要继续，就要找到上一次确认完成的位置。",
        "我会给任务保留稳定编号，写下最后确认的步骤，再从未完成的步骤继续。",
        "重启后先查持久化状态和外部回执。已完成的不重做，仍在执行的先核对租约，结果未知的单独对账。重放时用同一业务编号约束重复副作用。",
        "转人工之前进程退出，下一班怎么发现漏单？",
        "先持久化待核对事项和下一次检查时间，再通知值班人。定期扫描逾期记录，领取时校验状态，确认完成后才能关闭。",
    ),
}


# 本人说明不是自己做的：只给划清边界的说法，任何让人认领的第一人称示范都不出现。
BOUNDARY = {
    "title": "这部分不是你做的，如实划清就够了",
    "reason": "把别人的工作说成自己的，追问两层就会露出来。",
    "short": "这部分不是我做的，我不替它下结论。",
    "detail": "这部分不是我做的。只有亲眼看过的输入、输出或约定才说，其余如实说不清楚。",
    "variant": "面试官继续追问它的内部实现呢？",
    "solution": "直接说明没有看过实现，再请对方换到你负责的部分。",
}
NO_EXAMPLE = {
    "title": "这一问暂不给示范",
    "reason": "现有示范和这道题、你的回答对不上，套用反而误导。",
    "short": "", "detail": "", "variant": "", "solution": "",
    "next_step": "先直接回答题目问到的对象，再补一个你亲自看到的例子；然后在本题重答，或回看原问答。",
}
# 固定示范只在题目和回答都落在同一主题时使用。
_RELEVANT = {
    "page": r"超时|回滚|重复下单|没收到响应|重复提交|请求号|幂等|再点|再发",
    "server": r"超时|回滚|重复下单|没收到响应|重复提交|请求号|幂等|再试|重试",
    "artifact": r"截图|报表|产物|文件内容|任务完成|交付",
    "retrieval": r"(?i)召回|检索|排序|向量|引用|RAG|切分|chunk",
    "recovery": r"超时|恢复|重启|中断|崩溃|队列|对账|重放|调度|重试",
    "test": r"用例|测试|函数|参数|断言|边界|输入",
    "decision": r"为什么|取舍|选|权衡|方案|决定|比较|考虑|因为",
}


def _lesson(topic, question, answer):
    if topic == "scope":
        # 分工示范只要本人谈到了分工就相关，不要求题目先提。
        return asdict(LESSONS[topic])
    pattern = _RELEVANT[topic]
    if re.search(pattern, question) and re.search(pattern, answer):
        return asdict(LESSONS[topic])
    return dict(NO_EXAMPLE)


def reading_for(session, turns, feedback=None, notes=None):
    """一场最多选三处。后文补正只在同项目且能定位原话时成立。"""
    sid = session["session_id"]
    plan = session.get("plan") or {}
    events = [t for t in turns if t.get("session_id") == sid]
    positions = answer_positions(events)
    answers = [t for t in events if t["turn_id"] in positions]
    catalog = interview_catalog.catalog_for(plan, events, sid)
    scopes = {p.project_id: p for p in catalog.projects}
    points = {p["turn_id"]: p for p in (feedback or {}).get("points", [])}
    teaching = {p["turn_id"]: p["teaching"] for group in ("turns", "points")
                for p in (feedback or {}).get(group, []) if p.get("teaching") and not p.get("amended_by")}
    hint = (notes or {}).get("insight") or {}
    options = []
    for index, row in enumerate(answers):
        key = row["turn_id"]
        project_id = (row.get("decision") or {}).get("project_id")
        project = scopes.get(project_id)
        duty = project.contribution if project and project.ownership == "confirmed" else ""
        disowned = disclaimer(row["answer"])
        outside = bool(project and project.ownership in {"teammate", "excluded"}) or disowned == "all"
        if disowned:
            duty = ""
        topic = "scope" if outside or disowned else _topic(row, duty)
        point = None if outside else points.get(key)
        amended = _amendment(row, answers[index+1:], topic, hint, notes)
        if amended:
            point = None
        rank = (10 if amended else 0) + (5 if point and point["kind"] == "gap" else 0)
        rank += 3 if topic != "decision" else 0
        if key == (notes or {}).get("priority_turn"):
            rank += 4
        lesson = dict(BOUNDARY) if outside else _lesson(topic, row.get("question", ""), row["answer"])
        if key in teaching and not amended and not outside and not disowned:
            sample = teaching[key]
            lesson.pop("next_step", None)
            lesson.update(title=sample["title"], short=sample["short"], detail=sample["full"],
                          variant=sample["variant"], solution=sample["solution"])
            rank += 6
            # 旧场次的示范可能挂在要点上。要点已单独展示，补充说明只取同题讲评。
            reason = next((entry.get("note") or "" for entry in feedback.get("turns", [])
                           if entry["turn_id"] == key), "").strip()
            lesson["reason"] = "" if point and reason == point["note"].strip() else reason
        is_example = catalog.scan_origin == "example"
        card = {
            **lesson, "turn_id": key, "position": positions[key], "stage": row.get("stage_title") or "面试",
            "question": questions.of(row)["question"], "quote": row["answer"], "topic": topic,
            "project": project.name if project else "", "duty": duty if not is_example else "",
            "example": is_example, "corrected": bool(project and project.corrected),
            "amendment": amended, "note": point["note"] if point else "",
            "tip": point.get("practice", "") if point else "",
            "basis": "这项分工已撤回。" if outside and not disowned else "按你本人的说明，这部分不记为你的工作。" if outside else "本场原话与后文" if amended else "根据本场回答生成" if key in teaching else "原话与逐问讲评" if point else "根据题意选取的教学示范",
        }
        options.append((rank + (2 if card["short"] else 0), card))
    cards = []
    for _, card in sorted(options, key=lambda x: -x[0]):
        if any(c["topic"] == card["topic"] for c in cards):
            continue
        cards.append(card)
        if len(cards) == 3:
            break
    if not cards:
        opening = next((s for s in plan.get("stages", []) if s.get("id") != "questions"), {})
        seed = {"question": opening.get("opening", ""), "answer": "", "stage_id": opening.get("id")}
        cards.append({**_lesson(_topic(seed, ""), seed["question"], seed["question"]), "question": seed["question"], "stage": "题意示范",
                      "basis": "暂无有效作答，先看一道示范。"})
    result = {
        "sessions_answered": len(positions), "events": len(events),
        "controls": sum(bool(t.get("control") or t.get("next_action") == "wait") for t in events),
        "questions": sum(t.get("stage_id") == "questions" and not t.get("control") for t in events),
        "feedback_count": len((feedback or {}).get("turns", [])),
        "role": (plan.get("profile") or {}).get("role", ""),
        "goals": interview_policy.goal_states(plan, [t for t in events if not t.get("muted")]),
        "priority": catalog.priority, "cards": cards,
        "evidence": evidence_paths(plan, answers, catalog, positions),
        "claims": claim_drafts(catalog),
        "boundary_checks": _boundary_checks(events, positions),
        "control_history": [{"turn_id": t["turn_id"], "label": t.get("control_label") or "等待补充",
                             "original": t.get("control_text") or (t.get("answer") if t.get("next_action") == "wait" else ""),
                             "reply": t.get("followup_question", "")}
                            for t in events if t.get("control") or t.get("next_action") == "wait"],
        "unfinished": not bool(session.get("finished_at")), "observations": session.get("observations", []),
    }
    result["corrections"] = [
        {"project_id": project.project_id, "name": project.name, "duty": project.contribution,
         "ownership": project.ownership, "scope": interview_catalog.OWNERSHIP_LABEL.get(project.ownership, ""),
         "source_id": item.get("id") if project.ownership == "confirmed" else None, "position": index}
        for index, (project, item) in enumerate(zip(catalog.projects, ((plan.get("material") or {}).get("dossier") or {}).get("projects", [])))
        if project.corrected and (project.ownership != "confirmed" or project.contribution) and catalog.scan_origin != "example"
    ]
    return {**result, "markdown": _markdown(result)}


def _boundary_checks(events, positions):
    by_id = {t["turn_id"]: t for t in events if t["turn_id"] in positions}
    observations = []
    for event in events:
        prior = by_id.get(event.get("boundary_of"))
        if not prior or event.get("retracted"):
            continue
        offer = prior.get("rule_offer") or {}
        if not offer or offer.get("mode") != "explicit":
            continue
        observations.append({
            "source_turn": prior["turn_id"], "quote": offer["quote"], "expression": offer["expression"],
            "position": positions[prior["turn_id"]], "call": offer["call"], "input": offer["input"],
            "status": event["boundary_status"], "label": event["control_label"],
            "prediction": event.get("boundary_prediction"), "result": event["summary"],
            "receipt": event.get("new_input_check"), "question": event["followup_question"],
        })
    return observations


def _topic(row, duty):
    """按原话和题意选择练习方向，关键词不用于打分。"""
    utterance = row.get("answer", "")
    duty = personal_scope(duty)
    text = utterance + " " + row.get("question", "")
    if re.search(r"负责|分工|参与|队友|同事|同伴", utterance) and not re.search(
        r"超时|回滚|会先|查询|验证了|测试了|重试|查状态|请求号|条件|举例", utterance
    ):
        return "scope"
    if re.search(r"截图|报表生成|生成报表|产物|文件内容|任务完成", text):
        return "artifact"
    if re.search(r"超时|回滚|重复下单|没收到响应|重复提交|请求号|幂等", text):
        if re.search(r"前端|页面|界面|交互|客户端", duty):
            return "page"
        if re.search(r"后端|服务端|幂等", duty):
            return "server"
        return "page" if re.search(r"页面|客户端|下单|提交|响应", text) else "recovery"
    if re.search(r"召回|检索|排序|向量|引用错|RAG", text, re.I):
        return "retrieval"
    if re.search(r"恢复|重启|中断|崩溃|队列|对账|重放|调度", text):
        return "recovery"
    if row.get("stage_id") in {"code", "vibe"} or re.search(r"用例|测试|函数|参数|断言", text):
        return "test"
    return "decision"


def _amendment(row, later, topic, insight, notes):
    """模型定位和明确改口都要经过同一项目与顺序检查。"""
    project = (row.get("decision") or {}).get("project_id")
    for next_row in later:
        if (next_row.get("decision") or {}).get("project_id") != project:
            continue
        checked = ((notes or {}).get("priority_turn") == row["turn_id"] and insight.get("kind") == "amend"
                   and next_row["turn_id"] == insight.get("support_turn"))
        initial = row["answer"]
        correction = next_row["answer"]
        explicit = (topic in {"page", "server"} and re.search(r"一定|肯定|必然|直接再|直接重试", initial)
                    and re.search(r"纠正|改口|说错|更正|刚才不对", correction)
                    and re.search(r"不能确定|结果未知|只能说明|先查|待确认", correction))
        if checked or explicit:
            return {"turn_id": next_row["turn_id"], "quote": correction}
    return None


def _markdown(reading):
    """两类导出使用同一份正文。示范与个人原话分别标注。"""
    lines = ["## 本场精读", f"有效作答{reading['sessions_answered']}次 · 现场操作{reading['controls']}次 · 反问{reading['questions']}次"]
    for change in reading["corrections"]:
        lines.append(f"分工更正 · 档案第{change['position']+1}项「{change['name']}」 · " + (change["duty"] or change["scope"]))
    for card in reading["cards"]:
        lines.extend(["", "### " + card["title"], card["basis"]])
        if card.get("duty"):
            lines.append("本场分工 · " + card["duty"])
        if card.get("turn_id"):
            lines.append(f"第{card['position']}问原话 · " + card["quote"])
        if card.get("amendment"):
            lines.append("后来已更正 · " + card["amendment"]["quote"])
        if card.get("note"):
            lines.append(card["note"])
            if card["tip"]:
                lines.append(card["tip"])
        if card["reason"]:
            lines.append(card["reason"])
        if card["short"]:
            lines.extend(["示范表达 · " + card["short"], card["detail"],
                          "换个条件 · " + card["variant"], card["solution"]])
        else:
            lines.append("下一步 · " + card["next_step"])
    for boundary in reading["boundary_checks"]:
        lines.extend(["", "### " + boundary["label"], "原话 · " + boundary["quote"],
                      "待验解释 · " + boundary["expression"], "核对输入 · " + boundary["call"], boundary["result"]])
        if check := boundary["receipt"]:
            lines.extend(["运行号 · " + check["run_id"], "登记样例 · " + check["original_snapshot"],
                          "单例核对 · " + check["check_snapshot"]])
    if reading["control_history"]:
        lines.extend(["", "### 现场操作与原话（不计作答）"])
        for event in reading["control_history"]:
            lines.append("- " + event["label"])
            if event["original"]:
                lines.append("  - 当时说的话 · " + event["original"])
            if event["reply"]:
                lines.append("  - 面试官回应 · " + event["reply"])
    if reading["claims"]:
        lines.extend(["", "### 本场简历核对", "以下为改写草稿。"])
        for item in reading["claims"]:
            lines.append(f"- 第{item['position']+1}项 · {item['name']} · 分工原话 · {item['duty']}")
            if item["conservative"]:
                lines.append("  - 保守写法 · " + item["conservative"])
            lines.extend("  - " + gap for gap in item["gaps"])
    for item in reading["observations"]:
        change = {"retract": "撤回预判", "confirm": "本例支持预判"}.get(item["review"], "未决")
        lines.append(f"教学验证（不计分） · {item['version']} / {item.get('run_version') or '未执行'} · {change} · {item['reason']}")
    return "\n".join(lines)


def superseded_claims(answers):
    """只有可核的同一情境改口才会使一个旧判断退出当前建议和成长。"""
    changed = {}
    for index, row in enumerate(answers):
        topic = _topic(row, "")
        if topic == "recovery" and "超时" in row["answer"]:
            topic = "server"
        correction = _amendment(row, answers[index+1:], topic, {}, None)
        if correction:
            changed[row["turn_id"]] = correction["turn_id"]
    return changed
