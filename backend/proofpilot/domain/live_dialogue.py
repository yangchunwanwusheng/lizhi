"""面试现场只做一个决定和一句回应。实战、结束与评分都需要各自的真实依据。"""

from __future__ import annotations

import asyncio
import json
import os
import re
from copy import copy
from dataclasses import replace
from itertools import takewhile
from types import SimpleNamespace

from fastapi import HTTPException

from proofpilot.core.config import get_settings
from proofpilot.domain import (
    approach,
    guide,
    interview_agenda,
    interview_catalog,
    interview_control,
    interview_plan,
    interview_policy,
    interview_runs,
    premises,
    prep,
    tempo,
    turn_rules,
)
from proofpilot.domain.candidate_materials import disclaimer
from proofpilot.domain.counterfactual.prediction import build_order_prediction
from proofpilot.domain.interview_modules import AIMS, hand_over, suits
from proofpilot.domain.interview_topics import ENGLISH, TOPICS, active_inquiry, covered_topics, ranked, topic_choices
from proofpilot.domain.live_context import CONTEXT_VERSION, continued_question, dialogue_excerpt, select_context

# 调用方只交付有效目标的枚举；练习来源、上场答案和教练说明不进入面试。
LENSES = {
    "ownership": "通过一次真实经历了解本人负责的行动和团队分工",
    "tradeoff": "了解候选人如何在约束下比较可选办法",
    "verification": "从他举的一个具体例子了解他如何判断对错",
    "failure": "讨论方案适用的边界和失效后的影响",
    "transfer": "换一个条件，了解候选人如何调整原来的办法",
}


def active_records(turns, sid):
    """更正替代原话，撤回和思考不会变成后续推理的依据。"""
    rows = [t for t in turns if t.get("session_id") == sid and not t.get("retracted")]
    replaced = {t["correction_of"] for t in rows if t.get("correction_of")}
    # 更正只替代口述。保留同场同一环节的回场定位，不把被替代的原话带回上下文。
    by_id = {}
    for t in rows:
        original = by_id.get(t.get("correction_of"))
        if (
            original
            and original.get("stage_id") == t.get("stage_id")
            and original.get("parent_turn_id")
            and original.get("return_receipt_id")
            and not (t.get("parent_turn_id") or t.get("return_receipt_id"))
        ):
            t = {**t, "parent_turn_id": original["parent_turn_id"], "return_receipt_id": original["return_receipt_id"]}
        by_id[t["turn_id"]] = t
    # 等待与显式控制（澄清、重听、更正分工）不推进题面，也不进入后续推理依据。
    return [t for key, t in by_id.items() if key not in replaced and t.get("next_action") not in {"wait", "control"}]


def history_for(rows):
    """需要单独回放历史时使用与在线现场相同的取材入口。"""
    return select_context(rows).history


def _compact_fact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _facts(plan, stage, receipt, answer, final_segment_chars=None, *, turns=(), session_id=None, question="", locators=None):
    """问题资料、岗位说明、项目目录、实现与运行结果各自有来源。模型只接收短编号。"""
    profile = plan["profile"]
    facts = []

    def add(key, label, data, kind="self_declared", role=None):
        value = data if isinstance(data, str) else _compact_fact(data)
        if isinstance(data, dict) and len(value) > 3000:
            bounded = {"范围提示": "长字段未展示，不能据此判断其内容。"}
            for name, part in data.items():
                if len(_compact_fact({**bounded, name: part})) <= 3000:
                    bounded[name] = part
            value = _compact_fact(bounded)
        item = {"id": key, "path": label, "excerpt": value[:3000], "source_type": kind}
        if role:
            item["repository_role"] = role
        facts.append(item)

    # 目录来自开场冻结的材料，只随本场本人更正变化。第 6 个项目和 JD 后段要求同样可达。
    catalog = interview_catalog.catalog_for(plan, turns, session_id or plan.get("session_id"))
    target = interview_catalog.target_for(catalog, stage)
    query = [question, answer]
    job = {"岗位": profile["role"], "单位": profile["company"]}
    # 核实个人经历或读源码时，岗位中的技术清单没有证明力，容易把要求误当成实现：
    # intro/resume/project 只带本人选择的重点，不下发 JD 原文；岗位类环节整段下发，后段要求同样可达。
    if stage["id"] not in {"intro", "resume", "project"}:
        job["JD"] = profile["jd"]
        job["本场目标"] = profile["goal"]
        job["企业背景材料，并非公司承诺"] = turn_rules.whole_sentences(catalog.company_context, 2000)
    if catalog.priority:
        job["选题重点，不能推断使用过"] = catalog.priority
    if selected_goal := stage.get("objective_ref"):
        job["本题考察目的，不能推断是本人工作"] = selected_goal["signal"]
        job["选题依据"] = selected_goal["quote"]
    add("job", "应聘方向与岗位说明，不能视作个人经历", job, "job_posting")
    example_scan = catalog.scan_origin == "example"
    if catalog.projects:
        add("cv", "本场项目目录。本题项目已单独标出，其他项目不可推断", interview_catalog.directory(catalog, target))
        if example_scan and catalog.claim:
            # 示例扫描与个人档案同时存在：示例只能作假设情境，绝不并入本人经历。
            add("example", "内置示例的描述，非本人经历，只可用于假设场景", catalog.claim, "example")
    elif example_scan and not profile.get("contribution") and catalog.claim:
        add("example", "示例项目，非本人经历，只可用于假设场景", catalog.claim, "example")
    elif catalog.claim:
        add("cv", "候选人自述", catalog.claim)
    scope = [catalog.exclusions]
    if target:
        scope.append(target.exclusions)
        if target.shared:
            scope.append(f"团队共同完成（先问本人具体做了哪一步）：{target.shared}")
        if target.unstated:
            scope.append(f"材料没说是谁做的（先确认，不能当作本人完成）：{target.unstated}")
    if exclusions := "；".join(filter(None, scope)):
        add("scope", "候选人明确说明的分工与限制。不能把已否定的事当作提问前提", exclusions)
    if probe := stage.get("probe"):
        predicted = build_order_prediction(probe)
        code = {
            "文件": probe["path"],
            "原版": (probe.get("before_code") or "")[:1100],
            "改版": (probe.get("after_code") or "")[:1100],
        }
        if predicted:
            code["静态核对的顺序"] = predicted["explanation"].split("。")[0]
        role = "reference_project" if example_scan else "user_project"
        if probe.get("mutation_type") in {"project_example", "source_run"}:
            code.pop("改版", None)
            code["样例说明"] = (probe.get("lab_prompt") or "")[:750]
            add("src", "本题只有原函数，未提供改版。执行结果另见运行记录。", code, "repository", role)
        else:
            add("src", "本题原版、改版分别标注，未经实际运行", code, "repository", role)
    elif ref := interview_catalog.pick_code(catalog, target, query):
        if stage["id"] in {"resume", "design", "knowledge"}:
            if locators is not None:
                locators["code"] = ref.locator
            # 普通追问按需取一段目标项目的实现。代码只说明行为，归属以本人分工为准。
            add(
                "code",
                f"{target.name} 仓库 {ref.path}:{ref.line or '?'} 的一段实现（版本 {ref.version[:12]}）。只说明行为，不证明由本人编写",
                {"位置": f"{ref.path}:{ref.line or '?'}", "版本": ref.version[:12], "实现": ref.excerpt},
                "repository",
                "user_project",
            )
    if stage.get("task_summary"):
        add("task", "本次独立练习，不代表原项目", stage["task_summary"][:480])
    # 本轮回答本身就是依据。否则工作流强制引用时只能选岗位、档案或不一定相关的旧话。
    if final_segment_chars:
        # 只把分界用于理解发言顺序。完整作答仍由同一请求的answer字段提供。
        first, last = answer[:-final_segment_chars], answer[-final_segment_chars:]
        limit = 1400
        while True:
            reply = _compact_fact({"前段": dialogue_excerpt(first, limit), "末段": dialogue_excerpt(last, limit)})
            if len(reply) <= 3000:
                break
            limit //= 2
        label = "本轮听写按时间分段，长段节选。完整回答见当前发言"
    else:
        reply = dialogue_excerpt(answer, 3000)
        label = "本轮本人回答" if reply == answer else "本轮本人回答节选，完整回答见当前发言"
    add("reply", label + "，若与过往自述不一致以本轮更正为准", reply)
    if receipt:
        # 回场首问只能引用已提交的这份代码和判题回执。保留对话历史，不混入招聘材料或其他题。
        facts.clear()
        add(
            "run",
            "本次运行事实，不能推广到线上",
            {
                "结论": receipt["question"],
                "协助": interview_runs.HELP.get(receipt.get("help_kind"), receipt["hinted"]),
                "范围": receipt.get("verification", "旧回执，未核对跨版本范围"),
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
    end = pace.get("remaining_seconds", sum(s["minutes"] for s in overall) * 60 - pace["elapsed"])
    active = [
        r
        for r in rows
        if (r.get("stage_id") == stage["id"] or (stage.get("entry_turn_id") and r["turn_id"] == stage["entry_turn_id"]))
        and (not r.get("control") or r.get("next_action") == "challenge")
    ]
    used = receipt or any(
        t.get("challenge_receipt") or t.get("challenge_left") or t.get("challenge_declined") or t.get("oral_only")
        for t in active
    )
    # 介绍完总要接着他的话问一处才走。只有整场剩的时间不够后面每个环节各一分钟时例外。
    first_intro = (
        stage["id"] == "intro" and end >= 60 * (len(overall) - index)
        and all((r.get("decision") or {}).get("intent") in {"rephrase", "wait"} for r in active)
    )
    current_task = stage["id"] in interview_plan.PRACTICAL
    handoff_task = following and following["id"] in interview_plan.PRACTICAL
    invite = bool(
        (current_task or handoff_task) and not (plan.get("live") and _missing_task(stage if current_task else following))
        and not used and not body.oral_only and end > 15 and not body.correction_of
        and not first_intro
    )
    next_is_closing = following and following["id"] == "questions"
    # 用本段近期真实作答时长给下一问留位置，不在反问前再开一道答不完的新题。
    durations = [r["answer_seconds"] for r in active[-4:] if r.get("answer_seconds", 0) > 0]
    window = min(75, max(15, sum(durations) / len(durations) + 3)) if durations else 15
    near_end = available <= (window if next_is_closing else 15)
    if next_is_closing and end <= following["minutes"] * 60:
        near_end = True
    near_end = near_end and not first_intro
    can_move = (
        near_end
        or bool(receipt)
        or (current_task and used)
        or (len(active) >= 1 and spent >= pace["budget_seconds"] * 0.82)
    )
    # 介绍中的职责和结果当轮已说清时可以收住，后续环节仍按本人确认的顺序推进。
    if stage["id"] == "intro" and following and not handoff_task and not next_is_closing and not body.correction_of:
        can_move = True
    if next_is_closing and not near_end:
        can_move = end <= following["minutes"] * 60 + 12
    can_move = can_move and not first_intro
    actions = {"wait": "对方明确想继续思考或撤回尚未补充，留给他时间。"}
    if not near_end or body.correction_of:
        actions["rephrase"] = "对方没听懂时，保留原意换句更具体的话，不增加新前提。明确要求原样复述时才照读原题。"
    if (not near_end and end > 12) or body.correction_of:
        actions["ask"] = "针对本人还没解释清楚的一处追问，或另选一个适合本环节的新问题。"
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
            actions["next"] = "用bridge接住他刚讲的，再以新环节面试官的身份问第一问，不再追问上一题。"
        else:
            actions["finish"] = "先接住他刚讲的那件事，再道谢收尾，等本人确认结束。不提新问题，不换话题，不说后续安排。"
    return following, actions, available


def _room_for_one_more(plan, stage, turns, rows, pace) -> bool:
    """这个环节到点了，他正说不上来。后面每个环节都还留得出起码的时间，就多留一轮把这题讲明白，一个环节只留一次。"""
    here = [t.get("decision") or {} for t in turns if t.get("session_id") == plan["session_id"] and t.get("stage_id") == stage["id"] and not t.get("retracted")]
    if any((d.get("help") or {}).get("last") or (d.get("explain") or {}).get("last") for d in here):
        return False
    end = pace.get("remaining_seconds", sum(s["minutes"] for s in plan["stages"]) * 60 - pace["elapsed"])
    spoken = [r["answer_seconds"] for r in rows[-4:] if r.get("answer_seconds", 0) > 0]
    need = 25 + min(75, max(15, sum(spoken) / len(spoken) if spoken else 30))  # 讲明白约二十秒，再听他说一次
    return end - need >= 60 * sum(map(tempo.least, plan["stages"][pace["index"] + 1:]))


def preparation_actions(plan, stage, turns, body, pace, last, *, starting):
    """只准备普通语音题；转场边界、反问、执行和回场仍走正式入口。"""
    if (
        not plan.get("live")
        or not get_settings().jiuwen_configured
        or stage["id"] in interview_plan.PRACTICAL
        or stage["id"] == "questions"
        or plan.get("evidence_mode") == "bounded"
        or body.interaction_mode not in {"voice", "video"}
        or not body.client_submission_id
        or body.correction_of or body.source_check or body.oral_only or body.board
        or (last and (last.get("challenge_receipt") or last.get("source_check")))
    ):
        return None
    current = active_records(turns, plan["session_id"])
    _, actions, _ = transition_options(plan, stage, current, pace, None, body)
    if not starting:
        return actions
    # 自动交卷前几秒可能刚好跨过转场阈值。两端的可选行为不同时不做推测。
    later = {**pace, "elapsed": pace["elapsed"] + 4, "spent_seconds": pace["spent_seconds"] + 4}
    if "remaining_seconds" in pace:
        later["remaining_seconds"] = max(0, pace["remaining_seconds"] - 4)
    _, future, _ = transition_options(plan, stage, current, later, None, body)
    return actions if "ask" in actions and actions == future else None


def _guidance(stage, following, actions, seconds, previous):
    """每轮只给当前面试官需要的取材范围和转场约束。"""
    if following and "next" in actions and "ask" not in actions and "pivot" not in actions:
        return (
            f"刚才的{stage['title']}已经结束。现在你是{following['host']}，开始{following['title']}。"
            f"{AIMS[following['id']]}直接问新话题的第一句，别追问上个环节。"
            + ("这一问只问他这个人，不出现技术名词。" if following["id"] == "match" else "")
            + "若对方明确要求继续思考，先等他说完。"
        )
    host = stage["host"]
    current = stage["id"]
    style = {
        "技术面试官": "结合具体输入和输出，别把自我介绍拖成连续的技术审问。",
        "技术负责人": "从本人能影响的取舍切入，避免重复一面的实现题。",
        "招聘经理": "聊候选人的选择、分歧和协作结果，不再问实现细节。",
    }.get(host, "")
    aim = AIMS[current]
    if current == "resume":
        aim = "考察本人在实际分工中的判断。"
    notes = [
        f"你是{host}，{style}当前环节{stage['title']}，约余{seconds}秒。{aim}",
        "没有明确上线时只能用假设情境，不虚构企业信息。",
    ]
    if current == "match":
        notes.append(
            "你在招聘面，只了解人的选择和行为。不要问操作步骤、标准流程、技术参数或指标。"
            "没有亲历时，问他现在的职业选择、工作习惯或意愿，不能把惯常做法或设想追问成某一次真实事件。"
            "选observe只能接着他刚才亲口讲过的一次行为，问一个当时的判断。"
            "没有相关经历或已答清时用topic_a或topic_b，从对应方向另开一题。别预设已经投递、转行或入职。"
            "只沿他亲口说过的动作追一个未讲的决定。本人考虑过、事后想法、题面假设都不能变成当时发生的事。"
            "topic_a或topic_b问他通常怎样判断，避免要求他必须有某类经历。若只说一般做法，直接沿做法聊，不要问当时发生了什么。"
            "若他只愿谈工作经过，直接接一次他愿意讲的行动。只在他明确说有顾虑时问那次顾虑。"
        )
    if interview_agenda.source_without_parameters(stage):
        notes.append("本题只有无参数原函数。核对实际返回值和样例能证明的范围；不要追问输入、传参或臆造分支。")
    elif current == "project" and (stage.get("probe") or {}).get("mutation_type") in {"project_example", "source_run"}:
        notes.append(
            "本题只有原函数，别问改版差异。只围绕已给样例说明输入、返回值和边界。核对记录只对应单个函数，不能当成项目整体已通过。"
        )
    elif current == "project":
        notes.append(
            "区别题面原版、改版和本地实验。修改前后结果不同不构成矛盾。说清所指版本。改了哪个判断题面已经写明，不问他改的是哪一行。按候选人的说法问一个输入或失败点，不要暗示答案。"
            "代码中没有的异常类型、下游实现都是未知，别预设具体报错，别把假设说成亲历。"
        )
    if current == "design":
        notes.append("从他亲手做过的部分选一个约束，问他如何取舍。不熟悉的领域别连续换场景盘问。")
    if current == "knowledge":
        notes.append("这是岗位情境，未向本人展示实战题面。不能声称题意已规定某条规则。引用实现细节只能用本轮可见源码。")
    if current == "intro":
        notes.append(
            "他刚介绍完自己时，从他讲的事里挑一件和岗位最相关、他亲手做的，问一个他还没讲到的点。"
            "没讲到具体的事，就请他挑一段讲。已经接着问过一处，有next就转场。技术实现留到后面的环节。"
        )
    if current == "resume":
        notes.append("沿着本人实际接触的材料或行为问。已有观察，问哪项对照能解释它，不预设做过进一步排查。没有数据不索要成绩。")
        if any(r.get("stage_id") == "intro" for r in previous):
            notes.append("从介绍中本人做过的一件事切入，不要重复核对分工。")
    if "pivot" not in actions and (directions := covered_topics(stage, previous)):
        notes.append("本环节已经问过的方向有" + "、".join(directions) + "。若信息足够就换个角度。")
    if following and "next" in actions:
        notes.append(f"当前目标达成请选next，由{following['host']}开始{following['title']}。{AIMS[following['id']]}")
        if following["id"] == "project":
            notes.append("转场只需自然引出源码推演，题面将由系统给出。")
        if following["id"] == "resume" and previous:
            notes.append("他前面讲过自己的分工。第一问挑他做过的一件具体的事问起，别再问负责哪部分。")
        if following["id"] == "questions":
            notes.append("请邀请对方提出问题。")
    if "invite" in actions:
        notes.append("在用户主动想写代码，或一个具体输入能区分解释时选invite，line直接邀请，不要替对方答应。")
    if seconds <= 15 and {"next", "invite", "finish"} & actions.keys():
        notes.append("本环节已经到时间，对方未要求思考时应衔接下个话题或结束，避免再追细节。")
    if current in interview_plan.PRACTICAL and previous and previous[-1].get("challenge_receipt"):
        notes.append(
            "这是回场首答。只核实本次样例测到的边界和一个未覆盖条件，已说清就转场，切忌借由细枝末节不断开新题。"
        )
    return "".join(notes)


def _local(stage, following, actions, rows, receipt):
    """明确标注离线提纲，不生成模拟评分。"""
    if "invite" in actions and (stage["id"] in interview_plan.PRACTICAL or rows):
        return "invite", _TRY_IT[0]
    short_intro = stage["id"] == "intro" and sum(r.get("stage_id") == "intro" for r in rows) < 2
    if following and "next" in actions and not (short_intro and "ask" in actions):
        return "next", following["opening"]
    if "finish" in actions:
        return "finish", _ENDING[0]
    if receipt:
        return "ask", "换一个输入，怎样区分这两种实现？"
    prompts = (
        "你怎么验证这个判断？能举一个具体输入吗？",
        "这一步谁来负责？如果失败，用户会看到什么？",
        "当时有没有考虑过别的方案，最后为什么放弃了？",
        "如果换一种使用场景，刚才的办法有什么限制？",
    )
    return "ask", prompts[len(rows) % len(prompts)]


def _distinct_prompt(stage, rows, question, line, *, run_only=False, english=False, sid=""):
    """保留原答并挑一条同场没问过的提纲。"""
    asked = [question, *_questions_heard(rows)]
    if not _already_asked(line, asked):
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
        "resume": ["如果少一周时间，你会先砍掉什么？", "换你来验收这一步，你会看什么结果？"],
        "match": ["要是跟队友看法不同，你打算怎么沟通？", "拿上一个项目举例，你最想继续做哪部分工作？"],
        "vibe": ["假设助手漏掉一个边界，你先加哪条测试？"],
        "code": ["换一个还没测过的输入，你预期会返回什么？"],
        "industry": ["如果要把现在的工具换掉，最难迁移的部分是什么？"],
    }.get(stage["id"], [])
    if run_only:
        candidates = ["这次运行还有哪个条件没测到？", "再测一次，你会换哪个输入？"]
    if english:
        candidates = ["Which input would you test next?"] if run_only else list(ENGLISH.get(stage["id"], {}).values())
    if candidates:
        candidates = turn_rules.rotated(candidates, sid)
    candidates.extend(["What would you like to add?", "Which part deserves another look?"] if english else
                      ["这部分还有什么想补充的吗？", "还有哪个细节值得再聊聊？"])
    return next((q for q in candidates if not _already_asked(q, asked)), guide.CONTINUE[english])


def _questions_heard(rows):
    return list(dict.fromkeys(r[key] for r in rows if not r.get("retracted")
                              for key in ("question", "lead_in", "followup_question") if r.get(key)))


def _echo(line, asked):
    plain = interview_agenda.normalized_question(line)
    return interview_agenda.repeated(line, set()) or any(interview_agenda.normalized_question(q).endswith(plain) for q in asked)


def _already_asked(line, asked):
    """已经问过的句子和不成问题的空话。"""
    return _echo(line, asked) or turn_rules.same_core(line, asked)


_PREMISE = re.compile(
    r"(?:不同意|不认同|不接受)你?(?:这个|这种|题目的?)?(?:前提|说法|假设)|(?:这个|题目的?|你的)?前提(?:就)?(?:不对|不成立|有问题|错了?)"
    r"|(?:题目|问题|问法)(?:本身)?(?:不对|有问题|错了)|你(?:理解|说|问)错了"
)
_HANDBACK = re.compile(r"刚才(?:问|聊)的是|想(?:先|接着|继续)聊|要(?:接着|继续)聊|想聊哪|" + guide.ASKS_TOPIC)
_REASSIGN = re.compile(r"(?:更正|纠正|说错)[^。！？]{0,30}" + guide.DENIES_ROLE + r"(?:做|负责|写)")
# 打字或听写清楚时说“没听清”是编的。
_MISHEARD = re.compile(r"没(?:太)?听清")
_PULL_BACK = "这个咱们先放一放。回到刚才的问题："
_LATER = "这个待会儿细聊。先说刚才的问题："
# 他说起别的事，面试官冲了他一句，或者把没问过的题说成“重述”。
_OFF_TOPIC = re.compile(r"[这那](?:两|几)?(?:件|个|回)?事?[^，。？]{0,4}(?:没(?:有)?(?:什么)?关系|不是一回事)|(?:刚才|题目|问题|这题)[^，。？]{0,6}(?:关系不大|没(?:有)?关系|无关|不相关)"
                        r"|跑题|答非所问|重述|待会儿?细聊")
_CHALLENGE = re.compile(r"我(?:可)?(?:没|从来没)|默认|你.{0,4}(?:错|混)|前提|(?:题|问).{0,6}(?:错|不对|有问题)")

# 换环节、换话题之前先应一声，中英各一组。轮着用，免得每次都是同一句。
_HEARD = (("好，这部分我听明白了。", "嗯，这块我清楚了。", "好，刚才这段我记下了。", "行，这个我有数了。"),
          ("Okay, that's clear to me.", "Got it, thanks for explaining.", "Alright, I've noted that.", "Thanks, that helps."))
_ASIDE = (("好，这块先聊到这儿。", "明白了，换个角度问你。", "嗯，这个清楚了，再问一个别的。"),
          ("Okay, let's leave that there.", "Got it. Let me come at this from another angle.", "Alright, something different."))
# 他只说了句“就这样”，什么也没讲，不能说听明白了。
_CLOSED = (("好，那这题先到这儿，换一个问。", "行，这题就到这儿，问你个别的。"), ("Okay, let's leave that one and try another.", "Alright, here's a different one."))
_LET_GO = ("没关系，这块先放一放。", "No problem, we can leave that there.")
_ENDING = ("今天先聊到这里，感谢你的时间。", "That's all I have for today. Thanks for your time.")
# 模型重说的那句不能用时，由后端换个说法，或先顺着他的更正往下走。
_RESTATE = {
    "amend": ("好，按你说的来。", "Alright, let's go with your version."),
    "rephrase": ("我换个说法：这个问题里，你自己做过哪一步？",
                 "Let me put it another way: in that work, which step did you do yourself?"),
}
_TRY_IT = ("我们可以用一个具体输入验证你的判断。现在试一下吗？",
           "We can check that with a concrete input. Would you like to try it now?")
_SWITCH = ("好，换一个。", "Sure, let's switch.")
_MOVE_ALONG = ("好，那往下聊。", "Sure, let's move on.")
_CODE_AWAY = ("好，代码先看到这里。", "Alright, let's leave the code there.")
_SIMPLER = ("后面问得浅一点。", "I'll keep the next ones simpler.")
_HAN = re.compile(r"[一-鿿]")
_JUDGING = re.compile(r"不错|很好|很棒|优秀|完美|厉害|扎实|到位|出色|满意|加分|遗憾|可惜|(?:讲|答|说|回答|想)得"
                      r"|(?:思路|理解|判断|回答|说法)[^，。]{0,3}(?:正确|清晰|对|错|没问题)"
                      r"|\b(?:good|great|nice|excellent|impressive|perfect|correct|wrong|well done)\b", re.I)
_ANNOUNCE = re.compile(r"接下来|下面|下一|换个|(?:这|那)个环节|放一放|聊到这|告一段落|你好|我是|咱们|(?:先)?回到|题目问的"
                       r"|\b(?:next|let's|mov(?:e|ing) on|hello|hi|i'm)\b", re.I)


def _acknowledge(lines, answer, count, english, question=""):
    """他说不上来的时候不能回一句“我听明白了”。讲了内容、只是带一句记不清的，不能说成放一放。"""
    if guide.only_fillers(answer):
        return "Take your time." if english else "不急。"
    heard = guide.read(answer, question)
    if heard.help or heard.stuck or guide.unable(answer, question):
        return _LET_GO[english]
    if guide.says_nothing(answer):
        return _CLOSED[english][count % 2] if lines is _ASIDE else _ASIDE[english][0]
    if lines is _HEARD and guide.wavers(answer):
        return _ASIDE[english][0]  # 他自己都说没底，不替他说听明白了
    return lines[english][count % len(lines[english])]


def _is_about(text, answer, english) -> bool:
    """接的是不是他刚说的那段。翻出前面几轮的事来接，他会觉得没在听。"""
    if english:
        return True
    pairs, said = turn_rules.pairs(text), turn_rules.flat(answer)
    return sum(pair in said for pair in pairs) >= max(1, 0.1 * len(pairs))


def _sentences(text):
    return [part.strip() for part in re.split(r"(?<=[。！？!?])\s*|(?<=\.)\s+", text) if part.strip()]


def _made_up(text, spoken, foreign, answer, english):
    if not english:
        return turn_rules.unfounded(text, spoken, foreign, answer)
    # 英文每个词都是字母，只核对句中的专名，和写成代码样子的名字。
    named = re.findall(r"(?<=[\w,;] )[A-Z][\w+#-]*|\b[a-z]+(?:_[a-z0-9]+)+\b|\b[A-Za-z]+[a-z][A-Z]\w*", text)
    known = spoken.casefold()
    return any(name not in _COMMON and name.casefold().removesuffix("s") not in known for name in named)


_COMMON = {"I", "I'd", "API", "APIs", "ID", "IDs", "CPU", "SQL", "HTTP", "JSON", "UI", "AI", "URL", "OK"}
_SUPPOSE = re.compile(r"\b(?:if|suppose|say|imagine|what would|how would|could|might)\b", re.I)


# 模型写的接话总爱用同一个收尾，转几次场就听出是模板。留下他讲的那件事，前后的话轮着换。
_PAUSED = "好，{}，这块先聊到这儿。"
_WRAPS = ("好，{}，我清楚了。", "嗯，{}，这个我有数了。", "好，{}，我听明白了。", "行，{}，我记下了。")
_THIS = (r"(?:[这那](?:个|块|点|些|样|部分|一?段|种)?(?:机制|节奏|思路|做法|权衡|想法|标准|逻辑|设计|判断|取舍|办法|方案|情况|过程|细节|顾虑|考虑|道理|区别|理由|原因|流程|策略|经历|意思)?)?")
_WRAPPED = re.compile(
    r"(?:好的?|嗯|行|明白了?|了解)?[，,]?([^。！]{4,}?)"
    rf"(?:(?:[，,]?{_THIS}我|[，,]{_THIS})[都就也]?(?:清楚|明白|有数|了解|理解|听懂|听明白|听到|收到|记下|记住|知道)来?了|[，,]{_THIS})?[。！]")
# “你刚讲了用字符重叠筛掉重复”，前半截是在报幕，直接说那件事。他的愿望和看法还是要说成“你希望”。
_RETOLD = re.compile(r"^(?:你(?:刚才?|刚刚|前面)?(?:讲|说|提)|(?:我们|咱们?)?(?:刚才?|刚刚|前面)(?:讲|说|提|聊))(?:了|到了?|的是|过|(?=[，,]))[，,]?(?=(希望|想|觉得|认为|看重|更|喜欢|愿意|担心|怕)?)")
# 下面聊什么由后端说，夹在中间的那半句“现在聊聊项目”去掉。
_TURNING = re.compile(r"[，,](?:那么?)?(?:现在|咱们?|我们|然后|接着)(?:就|再|来|先)?(?:聊|说|谈|转|进)[^，。！]*")
# 把他没做过、没想过的又念一遍，听着像在记他一笔。
_LACKING = re.compile(r"没(?:有)?(?:什么|太|怎么|再|去)?(?:深入|细|深)?(?:经验|考虑|接触|做过|究|想过|研究|了解|概念|把握|头绪)|不(?:太)?(?:了解|熟|清楚|懂|确定(?!性))|不在你|(?:需要|缺)[^，。]{0,4}经验")


def _picked_up(bridge, spoken, foreign, answer, count, english, question=""):
    """模型写的接话只留核对得上的：说的是他讲过的事，不夸不判，不提问，也不抢着宣布换题。"""
    kept = []
    for part in _sentences(_TURNING.sub("", bridge or "")):
        if _ANNOUNCE.search(part):
            break
        kept.append(part)
    text = (" " if english else "").join(kept).rstrip("，,；; ")
    if text and text[-1] not in "。！.!":
        text += "." if english else "。"
    size = len(text.split()) * 2 if english else len(text)
    if (6 <= size <= 50 and bool(_HAN.search(text)) is not english
            and not re.search(r"[？?“”「」『』\"]", text) and not _JUDGING.search(text)
            and not _made_up(text, spoken, foreign, answer, english) and _is_about(text, answer, english)
            and set(re.findall(r"\d+", text)) <= set(re.findall(r"\d+", spoken))):
        if not english and _LACKING.search(text):
            return _acknowledge(_HEARD, answer, count, english, question)
        said = None if english else _WRAPPED.fullmatch(text)
        # 他自己都说没底，就不替他说听明白了。
        wrap = _PAUSED if said and guide.wavers(answer) else _WRAPS[count % len(_WRAPS)]
        return wrap.format(_RETOLD.sub(lambda m: "你" if m[1] else "", said[1])) if said else text
    return _acknowledge(_HEARD, answer, count, english, question)


_NODDING = re.compile(r"(?:行|好|嗯|可以|没问题|那咱们?)(?!像)[^。！？?]{0,14}[。！]$")  # “行，那咱聊点轻松的。”前面已经应过了


def _first_question(line, english):
    """问好和宣布换题由后端说。模型自己又说了一遍时去掉，只留下新题。"""
    parts = _sentences(line)
    while len(parts) > 1 and not re.search(r"[？?]", parts[0]) and (_ANNOUNCE.search(parts[0]) or _NODDING.match(parts[0])):
        parts.pop(0)
    return (" " if english else "").join(parts)


def _enter(out, stage, following, picked_up, question="", *, english=False):
    if _missing_task(following):
        lead_in, line = move_along(stage, following, english)
    else:
        lead_in, line = hand_over(stage, following, picked_up, question, english=english)
    out.update(move_to=following["id"], next_action="advance", followup_question=line, next_step=line, lead_in=lead_in)
    if out.get("control") and can_invite(following):
        out.update(next_action="challenge", challenge_mode=following["id"], challenge_goal=line)


_SECOND_TRY_SECONDS = 3  # 换一句等不到就用提纲，不让对方干等
# 上一句为什么不能播。写成面试官听得懂的话，让模型自己换一句。
_WHY = {
    "language": "这场说英语，你说成了中文",
    "no_question": "这句不是在问他",
    "swapped": "他是在认真回答，没有让你等，也没有让你解释题目",
    "action_not_allowed": "现在还不到换环节的时候",
    "unsupported_premise": "里面有他没说过的东西，不能当成发生过",
    "reversed_premise": "他说的是没有这么做，你当成做了",
    "turned_around": "他刚说的是做成了，你听反了",
    "invented_quote": "引的那句话他没说过",
    "other_project": "那是他另一个项目里的东西",
    "carried_term": "那是别处的东西，他这段没讲到",
    "misheard": "他说得很清楚，没有听不清这回事",
    "handback": "该问什么由你来定，别反过来让他挑",
    "repeated_question": "这个已经问过了",
    "unverified_quote": "听不出是接着他哪句话问的",
    "unverified_reference": "题面和代码里没有你说的这个东西",
    "amend": "他指出你的前提不对，这一问已经作废",
}


def _another_way(guidance, reason, rejected, asked, english, form=""):
    """说清上一句为什么不能用，请它换一句。"""
    return (
        guidance
        + (f"你刚才想说“{rejected}”，这句不能用：{_WHY[reason]}。" if rejected else f"{_WHY[reason]}。")
        + "换一句。顺着他刚讲的这段往下接，挑一处他没讲透、你又真想弄明白的，像两个同事接着聊。"
        "直接说事，不复述他的原句，不加引号，不用‘你提到’‘你刚才说’起头。"
        "他亲口说过的才能当事实，没说过的用‘如果’来问。" + ("" if form else "只问一件事，十五到三十字。")
        + (f"已经问过的别再问：{'；'.join(asked[-4:])}。" if asked else "")
        + ("请用英语提问。" if english else "")
    )


def _add_usage(result, second):
    """换一句是多花的一次调用，用量和记录都算进这一轮。没等到结果时用量不完整，也照实记。"""
    second = second or {}
    first, extra = dict(result.get("usage") or {}), second.get("usage") or {}
    for key, value in extra.items():
        if type(value) is int:
            first[key] = (first.get(key) or 0) + value
    if "complete" in first or "complete" in extra:
        first["complete"] = first.get("complete") is True and extra.get("complete") is True
    result["usage"] = first
    result["workflow_trace"] = [*result.get("workflow_trace", ()), *second.get("workflow_trace", ())]


def _off_script(answer: str) -> str:
    """模型不可用时也能确定的非作答。只认短而明确的话，带实质内容的照常按回答处理。"""
    text = answer.strip()
    # “没有实现X，而是……”这类是在讲方案，不是撇清归属。
    if len(text) > 80 or re.search(r"而是|但是?我", text):
        return ""
    # 长话里带一句“没写”多半是在讲实际做法，只认短的撇清。
    if len(text) <= 40 and disclaimer(text) == "all":
        return "correct_role"
    if _PREMISE.search(text):
        return "amend"
    if turn_rules.off_topic(text):
        return "refocus"
    return ""


def _off_script_response(intent, body, stage, question, catalog, target):
    out = _scope_response(body, stage, question, catalog, target, {"intent": "clarify_scope", "scope": False}, None)
    name = f"在「{target.name}」里，" if target else "在这段经历里，"
    line, label, move = {
        "correct_role": (f"好，这部分不记作你的工作。{name}你亲手做过或亲自核对过哪一步？", "更正分工", "clarify"),
        "amend": ("好，先核对前提。题目里哪一点和实际不符？当时实际是怎么做的？", "质疑前提", "clarify"),
        "refocus": (_PULL_BACK + re.sub(r"^好，[^。？！]*。", "", question.removeprefix(_PULL_BACK)), "拉回话题", "control"),
    }[intent]
    out.update(followup_question=line, next_step=line, next_action=move, control_label=label)
    out["decision"]["intent"] = intent
    return out


def switch_to(prompt, english=False, opener=_SWITCH):
    """换话题先应一声再问。"""
    return opener[english] + (" " if english else "") + prompt


def _missing_task(stage):
    return stage["id"] in interview_plan.PRACTICAL and not (stage.get("task_summary") or "").strip()


def can_invite(stage):
    return stage["id"] in interview_plan.PRACTICAL and bool(stage.get("lab_id")) and not _missing_task(stage)


def move_along(stage, following, english=False):
    """本人点了往下走：应一声，再带到下个环节。"""
    if _missing_task(following):
        lead = _MOVE_ALONG[english] + (" " if english else "")
        return lead, lead + interview_plan.NO_TASK[english]
    return hand_over(stage, following, _MOVE_ALONG[english], english=english)


def next_topic(stage, rows, question, *, english=False, knobs=None):
    """按钮换方向和开口换题用同一套挑法。"""
    return _next_topic(stage, rows, [*_questions_heard(rows), question], english, knobs=knobs)


# 开场那一问常由面试官自己出。它已经问过的，换个说法也不再当成新方向。
_ASKED_IN_OTHER_WORDS = {("match", "conflict"): "分歧|意见(?:不|有)|不合|争执|吵", ("match", "choice"): "两个(?:机会|选择)|同时(?:拿到|有)",
                         ("match", "feedback"): "提(?:过)?意见|反馈", ("match", "learning"): "陌生|怎么(?:开始)?学"}
# 问当时还有没有别的选择，说法很多，出现这几个词就算同一个方向。
_OTHER_OPTIONS = "取舍|否掉|方案|考虑过|备选|别的(?:做法|办法)"


def _next_topic(stage, rows, asked, english=False, *, knobs=None, fallback_sid=""):
    """换方向时取一个和问过的话不重样的提纲方向。源码题只有一段代码，不在本题里换汤。"""
    if stage.get("probe"):
        return None, None
    used = {(r.get("decision") or {}).get("topic") for r in rows if r.get("stage_id") == stage["id"]}
    pool = ranked(stage["id"], stage.get("profile") or {}, knobs)
    if fallback_sid and pool:
        pool = turn_rules.rotated(pool, fallback_sid)
    if english:
        # 英文句子的相邻字母大多相同，不能按重合比例判断，只看问没问过原句。
        texts = ENGLISH.get(stage["id"], {})
        return next(((topic, texts[topic]) for topic, *_ in pool
                     if topic in texts and topic not in used and not any(texts[topic] in q for q in asked)), (None, None))
    for topic, _, prompt in pool:
        same = _ASKED_IN_OTHER_WORDS.get((stage["id"], topic)) or (topic == "decision" and _OTHER_OPTIONS)
        if topic not in used and not (same and any(re.search(same, q) for q in asked)) and not _already_asked(prompt, asked):
            return topic, prompt
    return None, None


def _stage_questions(stage, rows, question):
    return [r["question"] for r in rows if r.get("stage_id") == stage["id"]] + [question]


def _move_on(body, stage, question, target, line="", *, following=None, switch=None, topic=None, english=False, pace="", said=""):
    """本人要求换题或点名另一个项目。不调用模型，下一问一定换掉。said是进下一环节前先应他的那句。"""
    out = _scope_response(body, stage, question, None, target, {"intent": "pivot", "scope": False}, switch,
                          line=line or following["opening"])
    out.update(control_label="换个项目" if switch else "换个方向", next_action="clarify")
    out["decision"].update(wording="stage_prompt" if following else "agenda", new_point=True)
    if topic:
        out["decision"]["topic"] = topic
    if pace:
        out["decision"]["pace"] = pace
    if following:
        _enter(out, stage, following, said or _MOVE_ALONG[english], line, english=english)
    return out


def manual_invitation(stage, following, turns, clock, turn_id, english):
    """手动转场也是一次操作，邀请和回执挂在这里，不借用上一答。"""
    question, asked, _ = interview_control.current_question(turns, clock["session_id"], stage)
    entry = _move_on(None, stage, question, None, following=following, english=english)
    entry.update(control_label="换到下一环节", question_id=asked, next_question_id=turn_id,
                 session_id=clock["session_id"], session_revision=clock["revision"],
                 answer_seconds=0, end_elapsed=clock["stage_start"], uncertainty="切换环节，不计作答。")
    return entry


def requested_stage(plan, stage, turns, question, body, pace, target=None):
    """按本场顺序处理明确的转场，跨段只接受紧接着的本人确认。"""
    if body.correction_of or getattr(body, "reclaim_of", None) not in (None, "probe"):
        return None
    stages, here = plan["stages"], pace["index"]
    english = plan["profile"].get("language") == "en"
    previous = next((t for t in reversed(turns) if t.get("session_id") == plan["session_id"]), {})
    offer = (previous.get("decision") or {}).get("stage_offer") if previous.get("stage_id") == stage["id"] and not previous.get("retracted") else None
    request = turn_rules.stage_request(body.answer, stages)
    choice = turn_rules.skip_choice(body.answer, request, offer) if offer else None
    if choice is not None and not request:
        request = turn_rules.StageRequest(offer, False)
    if not request:
        return None

    def name(item):
        return turn_rules.stage_name(item["id"], True) if english else item["title"]

    def notice(line):
        out = _scope_response(body, stage, question, None, target, {"intent": "clarify_scope"}, None, line=line)
        out["control_label"] = "确认环节"
        return out

    key = request.target
    index = here + 1 if key == "next" else next((i for i, s in enumerate(stages) if s["id"] == key), None)
    if choice is False:
        out = notice("Sure, let's finish this part first." if english else "好，咱们先把这一段聊完。")
    elif index is None:
        title = turn_rules.stage_name(key, english)
        out = notice(f"We didn't schedule {title}. Look for it under Edit stages when setting up your next interview."
                     if english else f"这场没安排「{title}」。下次准备面试时，可以在「调整环节」里找这项练习。")
    elif index == len(stages):
        out = notice("We're already in the last part." if english else "现在已经是最后一段了。")
    elif index == here:
        out = notice(f"We're already in {name(stage)}." if english else f"现在就是「{name(stage)}」环节。")
    elif index < here:
        title = name(stages[index])
        skipped = any(h["id"] == key and h["status"] == "skipped" for h in pace.get("history", ()))
        if skipped:
            out = notice(f"We skipped {title} earlier." if english else f"刚才已经跳过了「{title}」。")
        else:
            out = notice(f"We already covered {title}." if english else f"「{title}」刚才已经聊过了。")
    elif index > here + 1 and not choice:
        title = name(stages[index])
        between = (", " if english else "、").join(map(name, stages[here + 1:index]))
        out = notice(f"{title} is part {index + 1}. We still have {between} in between. Finish in order or skip ahead?"
                     if english else f"「{title}」排在第{index + 1}段，中间还有{between}。先按顺序聊完，还是直接跳过去？")
        out["decision"]["stage_offer"] = key
    else:
        out = _move_on(body, stage, question, target, following=stages[index], english=english)
        out["control_label"] = "切换环节"
        if index > here + 1:
            out["decision"]["skip_to"] = key
    if request.answered:
        _as_answer(out, body)
        out["decision"]["intent"] = "pivot"
        if not out.get("move_to"):
            out["next_action"] = "clarify"
    return out


def _change_response(body, stage, question, target, rows, following, english=False, knobs=None, pace=""):
    asked = _stage_questions(stage, rows, question)
    topic, prompt = _next_topic(stage, rows, asked, english, knobs=knobs)
    if prompt:
        return _move_on(body, stage, question, target, switch_to(prompt, english), topic=topic, pace=pace)
    if following:
        return _move_on(body, stage, question, target, following=following, english=english, pace=pace)
    return _move_on(body, stage, question, target,
                    "We've covered what I had for this part. Feel free to add anything."
                    if english else "这个环节能问的都问过了。还有想补充的可以接着说。", pace=pace)


_TALKED = frozenset({"resume", "design", "knowledge", "industry"})  # 能跟着他点的项目聊的环节


def _leave_code(body, stage, question, entry, following, pace, english):
    """源码题绑定了这段代码。他点名要聊别的项目，就把代码收起来，进下一环节接着聊那个。"""
    chosen = {"project_id": entry.project_id}
    if english or following["id"] not in _TALKED:
        return _move_on(body, stage, question, entry, following=following, switch=chosen, english=english, pace=pace)
    return _move_on(body, stage, question, entry, "咱们" + turn_rules.project_opening(entry, body.answer).removeprefix("好，"),
                    following=following, switch={**chosen, "stage_id": following["id"]}, pace=pace,
                    said=_CODE_AWAY[0] + (_SIMPLER[0] if pace == "easier" else ""))


def identify(body, stage, question, english):
    """单问身份留在原题。答完顺带问的，只把作答交给面试官。"""
    answer = guide.before_identity(body.answer)
    if answer is None:
        return body, None
    if answer:
        words = copy(body)
        words.answer = answer
        return words, None
    reply = guide.identity_reply(body.answer, english)
    line = guide.join(reply, guide.CONTINUE[english], english)
    out = _scope_response(body, stage, question, None, None, {"intent": "explain"}, None, line=line)
    out.update(control_label="确认面试官身份", uncertainty="本次对话不计作答。")
    out["decision"].update(reply=reply, explain={"kind": "other", "source": "general"})
    return body, out


def _fresh_question(out, turns, sid, stage, english):
    """改写后再查重，答疑和提示仍算原题。"""
    decision = out.get("decision") or {}
    text = out.get("followup_question") or ""
    if decision.get("stage_offer") or not re.search(r"[？?]", text):
        return
    # 本人要求重听，或明确拉回没答完的原题，不是在出新题。
    if decision.get("intent") in {"repeat", "supplement", "refocus", "style"} or text.startswith(_LATER):
        return
    if out.get("next_action") == "control" and decision.get("pace") and text == out.get("question"):
        return  # 只记下下一问的难易，当前这问还没答
    if decision.get("intent") == "rephrase" and (text.startswith(guide.SAY_AGAIN[english])
                                                or text.endswith(guide.core(out.get("question") or ""))):
        return
    rows = [r for r in turns if r.get("session_id") == sid and not r.get("retracted")]
    asked = [*_questions_heard(rows), out.get("question") or ""]
    if len(re.findall(r"[？?]", text)) > 1:
        kept = []
        for part in re.findall(r"[^？?]+[？?]?", text):
            if turn_rules.same_core(part, [*asked, *kept]):
                continue
            kept.append(part)
            if decision.get("pace") == "slower":
                break
        if any(re.search(r"[？?]", p) for p in kept):
            text = "".join(kept).strip()
            out["followup_question"] = out["next_step"] = text
    if not turn_rules.same_core(text, asked):
        return
    opener = out.get("lead_in") or decision.get("reply") or ""
    if not text.startswith(opener) or turn_rules.same_core(opener, asked):
        opener = ""
    if decision.get("help"):
        line = guide.narrowed(decision["help"]["level"], asked, english, sid, stage["id"])
    elif decision.get("explain") or out.get("next_action") in {"control", "finish", "answer"}:
        line = guide.CONTINUE[english] if out.get("next_action") not in {"finish", "answer"} else ""
    else:
        line = _distinct_prompt(stage, rows, out.get("question") or "", "", english=english, sid=sid,
                                run_only=bool(out.get("return_receipt_id")))
    fresh = guide.join(opener, line, english)
    decision.setdefault("held_back", []).append({"line": text[:160], "reason": "repeated_question"})
    decision.update(wording="stage_prompt", wording_reason="repeated_question")
    if not opener:
        decision.pop("basis_quote", None)
        if out.get("lead_in"):
            out["lead_in"] = ""
        if decision.get("reply"):
            decision["reply"] = ""
        out["evidence_ids"] = []
        if "context_summary" in decision:
            decision["context_summary"]["cited"] = []
    out["followup_question"] = out["next_step"] = fresh or _ENDING[english]
    if out.get("challenge_goal") == text:
        out["challenge_goal"] = fresh


def spoken_turn(out, original, words, english, plan, turns, stage):
    """保留他的整段原话，核对最后要说的每一句。"""
    decision = out.get("decision") or {}
    for holder, keys in ((out, ("followup_question", "next_step", "lead_in", "challenge_goal")), (decision, ("reply",))):
        for key in keys:
            if holder.get(key):
                clean = guide.honest(holder[key])
                holder[key] = clean or (guide.CONTINUE[english] if key in {"followup_question", "next_step"} else "")
    target = next((s for s in plan["stages"] if s["id"] == out.get("move_to")), stage)
    _fresh_question(out, turns, plan["session_id"], target, english)
    if words is not original:
        out["control_text" if out.get("control") else "answer"] = original.answer
        reply = guide.identity_reply(original.answer[len(words.answer):], english)
        for key in ("followup_question", "next_step", "lead_in"):
            if key in out:
                out[key] = guide.join(reply, out[key], english)
        decision["reply"] = guide.join(reply, decision.get("reply") or "", english)
    return out


async def respond(mission_id, plan, stage, turns, question, body, pace, last, generate, *, probe=None):
    english = plan["profile"].get("language") == "en"
    if plan.get("live") and _missing_task(stage) and not (last or {}).get("challenge_receipt"):
        return _scope_response(body, stage, question, None, None, {"intent": "clarify_scope"}, None, line=interview_plan.NO_TASK[english])
    words, fixed = identify(body, stage, question, english)
    if fixed:
        return fixed
    if words is not body:
        pace = {**pace, "identity": True}
    args = mission_id, plan, stage, turns, question, words, pace, last, generate
    out = await probe(_checked, *args) if probe else await _checked(*args)
    return spoken_turn(out, body, words, english, plan, turns, stage)


async def _checked(mission_id, plan, stage, turns, question, body, pace, last, generate):
    """想好这一轮说什么，出口之前再核一遍：话里默认他做过、说过的事，找不到出处就换成不默认的问法。"""
    shown: list = []

    async def noting(purpose, mission, instruction, evidence, **extra):
        shown[:] = evidence
        return await generate(purpose, mission, instruction, evidence, **extra)

    out = await _respond(mission_id, plan, stage, turns, question, body, pace, last, noting)
    if out.get("engine") != "openjiuwen" or stage["id"] == "questions" or plan["profile"].get("language") == "en":
        return out
    rows = active_records(turns, plan["session_id"])
    catalog = interview_catalog.catalog_for(plan, turns, plan["session_id"])
    said = [(r.get("question") or "", r["answer"]) for r in rows if (r.get("answer") or "").strip() and r["turn_id"] != body.correction_of] + [(question, body.answer)]
    own = [f"{p.name}：{p.contribution} 技术：{p.stack}。结果：{p.result} {p.quote}" for p in catalog.projects] or [catalog.claim]
    # 只有说明他做过什么的材料算出处。他这一轮的回答也在里面，那是说过的话，另按题目是不是假设来看。
    own += [turn_rules.evidence_text(e) for e in shown if re.fullmatch(r"cv|case|src|run|code\w*", e["id"])]
    await premises.settle(out, said, "\n".join(own), [*_questions_heard(t for t in turns if t.get("session_id") == plan["session_id"]), question])
    decision = out["decision"]
    if out.get("control") and decision.get("explain") and decision.get("held_back") and not decision.get("reply"):
        # 最后一次核对撤回了整句答复，不能另起一问。
        decision["reply"] = guide.UNSURE["other"][0]
        decision["explain"]["source"] = "none"
        out["followup_question"] = out["next_step"] = decision["reply"] + guide.CONTINUE[0]
        out["evidence_ids"] = []
    return out


def _link_answer(out, plan, stage, last):
    """答完就换环节，也要记清答的是哪段源码、哪次运行。"""
    if stage.get("probe"):
        out.update(scan_id=plan["material"]["scan_id"], probe_index=0, probe_id=stage["probe"]["probe_id"])
    if receipt := (last or {}).get("challenge_receipt"):
        out.update(return_receipt_id=receipt["attempt_id"], parent_turn_id=last["turn_id"])


async def _respond(mission_id, plan, stage, turns, question, body, pace, last, generate):
    """实时回复只接收受约束的动作和要播报的短句，评价留给复盘。"""
    sid = plan["session_id"]
    rows = active_records(turns, sid)
    if body.correction_of:
        if not any(t["turn_id"] == body.correction_of and not t.get("control") for t in rows):
            raise HTTPException(409, "只能更正本场有效回答")
        rows = [r for r in rows if r["turn_id"] != body.correction_of]
    receipt = (last or {}).get("challenge_receipt")
    following, actions, seconds = transition_options(plan, stage, rows, pace, receipt, body)
    stage = {**stage, "profile": plan["profile"]}  # 换方向时按岗位挑先后
    previous_check = (last or {}).get("source_check")
    online = get_settings().jiuwen_configured
    catalog = interview_catalog.catalog_for(plan, turns, sid)
    target = interview_catalog.target_for(catalog, stage)
    switch = None
    english = plan["profile"].get("language") == "en"
    if move := requested_stage(plan, stage, turns, question, body, pace, target):
        if not move.get("control"):
            _link_answer(move, plan, stage, last)
        return move
    refused = disconnected = False
    policy = plan.get("interaction_policy", "host-v1")
    interpret = policy in {"host-v2", "host-v3", "host-v4"}
    normal = not (receipt or previous_check or body.correction_of)
    # 本人点过“这是我的回答”，这段话就只按回答处理。
    reclaimed = bool(getattr(body, "reclaim_of", None))
    kinds = frozenset() if reclaimed else turn_rules.exchanges(body.answer)
    # 他在问、说不上来、想换个快慢：先从词面认，拿不准的留给模型在同一次调用里判断。
    knobs = pace.get("approach") or approach.Approaches()
    pending = (pace.get("probes") or {}).get("pending") or {}
    bluff = "board_id" in pending and pending.get("type") != "check"  # 这一问的前提是面试官故意说错的
    guided = bool(plan.get("live") and interpret and normal and stage["id"] != "questions"
                  and getattr(body, "reclaim_of", None) in (None, "probe") and not bluff)
    cue = guide.read(body.answer, question) if guided else guide.Heard()
    if bluff and normal and (wants := guide.read(body.answer, question)).pure:
        if wants.help or wants.pace:
            return (cross_check(body, stage, question, catalog, target, policy=policy, english=english) if wants.help
                    else keep_pace(body, stage, question, catalog, target, wants.pace, policy=policy, english=english))
        if wants.asks == "other":
            guided, cue = True, wants  # 请看原文不等于接受了题里的前提
    if guided and not (cue.asks or cue.answered) and "ask_employer" in kinds and turn_rules.asks_back(body.answer):
        cue = guide.Heard(asks="employer", question=body.answer.strip()[-200:])
    if cue.reword and pending.get("type") == "check":
        cue = replace(cue, reword=False)  # 没听懂的是代码跑出来的结果：照执行记录换两种说法，不交给模型改写，也不当成要提示
    elif cue.reword and (guide.reworded(turns, sid) or "ask" not in actions):
        # 换过一次还接不上，难住他的就不是措辞了，按要提示来带。到点了没时间再问一遍，也直接把关键的告诉他。
        cue = replace(cue, reword=False, help=cue.help or "hint")
    gear = tempo.after(tempo.state(turns, sid, knobs.value("level", 2)).gear, cue.pace) if plan.get("live") else tempo.STEADY
    tail = getattr(body, "final_segment_chars", None)
    if tail and not reclaimed and "wait" in turn_rules.exchanges(body.answer[-tail:]):
        kinds |= {"wait"}
    if normal and not reclaimed and turn_rules.paused_midway(body.answer):
        # 还没说完的话不能交给模型决定要不要往下问。前半句放回输入框，接着说就是同一段回答。
        return _model_control(body, stage, question, catalog, target, "wait", {}, policy=policy)
    if guided and not reclaimed and knobs.value("patience") == "long" and guide.trails_off(body.answer):
        # 他习惯停下来想。话还没落地就先等着，已经说的半句留在输入框里。
        out = _model_control(body, stage, question, catalog, target, "wait", {}, policy=policy)
        line = "Take your time, go on." if english else "不急，你接着说。"
        out.update(followup_question=line, next_step=line)
        out["decision"]["unfinished"] = body.answer
        return out
    if normal and not reclaimed and turn_rules.asks_repeat(body.answer):
        return _model_control(body, stage, question, catalog, target, "repeat", {}, policy=policy)
    # 特殊提问会借reclaim_of让实答不被当场控话；明说补上一问的不在此列。
    if normal and getattr(body, "reclaim_of", None) in (None, "probe") and turn_rules.supplements_previous(body.answer):
        earlier = next((r for r in reversed(active_records(turns, sid)) if not r.get("control") and r.get("answer")), None)
        if earlier:
            line = (f"Noted on the previous question. Back to this one: {question}" if english
                    else f"好，记在上一问了。现在这题：{question}")
            out = _scope_response(body, stage, question, catalog, target, {"intent": "supplement", "scope": False},
                                  None, line=line)
            out["control_label"] = "补充上一问"
            out["decision"].update(supplement_of=earlier["turn_id"], interaction_policy=policy)
            return out
    if target and normal and not reclaimed and not stage.get("probe"):
        intent = interview_control.spoken_scope(body.answer, catalog, target)
        if intent:
            if intent.get("responsibility"):
                switch = interview_control.responsibility_change(target, intent["responsibility"])
            if not intent.get("answered"):
                return _scope_response(body, stage, question, catalog, target, intent, switch)
            if switch:
                # 复合发言保留完整原答，在本次模型调用前就替换掉错误的职责。
                turns = [*turns, {"turn_id": "current-role", "session_id": sid, "stage_id": stage["id"],
                                  "decision": {"project_switch": switch}}]
                catalog = interview_catalog.catalog_for(plan, turns, sid)
                target = interview_catalog.target_for(catalog, stage)
    off_script = "" if reclaimed or not normal else _off_script(body.answer)
    if off_script and (not online or off_script == "refocus"):
        return _off_script_response(off_script, body, stage, question, catalog, target)
    mention = None
    if normal and not reclaimed and not switch and stage["id"] != "questions":
        # 自我介绍环节还没落到某个项目上，只认换题，不认点名和跟项目。
        projects = stage["id"] != "intro"
        here = [r for r in rows if r.get("stage_id") == stage["id"]]
        # “想问一下你们团队……评测吗”是反问，不是点名要谈项目。
        # “还是说更想聊聊什么场景下重试”是在问这题想听哪方面，也不是要换项目。
        if projects and "ask_employer" not in kinds and cue.asks not in guide.ABOUT_ASKING and (entry := turn_rules.requested_project(catalog, target, body.answer)):
            chosen = {"project_id": entry.project_id}
            if stage.get("probe"):
                if following:
                    return _leave_code(body, stage, question, entry, following, cue.pace, english)
            else:
                return _move_on(body, stage, question, entry, turn_rules.project_opening(entry, body.answer), switch=chosen, pace=cue.pace)
        if "topic" in kinds and "suggest_next" not in kinds and turn_rules.only_wants_change(body.answer):
            return _change_response(body, stage, question, target, here, following, english, knobs, cue.pace)
        entry = None if not projects or stage.get("probe") or kinds or cue.pure else turn_rules.mentioned_project(catalog, target, body.answer)
        if entry and entry.ownership == "confirmed":
            # 本人正在讲另一个项目，下一问跟着他走。
            mention = {"project_id": entry.project_id}
            turns = [*turns, {"turn_id": "current-project", "session_id": sid, "stage_id": stage["id"],
                              "decision": {"project_switch": mention}}]
            catalog = interview_catalog.catalog_for(plan, turns, sid)
            target = interview_catalog.target_for(catalog, stage)
    asked_actions = frozenset(actions)
    agenda = None
    adaptive = plan.get("live") and plan.get("agenda_policy", interview_agenda.POLICY_VERSION) == interview_agenda.POLICY_VERSION
    choices = {}
    inquiry = None
    routes = {}
    catalog_rows = [
        row for row in rows
        if not target or not (row.get("decision") or {}).get("project_id")
        or row["decision"]["project_id"] == target.project_id
    ]
    if premises := (pace.get("probes") or {}).get("false_premises"):
        catalog_rows = [row for row in catalog_rows if row["turn_id"] not in premises]
    standing = guide.standing(turns, sid, stage["id"]) if guided else guide.Standing()
    asked_id = standing.asked_id or (last.get("next_question_id") or last.get("question_id") or last["turn_id"] if last
                else interview_control.opening_question_id(stage)) if guided else ""
    chain = {*standing.ids, asked_id} - {""}  # 为了带他想原题换过几次问法，提示到第几级合起来算
    before = guide.given(turns, sid, chain) if guided else 0
    taught = bool(before or guided and guide.told(turns, sid, chain, "usual"))
    if taught and cue.help == "show" and cue.question and not cue.asks:
        cue = replace(cue, asks="usual", help="")
    runs = (pace.get("probes") or {}).get("runs") if guided and cue.asks == "check" else None  # 他问对不对的那段话能真跑一遍
    unidentified = False
    if runs and runs.get("among") and not runs["known"]:
        from proofpilot.domain import live_check

        # 没点名的先认一认说的是哪个函数，认不出来就不答应跑。
        about = await live_check.point(runs["question"], runs["answer"], runs["among"])
        unidentified = not about
        runs = {**runs, "about": about} if about else None
    # 说的是代码会怎么跑，又没有真跑过的那一句。只问了一句“对吗”，说的是上一答。
    told = {"question": question, "answer": body.answer} if cue.said.strip() else next(
        (r for r in reversed(catalog_rows) if (r.get("answer") or "").strip() and not r.get("control")), {})
    unrun = guide.code_claim(told.get("answer"), told.get("question") or "", unidentified or bool(stage.get("probe"))) if guided and not runs else ""
    strict = plan["profile"].get("style", "formal") != "coaching"
    # 压力面和说过“要提示我会开口”的人，等他开口再给。
    waits = plan["profile"].get("style") == "pressure" or knobs.value("offer") == "ask"
    talking = guided and stage["id"] not in interview_plan.PRACTICAL
    can_try = talking and online and stage["id"] not in guide.SHALLOW and not (switch or "topic" in kinds or _REASSIGN.search(body.answer))
    # 到了上限还可以补做一次，刚讲过一般做法的就不再留。
    told = [((t.get("decision") or {}).get("explain") or {}).get("kind") for t in turns if t.get("session_id") == sid and not t.get("retracted")]
    streak = turn_rules.point_streak(catalog_rows, stage["id"])
    limit = 2 if gear == tempo.SLOW or guide.clear_twice(catalog_rows, stage["id"]) else 3
    worn = streak >= limit
    trying = bool(can_try and "ask" in actions and guide.would_try(body.answer, cue))
    make_up = trying and streak <= limit and told[-1:] != ["usual"]
    out_of_tries = trying and worn and not make_up
    # 说了自己没想过，又问这种事一般怎么做：和开口要提示是一回事，答清这句，再请他用一次。
    asks_how = bool(guided and online and cue.asks == "usual" and guide.admits(body.answer))
    helps = talking and (cue.help or asks_how or not waits)
    # 到点了他还在问、还说不上来，不能一句不回就换环节。整场有余地就多留一轮，没有余地就把关键的一步先告诉他。
    ending = bool(talking and online and "ask" not in actions and following and following["id"] not in interview_plan.PRACTICAL)
    room = ending and _room_for_one_more(plan, stage, turns, rows, pace)
    level = 0
    if helps and not out_of_tries and ("ask" in actions or room):
        # 提示过一次还是接不上，就直接讲明白，不让他再猜第二回。只是在确认上次说的是哪一样的，照旧升一级。
        level = guide.next_level(before, stage["id"], tell=cue.help == "tell" or asks_how or before > 0 and bool(cue.help or cue.stuck),
                                 prefer=knobs.value("hint"), rows=rows,
                                 show=cue.help == "show", new_to_him=guide.blank(body.answer), last=room)
    adrift = guide.adrift(body.answer, question, cue) if talking and online else ""
    # 一开口就说不清楚、最后停在说不下去的地方，也是没答上来，不能应一句“这块我清楚了”。
    stranded = (guide.ends_lost(body.answer) or (body.answer[-120:] if guide.lost(body.answer) or guide.breaks_off(body.answer) else "")
                ) if ending and cue.answered and not (cue.asks or cue.help or cue.stuck) and stage["id"] not in guide.SHALLOW else ""
    closing = bool(ending and helps and not level and (cue.help or cue.stuck or stranded) and (not cue.asks or adrift)
                   and before < (guide.NARROW if stage["id"] in guide.SHALLOW and not cue.help else guide.EXAMPLE))
    style = (cue.style if cue.style != "easy" else "") or guide.style(turns, sid)
    easy = guided and (cue.style == "easy" or guide.eased(turns, sid))
    form = guide.form(knobs, style)
    posed = _waiting_for(turns, sid, question) if guided else question
    scene = SimpleNamespace(
        mission_id=mission_id, plan=plan, stage=stage, turns=turns, rows=catalog_rows, question=question, posed=posed, asked_id=asked_id,
        body=body, catalog=catalog, target=target, following=following, cue=cue, knobs=knobs, gear=gear, policy=policy,
        english=english, strict=strict, online=online, generate=generate, sid=sid, chain=chain, level=level, taught=taught, make_up=make_up, last=room, closing=closing,
        case=pace.get("case"), origin=standing.origin, style=style, easy=easy, form=form, half=False, runs=runs, unrun=unrun, unidentified=unidentified,
        recalled="", asking=adrift, fillers=guide.only_fillers(body.answer))
    if not online and cue.asks == "check" and not runs:
        out = _handed_back(scene, "explain", "check", {})
        if cue.answered:
            _as_answer(out, scene.body)
            out["next_action"] = "clarify"
        return out
    if scene.fillers:
        scene.level = guide.NARROW
        if bluff or not normal:
            return _handed_back(scene, "hint", "", {}, level=guide.NARROW)
        return await _accompany(scene, ("hint", ""))
    if out_of_tries and cue.pure:
        return await _accompany(scene, ("parting", ""))  # 只问做法，答完再换题
    # 猜了一句又说不会，也还是没答出来。
    guess = guide.guess(body.answer, question) if guided and online and (cue.help or cue.stuck) else ""
    empty = cue.pure or bool(guess) and guide.content(cue.said) - guide.size(guess) < 8
    let_go = guided and empty and not make_up and bool(cue.help or cue.stuck) and before > 0 and "ask" in actions and not level
    if let_go and cue.help and online and stage["id"] in guide.SHALLOW and not guide.told(turns, sid, chain, "method"):
        return await _accompany(scene, ("explain", "method"))  # 问的是他这个人，没有答案可讲，就告诉他这类题怎么讲
    if let_go:
        # 换题之前，他最后猜的那句、问的那句先回了。
        return await _accompany(scene, ("parting", "")) if guess else _let_go(scene)
    spoke = next((t for t in reversed(turns) if t.get("session_id") == sid and not t.get("retracted") and (t.get("decision") or {}).get("intent") != "wait"), {})
    hinted = ((spoke.get("decision") or {}).get("help") or {}).get("level")
    if adrift and level and (hinted or cue.help or cue.stuck) and not (receipt or previous_check or body.correction_of):
        # 他还在问这一步指哪个，自己也没底：先回他这句，再往前带一级。这时换题，他两头都接不上。
        scene.half = not cue.pure and not guide.only_asking(body.answer, question)
        return await _accompany(scene, ("hint", ""))
    if guided and cue.pure and cue.style and not (cue.asks or cue.help or cue.stuck or cue.pace):
        # 要先摆个情形的，这一题就得重新摆；别的问法只应一声，把原题再说一遍。
        return await _accompany(scene, ("slower", "")) if cue.style == "scene" and online and "ask" in actions else _restyled(scene)
    if guided and cue.pure and (move := _guide_move(cue, level, "ask" in actions, stage["id"] in interview_plan.PRACTICAL)):
        return await _accompany(scene, move)
    if "ask" in actions and not (receipt or previous_check or body.correction_of):
        if online and stage["id"] in {"resume", "design", "project", "knowledge", "industry"}:
            inquiry = active_inquiry(stage, catalog_rows)
            routes = inquiry.routes(stage, plan.get("context", {}).get("lens"))
            if ("counterexample" in routes and stage["id"] != "project"
                    and plan.get("counterexample_policy", "baseline") == "contrast-v1"):
                routes["counterexample"] = (
                    "找一个与已读实现的执行顺序相容、却能推翻他结论的具体条件。先后与完成时刻要准确。"
                    "只问这时他在本人职责内能看到什么、据此能确认哪一步，二选一。"
                    "若保证依赖未读到的约束，说明还缺哪项依据，问他如何核对，别让他猜队友模块的运行结果。"
                    "已覆盖这个条件就换一个还未解释的判断。"
                )
            actions.pop("ask")
            # 实战邀请与口述选择同时开放时，为原题条件和矛盾核对留位。
            # 两者都不同于泛问一个例子；控制动作始终保留。
            if "restore" in routes and len(actions) + len(routes) > 8:
                routes.pop("observe", None)
            if inquiry.probes[-2:] == ("observe", "observe") and len(actions) + len(routes) < 8:
                # 连问两次后不开放泛化追索。仍给本轮主动补证或更正保留独立入口。
                routes["new_evidence"] = "本人刚补充的新事实或更正有实质增量，只沿这条新依据问。"
            if adaptive:
                agenda = interview_agenda.restore(stage, rows, plan["profile"], target.project_id if target else None,
                                                  known=knobs, gear=gear)
                agenda.constrain(routes, seconds)
            else:
                tempo.constrain(gear, len(inquiry.probes), routes)
            actions.update(routes)
        else:
            choices = topic_choices(stage, rows, offline=not online, known=knobs)
            if not online and adaptive and stage["id"] in interview_agenda.TECHNICAL:
                agenda = interview_agenda.restore(stage, rows, plan["profile"], target.project_id if target else None,
                                                  known=knobs, gear=gear)
                choices = dict(zip(("topic_a", "topic_b"), agenda.options[:2], strict=False))
            if online and choices and stage["id"] == "match":
                # 招聘面的一次经历允许深入一层。澄清不占追问，也不重置已经问过的方向。
                # 已有旧版场次没有probe，普通ask同样计作一次深入。
                actions.pop("ask")
                prior = next(
                    (
                        r.get("decision") or {}
                        for r in reversed(rows)
                        if r.get("stage_id") == "match" and (r.get("decision") or {}).get("intent") == "ask"
                    ),
                    None,
                )
                if not prior or prior.get("topic"):
                    routes["observe"] = (
                        "只追刚讲的亲历，聚焦他做了什么判断或看到了什么。未参与、不知或已答清时另选方向。"
                    )
                    actions.update(routes)
            for choice, (_, scope) in choices.items():
                actions[choice] = "换个角度了解" + scope
    asked = [*([standing.origin["text"]] if standing.origin else []), *_stage_questions(stage, catalog_rows, question)]
    # 上一句只请他接着说，没有念题：要把真正在答的那一问告诉面试官。
    guiding = guide.back_to_origin(standing.origin) if standing.origin and (posed == question or standing.origin["text"] != posed) else ""
    if posed != question:
        guiding += guide.RESUMED.format(asked=guide.core(posed)[-120:])
    recall = None  # 案卷里和他刚说的是同一件事的那一条
    latest = next((t for t in reversed(turns) if t.get("session_id") == sid and not t.get("retracted")), {})
    # 他答了一段，又确认这一问想听哪一种、该怎么答：告诉他，请他把这题说完，不能一边说想听什么一边换题。连着问到第三次就照常往下走，时间到了的只等一次。
    enough = 1 if ending else 2
    just_told = len(told) >= enough and all(kind in guide.ABOUT_ASKING for kind in told[-enough:])
    unsure = bool(guided and online and cue.aside and cue.asks in guide.ABOUT_ASKING and not just_told)
    out_of_time = ending and not room
    if unsure and ending and room:
        return await _accompany(scene, ("explain", cue.asks))
    if closing and normal:
        return await _accompany(scene, ("leave", ""))  # 时间到了他还说不上来：把关键的一步告诉他，再往下走。已经讲出来的照常算回答
    # 刚给过提示，他这一轮只是在确认说的是哪一样，还没用上。答清了让他接着想，这时换题，提示就白给了。
    confirming = bool(guided and online and hinted and "ask" in asked_actions and guide.awaits(body.answer)
                      and guide.size(cue.said) - sum(map(guide.size, guide.questions(body.answer))) < 20)
    # 这一轮正要告诉他一步怎么做，或者他没底、请你从简单的问起：先让他把这一步用上，不在同一句话里换题。刚讲过一次做法的不再等。
    smaller = cue.pace == "easier" and guide.wavers(body.answer)
    again = just_told or told[-1:] == ["usual"] == [cue.asks] or told[-2:] == ["term", "term"] == [cue.asks] * 2
    stay = make_up if trying else (
        confirming or bool(before and online and cue.asks in guide.TRY_AGAIN and not again and "ask" in asked_actions)
        or bool(talking and online and "ask" in asked_actions and cue.answered and (
            level and (cue.help or cue.stuck) or cue.asks == "usual" and told[-1:] != ["usual"] or smaller)))
    must_move = bool(
        online and normal and plan.get("live") and "ask" in asked_actions and not unsure and not stay and not cue.reword
        and (worn or turn_rules.has_nothing_more(body.answer, question) and not (cue.answered and (cue.asks or cue.stuck)))
    )
    fresh_topic = _next_topic(stage, catalog_rows, asked, english, knobs=knobs) if must_move else (None, None)
    if standing.origin and "counterexample" in routes:
        # 他是顺着提示想过来的，刚才已经带他看过那一步，不再退回去核对执行顺序。
        for name in (actions, routes):
            name.pop("observe", None)
    if stay:
        actions.pop("next", None)
    if (stay or cue.reword) and inquiry:
        for name in ("pivot", "tradeoff", "counterexample", *choices):
            actions.pop(name, None)
            routes.pop(name, None)
        routes["observe"] = actions["observe"] = ("他没听明白的那一处，换成平时说的话再问一遍。" if cue.reword
                                                  else "假如现在补做，先看什么？" if make_up and cue.asks != "usual"
                                                  else "他没底的那一处拆小，只问最先的一小步，用他说过的词问。" if smaller
                                                  else _ASK_AFTER_REPLY)
    if must_move:
        for name in ("ask", "observe", "new_evidence", "tradeoff", "counterexample", "repair", "restore"):
            actions.pop(name, None)
            routes.pop(name, None)
        fresh = fresh_topic[1] or (stage.get("probe") and "pivot" in actions)
        if not fresh and following:
            actions = {"next": "这个环节能问的已经问完，直接开始下一环节。"}
            routes, choices = {}, {}
        elif not {"pivot", "next", "finish", *choices} & actions.keys():
            actions["pivot"] = "换一个还没问过的方向。"
            routes["pivot"] = actions["pivot"]
    # 刚重播过一次就不再开放重播：第二次仍不清楚应说明范围或换具体例子，避免自动循环。
    # 显式重听是控制轮次，不进有效答投影，所以从本场最近一条记录判断；模型重播同样计入。
    just_replayed = ((latest.get("decision") or {}).get("wording_reason") == "interrupted_question")
    final_segment_chars = getattr(body, "final_segment_chars", None)
    # 上一句是答疑时，这次播报的是那句答疑，不能拿它的进度去截原题。
    answered_him = latest.get("control") and (latest.get("decision") or {}).get("explain")
    spoken = continued_question(
        question, () if body.correction_of else turns, sid, stage["id"],
        () if answered_him else getattr(body, "voice_playbacks", ())
    )
    locators = {}
    evidence = _facts(
        plan, stage, receipt, body.answer, final_segment_chars, locators=locators,
        turns=turns, session_id=sid, question=spoken,
    )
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
        if seconds > 15:
            actions["ask"] = "核对这次运行的判断依据或另一个边界。"
    if (
        not receipt
        and not previous_check
        and following
        and "invite" in actions
        and stage["id"] not in interview_plan.PRACTICAL
    ):
        evidence.append({"id": "task", "path": "下一项练习的公开题意", "excerpt": following["task_summary"][:480]})
    if online and plan.get("live") and following and not (receipt or previous_check or body.correction_of) and len(actions) < 8:
        actions["suggest_next"] = "仅当本人明确要求跳过当前环节时，提示本人切到下一个环节。不替本人确认或提交。"
    # 一句话里答了又问，或者说到一半卡住：答的那一半照常算数，同一次调用里先回应再往下问。
    # 到点了，最后停在“这一步我卡住了”上，也不能只应一声“记下了”。
    half = bool(cue.answered and (asks_how or not cue.asks and (cue.stuck or cue.help or stranded)) and level)
    if half and online and not (receipt or previous_check or body.correction_of or must_move and not (cue.help or asks_how) or seconds <= 15 and not room):
        # 说到一半开口要提示：先把缺的那一步带到，话照常留作回答。
        scene.half = True
        return await _accompany(scene, ("hint", ""))
    asks, aside = cue.asks, cue.aside or (cue.said if half else "")
    # 话里带着问句，词面定不下来是不是在问你：同一次调用里，请面试官先找出他还等着回的那一句，回了它再往下说。考点问够了要换题、到点了要换环节，都一样。
    # 请你换个说法的那一句不用回，照着换就是了。
    his_asks = [q for q in guide.questions(body.answer) if not (guide.asks_reword(q) or guide.wants(q))] if guided and online and not (cue.pure or aside or closing) else []
    awaiting = guide.awaits(body.answer) if his_asks else ""  # 话就停在问句上，一定得回
    likely = guide.sorts(awaiting, question) if awaiting else []
    if stranded and not awaiting and not (cue.pure or aside or closing):
        his_asks, awaiting, likely = [stranded], stranded, ["做法"]
    if aside or his_asks:
        # 换说法、讲题意，都是先回他那一句；他也没说要换环节、要再想想。摆出来选，面试官会把“他在问”当成另一条路，后面的话就断了。
        # 明说没听清、请再说一遍的，还得能把原题重说一次。
        for name in (*(() if "repeat" in kinds else ("rephrase",)), *({"suggest_next", "wait"} - kinds)):
            if len(actions) > 1:
                actions.pop(name, None)
    if guided and online and not (cue.pure or aside) and ("ask" in asked_actions or room):
        # 没带问号的，把答疑和引路一并开放，由面试官听完再定。
        if not his_asks and guide.may_ask(body.answer) and (not must_move or guide.size(body.answer) <= 40):
            actions["explain"] = "他整段都是在问你，没有作答。先回答他，再把原题递回去。"
        if not must_move and level and guide.may_be_stuck(body.answer, question):
            actions["hint"] = "他整段都是说不上来，没有作答。把题缩小到一步，再问这一步。"
            level = scene.level = guide.next_level(before, stage["id"], tell=before > 0, prefer=knobs.value("hint"), rows=rows, new_to_him=guide.blank(body.answer))
    sources = {}
    delegated = False
    replay = False
    how, restricted = "", bool(receipt or previous_check)
    if online:
        context = {} if restricted else plan.get("context", {})
        code_ref = next((item for item in evidence if item["id"] == "code"), None)
        enabled = plan.get("evidence_mode", "bounded") == "bounded" and os.getenv("STUDIO_EVIDENCE_SELECTION") == "1"
        previous_reads = sum(1 for row in turns if row.get("session_id") == sid and
                             ((row.get("decision") or {}).get("context_summary") or {}).get("mode") == "delegated")
        selection_reason = "direct"
        if enabled and previous_reads >= 2:
            selection_reason = "session_limit"
        elif enabled and seconds <= 15:
            selection_reason = "near_end"
        elif (enabled and not restricted and code_ref and not body.correction_of
                and target and target.ownership == "confirmed" and not switch):
            selection_reason = "no_distinct_reference"
            # 回复和职责等必读材料优先，给矛盾核对预留一份历史原答。
            available = 8 - len(evidence) - int(bool(inquiry and inquiry.anchor))
            more = interview_catalog.additional_references(
                target, [spoken, body.answer], json.loads(code_ref["excerpt"]).get("位置"),
                min(2, available), locators=locators,
            )
            reserve = pace.get("reserve_selection")
            if more and reserve and not await reserve():
                more = []
                selection_reason = "session_limit"
            evidence.extend(more)
            delegated = bool(more)
            if delegated:
                selection_reason = "selection_complete"
        if (case := pace.get("case")) and not restricted:
            # 往期、画像、其余代码和岗位说明都交给案卷，装得下就全给。
            shelf = case.shelf(target, evidence, locators)
            evidence.extend(shelf.evidence()[: max(0, 8 - len(evidence))])
            if normal and not (must_move or body.correction_of or english or half or cue.help or cue.stuck):
                recall = _recalled(shelf, evidence, rows, spoken, body.answer)
        prepared = select_context(
            catalog_rows,
            question=spoken,
            answer=body.answer,
            slots=0 if restricted else 8 - len(evidence),
            prefix=context.get("prefix", ()),
            handoff=context.get("handoff", ()),
            anchor=inquiry.anchor if inquiry else None,
        )
        evidence.extend(prepared.evidence)
        sources = prepared.sources
        if "reconcile" in routes and (not inquiry or not inquiry.anchor or sources.get("h1") != inquiry.anchor):
            # 相似度检索找到的h1不能冒充追问起点。无有效旧话时只准针对当前回答继续。
            routes.pop("reconcile")
            actions.pop("reconcile")
        instruction = _guidance(stage, following, actions, seconds, rows)
        if interpret and not restricted:
            prior = [state for state in interview_policy.goal_states(plan, turns)
                     if state["state"] not in {"unasked", "asked"} and
                     (not state.get("project_id") or (target and state["project_id"] == target.project_id))]
            brief = [{"方向": s["label"], "状态": s["state"], "已答": s["attempts"]} for s in prior[-5:]]
            if brief:
                instruction += "已经记录的考察目标：" + _compact_fact(brief) + "。尊重拒谈和更正，已核实的条件不再次追问。"
            instruction += ("" if form == "whole" else "每次只问一个问题。") + "先明确需要新核实的证据；已有答案如果足够就转向，不要换个说法重复问。"

        if delegated:
            instruction += (
                "需要对照本题主张和同版实现。找到反例就只追问原主张依赖的条件。"
                "未读到足以判断的约束时明确尚未核实，不能把片段没有出现某操作当成整个项目缺少该操作。"
                "源码只解释实现，不证明个人归属，不扩大到实际线上结果。"
            )
        if goal := stage.get("objective_ref"):
            instruction += f"本环节目标是{goal['label']}。{goal['signal']}。"
            if agenda and not agenda.depth:
                instruction += "就本题目标接住他刚才的判断，先变一个与目标直接相关的条件。不要把岗位要求说成本人做过的事情。"
        if agenda:
            instruction += agenda.guidance()
            prior_angles = [
                (t.get("decision") or {}).get("target_label") for t in catalog_rows
                if not t.get("control") and t.get("stage_id") != stage["id"]
            ]
            covered = list(dict.fromkeys(angle for angle in prior_angles if angle))[-4:]
            if covered:
                instruction += "先前环节已提出这些角度，不再复述：" + "、".join(covered) + "。"
        if normal and not english and (past := list(dict.fromkeys(guide.core(r["question"])[-40:] for r in rows if r.get("question") and not r.get("control")))[-12:]):
            instruction += "这场问过、他也答过的，换个说法也不再问：" + "；".join(past) + "。"
        if not restricted:
            instruction += prep.brief(stage, following, actions) + tempo.guidance(gear) + (how := knobs.guidance(stage) + guide.manner(knobs, style, easy))
        instruction += guiding
        if cue.aside:
            instruction += guide.RUN_BRIEF if runs else guide.UNRUN_BRIEF if unrun and cue.asks == "check" else (f"他答完以后又问了一句：“{cue.question}”。"
                                                         + (guide.NO_TIME if out_of_time and cue.asks in guide.ABOUT_ASKING
                                                            else guide.ask_brief(cue.asks, strict=strict, hinted=taught, himself=guide.personal(stage["id"], cue.question, question))))
        elif awaiting:
            instruction += (f"他的话停在这里，在等你回：“{awaiting}”。" + (guide.NAME_BRIEF if guide.wants_name(body.answer) else "")
                            + (guide.NO_TIME if out_of_time and likely == ["题意"] else "")
                            + ("他说的是代码会怎么跑，没有真跑过。他等你说对不对，reply就只说这句还没核过，不说对也不说错；line也不把他说的结果当成事实。" if unrun else ""))
        elif cue.reword:
            instruction += guide.PUT_IT_PLAINLY
        elif half:
            instruction += guide.HALF_BRIEF.format(said=body.answer[-120:], how=guide.HALF_HOW[level])
        if helped := guide.last_help(turns, sid, chain) if guided else None:
            instruction += f"这道题你提示过他：“{helped['followup_question'][:160]}”。他现在是接着提示说的，已经用上提示里的内容就别再考一遍。"
        elif (latest.get("decision") or {}).get("explain") and latest.get("control"):
            instruction += f"他刚才问了你一句，你答的是：“{latest['followup_question'][:160]}”。他现在是听完以后来作答的。"
        if "suggest_next" in actions:
            instruction += "明确要求换环节时选suggest_next，留给本人确认。只想换个问题时仍在本环节转向。"
        if target and not restricted:
            # 每道题先锁定对象。分工只以目录里该项目的本人陈述为准，其他项目与队友实现只能作假设。
            # 自我介绍讲的是整个人，不限定在某个项目上。
            instruction += ("这是自我介绍，顺着他刚讲的经历问，不必拉回某个项目。" if stage["id"] == "intro"
                            else f"本题问的是「{target.name}」。")
            if catalog.same_names:
                instruction += "目录中有同名项目，以编号区分，不按名字合并。"
            if target.corrected and target.ownership == "confirmed":
                instruction += "本人已更正分工。此前归属已失效，严格按cv中的新职责提问，不问队友实现。"
            if target.ownership == "teammate":
                instruction += "本人已说明这部分由队友负责，只问本人可控的部分，不问该实现。"
            elif target.ownership == "excluded":
                instruction += "本人已排除这个方向，改问岗位情境或其他项目。"
            instruction += "岗位说明只用于选题，不能当作本人做过；涉及个人分工时引用cv中本题项目。"
        if "reconcile" in routes and inquiry and inquiry.anchor and sources.get("h1") == inquiry.anchor:
            instruction += "把起点h1与新回答对照。只有同一条件下的两句说法仍然矛盾，才用reconcile。"
        elif sources:
            instruction += "h编号由检索找出，只有本轮明确说是同一项目才可串联引用。不同项目不引，关联不明先核实。"
        if final_segment_chars and not restricted:
            instruction += (
                "结合完整回答，按听写末段判断他现在是否还要时间。前段请求思考后已经继续回答，就接着回答的内容交流。"
            )
        if spoken != question:
            instruction += (
                "题面仅含已确认播完的部分。对方可能看过屏幕原题，不预设他听完或完全不知情；必要时先核对理解。"
            )
            if just_replayed:
                instruction += "刚重播过一次。这次说明范围或换个具体例子，不要再重播原题。"
        if context.get("handoff"):
            instruction += (
                "上轮交接仅限本人选定的原话。若当前回答在补充这件事，把两次回答放在一起，"
                "只问新信息仍不能解释的一处联系；项目不同或本人更正时不沿用旧前提。"
                "对方要求回忆时，点出选中片段里的核心动作，不猜其余经历。"
            )
        elif not rows and not restricted and not context.get("prefix"):
            instruction += "没有上轮交接记录。若对方问起此前面试，说明看不到旧回答，接着问一个本次档案里的具体问题。"
        if lens := LENSES.get(context.get("lens")):
            instruction += f"本场可从这个角度提问：{lens}。结合当前角色和回答，已说清就不再重复。"
            if context.get("angle") == "contrast":
                instruction += "本次练对照。围绕本人举的例子，问一个能区分两种解释的条件，不预设做过对照实验。"
            elif context.get("angle") == "limit":
                instruction += "本次练边界。只看这份依据能支持到哪一步，别要求他为没有观察的结果作证。"
        if getattr(body, "concise_questions", False) and form not in {"whole", "scene"}:
            instruction += "优先简明，一次问一个点。保留项目名、条件和版本，必要时先用一句话说明范围。"
        if getattr(body, "speech_uncertain_words", ()):
            instruction += "本轮有未确认的听写内容。涉及归属、数字或否定等关键信息时先核对。"
        if english:
            instruction += "请用英语说话和提问。"
        if ((last or {}).get("decision") or {}).get("intent") == "rephrase":
            instruction += "刚才已按对方要求换过一次问法。本轮只根据当前回答判断。若他已经说明做法，请接着讨论或转场，除非再次明确要求重述。"
        if previous_check:
            instruction += "只引用run中的本题执行记录，不推断未测输入的运行结果。"
        if receipt:
            if receipt.get("verification") == "unverified":
                instruction += "这次执行暂不能验证，只能讨论验证思路，不能声称通过、失败或获得了帮助。"
            elif receipt.get("help_kind") != "applied":
                instruction += "没有采纳依据，禁止称助手修改了代码。"
            instruction += "本次回场唯一依据是run，evidence_ids只能引用run。不要把未覆盖的假设场景说成压测或线上发生过的事实。若已说明边界就选next。"
        if normal:
            instruction += (
                "追问只能建立在本人本轮回答、本题项目材料写明的事，或他早先亲口说过的话上。没出现过的组件、做法、数据、经历不能当成发生过，"
                "他说起另一件事时，不说没关系、跑题，顺着他说的问也行。没问过的题不说重述。"
                "他说会、可以、打算怎么做的是设想，不能问成已经做完了；他没说发生过的，先问有没有。"
                "他说不、没有的事不能反过来问。题面写明的条件不再问，追问不能比上一问更浅。"
            )
            if make_up:
                instruction += guide.MAKE_UP
            elif gaps := turn_rules.exposed_gaps(body.answer):
                instruction += "他自己暴露的缺口：“" + "”“".join(gaps) + "”。优先追这里，闲话不追。"
            elif can_try and not trying and not must_move and guide.opens_short(body.answer) and not guide.did_another_way(body.answer):
                instruction += guide.MAKE_UP
            if any(e["id"] == "case" for e in evidence):
                instruction += (
                    "case里有他往期说过的话和补充的资料。和他刚说的是同一件事时，优先拿来问：对得上就从那儿往深问一层，前后说法不一样就摆出两句请他说说。"
                    "不是同一件事就不提。旧话只当他说过的话，不当成已证实的事；用了就把case写进evidence_ids。"
                )
        if recall:
            instruction += recall["brief"]
        if mention:
            instruction += f"他现在讲的是《{target.name}》。顺着他这段话追问，不指出他换了项目，也不问他想聊哪个。"
        if must_move:
            instruction += "这个考点已经问够了，不能再围绕这些问句追：" + "；".join(asked[-3:]) + "。"
            if fresh_topic[1] and not english:
                instruction += (f"下一问换到这个方向：“{fresh_topic[1]}”。意思不变，先用半句话接住他刚说的，"
                                "再落到他讲过或材料里写明的一件具体的事上问。")
            else:
                instruction += "换一个没问过的方向。"
        if body.correction_of:
            instruction += "刚才问句里的前提和旧答都不能作证。仅根据本轮更正后的动作，问一个他亲自处理过的例子。"
        if inquiry and not make_up:
            instruction += ("" if form == "whole" else "只留一个回答点，") + "不问已能从原话直接读出的结论。"
            if inquiry.probes:
                instruction += "从起点到本题已尝试的追问依次是" + "、".join(inquiry.probes[-5:]) + "。"
                instruction += (
                    "只在新依据能区分两种结果时沿原问题深入。换措辞、再加假设或索要同一缺失记录都不算新方向。"
                    "已说明不确定并保留待核对状态，就不要再问能不能确定。若回答新增条件，下一问必须利用该条件。"
                )
            if inquiry.after_pivot:
                instruction += "刚换了话题。接着实际经历聊，不要再给假设。不要替他编当时的动机或后续动作。"
            elif "tradeoff" in routes:
                instruction += "明确做了选择却没解释再问取舍。有过强断言才试它的适用范围。"
            elif "repair" in routes:
                instruction += (
                    "核对刚才原题的条件。注意哪一个量变了、哪一个保持不变、哪一步在前。"
                    "本人重复一个已给出的处理规则且没有新增依据，选pivot，换一个尚未讨论的方向。"
                    "本人新举的条件与提问条件不同时，先指出两者差别，只问新依据能否区分它们。"
                    "只有原条件被弄反或风险仍在，才用restore对照两个具体条件。不要只把原题换个问法。"
                    "明确承认没覆盖才请他现场处理。已经解决、没参与或拒谈就转向，不再加一层假设。"
                )
            elif "counterexample" not in routes:
                instruction += "刚才已经请他处理过这个缺口。给出具体办法就收住，不要再叠加假设。"
            if stage["id"] == "resume" and ("counterexample" in routes or inquiry.after_pivot):
                instruction += "尽量沿着本人能观察到的过程提问。可以推演本人主动提出的具体方案，不要把已明确无法回答的经历改问成假设。"
                if context.get("lens") == "verification" and context.get("angle", "example") == "example":
                    instruction += "让他用自己手上的一个真实例子还原判断过程。"

        can_replay = spoken != question and "rephrase" in actions and not body.correction_of and not just_replayed
        # 要说他对、说他错，得有另一次独立的判断。问他自己的想法和经历没有对错，不判。
        judging = not (runs or unrun) and not guide.personal(stage["id"], aside, question) and (asks == "check" if aside else bool(his_asks and guide.guess(body.answer, question)))
        looking = asyncio.create_task(_second_look(spoken if posed == question else guide.core(posed) + spoken, body.answer, evidence)) if judging else None
        exchange = kinds - {"answer_term", "rephrase", "scope"} if his_asks else kinds  # 问题意、问词义的，由面试官从原话里找，不再另判一遍
        try:
            result = await generate(
                "live_turn",
                mission_id,
                instruction,
                evidence,
                mode="interview",
                session_id=sid,
                question=spoken,
                answer=body.answer,
                live_medium=body.interaction_mode,
                **({"interpret_exchange": True, "allowed_exchanges": sorted({*exchange, "answer"})}
                   if interpret and not restricted and exchange and not aside else {}),
                **({"exchange_schema": "v3"} if policy in {"host-v3", "host-v4"} and not restricted and exchange and not aside else {}),
                **({"aside": aside[-400:]} if aside else {"listen": True, **({"awaiting": likely} if awaiting else {})} if his_asks else {}),
                **({"read_answer": True} if guided else {}),
                **({"manner": how} if how else {}),
                history=prepared.history,
                **({"allow_question_replay": True} if can_replay else {}),
                **(shelf.wire(evidence, prepared, [spoken, body.answer], must={"h1"} if "reconcile" in routes else ()) if case and not restricted else {}),
                candidates=[{"action": k, "eligible": True, "detail": v} for k, v in actions.items()],
                **({"prior_refocus": True} if inquiry and inquiry.refocused else {}),
                budget={"total_timeout_s": 10, **({"max_tool_calls": len(evidence) - 1} if delegated else {})},
            )
        except HTTPException as exc:
            # 模型不可用时，能确定的更正、质疑和跑题仍按本意处理；其余回答照旧提示重试。
            if looking:
                looking.cancel()
                looking = None
            if off_script:
                return _off_script_response(off_script, body, stage, question, catalog, target)
            disconnected = bool(pace.get("identity") and exc.status_code in {503, 504})
            if exc.status_code != 502 and not disconnected:
                raise  # 服务连不上、太忙、额度用完，照实说。502是这一句说得不成格式或没过核对，用准备好的问法接着问
            result = {"action": "next", "line": "", "engine": "local" if disconnected else "openjiuwen", "workflow_trace": [],
                      "usage": {"mode": "openjiuwen", "usage_complete": False}}
            refused = True
        shown = result.pop("casefile", None)
        if case and not restricted:
            shelf.unfold(evidence, shown)
            if recall:
                held = next(e for e in evidence if e["id"] == recall["group"])
                if recall["text"] not in held["excerpt"]:
                    held["excerpt"] += "\n" + recall["text"]  # 额度里没装下，但已经写在提示里给他看过
        action = result.pop("action")
        line = guide.honest(result.pop("line"))
        reply, clarity = result.pop("reply", "") or "", result.pop("clarity", "") or ""
        waiting, sort = awaiting or result.pop("waiting", "") or "", guide.ASKED.get(result.pop("asks", "") or (likely[0] if awaiting and (reply or unrun) else ""), "")
        result.pop("waiting", None)
        if his_asks and not sort and not kinds and guide.only_asking(body.answer, question) and not guide.guess(body.answer, question):
            sort = "other"
        if his_asks and not sort:
            # 没有谁等着回，回应里却写着一个问句：那才是他这一轮想问的，后面那句是又起的一问，或者只剩半句。
            line, reply = guide.asked_instead(reply) or line, ""
        if not english:
            line = turn_rules.as_supposed(turn_rules.to_the_point(line), _spoken_facts(stage, catalog, target, catalog_rows, body.answer),
                                            result.get("basis_quote") or "", body.answer, question)
        bridge = result.pop("bridge", "")
        if his_asks and sort:
            aside, asks = waiting if turn_rules.quoted(waiting, [body.answer]) else his_asks[-1], sort
            unsure = asks in guide.ABOUT_ASKING and not just_told
        if can_replay and action in {"repeat", "explain_term"}:
            replay = action == "repeat"
            action = "rephrase"
            if replay:
                line = question
        if recall and result.get("evidence_ids") and turn_rules.draws_on(line, recall["text"], f"{spoken}\n{body.answer}"):
            recall["used"] = True  # 用没用上由原文判断，模型漏写出处就补上
            result["evidence_ids"] = list(dict.fromkeys([*result["evidence_ids"], recall["group"]]))
        # 还不到时候就想转场，不值得让整轮作废。原话照收，下面由后端接着问。
        refused = refused or (action in {"next", "finish", "invite", "oral"} and action not in actions)
        cited = cited_first = result.get("evidence_ids")
        if refused:
            result = {k: result[k] for k in ("engine", "model", "usage", "sdk_version", "workflow_trace", "prompt_version")
                      if k in result}
            action, line, delegated, result["evidence_ids"] = "", "", False, []
        elif action not in actions:
            raise HTTPException(502, "本轮回复选择了未开放的操作")
        elif action == "new_evidence" and "reply" not in (cited or ()):
            raise HTTPException(502, "新线索必须来自本次回答")
        elif action == "reconcile" and not {"h1", "reply"}.issubset(cited or ()):
            raise HTTPException(502, "核对前后说法必须同时引用追问起点和当前回答")
        elif delegated:
            used = set(result.get("retrieval_used_ids") or [])
            required = {e["id"] for e in evidence if not e["id"].startswith("code")}
            available_ids = {e["id"] for e in evidence}
            if (not required < used or not used <= available_ids or len(used) >= len(evidence)
                    or not set(cited or ()) <= used):
                raise HTTPException(502, "取证结果缺少必读内容或引用了未读取的实现。")
        if not refused and (not cited or not set(cited).issubset({item["id"] for item in evidence})):
            raise HTTPException(502, "回复必须引用本轮实际提供的材料")
        if action == "rephrase" and (aside or not replay and result.get("interaction") in {"answer", "role_answer", "answer_employer", "amend_answer"} and "ask" in asked_actions):
            action = "ask"  # 他问的那句已经由reply回了，或者他就是在答题。这句是一句追问，和别的追问一样核对
        if action in {"explain", "hint"}:
            kind = "" if action == "hint" else cue.asks or ("employer" if "ask_employer" in kinds else "other")
            chosen = {**result, "reply": reply, "line": line, "second": await _looked(looking, asks)}
            if guide.not_answering(body.answer, action):
                return _handed_back(scene, action, kind, chosen, level=level, locators=locators, evidence=evidence)
            # 他说了自己的内容，不能当成只是在问。话留作回答，回应照说。
            return _keep_as_answer(scene, action, kind, chosen, level, clarity=clarity)
    else:
        result = {"engine": "local", "workflow_trace": [], "usage": {"mode": "local_outline"}, "evidence_ids": []}
        bridge = reply = clarity = ""
        action, line = _local(stage, following, actions, rows, receipt)
        if action == "ask" and choices:
            # 每次消费一个未使用的提纲方向。通用提问不与提纲交替，否则会与已问方向同义重叠。
            action = next(iter(choices))
        elif action == "ask" and stage["id"] in TOPICS and not (receipt or previous_check or body.correction_of):
            # 离线提纲已经问完。进入下一项已确认的安排，或留给本人决定是否结束。
            if following:
                action, line = "next", following["opening"]
            else:
                action, line = "finish", "本环节的问题已经问完了。还有什么想补充的吗？"
    interaction = result.pop("interaction", None)
    if aside and not (his_asks and interaction in {"role", "role_answer", "amend", "amend_answer"}):
        interaction = "answer"
    duty = result.pop("duty_quote", None)
    # 工作流总会带这个字段，空着也算没给依据。
    basis = result.pop("basis_quote", None)
    foreign = _foreign_words(catalog, target) if stage["id"] != "intro" else set()  # 自我介绍讲的是整个人，说到哪个项目都不算串
    if online and normal and result.get("evidence_ids"):
        # 他念的是这一轮给过他的代码，只是没报出处，不能当成编的拦下。
        result["evidence_ids"] = turn_rules.cite_code(
            line, evidence, result["evidence_ids"],
            _spoken_facts(stage, catalog, target, catalog_rows, body.answer, evidence, result["evidence_ids"]))
    rest = guide.size(cue.said) - sum(map(guide.size, his_asks))
    only = (asks in guide.ABOUT_ASKING or his_asks and asks in {"other", "term", "usual"}) and guide.only_asking(body.answer, question)
    if asks and (only or rest < 20 and (clarity == "几乎没说" and (cue.asks or asks != "nod" and reply) or his_asks and unsure and reply or awaiting and rest < 6 and asks != "nod" and reply)):
        # 词面上剩了几个字，面试官听来他只是在问。不算一次作答。
        return _handed_back(scene, "explain", asks, {**result, "reply": reply, "line": line, "second": await _looked(looking, asks), "asking": aside},
                            locators=locators, evidence=evidence)

    if his_asks and unsure and ending and room and reply:
        # 到点了，可他还在问这题指什么，后面时间也够：告诉他，请他说完再走。
        return _keep_as_answer(scene, "explain", asks, {**result, "reply": reply, "line": "", "asking": aside}, 0, clarity=clarity)

    def basis_for(text, quote, cited, said):
        # 假设不需要借他的话作证。引错的原话也不能写进记录。
        if turn_rules.scenario(text) and not turn_rules.quoted(quote, _sources(stage, target, evidence, cited, said)):
            return None
        return quote

    def unusable(text, quote, cited, said, *, closing=False, fresh=False):
        """播出去之前的核对：说了他没讲过的事、和问过的重样，或者根本不是在问。返回不能用的原因。"""
        if english:
            if _HAN.search(text):
                return "language"
            if "?" not in text:
                return "no_question"
            known = f"{_spoken_facts(stage, catalog, target, catalog_rows, said, evidence, cited)}\n{question}"
            if any(word in text.casefold() and word not in known.casefold() for word in foreign):
                return "other_project"
            if not _SUPPOSE.search(text) and _made_up(text, known, foreign, said, english):
                return "unsupported_premise"
            return "repeated_question" if _echo(text, asked) else ""
        if recall and recall["used"] and recall["group"] == "job":
            facts_in = turn_rules.beside_posting(text)  # 引岗位要求的那半句不是在说他做过什么
        else:
            facts_in = text
        if reason := turn_rules.unfounded(
                facts_in, _spoken_facts(stage, catalog, target, catalog_rows, said, evidence, cited), foreign, said):
            return reason
        if not closing and target and turn_rules.carried(
                text, turn_rules.project_terms(catalog).get(target.project_id, ()), said,
                "\n".join([*(r.get("answer") or "" for r in catalog_rows if r.get("stage_id") == stage["id"]),
                           *([recall["text"]] if recall and recall["used"] else [])]), question):
            return "carried_term"
        if _MISHEARD.search(text) and not getattr(body, "speech_uncertain_words", ()):
            return "misheard"
        if _HANDBACK.search(text):
            return "handback"  # 让对方挑话题不是追问
        if not re.search(r"[？?]|说说|讲讲|聊聊|谈谈|[说讲]一下|举个?例", text):
            return "no_question"
        if closing and not (fresh_topic[1] and not english and not _already_asked(text, asked)
                            and (same_topic(text, fresh_topic[1]) or fresh_topic[0] == "decision" and re.search(_OTHER_OPTIONS, text))):
            return "closed_point"  # 问够了要换考点。说的不是后端给的那个方向，就用准备好的问法
        # 沿用已有的重问机会。其余近似问句在出口直接换本地问法。
        before = [r.get("question") or "" for r in rows]
        if (turn_rules.rehashes(text, asked) or turn_rules.rehashes(text, before, 0.8)) and turn_rules.same_core(text, [*before, question]):
            return "repeated_question"
        if not fresh and quote is not None and not turn_rules.quoted(quote, _sources(stage, target, evidence, cited, said)):
            return "unverified_quote"
        return ""

    async def again(reason, rejected="", said=""):
        """这句不能播，就把原因告诉模型请它换一句。换来的也要过同样的核对，不过才轮到提纲。"""
        if disconnected:
            return None
        said = said or body.answer
        material = [{**e, "excerpt": said[:3000]} if e["id"] == "reply" else e
                    for e in evidence if e["id"] in {"reply", "cv", "scope", "src"}]
        guidance = _guidance(stage, None, {"ask": ""}, seconds, rows) + (
            f"本题问的是「{target.name}」。" if target and stage["id"] != "intro" else "")
        guidance += guiding
        # 上一问没播完时，这里同样只给他听到的那一段。
        heard = [*asked[:-1], *([spoken] if spoken else [])]
        second = None
        try:
            async with asyncio.timeout(_SECOND_TRY_SECONDS):
                second = await generate(
                    "live_turn", mission_id, _another_way(guidance, reason, rejected, heard, english, form) + ("" if restricted else tempo.guidance(gear)) + how, material,
                    mode="interview", session_id=sid, question=spoken, answer=said,
                    live_medium=body.interaction_mode, history=prepared.history[-2:], **({"manner": how} if how else {}),
                    candidates=[{"action": "ask", "eligible": True, "detail": "接着他刚讲的这段，问一处还没讲清的。"}],
                    budget={"total_timeout_s": 10},
                )
        except (TimeoutError, HTTPException):
            pass
        _add_usage(result, second)
        if not second or second.get("action") != "ask":
            return None
        text, cited = guide.honest(second.get("line") or "").strip(), second.get("evidence_ids") or []
        text = text if english else turn_rules.as_supposed(
            turn_rules.to_the_point(text), _spoken_facts(stage, catalog, target, catalog_rows, said), second.get("basis_quote") or "", said, question)
        if not cited or not set(cited) <= {e["id"] for e in material}:
            return None
        quote = basis_for(text, second.get("basis_quote"), cited, said)
        same = interview_agenda.normalized_question(text) == interview_agenda.normalized_question(rejected)
        problem = "repeated_question" if same and reason != "unverified_quote" else (
            unusable(text, quote, cited, said)
            or ("unverified_reference" if interview_agenda.unsupported_reference(stage, text, evidence, cited) else ""))
        if problem:
            held.append({"line": text[:160], "reason": problem})
            return None
        # 引号是给人看的，念出来就成了背他的原话。
        return re.sub(r"[“”「」『』]", "", text), cited, quote

    held: list[dict] = []  # 拦下来没播的话，和当轮一起存，事后查得到拦得对不对
    swapped = False
    # 时间到了只剩转场或邀请时，下面把模型的选择改判成追问，也不能再多问一轮。
    can_ask = bool({"ask", *routes, *choices} & actions.keys())
    # 等待、重述、换环节都要本人开口提过，实答不能被它们收走。
    asked_for = {"wait": {"wait"}, "rephrase": {"rephrase", "answer_term", "scope", "repeat", "amend"},
           "suggest_next": {"suggest_next", "topic"}}.get(action)
    if normal and online and asked_for and not kinds & asked_for:
        # 选了“重说题意”，说出来的却常常是一句好好的追问。中文下面有逐条核对，过得了就照用。
        swapped = english or action != "rephrase"
        action, replay, refused = "ask", False, refused or not can_ask
    if "amend" in kinds and interaction == "answer" and len(body.answer) <= 30 and _CHALLENGE.search(body.answer):
        # 整句只是在纠正问题的前提，记成作答会让复盘拿它打分。
        interaction = "amend"
    elif interaction in {"answer", "role_answer"} and len(body.answer) <= 80 and "role" in kinds and _REASSIGN.search(body.answer):
        # 明说分工记错了的话，不能只当成一次作答，否则材料里的归属一直是错的。
        interaction, duty = "role", body.answer
    elif "ask_employer" in kinds and turn_rules.asks_back(body.answer):
        # 整句就是在问对方公司，模型判成别的也不改。
        interaction = "ask_employer"
    if interpret and normal and not aside and interaction != "answer" and interaction not in kinds and (interaction or not kinds):
        # 模型想把实答当控制话，不认。它给控制话配的问句也跟着作废。
        swapped = swapped or interaction is not None
        interaction = "answer"
    answered_change = interpret and not (receipt or previous_check or body.correction_of or switch) and (
        interview_control.answer_then_change(body.answer)
        or (interaction in {None, "answer", "answer_term", "answer_employer", "amend_answer", "role_answer"}
            and turn_rules.trailing_change(body.answer))
    )
    if answered_change:
        # 用户已经完成回答，换题仅改变下一问。到达转场边界仍按原时间安排。
        interaction = "answer"
        if "ask" in actions or routes or choices:
            action = "pivot" if "pivot" in routes else "ask"
            requested_topic, line = _next_topic(stage, catalog_rows, asked, english, knobs=knobs)
            if not line and following:
                action = "next"  # 本人要往下走，这个环节又没有新方向，就直接带进下一环节
            line = switch_to(line, english) if line else following["opening"] if following else (
                "That's all I had for this part. Is there anything you'd like to add?" if english
                else "这部分想问的都问过了。还有要补充的吗？")
            result["evidence_ids"] = []
        elif following and "next" in actions:
            action, line = "next", following["opening"]
        elif "finish" in actions:
            action, line = "finish", ("That's all for today. Is there anything you'd like to add?" if english
                                      else "本场就到这里。还有要补充的吗？")
    if interpret and not (receipt or previous_check or body.correction_of or switch or answered_change):
        # 转场是主持人的决定。没有本人换题请求，不能因模型选择topic抹去实答。
        if (interaction == "topic" and action in {"next", "finish"} and "ask" not in actions and not routes
                and not interview_control.requests_topic_change(body.answer)):
            interaction = "answer"
        if policy == "host-v4":
            if interview_control.user_change_only(body.answer):
                interaction = "topic"
            if (interaction == "role_answer" and target and not stage.get("probe") and stage["id"] != "intro"
                    and interview_control.duty_only(body.answer, duty)):
                interaction = "role"
        if interaction == "role" and len(body.answer) > 80 and not _REASSIGN.search(body.answer):
            # 一大段实答里顺带提到分工，整段仍是作答。
            interaction = "role_answer"
        if interaction == "role" and stage["id"] == "intro" and not rows and target and target.contribution:
            interaction = "role_answer"
        if interaction in {"scope", "repeat", "wait"}:
            control = {"scope": "clarify_scope", "repeat": "repeat", "wait": "wait"}[interaction]
            return _model_control(body, stage, question, catalog, target, control, result, policy=policy, english=english)
        if (interaction in {"role", "role_answer"} and target and not stage.get("probe")
                and isinstance(duty, str) and duty.strip() and duty in body.answer):
            switch = interview_control.responsibility_change(target, interview_control.own_words(body.answer, duty))
            if interaction == "role":
                return _model_control(body, stage, question, catalog, target, "correct_role", result, switch, policy=policy)
        if interaction in {"decline", "topic", "amend", "ask_employer", "rephrase"}:
            if interaction == "ask_employer":
                later = any(s["id"] == "questions" for s in plan["stages"][pace["index"] + 1:])
                line = ("这个先记着，后面专门留了时间给你问，到时候我对着岗位说明答你。咱们先把刚才那题聊完。" if later
                        else "这个我手上没有信息，得问招聘方。咱们先把刚才那题聊完。")
                if (latest.get("decision") or {}).get("intent") == "ask_employer":
                    line = "这个也记下了，一起放到后面说。刚才那题你先讲讲。" if later else "这个我也答不上来，见面时一起问。刚才那题你先讲讲。"
            topic = None
            if interaction in {"topic", "decline"} and (
                action != "pivot" or _already_asked(line, asked)
                or turn_rules.unfounded(line, _spoken_facts(stage, catalog, target, catalog_rows, body.answer))
            ):
                topic, line = _next_topic(stage, catalog_rows, asked, english, knobs=knobs)
                if not line and following:
                    out = _move_on(body, stage, question, target, following=following, english=english)
                    out.update({k: result[k] for k in ("engine", "model", "usage", "sdk_version", "workflow_trace", "prompt_version")
                                if k in result})
                    out["control_label"] = "暂不讨论" if interaction == "decline" else "换个方向"
                    out["decision"].update(interaction=interaction, interaction_policy=policy, refusal_closed=interaction == "decline")
                    return out
                line = switch_to(line, english, _LET_GO if interaction == "decline" else _SWITCH) if line else (
                    "Let's leave that there. Is there another piece of work you'd like to talk about?" if english
                    else "这个方向就到这里。还有哪一件你愿意聊的工作？")
            if interaction == "amend" and _CHALLENGE.search(body.answer):
                # 本人指出问题里有他没说过的东西：上一问作废，只接着他真正讲过的话问。
                earlier = next((r["answer"] for r in reversed(catalog_rows)
                                if not r.get("control") and (r.get("answer") or "").strip()), "")
                second = await again("amend", question, earlier) if online and earlier else None
                follow = second[0] if second else turn_rules.grounded_question(earlier, asked, sid)[0]
                if not follow:
                    topic, follow = _next_topic(stage, catalog_rows, asked, english, knobs=knobs)
                line = "抱歉，那句是我问偏了，不算数。" + (follow or "你实际做过的是哪一步？")
            elif interaction in {"amend", "rephrase"}:
                known = _spoken_facts(stage, catalog, target, catalog_rows, body.answer) + question
                if english and _HAN.search(line) or _made_up(line, known, (), "", english):
                    line = _RESTATE[interaction][english]
            exchange = _model_exchange(body, stage, question, target, interaction, line, result, policy=policy)
            if interaction == "amend" and _CHALLENGE.search(body.answer):
                # 旧问句已经作废，下一段回答要记在新问句名下。
                exchange["next_action"] = "clarify"
            if topic:
                exchange["decision"].update(topic=topic, wording="agenda")
                exchange["evidence_ids"] = []
            if interaction in {"topic", "decline"} and following and "next" in actions and not routes and "ask" not in actions:
                _enter(exchange, stage, following, (_LET_GO if interaction == "decline" else _MOVE_ALONG)[english], english=english)
                exchange["evidence_ids"] = []
                exchange["decision"].update(wording="stage_prompt")
                exchange["decision"].pop("topic", None)
            return exchange
        if interaction in {"answer", "answer_term", "answer_employer", "amend_answer", "role_answer"}:
            if action == "wait" or replay:
                # 已有实质回答，不能用不推进的等待或旧题重播吞掉原话。
                action, replay, refused = "ask", False, refused or not can_ask
                line = "Which concrete result would you check that against?" if english else "关于刚才的做法，你会用哪个具体结果核对？"
    if online and target and target.project_id in line:
        line = line.replace(target.project_id, f"「{target.name}」")
    failed_check, moving, reworded = "", must_move, ""
    # 他说的是另一件事：先记下，把原题原样再问一遍，不冲他，也不把新题说成重述。
    pulled = bool(online and normal and not english and not answered_change and not must_move and _OFF_TOPIC.search(line))
    if pulled:
        line, basis = _LATER + guide.core(posed.removeprefix(_LATER)), None
        action, result["evidence_ids"], refused = "ask" if can_ask else action, ["reply"], refused and not can_ask
    asking = not pulled and action in {"ask", "pivot", *routes, *choices}
    if refused and not answered_change:
        failed_check = "action_not_allowed"
    elif english and swapped and not answered_change:
        failed_check = "swapped"
    elif online and normal and asking and not answered_change:
        moving = must_move or action == "pivot" or action in choices
        if interview_agenda.unsupported_reference(stage, line, evidence, result["evidence_ids"]):
            pass  # 交给下面的题面引用核对处理
        elif swapped and not turn_rules.scenario(line):
            failed_check = "swapped"
        else:
            basis = basis_for(line, basis, result["evidence_ids"], body.answer)
            failed_check = unusable(line, basis, result["evidence_ids"], body.answer, closing=must_move, fresh=moving)
            if moving and not turn_rules.quoted(basis, _sources(stage, target, evidence, result["evidence_ids"], body.answer)):
                basis = None  # 另起一题不必有依据，但编出来的不能记成他说过的话
        if failed_check == "carried_term":
            moving = False  # 换出来的问法仍接着本人这段话，不借机跳去别处
        elif failed_check == "no_question":
            moving = True
    # 他问的是题意，题还没答完。说清楚就停下等他，不管面试官想好了怎样的下一问。问的是题里的词，后面那句又不能用，也一样。
    apply_it = bool(taught and aside and asks in guide.TRY_AGAIN and can_ask and not (answered_change or must_move))
    only_told = bool(apply_it or unsure and (failed_check or must_move or asking or action == "next") and "ask" in asked_actions
                     or can_ask and failed_check and asks == "term" and reply
                     # 讲到一半问一般怎么做，也是刚告诉他，先让他用上再换题。他已经讲清了的照常往下走。
                     or can_ask and not out_of_tries and (must_move or action == "pivot" or action in choices) and his_asks and asks == "usual" and reply and clarity != "讲得具体" and told[-1:] != ["usual"])
    if only_told:
        # 答完让他继续。提示过的那道题，留下通过核对的问句让他试一次。
        if line and failed_check:
            held.append({"line": line[:160], "reason": failed_check})
        if not apply_it or failed_check or not asking or interview_agenda.unsupported_reference(stage, line, evidence, result["evidence_ids"]):
            line, basis, result["evidence_ids"] = "", None, ["reply"]
        action, failed_check, moving, must_move, refused = "ask", "", False, False, False
    stuck = normal and can_ask and not cue.asks and (cue.stuck and helps or (
        clarity == "几乎没说" and guide.heard_as("stuck", body.answer, question) == "stuck"))
    if stuck and asking and not failed_check and interview_agenda.unsupported_reference(stage, line, evidence, result["evidence_ids"]):
        failed_check = "unverified_reference"
    if stuck and failed_check:
        # 问句没过核对，仍然带他想原题，不能当成这一题讲清了。
        fallback = {**result, "line": "", "reply": ""}
        if cue.answered:
            out = _keep_as_answer(scene, "hint", "", fallback, guide.NARROW, clarity=clarity)
        else:
            out = _handed_back(scene, "hint", "", fallback, level=guide.NARROW)
        out["decision"].update(wording_reason=failed_check, held_back=[{"line": line[:160], "reason": failed_check}])
        return out
    if only_told:
        pass
    elif online and normal and failed_check and moving:
        held.append({"line": line[:160], "reason": failed_check})
        if not must_move and can_ask and asking and (second := await again(failed_check, line)):
            # 它想换个方向，那句话却不能用。他刚讲的还热着，就接着往下问，不拿一道不相干的提纲题顶上。
            line, result["evidence_ids"], basis = second
            action, reworded, failed_check, moving = "ask", failed_check, "", False
    elif online and normal and not moving and not pulled and not answered_change and (not refused or can_ask):
        problem = failed_check
        if asking and not problem:
            if interview_agenda.unsupported_reference(stage, line, evidence, result["evidence_ids"]):
                problem = "unverified_reference"
            elif _echo(line, [*asked, *(row["question"] for row in rows)]):
                problem = "repeated_question"
        if problem:
            held.append({"line": line[:160], "reason": problem})
        if problem and (second := await again(problem, line)):
            line, result["evidence_ids"], basis = second
            action, failed_check, reworded = "ask", "", problem
    if failed_check:
        follow, clause, topic_key = None, None, None
        if stage["id"] == "intro" and not english and can_ask:
            # 刚听完自我介绍，“这个做法”指不出是哪件事。点明聊哪个项目。
            follow = next((q for q in (turn_rules.first_question(catalog, body.answer),) if q and q not in asked), None)
        if not follow and (not refused or can_ask):
            if not moving and not english:
                follow, clause = turn_rules.grounded_question(body.answer, asked + _questions_heard(rows), sid)
            if not follow:
                topic_key, follow = _next_topic(stage, catalog_rows, asked, english, knobs=knobs, fallback_sid=sid)
                if follow:
                    follow = _acknowledge(_ASIDE, body.answer, len(rows), english, question) + (" " if english else "") + follow
                moving = True
            if not follow and not english and not must_move and not following:
                # 源码题没有提纲可换，一句问法被拦下不等于这个环节问完了。
                follow, clause = turn_rules.grounded_question(body.answer, asked, sid)
        result["evidence_ids"] = ["reply"] if clause else []
        basis = clause or ""
        if follow:
            action, line = "ask" if "pivot" not in routes or not moving else "pivot", follow
            if topic_key:
                must_move = True
        elif "invite" in actions and "next" not in actions:
            # 下一步是动手题。先问他愿不愿意，不能直接把人带进去。
            action, line = "invite", _TRY_IT[english]
        elif following:
            action, line = "next", following["opening"]
        else:
            action, line = "finish", ("We've covered what I had for this part. Is there anything you'd like to add?" if english
                                      else "这个环节能问的都问过了。还有想补充的吗？")
    signal = result.pop("answer_signal", None)
    refocused = result.pop("refocused", False)
    refusal_closed = result.pop("refusal_closed", False) is True
    probe = action if action in routes else None
    if probe:
        action = "ask"
    topic = None
    wording = "agenda" if answered_change else "stage_prompt" if failed_check or not online else "generated"
    if failed_check and probe != "pivot":
        probe = None
    if answered_change and action == "ask":
        topic = requested_topic
    if action == "wait":
        # 等待不会推进题面。给听者的确认与控制信号一致，避免播出另一道不计入作答的问题。
        line = "Take your time." if english else "你慢慢想。"
        wording = "stage_prompt"
    if action == "finish" and wording == "generated" and re.search(r"[？?]", line) and not re.search(r"补充|\badd\b", line):
        # 时间到了还起一个新话题，和旁边的“结束并查看复盘”对不上。
        line, wording = _ENDING[english], "stage_prompt"
    if action in choices:
        topic, scope = choices[action]
        action = "ask"
        if not online:
            line, wording = scope, "agenda"
    guard = None
    if pulled:
        wording = "stage_prompt"
    if action == "ask" and wording != "agenda" and not failed_check and not pulled and not only_told:
        if interview_agenda.unsupported_reference(stage, line, evidence, result["evidence_ids"]):
            guard = "unverified_reference"
        distinct = _distinct_prompt(
            stage,
            rows,
            question,
            "" if guard else line,
            run_only=bool(receipt or previous_check),
            english=english,
            sid=sid,
        )
        if distinct != line:
            topic = None
            if agenda and agenda.next_option and not english and not refusal_closed:
                topic, distinct = agenda.next_option
            if guard:
                # 原回执仅记录实际引用，不能让未经核实的新问句沿用错误引文。
                result["evidence_ids"] = [e["id"] for e in evidence if e["id"] == "run"]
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
            "context_version": CONTEXT_VERSION,
            "source_turn_ids": list(dict.fromkeys(sources[key] for key in result["evidence_ids"] if key in sources)),
            "need": "discussion",
            "gate": "available" if "invite" in actions else "discussion",
            # 本题所指项目与材料版本落库，复盘与下一轮按同一编号回读。
            "project_id": target.project_id if target else None,
            "source_version": (target.version if target else catalog.source_version)[:40],
        },
    }
    if interpret:
        out["decision"]["interaction_policy"] = policy
        if interaction:
            out["decision"]["interaction"] = interaction
        if interaction in {"answer", "answer_term", "answer_employer", "amend_answer", "role_answer"} and action == "rephrase":
            # 请求解释某个术语时已经回答了实际问题，仍应保留用户的实答。
            out["decision"]["intent"] = "ask"
    if clarity in tempo.CLARITY and normal and not out.get("control"):
        out["decision"]["clarity"] = guide.heard_as(tempo.CLARITY[clarity], body.answer, question)
    if cue.style:
        out["decision"]["style"] = cue.style
    if cue.pace:
        out["decision"]["pace"] = cue.pace
    if switch:
        out["decision"]["project_switch"] = switch
    if action == "suggest_next" and following:
        out.update(control=True, control_label="请求换环节", answer="", next_action="control")
        line = ("We can move on to the next part. Confirm when you're ready. This question won't count as answered." if english
                else f"可以切换到「{following['title']}」。确认后再进入，当前问题不会计为作答。")
        out["next_step"] = out["followup_question"] = line
        out["decision"].update(control=True, wording="stage_prompt")
    if signal:
        out["decision"]["answer_signal"] = signal
    if agenda and action == "ask":
        out["decision"].update(agenda.decision(probe, signal, prompted_topic=topic))
    if plan.get("live"):
        offered = [e["id"] for e in evidence] if online else []
        inspected = list(dict.fromkeys(result.get("retrieval_used_ids", []))) if online else []
        read = inspected if delegated else []
        # 直送材料和自主读取分开计数。被本地题纲替换的问句不能沿用原模型引用。
        cited = result["evidence_ids"] if wording == "generated" else []
        out["decision"]["context_summary"] = {
            "mode": "delegated" if delegated else "direct" if online else "outline",
            "read": read, "read_count": len(read), "tool_calls": result.get("tool_calls", result.get("retrieval_tool_calls", 0)),
            "available": offered, "cited": cited,
            "direct_ids": [] if delegated else inspected,
            "not_read": [key for key in offered if key not in inspected],
            "stop_reason": ("scope_bound" if receipt or previous_check else
                            selection_reason if online else "offline"),
            "history_count": len(prepared.history) if online else 0,
            "excluded_project_turns": len(rows) - len(catalog_rows),
            "excluded_inactive_turns": sum(t.get("session_id") == sid for t in turns) - len(rows),
            "restricted_to_run": bool(receipt or previous_check),
        }
        if online and case and not (receipt or previous_check):
            told = shelf.receipt(shown, evidence, sources, cited, basis or "", line)
            out["decision"]["case_refs"] = told["case_refs"]
            if recall:
                used = recall["used"] and wording == "generated" and not out["decision"].get("reworded")
                out["decision"]["recall"] = {"id": recall["id"], "used": used}
                if used and (item := next((i for i in case.items if i.id == recall["id"].split("#")[0]), None)):
                    told["case_refs"][:] = [r for r in told["case_refs"] if r["id"].startswith("project:")] + [
                        {"id": item.id, "kind": item.kind, "title": item.title[:60]}]
            out["decision"]["context_summary"]["case"] = told["context"]
        if target and target.ownership == "confirmed" and not (receipt or previous_check):
            codes = [locators[k] for k in dict.fromkeys(cited) if k in locators] + (told["codes"] if online and case else [])
            if codes:
                out["decision"]["cited_code"] = codes
    if receipt:
        # 新版工作台才提供完整范围。旧记录只保留旧结果，不补造范围。
        keys = ("challenge_id", "task_version", "case_scope_id", "source_sha256", "run_id", "attempt_id")
        if receipt.get("verification") == "verified" and all(receipt.get(k) for k in keys):
            out["decision"]["execution_scope"] = {key: receipt[key] for key in keys}
            out["decision"]["help_kind"] = receipt["help_kind"]
    if len(spoken) < len(question):
        out["heard_chars"] = len(spoken)
    if must_move and action == "ask" and wording == "generated" and not topic:
        topic = fresh_topic[0]
    if topic:
        out["decision"]["topic"] = topic
    if probe and wording == "generated":
        out["decision"]["probe"] = probe
        if refocused is True and probe in {"observe", "restore"}:
            out["decision"]["refocused"] = True
    # 即使重复问句被本地提纲替换，本轮仍已执行拒谈后的pivot。
    if probe == "pivot" and refusal_closed and action == "ask":
        out["decision"]["refusal_closed"] = True
    if online and action == "ask" and wording == "stage_prompt":
        out["decision"]["wording_reason"] = failed_check or guard or "repeated_question"
    if reworded:
        out["decision"]["reworded"] = reworded
    if held:
        out["decision"]["held_back"] = held
    if basis and action == "ask":
        out["decision"]["basis_quote"] = basis[:120]
    if action == "ask" and (must_move or probe == "pivot" or topic):
        out["decision"]["new_point"] = True
    if mention:
        out["decision"]["project_switch"] = mention
    if replay:
        # 已读屏后的术语解释和本轮口头更正不能被原题覆盖。只有显式选择重播才用本地题面。
        out["decision"].update(wording="stage_prompt", wording_reason="interrupted_question", source_turn_ids=[])
    if body.correction_of:
        out["correction_of"] = body.correction_of
    _link_answer(out, plan, stage, last)
    if action == "invite":
        target = stage if stage["id"] in interview_plan.PRACTICAL else following
        out["challenge_goal"] = line
        out["challenge_mode"] = target["id"]
    opener, source = "", "general"
    if aside and online:
        kind = asks
        second = await _looked(looking, asks)
        opener, checked, source = _words(scene, "explain" if kind else "hint", kind,
                                   {"reply": reply, "line": line if apply_it else "", "evidence_ids": cited_first, "second": second, "asking": aside},
                                   0 if kind else level, evidence=evidence)
        if source == "run" and runs and runs.get("about") and not runs["known"] and stage.get("probe") and action == "ask":
            # 等另一个函数的结果时，不能拿屏幕上的代码替它下结论。
            line = next((pair[english] for pair in guide.VERIFY if not _already_asked(pair[english], asked)), None)
            line = line or guide.go_on(len(rows), before, english)
            wording = "stage_prompt"
            out.update(next_step=line, followup_question=line, evidence_ids=["reply"])
            out["decision"].update(wording=wording, wording_reason="pending_check")
        elif kind in {"check", "nod"} and unrun and action == "ask":
            # 对错还没核过，顺着他说的次数、返回值想出来的追问也不能留。请他说说是从哪看出来的，说过了就请他讲怎么验。
            line = next((pair[english] for pair in ((() if guide.shows_where(body.answer) else (guide.SHOW_ME_WHERE,)) + guide.VERIFY)
                         if not _already_asked(pair[english], asked)), line)
            wording = "stage_prompt"
            out.update(next_step=line, followup_question=line, evidence_ids=["reply"])
            out["decision"].update(wording=wording, wording_reason="not_run")
        elif kind in {"check", "nod"} and not guide.personal(stage["id"], aside, question) and guide.denies(reply) and not guide.denies(opener) and action == "ask" and wording == "generated":
            # 判断收回了，照着它想出来的追问也不能留。知道他还差哪一件就问那一件，不知道的请他自己说怎么验。
            follow = guide.missing_piece(second, english) or next((pair[english] for pair in guide.VERIFY if not _already_asked(pair[english], asked)), None) or (
                turn_rules.grounded_question(body.answer, asked, sid)[0])
            if follow:
                line, wording = follow, "stage_prompt"
                out.update(next_step=line, followup_question=line, evidence_ids=["reply"])
                out["decision"].update(wording=wording, wording_reason="verdict_withdrawn")
        if action == "next":
            opener = _nothing_asked(_only_reply(opener))
            if opener and kind in guide.ABOUT_ASKING:
                opener = guide.join(guide.without_invite(opener), guide.OUT_OF_TIME[english], english)
        elif kind in {"which", "method", "other"} and opener and action == "ask" and turn_rules.shared_run(line, opener) >= 6:
            line = ""  # 说清了想听什么，就不再拿同一句问一遍
        if kind:
            if not opener and (cue.asks or awaiting or kind not in {"nod", "other"}):
                # 他正等着回话，说不准也要当面说一声，不能当没听见。
                opener, source = guide.UNSURE["check" if kind == "nod" else kind][english], "none"
            if opener:
                out["decision"]["explain"] = _explained(scene, kind, source)
                if scene.recalled:
                    out["decision"]["recall"] = {"id": scene.recalled, "used": True}
                if action == "ask" and kind == "employer":
                    line = guide.go_on(len(rows), False, english)
                elif (apply_it or not line) and action == "ask" and kind in {*guide.ABOUT_ASKING, "term", "usual"}:
                    # 题还没答，请他接着说。这一轮之后问的仍是原来那道题。
                    line = _after_explanation(scene, kind, opener, checked)
                    out["decision"]["explain"]["back"] = True
                elif not line and action == "ask" and not re.search(r"[？?]", opener) and not guide.invites(opener):
                    # 只应了一声、没有往下问，他不知道该说什么。
                    line = turn_rules.grounded_question(body.answer, asked, sid)[0] or guide.go_on(len(rows), before, english)
                    out["decision"]["wording"] = "stage_prompt"
        elif opener and action == "ask":
            out["decision"]["help"] = {"level": level, "asked": bool(cue.help)}
        else:
            opener = ""  # 要换环节了，提示用不上
    if cue.style and not opener:
        opener = guide.STYLED[cue.style][english]  # 正好要换环节时也应一声，往后都照这样问
    if opener:
        out["decision"]["reply"] = opener
        if action != "next":
            out["followup_question"] = out["next_step"] = guide.join(opener, line, english)
    if action == "next":
        # 普通转场用接手面试官实际生成的问句。反问和离线开场使用约定题面，
        # 源码原题一字不改，保证投递档案的版本校验和实测可以对齐。
        fresh = ""
        if wording == "generated" and following["id"] not in {"project", "questions"} and prep.open_to(following, line):
            fresh = _first_question(line, english)
            if (not re.search(r"[？?]\s*$", fresh) or not suits(following["id"], fresh)
                    or _already_asked(fresh, [question, *_questions_heard(rows)])):
                fresh = ""  # 和刚说的“接下来聊什么”对不上，或者换了环节还问前面问过的，都等于没听
        picked_up = opener or _picked_up(
            "" if failed_check else bridge,
            _spoken_facts(stage, catalog, target, catalog_rows, body.answer, evidence, result["evidence_ids"]),
            foreign, body.answer, sum(bool(r.get("move_to")) for r in rows), english, question,
        )
        _enter(out, stage, following, picked_up, fresh, english=english)
        if not fresh:
            out["decision"]["wording"] = "stage_prompt"
    elif action in {"invite", "oral"} and stage["id"] not in interview_plan.PRACTICAL:
        out["move_to"] = following["id"]
    return out


# ---------------------------------------------------------------- 答疑、引路、换快慢


_ASK_AFTER_REPLY = "答清他确认的这一句，再问他有了这一步接着怎么做。"


def _guide_move(cue, level, can_ask, practical=False):
    """他没在作答时这一轮做什么。返回动作和答疑的种类。引路带到头、时间用完时返回空，照常往下走。"""
    if cue.asks:
        return "explain", cue.asks
    if cue.pace in {"easier", "harder"}:
        # 动手题只有一道，不能当场另出，就把原来这道说得更小一点。
        return ("slower" if practical else cue.pace, "") if can_ask else ("leave", "")
    if cue.reword and not cue.help:
        return "reword", ""  # 他说了听不懂又请你换个说法，先换说法，不当成不会
    if cue.help or cue.stuck:
        return ("hint", "") if level else ("leave", "") if not can_ask and not cue.stuck else None
    return ("slower", "") if can_ask else ("leave", "")


_GUIDE_LABELS = {"term": "问了个词", "check": "问说得对不对", "method": "问怎么答", "which": "确认问的是哪一种", "usual": "问一般怎么做", "past": "问上一场", "other": "问了一句",
                 "employer": "向招聘方确认", "hint": "要提示", "show": "想先听讲解", "stuck": "说不上来", "reword": "换个问法", "slower": "慢一点", "easier": "简单一点", "harder": "难一点"}
# 说到他本人的经历，才要核对有没有出处。讲通用道理时出现他没说过的词很正常。
_ABOUT_HIM = re.compile(r"你(?:们)?(?:当时|那时|之前|那会儿|原来|项目|做的|写的|用的|用了|做了|写了|的(?:代码|系统|项目|方案)|已经)")


def _fair(text, spoken, foreign, english):
    """去掉把没发生的事安到他头上的那几句。"""
    if english:
        return "" if _HAN.search(text) else text
    return "".join(part for part in guide.sentences(text)
                   if not (_ABOUT_HIM.search(part) and turn_rules.unfounded(part, spoken, foreign)))


def _strays(line, known, foreign, english):
    """递回去的那一问：不能把没说过的事安到他头上，也不能冒出一个谁都没提过的工具名。请他设想的说法不算编造。"""
    if english or _ABOUT_HIM.search(line):
        return bool(_made_up(line, known, foreign, "", english))
    named = {w.casefold() for w in re.findall(r"[A-Za-z][A-Za-z0-9_+#.-]+", line)}
    return any(w in line.casefold() for w in foreign if w not in known.casefold()) or any(w not in known.casefold() for w in named)


def _waiting_for(turns, sid, question):
    """他问清了题意，上一句只请他接着说。真正在等他答的是再前面那一问。"""
    for turn in reversed([t for t in turns if t.get("session_id") == sid and not t.get("retracted") and not t.get("control")]):
        if not ((turn.get("decision") or {}).get("explain") or {}).get("back") or guide.one_question(turn.get("followup_question")):
            break
        question = turn.get("question") or question
    return question


def same_topic(line, question):
    """两句问的是不是一件事：除了问话的虚词，至少共用一个两字以上的说法。"""
    def words(text):
        text = re.sub(r"刚才|当时|回到|问题|哪些?|什么|怎么|如何|有没有|是不是|考虑过?|别的|其他|自己|具体|这个|那个|你们?|我们?|咱们|的|了|吗|呢", " ", text)
        return {run[i:i + 2] for run in re.findall(r"[^\W\d_a-zA-Z]{2,}|[A-Za-z]{2,}", text) for i in range(len(run) - 1)}
    return bool(words(line) & words(question))


_POSTING = re.compile(r"岗位说明|招聘|JD|材料|公司背景|posting|job description|company background", re.I)
_EMPLOYER_TOPICS = (("team_size", r"多少(?:个)?人|几个?人|(?:团队|部门|组里?|公司)[^，。？]{0,8}多大|规模|how (?:big|many)"), ("mentoring", r"带教|导师|有人带|mentor"),
                    ("oncall", r"值班|on.?call"), ("pay", r"薪|待遇|工资|年终|福利|pay|salary"),
                    ("assessment", r"转正|考核|绩效|试用|probation"), ("hiring", r"几轮|招(?:聘|几|多少)|反馈|流程|rounds"),
                    ("onboarding", r"入职|新人|第一个月|onboard"), ("growth", r"晋升|发展|成长|grow"),
                    ("collaboration", r"协作|配合|合作|沟通|collaborat"), ("work", r"做什么|负责|日常|分工|day.to.day|responsib"))


_TOPIC_NAMES = {"team_size": "团队多大", "mentoring": "有没有人带", "oncall": "值班怎么排", "pay": "待遇", "assessment": "转正和考核", "hiring": "招聘流程", "onboarding": "入职后怎么安排",
                "growth": "怎么晋升", "collaboration": "怎么协作"}


def _from_employer(scene, asked, reply):
    """公司和岗位的事只有两种说法：材料里写了什么，或者不知道、见面时怎么问。返回要说的话和出处。"""
    from proofpilot.domain import interview_dialogue as dialogue

    english, profile = scene.english, scene.plan["profile"]
    company = (scene.plan["material"].get("dossier") or {}).get("company_context", "")
    if not english and (facts := dialogue.employment_facts(asked, profile["jd"], company)):
        message, source = facts
        return message, "none" if source == "unknown" else "material"
    material = f"{profile['jd']}\n{company}"

    def sourced(clause):
        if re.search(guide.JOB_TERMS, clause) and not dialogue.admits(clause):
            return clause.strip("，。；！,;! ") in material
        return bool(_POSTING.search(clause) or dialogue.admits(clause) or re.search(r"问(?!题)|请教|确认|见面|面试时", clause) or turn_rules.shared_run(clause, material) >= 4
                    or guide.size(clause) <= 4 and not re.search(r"放心|肯定|一定|保证", clause))

    text = guide.spoken_reply(reply)
    if not english:
        # 每一小句都要有出处：招聘信息里的原话，或者在说没写、见面时怎么问。一句话说到没出处的地方就停住。
        kept = []
        for sentence in guide.sentences(text):
            said = list(takewhile(sourced, re.split(r"(?<=[，。；！,;!])", sentence)))
            if any(dialogue.admits(c) or turn_rules.shared_run(c, material) >= 4 or re.search(r"问(?!题)", c) for c in said):
                kept.append(re.sub(r"[，,；;。！!\s]+$", "", "".join(said)) + "。")
        whole = "".join(kept)
        text = whole if guide.size(whole) == guide.size(text) or same_topic(whole, asked) else ""  # 去掉几句以后答非所问，就不用了
    numbers = set(re.findall(r"\d+", text)) <= set(re.findall(r"\d+", material))
    claims = [c for c in re.split(r"[,;!]|\.\s", text) if dialogue.vouches(c) and not dialogue.admits(c)] if english else ()
    if (text and numbers and bool(_HAN.search(text)) is not english and turn_rules.shared_run(text, material) >= 5
            and all(turn_rules.shared_run(c, material) >= 4 for c in claims)):
        if not _POSTING.search(text):
            text = ("The posting says: " if english else "岗位说明里写的是，") + text
        return text, "material"
    past = [t.get("followup_question") or "" for t in scene.turns if t.get("session_id") == scene.sid]
    if not english and dialogue.asks_work(asked) and (duty := dialogue.duties(profile["jd"])) and not any(duty in said for said in past):
        # 问的是进去做什么，职责就写在招聘信息里，先拿它回答。一起问的别的事没写，也要说一声。
        rest = next((_TOPIC_NAMES[key] for key, cue in _EMPLOYER_TOPICS if key in _TOPIC_NAMES and re.search(cue, asked)), "")
        return (f"{rest}，岗位说明里没写。职责写的是" if rest else "岗位说明里写的职责是") + f"{duty}。更细的安排没写，见面时可以再问。", "material"
    count = sum(((t.get("decision") or {}).get("explain") or {}).get("kind") == "employer" for t in scene.turns
                if t.get("session_id") == scene.sid)
    topic = dialogue.engineering_topic(asked) or next(
        (key for key, cue in _EMPLOYER_TOPICS if re.search(cue, asked, re.I)), "other")
    return dialogue.honest_unknown(text, topic, asked, material, past, count, english), "none"


def _guide_evidence(scene, kind, locators):
    """答疑和引路只带用得上的：他的分工、本题代码、他刚说的话。问公司时才带岗位说明。"""
    body = scene.body
    found = _facts(scene.plan, scene.stage, None, body.answer, None, locators=locators, turns=scene.turns,
                   session_id=scene.sid, question=scene.question)
    keep = {"cv", "scope", "src", "code", "example", "task", "reply"}
    if kind == "employer":
        keep = {"reply"}
    evidence = [e for e in found if e["id"] in keep]
    if kind == "employer":
        profile, dossier = scene.plan["profile"], scene.plan["material"].get("dossier") or {}
        for key, label, text in (("posting", "岗位说明原文", profile["jd"]),
                                 ("company", "公司背景，他自己提供的，不是公司承诺", dossier.get("company_context", ""))):
            if text:
                evidence.append({"id": key, "path": label, "excerpt": turn_rules.whole_sentences(text, 2800),
                                 "source_type": "job_posting" if key == "posting" else "self_declared"})
    return evidence


def _opening_words(scene):
    """这道题最早是怎么问的。提示过几次以后，当前题面已经是提示后的那句。"""
    if scene.origin:
        return scene.origin["text"]
    first = next((t for t in scene.turns if t.get("session_id") == scene.sid
                  and (t.get("next_question_id") or t.get("question_id")) == scene.asked_id
                  and ((t.get("decision") or {}).get("help") or {}).get("level")), None)
    return (first or {}).get("question") or scene.question


async def _looked(looking, asks):
    """他问说得对不对，就等那次独立的判断。只是等个点头的，多等一秒没有结果就不出声，不拖住他。"""
    if not looking:
        return None
    if asks != "nod":
        return await looking
    try:
        return await asyncio.wait_for(looking, 1)
    except TimeoutError:
        return None


# “咱们接着聊下一个”由换环节的那句来说，回他的话里不带。
_STEERS = re.compile(r"^(?:好的?|行|那么?|嗯)?[，,]?(?:(?:咱们|我们)?(?:接下来|接着|继续|往下)(?:咱们|我们)?(?:聊|说|看|讲|问)|换个(?:话题|方向|问题)|下一(?:个(?:问题|话题|环节)|题))"
                     r"|回到(?:刚才|原来|原题)|(?:留|放)(?:到|在)复盘|\b(?:let's (?:move|go|get)|moving on|back to (?:the|our))\b", re.I)


def _only_reply(text):
    kept = [s for s in guide.sentences(text) if not _STEERS.search(s)]
    return ("" if _HAN.search(text) else " ").join(kept)


# “先别管……”一场里说一次就够，再用到就从后半句说起。
_SET_ASIDE = re.compile(r"^(?:没事|不急|别急|没关系|好)?[，,。]?(?:咱们?|你)?先(?:不用|别|不)(?:去)?管[^，。！]{0,18}[，。,]")


# “直接说阈值是多少”“讲讲怎么平衡这两点”，没有问号也是在等他答。
_WANTS_ANSWER = re.compile(r"[？?]\s*$|^(?:那|你|所以|结合[^，。]{2,20}，|就)*(?:直接|先|具体|简单)?(?:说|讲|聊|谈)(?:说|讲|聊|谈|一?下)?(?!到|的|得|过|明)[^。]{0,60}(?:多少|怎么|如何|什么|有没有|是不是|哪|几)", re.I)
_NEVER_MIND = re.compile(r"^(?:这里|这块|你)?(?:不用|不必|别|先别|先不)(?:讲|说|管|想|急)|^[^，。]{2,14}不是重点")


def _nothing_asked(text):
    """马上就要收住，没有时间等他答，话里就不能再留一问。为那一问铺垫的半句也不留。"""
    kept = [s for s in guide.sentences(text) if not _WANTS_ANSWER.search(s)]
    if len(kept) < len(guide.sentences(text)):
        kept = [s for s in kept if not _NEVER_MIND.search(s)]
    return ("" if _HAN.search(text) else " ").join(kept)


def _said_afresh(scene, reply):
    """说过的开头和说过的整句解释不再说一遍。去完什么都不剩，就照原样说。"""
    before = [(t.get("decision") or {}).get("reply") or "" for t in scene.turns if t.get("session_id") == scene.sid and not t.get("retracted")]
    if any(_SET_ASIDE.search(text) for text in before) and guide.size(rest := _SET_ASIDE.sub("", reply)) >= 6:
        reply = rest
    old = {turn_rules.flat(s) for text in before for s in guide.sentences(text) if guide.size(s) >= 10}
    kept = [s for s in guide.sentences(reply) if turn_rules.flat(s) not in old]
    return ("" if _HAN.search(reply) else " ").join(kept) or reply


async def _second_look(question, said, evidence):
    """他说得对不对，换一次独立的调用再看一眼。没看成就当没有这次判断。"""
    from proofpilot.domain import interview_probes

    code = "\n".join(e["excerpt"] for e in evidence if e["id"] in {"code", "src"})[:4000]
    return await interview_probes.judge(guide.SECOND_LOOK, f"面试官问的是：{question[:600]}" + (f"\n这道题的代码：\n{code}" if code else ""), said, short=True)


async def _accompany(scene, move):
    """他没在作答。先接住这句，再把题递回去。只调一次模型，失败就用准备好的短句，不重试。"""
    action, kind = move
    body, stage, english = scene.body, scene.stage, scene.english
    if action == "leave" and not scene.closing:
        return _left(scene)
    himself = guide.personal(stage["id"], scene.cue.question, scene.question)
    guess = (guide.guess(body.answer, scene.question) or scene.asking) if action in {"hint", "leave", "parting"} else ""
    if kind == "past" or kind == "check" and (scene.runs or scene.unrun):
        return _handed_back(scene, action, kind, {})  # 能跑的、还没跑过的，都不请模型判断对错；带没带往期由记录说了算
    before = guide.last_help(scene.turns, scene.sid, scene.chain)
    original = _opening_words(scene)
    level = scene.level if action == "hint" else 0
    topic, prompt = (_next_topic(stage, scene.rows, _stage_questions(stage, scene.rows, scene.question), english,
                                 knobs=scene.knobs) if action in {"easier", "harder"} else (None, None))
    result, locators, evidence = {}, {}, []
    if scene.online:
        evidence = _guide_evidence(scene, kind, locators)
        project = scene.target.name if scene.target and scene.target.ownership == "confirmed" and stage["id"] != "intro" else ""
        prefer = scene.knobs.value("hint", "narrow")
        said = next((r.get("answer") for r in reversed(scene.rows) if (r.get("answer") or "").strip() and not r.get("control")), "")
        asks = {
            "explain": lambda: f"他问的是：“{scene.cue.question or body.answer}”。" + guide.ask_brief(kind, strict=scene.strict, himself=himself, hinted=scene.taught)
            + (guide.NAME_BRIEF if guide.wants_name(scene.cue.question or body.answer) else "")
            + (f"他说的“这样”指他上一次的回答：“{dialogue_excerpt(said, 400)}”。" if kind == "check" and said else ""),
            "leave": lambda: guide.closing_brief(stage["id"]) + (guide.STILL_ASKS.format(asking=scene.asking) if scene.asking else ""),
            "parting": lambda: guide.PARTING.format(said=body.answer[-200:]),
            "hint": lambda: guide.hint_brief(level, project=project, before=(before or {}).get("followup_question"), prefer=prefer,
                                             show=scene.cue.help == "show", last=scene.last, guess=guess, asking=scene.asking,
                                             how=scene.cue.question if scene.cue.asks == "usual" else "")
            + (guide.HALF_BRIEF.format(said=body.answer[-160:], how=guide.HALF_HOW[level])
               if scene.half and scene.cue.help != "show" else ""),
            "reword": lambda: f"他没听明白的是这一问：“{scene.posed}”。",
            "slower": lambda: "",
            "easier": lambda: f"可以往这个方向出：{prompt}" if prompt else "",
            "harder": lambda: f"可以往这个方向出：{prompt}" if prompt else "",
        }[action]()
        instruction = (
            f"你是{stage['host']}，当前环节{stage['title']}。" + (f"本题问的是「{project}」。" if project else "")
            + (f"这道题最早问的是：“{original}”。" if original != scene.question else "")
            + (guide.RESUMED.format(asked=guide.core(scene.posed)[-120:]) if scene.posed not in {scene.question, original} else "") + asks
            + (guide.MAKE_UP if scene.make_up else "")
            + (how := scene.knobs.guidance(stage) + guide.manner(scene.knobs, scene.style, scene.easy))
            + ("他否认过的事不能再当成他做过。" if any(e["id"] == "scope" for e in evidence) else "")
            + ("reply和line都用英语。" if english else ""))
        history = select_context(scene.rows, question=scene.question, answer=body.answer).history[-4:]
        looking = None if himself or scene.unrun or not (kind == "check" or guess) else asyncio.create_task(
            _second_look(original, body.answer if guess else said or body.answer, evidence))
        detail = _ASK_AFTER_REPLY if scene.make_up and (scene.cue.asks == "usual" or scene.cue.help == "show") else _GUIDE_LABELS.get(kind or action, "")
        try:
            result = await scene.generate(
                "live_turn", scene.mission_id, instruction, evidence, mode="interview", session_id=scene.sid,
                question=scene.question, answer=body.answer, live_medium=body.interaction_mode, history=history,
                candidates=[{"action": "hint" if action in {"leave", "parting"} else action, "eligible": True, "detail": detail}],
                budget={"total_timeout_s": 10}, **({"manner": how} if how else {}))
        except HTTPException as exc:
            # 接不上模型时仍要接住他这句话。额度和权限类的错误照实抛出。
            if exc.status_code not in {502, 503, 504}:
                if looking:
                    looking.cancel()
                raise
            result = {"usage": {"mode": "openjiuwen", "usage_complete": False}}
        if looking:
            result["second"] = await looking
    if action in {"leave", "parting"}:
        reply, _, _ = _words(scene, "hint", "", result, guide.EXAMPLE, evidence=evidence, locators=locators)
        return _left(scene, _nothing_asked(_only_reply(reply)), result) if action == "leave" else _let_go(scene, _only_reply(reply), result)
    # 确认题意时常把题里的词念一遍，那几个字不算内容。
    if scene.half or result.get("heard") in {"已经作答", "作答后又问"} and guide.content(scene.cue.said) >= (8 if kind == "which" else 2):
        # 词面看着像在问，其实他说了内容。话留作回答，不能丢。只说自己没想清楚的，不算内容。
        return _keep_as_answer(scene, action, kind, result, level, clarity="只说了大概" if scene.half else "")
    return _handed_back(scene, action, kind, result, level=level, topic=topic, prompt=prompt, locators=locators, evidence=evidence)


def _left(scene, said="", result=None):
    """时间到了，来不及带他一步步想。问出了关键的一步就先告诉他，再往下走。"""
    body, stage, english = scene.body, scene.stage, scene.english
    if scene.following:
        out = _move_on(body, stage, scene.question, scene.target, following=scene.following, english=english,
                       said=said or (_LET_GO[english] if scene.closing else ""))
    else:
        out = _scope_response(body, stage, scene.question, None, scene.target, {"intent": "slower", "scope": False}, None,
                              line="We're almost out of time. Anything you'd like to add?" if english
                              else "时间差不多了。刚才这题还有想补充的吗？")
    out.update({k: result[k] for k in ("engine", "model", "usage", "sdk_version", "workflow_trace", "prompt_version") if k in (result or {})})
    out["control_label"] = _GUIDE_LABELS[scene.cue.pace or "hint"]
    out["decision"].update(interaction_policy=scene.policy, **({"pace": scene.cue.pace} if scene.cue.pace else {}),
                           # 只告诉了，没等他再答，不算提示
                           **({"reply": said, "help": {"level": 0, "asked": bool(scene.cue.help), "told": True}} if said else {}))
    if scene.cue.answered or scene.cue.stuck and not scene.cue.help:
        # 讲了一半的，或者最后说的就是不会，都是对这道题的回答，复盘里要看得到。只说“给点提示”的不算。
        _as_answer(out, scene.body)
        out["decision"].update({"clarity": guide.heard_as(tempo.CLARITY["只说了大概"], body.answer, scene.question)} if scene.cue.answered
                               else {"answer_signal": "unknown", "clarity": "stuck"})
    return out


def _restyled(scene):
    """他只是在说想让你怎么问。应一声，把原来那题按他要的方式再问一遍。"""
    line = guide.join(guide.STYLED[scene.cue.style][scene.english], "".join(guide.sentences(_opening_words(scene))[-2:]), scene.english)
    out = _scope_response(scene.body, scene.stage, scene.question, None, scene.target, {"intent": "style", "scope": False}, None, line=line)
    out["control_label"] = "换个问法"
    out["decision"].update(interaction_policy=scene.policy, style=scene.cue.style)
    return out


def _let_go(scene, said="", result=None):
    """这道题已经带到头了还是说不上来：温和收住，换一个方向，不再追。said是换题之前先回他的那句。"""
    english, stage = scene.english, scene.stage
    count = sum(bool(((t.get("decision") or {}).get("help") or {}).get("let_go")) for t in scene.turns)
    opener = guide.join(said, guide.DONE[english], english) if said else guide.LET_GO[count % len(guide.LET_GO)][english]
    topic, prompt = _next_topic(stage, scene.rows, _stage_questions(stage, scene.rows, scene.question), english, knobs=scene.knobs)
    line = prompt or ("What else would you like to talk about here?" if english else "这个环节里，还有哪件事你想讲讲？")
    out = _move_on(scene.body, stage, scene.question, scene.target, guide.join(opener, line, english), topic=topic)
    if not prompt and scene.following:
        _enter(out, stage, scene.following, opener, english=english)
    out.update({k: result[k] for k in ("engine", "model", "usage", "sdk_version", "workflow_trace", "prompt_version") if k in (result or {})})
    out["control_label"] = _GUIDE_LABELS["hint" if scene.cue.help else "stuck"]
    out["decision"].update(interaction_policy=scene.policy, reply=opener, help={"level": 0, "asked": bool(scene.cue.help), "let_go": True})
    if scene.cue.stuck and not scene.cue.help:
        # 他说的“还是不会”是对这道题的最后一次回答，复盘里要看得到。只说“再给点提示”的不算。
        _as_answer(out, scene.body)
        out["decision"].update(answer_signal="unknown", clarity="stuck")
    return out


def _as_answer(out, body):
    for key in ("control", "control_text", "control_label"):
        out.pop(key, None)
    out.update(answer=body.answer, uncertainty="口述已保存，面试现场不按关键词给分。", probe_id="stage-" + out["stage_id"])
    out["decision"].update(intent="ask", interaction="answer", need="discussion", gate="discussion")
    out["decision"].pop("control", None)


_NO_RIGHT_OR_WRONG = re.compile(r"没有(?:什么)?(?:标准|绝对|唯一|固定)?的?(?:答案|对错)|no right (?:answer|or wrong)", re.I)


_PERSONAL_CLAIM = re.compile(
    r"[你您]们?(?:自己)?(?:刚才|刚刚|之前|原来|当时|那时|已经|曾经|后来|的?(?:代码|源码|项目|系统|方案|实现|简历)|"
    r"说|提到|讲过|把[^，。]{1,16}了|(?:是|就|也)?(?:用|做|写|选|提|讲|实现|采用|配置|设置|接入|部署)(?:了|过|的|到))"
    r"|(?:刚才|刚刚|之前|当时)[你您]|(?:这段|这份)(?:代码|源码|材料)里"
    r"|\byou (?:said|mentioned|used|built|wrote|chose|did|had|implemented|previously|already)|\byour (?:code|project|implementation)\b", re.I)
_ADVICE = re.compile(
    r"如果|假如|假设|要是|万一|if\b|suppose\b|[你您]们?的?(?:代码|项目|系统|方案)(?:可以|不妨|应该|适合)"
    r"|your (?:code|project|implementation) (?:can|could|should)\b", re.I)


def _usual_reply(scene, text, evidence, cited, foreign):
    """通行做法可以举新例子。替他认定的经历要有出处，问句列的选项不算。"""
    facts = _spoken_facts({**scene.stage, "opening": ""}, scene.catalog, scene.target, scene.rows, "", evidence, cited - {"reply"})
    said = "\n".join(r.get("answer") or "" for r in scene.rows if not r.get("control"))
    kept = []
    for sentence in guide.sentences(text):
        if interview_agenda.unsupported_reference(scene.stage, sentence, evidence, cited):
            continue
        if not _ADVICE.match(sentence) and (_PERSONAL_CLAIM.search(sentence) or premises.doubtful(sentence)):
            known = said if re.search(r"说|提到|讲|said|mentioned", sentence, re.I) else facts
            if not set(re.findall(r"\d+", sentence)) <= set(re.findall(r"\d+", known)):
                continue
            if _made_up(sentence, known, foreign, said, scene.english) or not turn_rules.mostly_said(sentence, known):
                continue
        kept.append(sentence)
    return (" " if scene.english else "").join(kept)


def _words(scene, action, kind, result, level, *, evidence=(), locators=None):
    """核对后返回回应、问句和出处。"""
    english, stage, target = scene.english, scene.stage, scene.target
    cited = set(result.get("evidence_ids") or ()) & {e["id"] for e in evidence}
    spoken = _spoken_facts(stage, scene.catalog, target, scene.rows, scene.body.answer, evidence, cited)
    foreign = _foreign_words(scene.catalog, target)
    raw, source = guide.honest(result.get("reply") or ""), "general"
    usual = action == "explain" and kind == "usual" and scene.cue.pure
    if usual or action == "explain" and (kind == "other" or not raw and kind in guide.TRY_AGAIN):
        # 答复有时写在问句栏里，也要核实出处。
        for draft in (raw, result.get("line") or ""):
            text = _nothing_asked(_only_reply(guide.honest(draft)))
            if usual:
                text = _usual_reply(scene, text, evidence, cited, foreign)
            elif interview_agenda.unsupported_reference(stage, text, evidence, cited) or _made_up(text, spoken, foreign, scene.body.answer, english):
                continue
            if not text:
                continue
            raw = text
            break
        else:
            raw = ""
    if kind == "employer":
        reply, source = _from_employer(scene, scene.cue.question or scene.body.answer, raw)
    elif kind == "check" and scene.runs:
        from proofpilot.domain import live_check

        return live_check.at_once(scene.runs["known"]) if scene.runs["known"] else guide.WILL_RUN[english], "", "run"
    elif kind in {"check", "nod"} and scene.unrun:
        return guide.not_run(scene.unrun, english, unidentified=scene.unidentified), "", "none"
    elif kind == "check" and not scene.online:
        return guide.NO_MODEL[english], "", "none"
    elif kind == "past" or guide.forgets(raw) and guide.asks_memory(scene.body.answer):
        reply, source, scene.recalled = _remembered(scene)
        return reply, "", source
    else:
        checked = raw if usual and not english else _fair(raw, spoken, foreign, english)
        reply = guide.spoken_reply(checked, limit=60 if level == guide.NARROW else guide.SPOKEN_LIMIT)
        reply = guide.without_made_up_names(reply, f"{spoken}\n{scene.question}\n{scene.body.answer}", english)
        code = next((e for e in evidence if e["id"] in cited & {"code", "src"}), None)
        named = re.findall(r"[A-Za-z_][A-Za-z0-9_.]{2,}", reply)
        if code and any(name.strip(".") in code["excerpt"] for name in named):
            source = "material"
        verdict = (result.get("second") or {}).get("verdict")
        if reply and re.search(r"拿不准|说不准|不确定|不敢说|can't (?:confirm|say)|not sure", reply, re.I):
            source = "none"
        asking = guide.whole_choice(result.get("asking") or scene.cue.question or "", scene.body.answer)
        himself = guide.personal(stage["id"], asking, scene.question)  # 问的是他自己的想法和经历，没有对错
        if himself and kind in {"check", "nod"}:
            reply = "" if source == "none" else "".join(s for s in guide.sentences(guide.without_faults(reply)) if not guide.denies(s) or "没有" in s)
            if not reply and kind == "check":
                reply = guide.NO_ANSWER[english]
            source = "general"
        elif kind == "nod":
            # 他猜了一句，等着应声。独立的那次判断和面试官看法一致，才说对或不对；两边对不上，说得出要看哪个条件就说条件，说不出才不出声。
            if verdict not in {"right", "short", "wrong"} or guide.denies(reply) != (verdict == "wrong"):
                reply, source = guide.depends(result.get("second"), scene.strict, english), "general"
            elif verdict != "wrong":
                fine = "" if source == "none" else guide.without_faults(reply)
                reply, source = fine or (guide.STANDS[english] if verdict == "right" else ""), "general"
        elif kind == "other" and (guide.denies(reply) or source == "none"):
            reply = ""  # 不知道他是不是在问，就不下判断
        elif reply and kind == "which" and not english:
            # 问的是他自己的想法和经历，他列的几种都算，不替他挑。
            if himself and guide.offers_choice(scene.cue.question or scene.body.answer) and not guide.asks_a_word(asking):
                reply = reply if guide.either(reply) else guide.ANY_OF_THEM[0]  # 说了都算，后面点名先讲哪样的那句也留着
            elif not scene.taught:
                reply = guide.only_which(reply)
        elif kind == "check" and verdict == "unclear" and (condition := guide.depends(result["second"], scene.strict, english)):
            claim = next(reversed(guide.sentences(scene.cue.said)), "").strip(" ，。")
            reply = condition + (f"你说的“{claim[:52]}”，现在还不能确定。" if claim and claim in scene.body.answer else "")
            source = "general"
        elif reply and kind == "check" and source != "none":
            # 有对错的事，不拿“没有标准答案”应付
            reply = "".join(s for s in guide.sentences(reply) if not _NO_RIGHT_OR_WRONG.search(s))
            if verdict not in {"short", "wrong"}:
                # 题目没问的不算他漏。说他没讲全，也要另一次独立的判断这么看。
                reply = guide.without_faults(reply) or (guide.STANDS[english] if verdict == "right" else "")
                if verdict == "right":
                    reply = re.sub(r"[这前后]半(?:部分|句|截|段)?", "这一点", reply)  # 两边都说他对，就不说成只对了一半
            if not reply or guide.denies(reply) != (verdict == "wrong"):
                # 说他对还是说他错，另一次独立的判断不这么看，就不下结论：说得出要看哪个条件就说条件，说不出才说拿不准。
                reply = guide.depends(result.get("second"), scene.strict, english)
                source = "general" if reply else "none"
                reply = reply or guide.UNSURE["check"][english]
        elif kind == "check" and (weighed := guide.depends(result.get("second"), scene.strict, english)):
            reply, source = weighed, "general"  # 面试官自己说不死，另一次判断说得出要看什么，就照那个说
        if english or himself:
            pass
        elif reply and kind in {"which", "term"} and guide.left_open(reply, asking):
            reply, source = guide.UNSURE["which"][0], "general"  # 他列了几种请你挑，回应里一种也没提
        elif kind in {"check", "nod", "other"} and guide.offers_choice(asking) and (guide.only_nods(reply or raw) or reply == guide.STANDS[0]):
            # 他问是甲还是乙，只回一个“对”等于没答
            reply = guide.BOTH_WORK[0] if verdict in {"right", "short"} else guide.depends(result.get("second"), scene.strict)
        if scene.unrun and (action == "hint" or kind == "other"):
            # “就是这行”是在指位置，不是在肯定上次猜的运行结果。
            reply = "".join(s for s in guide.sentences(reply) if not (guide.agrees(s) or guide.refutes(s))
                            or scene.cue.asks == "other" and s.startswith("就是") and not guide.code_claim(s, on_screen=True))
        if action == "hint" and result.get("second"):
            # 他猜的那句是对是错，另一次独立的判断不这么看，就只留提示，不下结论。
            apart = guide.agrees if verdict == "wrong" else guide.refutes
            reply = "".join(s for s in guide.sentences(reply) if not apart(s))
    apply_it = action == "explain" and scene.taught and kind in guide.TRY_AGAIN
    raw_line = guide.honest(result.get("line") or "")
    if action == "hint" and not english and (scene.fillers or re.search(r"你(?:刚才|之前)?(?:说|提到)", raw_line)):
        if turn_rules.unfounded(raw_line, spoken, foreign, scene.body.answer) or interview_agenda.unsupported_reference(stage, raw_line, evidence, cited):
            raw_line = ""
    if apply_it and (len(re.findall(r"[？?]", raw_line)) != 1 or not raw_line.rstrip().endswith(("？", "?"))):
        raw_line = ""
    line = guide.one_question(raw_line, scene.form == "whole" and not scene.fillers)
    if not line and not apply_it and re.search(r"(?:说说|讲讲|说一下|讲一下|就说|就讲|先说|先讲).{2,30}[。.]?$", raw_line):
        line = raw_line.strip()  # “就说你会怎么写查询”也是在请他往下讲
    if action == "hint" and not english:
        reply = guide.concrete_hint(reply)
        if not reply:
            line = guide.concrete_hint(line)
        line = turn_rules.as_tried(line)
        if guide.wants_a_name(line):
            line = ""  # 他说不上来，再考他一个名字还是接不上。换成“这一步你会怎么做”
    if reply and not apply_it and len(parts := guide.sentences(line)) > 1:
        # 问句前面那句铺垫又把回应说了一遍，去掉。
        lead = [p for p in parts[:-1] if turn_rules.shared_run(p, reply) < 4]
        line = (" " if english else "").join([*lead, parts[-1]])
    if action == "explain" and not apply_it and reply and line and kind not in {"term", "employer"} and turn_rules.shared_run(line, reply) >= 6:
        # 回应和问句重复时只留一句。问怎么答时留问句。
        reply, line = ("", line) if kind == "method" else (reply, "")
    if reply and kind != "employer":
        reply = _said_afresh(scene, reply)
    if action == "hint" and not english and not reply:
        line = guide.concrete_hint(line)
    if line and (bool(_HAN.search(line)) is english or _HANDBACK.search(line)
                 or _strays(line, f"{spoken}\n{scene.question}\n{reply}", foreign, english)):
        line = ""
    return reply, line, source


def _remembered(scene):
    """他问还记不记得以前那几场。这一问带着往期，就念出和这题对得上的那一句；没带就照实说没带。返回回应、出处、那一条的编号。"""
    from proofpilot.domain import casefile

    english = scene.english
    rows = [r for r in scene.case.shelf(scene.target, (), {}).rows if r["id"].startswith("past:")] if scene.case else []
    rows = [{**r, "own": r["text"].split(casefile._REPLIED, 1)[-1].removesuffix("（当时没讲清）")} for r in rows]
    rows = [r for r in rows if not scene.case.veil.quotes(r["own"])]
    if not rows:
        return guide.NO_PAST[english], "none", ""
    asked, named = guide.core(_opening_words(scene)), guide.recalled(scene.body.answer)
    found = turn_rules.talked_before([(r["id"], r["text"]) for r in rows], asked, named)
    best = next((r for r in rows if r["id"] == found), {"own": ""})
    piece = max(guide.sentences(best["own"]), key=lambda s: len(turn_rules.in_common(s, f"{asked}\n{named}")), default="").rstrip("。.")
    if not piece or bool(_HAN.search(piece)) is english:
        return guide.PAST_APART[english], "none", ""
    if guide.size(piece) > 45:
        clauses, piece = re.split(r"(?<=[，,；;])", piece), ""
        while clauses and (not piece or guide.size(piece + clauses[0]) <= 45):
            piece += clauses.pop(0)
        piece = piece.rstrip("，,；;")
    day = re.search(r"\d{4}-(\d{2})-(\d{2})", best["label"])
    when = f"{int(day[1])}月{int(day[2])}日那场" if day else "以前那场"
    return (f'I do. In an earlier session you said: "{piece}".' if english else f"有印象，{when}你说过：“{piece}”。"), "material", best["id"]


def _explained(scene, kind, source):
    about = source == "run" and scene.runs.get("about")
    return {"kind": "check" if kind == "nod" else kind, "source": source, **({"about": about} if about else {}), **({"last": True} if scene.last else {})}


def _after_explanation(scene, kind, reply, line):
    """答疑后只在提示过的原题上试一次。没合适的问句，就把话交还给他。"""
    here = [t for t in scene.turns if t.get("session_id") == scene.sid and not t.get("retracted")]
    if scene.taught and kind in guide.TRY_AGAIN and line and not guide.wants_a_name(line):
        original = _opening_words(scene)
        asked = [original, scene.question, *(t.get("followup_question") or "" for t in here), *(t.get("question") or "" for t in here)]
        focus = re.sub(r"哪(?:一)?[个本次条台张份种件]|这时候?|这次|你会|你打算", " ", line)
        if (same_topic(focus, original) or same_topic(focus, reply)) and not _already_asked(line, asked):
            return line
    if guide.invites(reply) or reply == guide.NO_MODEL[scene.english]:
        return ""
    count = sum(1 for t in here if (t.get("next_question_id") or t.get("question_id")) in scene.chain)
    return guide.go_on(count, scene.taught and kind in guide.TRY_AGAIN, scene.english, told=kind == "usual")


def _handed_back(scene, action, kind, result, *, level=0, topic=None, prompt=None, locators=None, evidence=(), kept=False):
    """答疑和提示后的问句接着算同一道题，换难易才是新题。"""
    english, question = scene.english, scene.question
    reply, line, source = _words(scene, action, kind, result, level, evidence=evidence, locators=locators)
    asked = _stage_questions(scene.stage, scene.rows, question)
    earlier = _questions_heard(t for t in scene.turns if t.get("session_id") == scene.sid)
    generated = bool(line)
    back = guide.BACK[english] + guide.core(_opening_words(scene))
    if action == "explain" and not kept and (kind == "other" or kind == "usual" and not scene.taught
                                              or not result.get("reply") and kind in {"which", "term"} and reply):
        line = ""
        if not reply:
            reply, source = guide.UNSURE["other"][english], "none"
            line = guide.CONTINUE[english]
        generated = source != "none"
    elif action == "explain":
        if not kind:
            reply = ""
        elif not reply:
            reply, source = guide.UNSURE[kind][english] if scene.cue.asks or kind != "check" else "", "none"
        if reply and (not kept or kind == "employer" or kind in guide.ABOUT_ASKING or scene.taught and kind in guide.TRY_AGAIN):
            line = _after_explanation(scene, kind, reply, line)
            generated = source not in {"none", "run"} and kind != "past"
        else:
            if kind in {"employer", "term"} and line and not english and not same_topic(line, _opening_words(scene)):
                line, generated = "", False
            line = line or prompt or back
    elif action == "hint":
        if line and _already_asked(line, [*earlier, question]):
            line = ""  # 同一句再问一遍，等于没往前带
        if scene.fillers:
            if re.search(r"清楚了|明白了|聊到这|换个?(?:方向|话题|问题)|再问一个|let's move on|got it", line, re.I):
                line = ""
            reply = _acknowledge(_HEARD, scene.body.answer, 0, english) if line else ""
        generated = bool(line)
        if not reply and not line:
            if result.get("reply") and not english and not guide.concrete_hint(result["reply"]):
                level = guide.NARROW
            line = guide.narrowed(level, [*earlier, question], english, scene.sid, scene.stage["id"])
        line = line or guide.nudge(level, earlier, english, scene.sid)
    elif action == "reword":
        if not line or turn_rules.flat(line) == turn_rules.flat(scene.posed):
            line, generated = guide.core(scene.posed), False  # 没换成，就老实说再说一遍
        reply = (guide.REWORDED if generated else guide.SAY_AGAIN)[english]
    elif action == "slower":
        reply = guide.STYLED[scene.cue.style][english] if scene.cue.style else guide.SLOWER[english]
        line = line or guide.core(scene.posed)
    else:
        reply = guide.EASIER[english] if action == "easier" else guide.HARDER[english]
        if not line or _already_asked(line, asked):
            line, generated = prompt or "", False
        if not line:
            line, topic = back, None  # 没有别的方向可换，还问原来这件事
    text = guide.join(reply, line, english)
    label = _GUIDE_LABELS.get(kind or ("stuck" if action == "hint" and not scene.cue.help else "show" if scene.cue.help == "show" else action), "")
    out = _scope_response(scene.body, scene.stage, question, None, scene.target, {"intent": "ask_employer" if kind == "employer" else action, "scope": False}, None, line=text)
    out.update({k: result[k] for k in ("engine", "model", "usage", "sdk_version", "workflow_trace", "prompt_version") if k in result})
    out.update(control_label=label, uncertainty="本次对话不计作答。", next_action="control" if action == "explain" else "clarify",
               evidence_ids=[k for k in result.get("evidence_ids") or () if k in {e["id"] for e in evidence}] if generated else [])
    out["decision"].update(interaction_policy=scene.policy, wording="generated" if generated else "stage_prompt", reply=reply,
                           project_id=scene.target.project_id if scene.target else None)
    if action == "explain" and kind:
        out["decision"]["explain"] = _explained(scene, kind, source)
        if scene.cue.pace:
            out["decision"]["pace"] = scene.cue.pace
        if scene.recalled:
            out["decision"]["recall"] = {"id": scene.recalled, "used": True}
    elif action == "hint":
        out["decision"]["help"] = {"level": level, "asked": bool(scene.cue.help), **({"last": True} if scene.last else {})}
    elif action == "reword":
        out["decision"]["intent"] = "rephrase"
    elif scene.cue.style:
        out["control_label"] = "换个问法"
        out["decision"].update(intent="style", style=scene.cue.style)
    else:
        out["decision"]["pace"] = scene.cue.pace or action
        if action != "slower":
            out["decision"].update(intent="pivot", new_point=True, **({"topic": topic} if topic else {}))
    if locators and "code" in out["evidence_ids"] and locators.get("code"):
        out["decision"]["cited_code"] = [locators["code"]]
    return out


def _keep_as_answer(scene, action, kind, result, level, clarity=""):
    """模型听出他其实在作答：原话记作回答，下一问接着递回去的那句。"""
    if action == "explain" and not scene.cue.asks and not re.search(r"[？?]", scene.body.answer):
        kind = ""  # 他没有在问，只接着往下问，不补一句解释
    # 他已经答过原题，接不出新的一问时往下一个方向走，不把原题再问一遍。
    topic, prompt = _next_topic(scene.stage, scene.rows, _stage_questions(scene.stage, scene.rows, scene.question),
                                scene.english, knobs=scene.knobs) if action == "explain" else (None, None)
    out = _handed_back(scene, action, kind, result, level=level, prompt=prompt, kept=True)
    _as_answer(out, scene.body)
    out["next_action"] = "clarify"
    if not kind:
        out["decision"].pop("pace", None)
    if clarity in tempo.CLARITY:
        out["decision"]["clarity"] = guide.heard_as(tempo.CLARITY[clarity], scene.body.answer, scene.question)
    return out


def _spoken_facts(stage, catalog, target, rows, answer, evidence=(), cited=()):
    """问句能当事实引用的原文：本人说过的话、本题项目材料、本轮读到的代码和回执。岗位要求不算。"""
    probe = stage.get("probe") or {}
    own = [target.name, target.contribution, target.stack, target.result] if target else [catalog.claim]
    read = [turn_rules.evidence_text(e) for e in evidence if e["id"] in cited and e["id"] not in {"job", "cv"}]
    return "\n".join(filter(None, [answer, stage.get("opening"), probe.get("before_code"), probe.get("after_code"),
                                  *(r.get("answer") for r in rows), *own, *read]))


def _sources(stage, target, evidence, cited, said):
    """模型给的依据只能出自本轮回答、本题项目材料或它引用的那几条原文。"""
    own = [target.name, target.contribution, target.stack, target.result] if target else []
    read = [turn_rules.evidence_text(e) for e in evidence if e["id"] in cited and e["id"] != "cv"]
    return [said, stage.get("opening") or "", *own, *read]


# 可以拿来问的几类：往期的话、以前想错的、简历里的补充，和岗位要求。
_RECALLABLE = {"past": "往期说过", "gap": "以前这么想过", "resume": "在简历里写过", "job": ""}


def _recalled(shelf, evidence, rows, question, answer):
    """从案卷里找出和他刚说的是同一件事的那一条。同一条一场只提一次，也不连着两轮都提。"""
    offered = [(r.get("decision") or {}).get("recall") for r in rows if not r.get("control")]
    if offered and offered[-1]:
        return None
    here = {e["id"] for e in evidence}
    pool = {row["id"]: row for row in shelf.rows
            if row["id"].split(":")[0] in _RECALLABLE and row["group"] in here and not row["id"].startswith(("job:role", "job:goal"))}
    key = turn_rules.same_matter([(k, r["text"]) for k, r in pool.items()], question, answer, {o["id"] for o in offered if o})
    if not key:
        return None
    row, kind = pool[key], key.split(":")[0]
    text = row["text"][:360]
    if kind == "job":
        brief = (f"岗位材料里写着：“{text}”，和他刚说的是同一件事。这一问往那边引：先用半句点出岗位看重什么，再问他做的那件事够不够得上。"
                 "岗位写的不是他做过的，不能说成他做过。用了就把job写进evidence_ids。真不是同一件事就不提。")
    else:
        when = row["label"].removeprefix("往期").strip()
        brief = (f"他{when and when + '那场'}{_RECALLABLE[kind]}：“{text}”。这和他刚说的是同一件事，这一问优先用上它：说法对得上，就点出那时说的一处，往深问一层；"
                 "说法不一样，就把两句摆在一起，请他说说现在怎么看。只说“你之前说过”，不说成已经证实。用了就把case写进evidence_ids。真不是同一件事就不提。")
    return {"id": key, "group": row["group"], "text": text, "brief": brief, "used": False}


def _foreign_words(catalog, target):
    if not target:
        return set()
    return set().union(*(words for key, words in turn_rules.project_terms(catalog).items() if key != target.project_id), set())


def _scope_response(body, stage, question, catalog, target, intent, switch, *, line=None):
    """明确口述控制独立落库，原话仅保留在操作记录，不送入教练有效答。"""
    decision = {"intent": intent["intent"], "wording": "control", "control": True,
                "project_id": target.project_id if target else None,
                "source_version": target.version if target else catalog.source_version if catalog else ""}
    if switch:
        decision["project_switch"] = switch
    if line:
        pass
    elif switch:
        decision["reason"] = "按本人更正后的分工调整本题。"
        line = interview_control.revised_question(target, switch["responsibility"], scope=intent["scope"])
    else:
        line = interview_control.scope_line(catalog, target, stage, False)
    return {
        "engine": "control", "usage": {"mode": "control"}, "workflow_trace": [], "evidence_ids": [],
        "question": question, "answer": "", "control": True,
        "control_label": interview_control.LABELS.get(intent["intent"], "换个方向"),
        "control_text": body.answer if body else "", "followup_question": line, "next_step": line, "stage_id": stage["id"],
        "stage_title": stage["title"], "host": stage["host"], "next_action": "clarify" if switch else "control",
        "interaction_mode": body.interaction_mode if body else "text", "oral_only": False, "decision": decision,
        "verdict": "ungraded", "premise_status": "unchecked", "uncertainty": "说明范围，不计作答。",
        "summary": "", "strengths": [], "gaps": [], "quote_alignments": [], "rejected_false_gaps": [],
    }


def cross_check(body, stage, question, catalog, target, *, policy, english=False):
    """故意说错的那一问上他要提示：题面不变，请他对着代码核一遍。记作给过提示。"""
    out = _scope_response(body, stage, question, catalog, target, {"intent": "hint", "scope": False}, None, line=guide.CROSS_CHECK[english])
    out.update(control_label=_GUIDE_LABELS["hint"], next_action="clarify")
    out["decision"].update(interaction_policy=policy, reply="", help={"level": guide.NARROW, "asked": True})
    return out


def keep_pace(body, stage, question, catalog, target, pace, *, policy, english=False):
    """正在问的这一问换不了难易，题面不动，他的要求先记下，下一问起照着来。"""
    out = _scope_response(body, stage, question, catalog, target, {"intent": pace, "scope": False}, None, line=question)
    out["control_label"] = _GUIDE_LABELS[pace]
    out["decision"].update(interaction_policy=policy, pace=pace, reply=guide.NOTED[pace][english])
    return out


def _model_control(body, stage, question, catalog, target, action, result, switch=None, *, policy, english=False):
    """语义分类只建议动作，题面和项目从服务端回读。沿用本次调用的真实用量。"""
    out = _scope_response(body, stage, question, catalog, target, {"intent": action, "scope": False}, switch)
    out.update({k: result[k] for k in ("engine", "model", "usage", "sdk_version", "workflow_trace", "prompt_version")
                if k in result})
    out["decision"]["interaction_policy"] = policy
    if action == "repeat":
        out["followup_question"] = out["next_step"] = question
        out["decision"].update(wording_reason="interrupted_question", wording="stage_prompt")
    if action == "wait":
        line = "Take your time." if english else "你慢慢想。"
        out.update(next_action="wait", followup_question=line, next_step=line)
        if said := turn_rules.before_pause(body.answer):
            out["decision"]["unfinished"] = said  # 前半句留给本人接着说，合成一段回答
    return out


def _model_exchange(body, stage, question, target, interaction, line, result, *, policy):
    """不把纯澄清、公司反问、拒谈或换方向当成一次能力观察。"""
    labels = {"decline": "暂不讨论", "topic": "换个方向", "amend": "更正前提",
              "rephrase": "澄清题意", "ask_employer": "向招聘方确认"}
    moving = interaction in {"decline", "topic"}
    intent = "pivot" if moving else interaction
    return {
        **result, "question": question, "answer": "", "control": True,
        "control_label": labels[interaction], "control_text": body.answer,
        "followup_question": line, "next_step": line, "stage_id": stage["id"],
        "stage_title": stage["title"], "host": stage["host"], "next_action": "clarify" if moving else "control",
        "interaction_mode": body.interaction_mode, "oral_only": False,
        "decision": {"intent": intent, "interaction": interaction, "control": True, "wording": "generated",
                     "project_id": target.project_id if target else None, "interaction_policy": policy,
                     "refusal_closed": interaction == "decline"},
        "verdict": "ungraded", "premise_status": "unchecked", "uncertainty": "本次对话不计作答。",
        "summary": "", "strengths": [], "gaps": [], "quote_alignments": [], "rejected_false_gaps": [],
    }
