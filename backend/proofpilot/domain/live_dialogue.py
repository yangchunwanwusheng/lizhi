"""面试现场只做一个决定和一句回应。实战、结束与评分都需要各自的真实依据。"""

from __future__ import annotations

import json
from difflib import SequenceMatcher

from fastapi import HTTPException

from proofpilot.core.config import get_settings
from proofpilot.domain import interview_plan
from proofpilot.domain.counterfactual.prediction import build_order_prediction
from proofpilot.domain.interview_modules import AIMS
from proofpilot.domain.interview_topics import topic_choices


def active_records(turns, sid):
    """更正替代原话，撤回和思考不会变成后续推理的依据。"""
    rows = [t for t in turns if t.get("session_id") == sid and not t.get("retracted")]
    replaced = {t["correction_of"] for t in rows if t.get("correction_of")}
    return [t for t in rows if t["turn_id"] not in replaced and t.get("next_action") != "wait"]


def history_for(rows):
    """开场职责、已更正事实、每段最后结论和最近对话按原始时间回读。"""
    # 重述请求只影响紧跟的那句话。下一回合已经带着澄清后的题面，不把请求再送给面试官。
    rows = [
        t for t in rows if t.get("stage_id") != "questions" and (t.get("decision") or {}).get("intent") != "rephrase"
    ]
    heads, ends, important = {}, {}, []
    for i, t in enumerate(rows):
        key = t.get("stage_id")
        heads.setdefault(key, i)
        ends[key] = i
        if t.get("correction_of") or t.get("challenge_receipt") or t.get("source_check"):
            important.append(i)
    seq = [*reversed(important[-4:]), *range(len(rows) - 1, max(-1, len(rows) - 6), -1)]
    seq.extend([*list(heads.values())[:1], *reversed(ends.values()), *reversed(heads.values())])
    result = []
    # 先按保留优先级选取，再按真实发生顺序排列。若先按时间排序，开场和早期更正都会被挤掉。
    for i in sorted(list(dict.fromkeys(seq))[:12]):
        t = rows[i]
        label = "更正" if t.get("correction_of") else t.get("stage_title", "面试")
        note = f"{label}｜{t['question'][:115]} → {t['answer'][: 280 if i >= len(rows) - 4 else 155]}"
        if rec := t.get("challenge_receipt"):
            note += f"；运行记录：{rec['question'][:130]}"
        if t.get("source_check"):
            note += "；原函数验证：" + t.get("summary", "")[:132]
        result.append(note)
    return result


def _facts(plan, stage, receipt):
    """问题资料、岗位要求、个人自述、运行结果各自有来源。模型只接收短编号。"""
    profile, source = plan["profile"], plan["material"]
    doc = source.get("dossier", {})
    facts = []

    def add(key, label, data, kind="self_declared"):
        value = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        facts.append({"id": key, "path": label, "excerpt": value[:3000], "source_type": kind})

    add(
        "job",
        "岗位要求，不能视作个人经历",
        {
            "岗位": profile["role"],
            "单位": profile["company"],
            "JD": profile["jd"][:620],
            "重点": doc.get("priority") or profile["goal"],
            "企业背景材料，并非公司承诺": doc.get("company_context", "")[:500],
        },
    )
    projects = doc.get("projects", [])
    if projects or source["claim"]:
        add(
            "cv",
            "档案中的个人陈述",
            {
                "明确非本人贡献": doc.get("exclusions", ""),
                "背景": doc.get("education", ""),
                "经历": [
                    [p["name"], p["contribution"][:350], p["result"][:170], p["stack"][:120]] for p in projects[:5]
                ]
                or [source["claim"]],
            },
        )
    if probe := stage.get("probe"):
        predicted = build_order_prediction(probe)
        source = {
            "文件": probe["path"],
            "原版": (probe.get("before_code") or "")[:1100],
            "改版": (probe.get("after_code") or "")[:1100],
        }
        if predicted:
            source["静态核对的顺序"] = predicted["explanation"].split("。")[0]
        if probe.get("mutation_type") in {"project_example", "source_run"}:
            source.pop("改版", None)
            source["样例说明"] = (probe.get("lab_prompt") or "")[:750]
            add("src", "本题只有原函数，未提供改版。执行结果另见运行记录。", source, "repository")
        else:
            add("src", "本题原版、改版分别标注，未经实际运行", source, "repository")
    if stage.get("task_summary"):
        add("task", "本次独立练习，不代表原项目", stage["task_summary"])
    if receipt:
        # 回场首问只能引用已提交的这份代码和判题回执。保留对话历史，不混入招聘材料或其他题。
        facts.clear()
        add(
            "run",
            "本次运行事实，不能推广到线上",
            {
                "结论": receipt["question"],
                "协助": receipt["hinted"],
                "判定": receipt.get("verdict"),
                "通过": receipt.get("passed_count"),
                "共计": receipt.get("total_count"),
                "用例": receipt.get("observations", [])[:4],
                "代码": receipt.get("source_excerpt", "")[:550],
            },
            "workbench_run",
        )
    return facts


def transition_options(plan, stage, rows, pace, receipt, body):
    """时长决定可以转到哪里，用户的原始选择决定哪些任务可打开。"""
    index = pace["index"]
    following = plan["stages"][index + 1] if index + 1 < len(plan["stages"]) else None
    spent = pace["spent_seconds"]
    available = max(0, pace["budget_seconds"] - spent)
    overall = plan["stages"]
    end = sum(s["minutes"] for s in overall) * 60 - pace["elapsed"]
    active = [
        r
        for r in rows
        if r.get("stage_id") == stage["id"] or (stage.get("entry_turn_id") and r["turn_id"] == stage["entry_turn_id"])
    ]
    used = receipt or any(
        t.get("challenge_receipt") or t.get("challenge_left") or t.get("challenge_declined") or t.get("oral_only")
        for t in active
    )
    current_task = stage["id"] in interview_plan.PRACTICAL
    handoff_task = following and following["id"] in interview_plan.PRACTICAL
    invite = bool(
        (current_task or handoff_task) and not used and not body.oral_only and end > 15 and not body.correction_of
    )
    near_end = available <= 15
    next_is_closing = following and following["id"] == "questions"
    can_move = (
        near_end
        or bool(receipt)
        or (current_task and used)
        or (len(active) >= 1 and spent >= pace["budget_seconds"] * 0.82)
    )
    intro_complete = stage["id"] == "intro" and len(active) >= 2 and following and not next_is_closing
    if intro_complete:
        can_move = True
    if next_is_closing and not near_end:
        can_move = end <= following["minutes"] * 60 + 12
    actions = {"wait": "对方明确想继续思考或撤回尚未补充，留给他时间。"}
    if not near_end or body.correction_of:
        actions["rephrase"] = "对方提出澄清或没听懂时，换成一个条件明确的短问题。仅在明确要求原样复述时复述。"
    if (not near_end and end > 12 and not intro_complete) or body.correction_of:
        actions["ask"] = "就当前回答再问一个有新信息的问题，已经答清就换角度。"
    # 实战后已依据提交回执提出一个边界问题。答完即转场，余时由后续环节重新分配。
    # 口述替代或退出编辑器没有运行事实，仍留在本环节进行口头验证。
    answered_execution = current_task and (receipt or any(t.get("return_receipt_id") for t in active))
    if answered_execution and not body.correction_of:
        actions.pop("ask", None)
        can_move = True
    if invite:
        target = stage if current_task else following
        actions["invite"] = f"适合验证本人的说法时，邀请用{target['title']}验证一个明确现象。无需对方先提出。"
        actions["oral"] = "本人明确选择口述。尊重决定，用口头场景继续，不再邀请。"
    if invite and handoff_task and not current_task:
        # 进入实战只能发出邀请或确认口述，不能仅更换标题后继续追问上一题。
        if can_move:
            actions.pop("ask", None)
    elif can_move or not ({"ask", "invite"} & actions.keys()):
        if following:
            actions["next"] = "开始下一个话题，直接提出第一个具体问题，不要播报换场。"
        else:
            actions["finish"] = "本场接近结束，简短自然地收尾，等本人确认结束。"
    return following, actions, available


def _guidance(stage, following, actions, seconds, previous):
    host = stage["host"]
    current = stage["id"]
    style = {
        "技术面试官": "像一线工程师，结合具体输入和输出，别把自我介绍拖成连续的技术审问。",
        "技术负责人": "像技术负责人，围绕方案取舍或事故代价切入，避免重复一面的实现题。",
        "招聘经理": "聊候选人的选择、分歧和协作结果，不再问实现细节。",
    }.get(host, "")
    notes = [
        f"你是{host}，{style}当前环节{stage['title']}，约余{seconds}秒。{AIMS[current]}",
        "正式招聘面，平等克制，听得出你听懂了上一句，但别复述整句话。像同事请教那样只问一个点。",
        "当前任务未讲清才沿此线追问。已谈过的机制不要再问；对方没有做过就换一个有实际经验的话题。不要凭空编造公司信息。",
        "严守候选人的实际经历。没有明确上线时只能用假设情境，不能暗示发生过线上故障、压测或清理。",
    ]
    if len(previous) >= 2:
        notes.append("围绕最新的那个问题接话。没有实际经验时可问如何验证，别要求给出并不存在的数字和报错。")
    notes.extend(
        [
            "招聘要求不等于个人经历。明确非本人职责不追问实现，最多询问协作。优先已选岗位重点。",
            "语音可能错听陌生名词。别沿着一个表名、字段或缩写反复盘问。若候选人纠正过名称，改为核对判断依据。",
            "源码前后版本不可颠倒。说出你指的是哪版；引用改动前先核对对应的行。",
        ]
    )
    if current == "match":
        notes.append(
            "你在招聘面，只了解人的选择和行为。不要问操作步骤、标准流程、技术参数或指标。"
            "例如聊聊改变想法的时刻、最喜欢的工作方式、为什么选这个方向，或面临不同机会时他怎么选。"
            "有个人经历就问他当时的顾虑或收获。不要把每件事都问成如何防止失败。"
        )
    if current == "project" and (stage.get("probe") or {}).get("mutation_type") in {"project_example", "source_run"}:
        notes.append(
            "本题只有原函数，别问改版差异。只围绕已给样例说明输入、返回值和边界。核对记录只对应单个函数，不能当成项目整体已通过。"
        )
    elif current == "project":
        notes.append(
            "讨论只限明确标记的原版与改版。先按候选人的说法问一个输入或失败点，不要暗示答案。"
            "代码中没有的异常类型、下游实现都是未知，别预设具体报错，别把假设说成亲历。"
        )
    if current == "design":
        notes.append("不要耗在同一条故障链。已经讨论故障后优先问方案取舍、部署约束、容量成本或如何分期验证。")
    if current == "match":
        notes.append("具体问职业选择、学习或工作习惯中的一件事，避免细究技术。")
    if current == "knowledge":
        notes.append("本环节讨论岗位场景，未提供源码。不能声称代码中已经写了某种实现。")
    if current == "intro" and following and "next" in actions:
        notes.append("自我介绍已结束，直接选next，除非对方主动要求澄清或思考。")
    elif current == "intro":
        notes.append("只核实个人分工和一个结果。先对这段经历形成轮廓。技术实现、重试策略、故障细节留到后面。")
    if current == "resume" and any(r.get("stage_id") == "intro" for r in previous):
        notes.append("之前已经了解过本人基本分工。选一次他能影响结果的决定，换个问题，别再让他自我介绍。")
    if following and "next" in actions:
        notes.append(f"若选next，现在由{following['host']}接手{following['title']}。{AIMS[following['id']]}")
        if following["id"] == "project":
            notes.append("转场只需自然引出源码推演，题面将由系统给出。")
        if following["id"] == "questions":
            notes.append("请邀请对方提出问题。")
        if following["host"] != host:
            notes.append("请用新面试官自己的口吻问候并切入新话题，别说“接下来由某某接手”。")
    if "invite" in actions:
        notes.append("在用户主动想写代码，或一个具体输入能区分解释时选invite，line直接邀请，不要替对方答应。")
    if seconds <= 15:
        notes.append("本环节已经到时间，对方未要求思考时应衔接下个话题或结束，避免再追细节。")
    if current in interview_plan.PRACTICAL and previous and previous[-1].get("challenge_receipt"):
        notes.append(
            "这是回场首答。只核实本次样例测到的边界和一个未覆盖条件，已说清就转场，切忌借由细枝末节不断开新题。"
        )
    notes.append(
        "避免复述和评价对方，别用“你提到”“既然”“承认”“你刚才说”打头。"
        "把要问的具体情形放在句首。问句只留一个，正常在35字以内。"
    )
    return "".join(notes)


def _local(stage, following, actions, rows, receipt):
    """明确标注离线提纲，不生成模拟评分。"""
    if "invite" in actions and (stage["id"] in interview_plan.PRACTICAL or rows):
        return "invite", "我们可以用一个具体输入验证你的判断。现在试一下吗？"
    if following and "next" in actions:
        return "next", following["opening"]
    if "finish" in actions:
        return "finish", "今天先聊到这里，感谢你的时间。"
    if receipt:
        return "ask", "换一个输入，怎样区分这两种实现？"
    prompts = (
        "你怎么验证这个判断？能举一个具体输入吗？",
        "这一步谁来负责？如果失败，用户会看到什么？",
        "当时有没有考虑过别的方案，最后为什么放弃了？",
        "如果换一种使用场景，刚才的办法有什么限制？",
    )
    return "ask", prompts[len(rows) % len(prompts)]


def _distinct_prompt(stage, rows, question, line):
    """拒绝逐字循环，保留同环节的公开提问。不会推断答题对错或擅自切换操作。"""

    def normalized(value):
        return value.strip().rstrip("。？！.?!")

    seen = {normalized(q) for q in [question, *(row["question"] for row in rows[-6:])]}
    proposed = normalized(line)
    # 只拦逐字重复和大段相同的问法。这是展示层去重，不用相似度判断候选人的意思或优劣。
    if proposed not in seen and not any(
        min(len(proposed), len(q)) >= 15 and SequenceMatcher(None, q, proposed, autojunk=False).ratio() >= 0.78
        for q in seen
    ):
        return line
    candidates = {
        "intro": ["挑一项你亲手交付的工作，最后谁在用它？", "你接手时，这个项目进行到哪一步了？"],
        "project": (
            ["只看这个函数，哪一个条件会改变结果？", "换一个边界输入，你会选什么？"]
            if (stage.get("probe") or {}).get("mutation_type") in {"project_example", "source_run"}
            else ["只看改版。选一行让它失败，调用方会看到什么？", "同一个输入，原版先走到哪一步？"]
        ),
        "knowledge": ["只看一次请求，在你说的这一步失败，用户会看到什么？", "假设只能留一条日志，你会记什么？"],
        "design": ["流量翻倍，哪个资源会先吃紧？", "如果今天必须回滚，你会保留哪些数据？"],
        "resume": ["如果少一周时间，你当时会先砍掉什么？", "你负责的这一步，是谁验收的？"],
        "match": ["最近一次跟队友看法不同，你当时怎么说的？", "拿上一个项目举例，你最想继续做哪部分工作？"],
        "vibe": ["假设助手漏掉一个边界，你先加哪条测试？"],
        "code": ["换一个还没测过的输入，你预期会返回什么？"],
        "industry": ["如果要把现在的工具换掉，最难迁移的部分是什么？"],
    }.get(stage["id"], [])
    candidates.extend(["说个最小的例子，第一步你会怎么做？", "只看你自己负责的那一步，怎么确认它做对了？"])
    return next((q for q in candidates if normalized(q) not in seen), stage.get("opening") or candidates[0])


async def respond(mission_id, plan, stage, turns, question, body, pace, last, generate):
    """实时回复只接收受约束的动作和要播报的短句，评价留给复盘。"""
    sid = plan["session_id"]
    rows = active_records(turns, sid)
    if body.correction_of:
        if not any(t["turn_id"] == body.correction_of for t in rows):
            raise HTTPException(409, "只能更正本场有效回答")
        rows = [r for r in rows if r["turn_id"] != body.correction_of]
    receipt = (last or {}).get("challenge_receipt")
    following, actions, seconds = transition_options(plan, stage, rows, pace, receipt, body)
    choices = topic_choices(stage, rows) if "ask" in actions and not (receipt or body.correction_of) else {}
    if choices:
        actions.pop("ask")
        for choice, (_, prompt) in choices.items():
            actions[choice] = "进入新角度：" + prompt
    evidence = _facts(plan, stage, receipt)
    previous_check = (last or {}).get("source_check")
    if previous_check:
        evidence = [
            {
                "id": "run",
                "path": "本场函数的实际执行记录，不代表整个项目",
                "source_type": "workbench_run",
                "excerpt": json.dumps(
                    {
                        "执行结果": last["summary"],
                        "记录": previous_check["tests"][:4],
                        "原函数": (stage.get("probe") or {}).get("before_code", "")[:750],
                    },
                    ensure_ascii=False,
                )[:3000],
            }
        ]
        choices = {}
        actions.pop("topic_a", None)
        actions.pop("topic_b", None)
        if seconds > 15:
            actions["ask"] = "核对这次运行的判断依据或另一个边界。"
    if (
        not receipt
        and not previous_check
        and following
        and "invite" in actions
        and stage["id"] not in interview_plan.PRACTICAL
    ):
        evidence.append({"id": "task", "path": "下一项练习的公开题意", "excerpt": following["task_summary"]})
    if get_settings().jiuwen_configured:
        instruction = _guidance(stage, following, actions, seconds, rows)
        if ((last or {}).get("decision") or {}).get("intent") == "rephrase":
            instruction += "刚才已按对方要求换过一次问法。本轮只根据当前回答判断。若他已经说明做法，请接着讨论或转场，除非再次明确要求重述。"
        if choices:
            instruction += "当前话题已有一轮追问。除非本人在要求思考、澄清、实际验证或到时间转场，从topic选项中选一个最适合此人且没谈过的方向。系统使用所选问题的原文。"
        if previous_check:
            instruction += "只引用run中的本题执行记录，不推断未测输入的运行结果。"
        if receipt:
            instruction += "本次回场唯一依据是run，evidence_ids只能引用run。不要把未覆盖的假设场景说成压测或线上发生过的事实。若已说明边界就选next。"
        if body.correction_of:
            instruction += "用户刚更正了原答，先前版本已经失效。以这份更正为准，不要重复质疑。"
        result = await generate(
            "live_turn",
            mission_id,
            instruction,
            evidence,
            mode="interview",
            session_id=sid,
            question=question,
            answer=body.answer,
            history=history_for(rows),
            candidates=[{"action": k, "eligible": True, "detail": v} for k, v in actions.items()],
            budget={"total_timeout_s": 10},
        )
        action = result.pop("action")
        line = result.pop("line")
        if action not in actions:
            raise HTTPException(502, "本轮回复选择了未开放的操作")
    else:
        result = {"engine": "local", "workflow_trace": [], "usage": {"mode": "local_outline"}, "evidence_ids": []}
        action, line = _local(stage, following, actions, rows, receipt)
        if action == "ask" and choices:
            action = next(iter(choices))
    topic = None
    wording = "generated" if result.get("engine") != "local" else "stage_prompt"
    if action in choices:
        topic, line = choices[action]
        action, wording = "ask", "agenda"
    elif action in {"ask", "rephrase"}:
        distinct = _distinct_prompt(stage, rows, question, line)
        if distinct != line:
            wording = "stage_prompt"
            line = distinct
    out = {
        **result,
        "answer": body.answer,
        "question": question,
        "stage_id": stage["id"],
        "stage_title": stage["title"],
        "host": stage["host"],
        "interaction_mode": body.interaction_mode,
        "probe_id": "stage-" + stage["id"],
        "next_step": line,
        "followup_question": line,
        "summary": "",
        "verdict": "ungraded",
        "uncertainty": "口述已保存，面试现场不按关键词给分。",
        "premise_status": "unchecked",
        "rejected_false_gaps": [],
        "strengths": [],
        "gaps": [],
        "quote_alignments": [],
        "next_action": {
            "ask": "clarify",
            "rephrase": "clarify",
            "next": "advance",
            "invite": "challenge",
            "oral": "clarify",
        }.get(action, action),
        "oral_only": bool(body.oral_only or action == "oral"),
        "decision": {
            "intent": action,
            "wording": wording,
            "need": "discussion",
            "gate": "available" if "invite" in actions else "discussion",
        },
    }
    if topic:
        out["decision"]["topic"] = topic
    if body.correction_of:
        out["correction_of"] = body.correction_of
    if stage.get("probe"):
        out.update(scan_id=plan["material"]["scan_id"], probe_index=0, probe_id=stage["probe"]["probe_id"])
    if receipt:
        out.update(return_receipt_id=receipt["attempt_id"], parent_turn_id=last["turn_id"])
    if action == "invite":
        target = stage if stage["id"] in interview_plan.PRACTICAL else following
        out["challenge_goal"] = line
        out["challenge_mode"] = target["id"]
    if action == "next" or (action in {"invite", "oral"} and stage["id"] not in interview_plan.PRACTICAL):
        out["move_to"] = following["id"]
        if action == "next":
            next_id = following["id"]
            new_host = following.get("host") != stage.get("host")
            if next_id in {"project", "questions"} or new_host:
                # 换人时明确使用接手环节的题面，避免新面试官仍在盘问上一题。
                # 源码原题保持不变，保证投递档案的版本校验和实测可以对齐。
                prompt = following["opening"]
                if new_host and next_id not in {"project", "questions", "intro"}:
                    lead_in = {"技术负责人": "你好，我负责这一轮技术面试。", "招聘经理": "你好，我想和你聊聊这份工作。"}
                    prompt = lead_in.get(following.get("host"), "") + prompt
                out["next_step"] = out["followup_question"] = prompt
                out["decision"]["wording"] = "stage_prompt"
    return out
