"""可回放的面试边界。由主持人决定措辞，明确控制和证据约束由业务层执行。"""
from __future__ import annotations

import re

from proofpilot.domain.interview_timeline import answer_positions

VERSIONS = ("base", "scope", "depth", "scope-depth")
SCOPE = re.compile(
    r"(?:(?:打断一下|不好意思|等一下|请问一下|请问|我想确认一下|我想问下|你刚才|您刚才|刚才|你|您|这里|现在|这道题|这题|具体)[，, ]*)*"
    r"(?:说的(?:是)?|在问(?:的)?(?:是)?|指(?:的)?(?:是)?|是指|问(?:的)?(?:是)?|是)?"
    r"(?:哪一?个|哪一?项|哪份|哪段)(?:的)?(?:项目|经历|仓库|代码库)(?:呢|呀|啊|来着|吗)?"
)
REPLAY = re.compile(r"(?:能不能|能|请|麻烦|刚才没听清[，, ]*|我想|我没听清[，, ]*)*(?:再(?:说|念|读|播|听)一遍|重复(?:一下|一遍)?|重听|重播)(?:刚才的|原来(?:的)?)?(?:原题|问题|题目|这道题)?(?:可以吗|好吗|吗|吧)?")
WAIT = re.compile(r"(?:稍等|等一下|等我一下|我想想|我再想一下|让我想(?:一想|一下|想)|给我(?:一会儿|一点时间|点时间)|我还没说完)(?:吧|啊|好吗)?")
REPHRASE = re.compile(r"(?:能不能|请|可以|能|麻烦)*(?:换个说法|换一种问法|换句话说|解释一下题意|这道题想问什么|具体想问什么|什么意思)(?:吗|呢)?")
DECLINE = re.compile(r"没(?:有)?参与|不(?:归我|是我|方便|想谈|想说|能透露|清楚|知道|负责)|没做过|不了解|跳过|换个方向|到此为止|无可奉告")
FOLLOWUP = re.compile(r"进程(?:退出|崩溃)|重启|宕机|超时|断电|并发|反例|相反|回包|响应丢失|切换版本|如果|假设|换成|只剩|恢复|重放|失败后")


def direct_control(text):
    """控制只匹配整句。用户复述后已经开始解释时，优先保留原话。"""
    clean = text.strip().rstrip("。！？!?，, ")
    if len(clean) > 150:
        return None
    parts = [s.strip() for s in re.split(r"[，。；,;？！!?]", clean) if s.strip()]
    if not parts:
        return None
    if SCOPE.fullmatch(clean):
        return "clarify_scope"
    last = parts[-1]
    # 有实质回答或明确否定时，不能把整段改成“等待”或“重复”。
    if any(re.search(r"我(?:们)?(?:会|用|先|把|通过|负责|做|已经|当时)|根据|所以|因为|实际上|处理方式|结果是|返回了", p)
           for p in parts):
        return None
    if re.search(r"不(?:用|要|需要|想)(?:再|重|复|等)|别(?:再|重|等)", clean):
        return None
    if len(clean) <= 72 and re.search(r"哪(?:个|一个|一份|份|一段|段|项|一项)(?:具体)?(?:的)?(?:项目|工程|仓库|经历|系统)|项目.{0,5}指.{0,3}哪", last):
        return "clarify_scope"
    if len(clean) <= 70 and (REPLAY.fullmatch(clean) or re.search(
        r"(?:原样|原题|原话|原句|原文).{0,6}(?:重|再|复述)|(?:重听|重播|再听|再读|再念|再说|重复|复述).{0,10}(?:一遍|一次|原话|题目|问题|原题|刚才|一下)|(?:没听清|没听见|声音断了)$", last
    )):
        return "repeat"
    if len(clean) <= 72 and (WAIT.fullmatch(last) or re.search(
        r"让我.{0,4}(?:想|组织|整理|理一下|缓一缓)|给我.{0,7}(?:时间|秒|分钟|想)|稍等|等我|停一下|我还没说完|再想想|我想一想", last
    )):
        return "wait"
    if REPHRASE.fullmatch(last) or re.search(
        r"换.{0,5}(?:说法|问法|讲法|方式|解释)|重新表述|讲得.{0,3}(?:简单|具体)|没听懂|没明白|不理解|是什么意思|指什么|怎么理解|什么叫|什么是|具体是指|能.{0,4}解释|这题.{0,5}(?:想问|问的|考察)", last
    ):
        return "rephrase"
    return None


def _concepts(text):
    groups = {
        "结果确认": r"成功|完成|确认|核对|校验|依据|结果|信号|证明",
        "提交后超时": r"超时|回包|响应丢失|没收到|未收到",
        "重试": r"重试|重发|再试",
        "幂等": r"重复|幂等|去重",
        "恢复": r"崩溃|宕机|退出|重启|断电|恢复",
        "权限": r"权限|授权|撤权|所有者",
        "并发": r"并发|同时|竞争",
        "取舍": r"代价|取舍|为什么|选择",
        "定位": r"定位|排查|日志|监控",
    }
    return {key for key, pattern in groups.items() if re.search(pattern, text)}


def adds_condition(previous, proposed):
    """条件变化优先于表面相似性，保留数字与故障窗口。"""
    if _concepts(proposed) - _concepts(previous):
        return True
    if set(re.findall(r"\d+", proposed)) - set(re.findall(r"\d+", previous)):
        return True
    return bool(set(FOLLOWUP.findall(proposed)) - set(FOLLOWUP.findall(previous)))


def recommend_action(packet, version):
    """回放与在线共用模型前置决策。只允许使用传入的新证据。"""
    if version not in VERSIONS:
        raise ValueError("未知策略版本")
    text = packet["utterance"].strip()
    ctx = packet["context"]
    project = packet["project_id"]
    history = [row for row in packet["history"] if row.get("project_id") == project]
    action = direct_control(text)
    if action == "clarify_scope" and "scope" not in version:
        action = "repeat" if packet["playback"]["status"] == "interrupted" else "rephrase"
    edit = re.search(r"更正|我刚才说错|纠正|改口|说反了|之前说错|我(?:只|仅)(?:做|负责|参与)|其实我|我负责的是|不对.{0,5}我", text)
    hypothetical = re.match(r"(假设|如果|假如|要是)", text)
    has_answer = re.search(r"我(?:们)?(?:会|先|用|把|通过)|根据|发现|实测|实际返回|因为|所以|验证了", text)
    if not action and not hypothetical and not has_answer and (edit or ctx.get("correction_of")):
        action = "correct_role"
    if not action and hypothetical and re.search(r"如何|怎么|什么|[?？]$", text):
        action = "rephrase"
    evidence = []
    if not action:
        prior = {e for h in history for e in h.get("evidence_ids", [])}
        evidence = [e for e in dict.fromkeys(packet.get("evidence_ids", ctx.get("new_evidence_ids", []))) if e not in prior]
        changed = bool(history and adds_condition(history[-1]["question"], packet["question"]))
        further = bool(re.search(r"但|除非|新增|相反|如果|另一个|还没|取决于|新证据|有个例外|补充", text))
        repeated = ctx["depth"] >= 2 and not changed and not evidence and not further and not ctx.get("correction_of")
        decline = DECLINE.search(text) or re.search(r"没有.{0,5}(?:过|经验)|没做|换.{0,4}(?:一个|方向|问题|话题)|不便|跳过", text)
        stop = ctx["remaining_seconds"] <= 15 or (decline and not has_answer)
        if "depth" in version and (stop or repeated):
            action = "pivot"
            evidence = []
        else:
            action = "ask"
    target = None if action in {"wait", "repeat", "pivot"} else project
    return {"action": action, "target": target, "evidence_ids": evidence}


def goal_states(plan, turns):
    """跨环节按出题目标、项目和证据范围回放。已解释不等于已验证。"""
    sid = plan.get("session_id")
    rows = [t for t in turns if t.get("session_id") == sid and not t.get("retracted")]
    positions = answer_positions(rows)
    states = {}
    for stage in plan.get("stages", []):
        if stage["id"] == "questions":
            continue
        key = (stage["id"], stage.get("project_id"), "opening")
        goal = stage.get("objective_ref") or {}
        states[key] = {"stage": stage["id"], "project_id": key[1], "target": "opening", "state": "unasked",
                       "label": goal.get("label") or stage.get("title", stage["id"]),
                       "source": goal.get("quote") or stage.get("reason", ""),
                       "minutes": stage.get("minutes", 0), "attempts": 0}
    counted = set()
    for row in rows:
        if row["turn_id"] in counted:
            continue
        counted.add(row["turn_id"])
        stage = row.get("stage_id")
        if not stage or stage == "questions":
            continue
        d = row.get("decision") or {}
        project = d.get("project_id")
        name = d.get("asked_target") or "opening"
        key = (stage, project, name)
        if key not in states and name == "opening":
            # 进环节时换了项目来问，仍是计划里的那一条，只是原先配的考察点不再作数。
            planned = next((k for k, v in states.items() if k[0] == stage and k[2] == name and v["state"] == "unasked"), None)
            moved = {"project_id": project, "label": row.get("stage_title", stage), "source": ""}
            states = {key if k == planned else k: {**v, **moved} if k == planned else v for k, v in states.items()}
        state = states.setdefault(key, {"stage": stage, "project_id": project, "target": name, "attempts": 0,
                                        "state": "asked", "label": row.get("stage_title", stage)})
        switch = d.get("project_switch") or {}
        if switch.get("ownership") in {"teammate", "excluded", "confirmed"}:
            state.update(state="declined" if switch["ownership"] == "excluded" else "corrected",
                         turn_id=row["turn_id"], basis="本人更新了分工范围")
        if row["turn_id"] not in positions:
            if d.get("refusal_closed"):
                state.update(state="declined", basis="本人明确要求停止讨论")
            if state["state"] == "unasked":
                state.update(state="asked")
            continue
        status, reason = "answered", "已收到本人原答"
        if d.get("answer_signal") in {"outside", "declined"}:
            status, reason = "declined", "本人说明不负责或暂不讨论"
        elif row.get("correction_of") or switch.get("responsibility"):
            status, reason = "corrected", "本人已更正，旧前提失效"
        elif d.get("probe") == "reconcile":
            status, reason = "conflict", "前后两条依据尚待核对"
        elif d.get("answer_signal") in {"settled", "evidence", "explanation", "complete", "mechanism"} or d.get("need") == "resolved":
            status, reason = "explained", "提示后给出解释，尚未运行验证" if row.get("assisted") else "本场已给出解释，尚未运行验证"
        receipt = row.get("challenge_receipt") or {}
        if receipt.get("verification") == "verified":
            status = "verified" if receipt.get("suite_passed") else "conflict"
            reason = "仅覆盖这次同版运行，帮助情况另列"
            state["run_id"] = receipt.get("run_id")
        state.update(state=status, basis=reason, turn_id=row["turn_id"], attempts=state["attempts"] + 1,
                     level=d.get("difficulty"), version=d.get("source_version"))
        next_key = d.get("next_target")
        if next_key and next_key != name:
            states.setdefault((stage, project, next_key), {"stage": stage, "project_id": project, "target": next_key,
                              "label": d.get("target_label", next_key), "state": "asked", "attempts": 0,
                              "source": d.get("reason", "")})
    return list(states.values())
