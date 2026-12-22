"""把当场的本人原话和新输入核对绑定在同一场次。模型和客户端都不能提交执行结果。"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from proofpilot.core.errors import StateConflictError
from proofpilot.domain import source_practice as practice
from proofpilot.domain.interview_timeline import answer_positions


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_turn: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["correct", "discuss", "verify"]
    prediction: str | None = Field(default=None, min_length=1, max_length=120)
    consent: bool = False

    @model_validator(mode="after")
    def check(self):
        if self.action == "verify" and (not self.consent or not self.prediction):
            raise ValueError("先给出预测，并确认只运行这一例。")
        if self.action != "verify" and self.consent:
            raise ValueError("只讨论或纠正时不接受运行授权。")
        if self.prediction is not None:
            practice._parse_prediction(self.prediction)
        return self


def original_probe(plan, stage, scan):
    """核对源文件、函数、登记样例、训练用途与本场冻结题，拒绝旧快照或题库复测。"""
    stored = stage.get("probe") or {}
    material = plan["material"]
    probes = (scan or {}).get("counterfactual_probes", [])
    probe = probes[0] if probes else {}
    task = probe.get("project_task") or {}
    digest = (scan or {}).get("source_file_sha256")
    if (not plan.get("live") or stage["id"] != "project" or material.get("origin") != "file"
            or not digest or digest != material.get("commit") or material.get("scan_id") != scan.get("scan_id")
            or probe.get("mutation_type") != "project_example" or task.get("kind") != "python"
            or task.get("split") != "train" or task.get("family_id") != "project-example"
            or task.get("independent_retest", False) is not False
            or task.get("grade_version") != "example-v1:" + digest or task.get("function") != probe.get("symbol")
            or not 1 <= len(task.get("tests") or ()) <= 4
            or any(not probe.get(k) or probe[k] != stored.get(k) for k in ("assessment_snapshot", "probe_id", "before_code", "symbol"))
            or practice.run_snapshot(probe["lab_id"], task, probe["before_code"]) != probe["assessment_snapshot"]):
        raise StateConflictError("本题的函数或样例已经变化，请重新核对。")
    return probe


_OPERATORS = {
    "超过": ">", "大于": ">", "高于": ">", "多于": ">", "晚于": ">", "至少": ">=", "不少于": ">=",
    "不低于": ">=", "大于等于": ">=", "大于或等于": ">=", "达到": ">=", "满": ">=",
    "小于": "<", "少于": "<", "低于": "<", "早于": "<", "不到": "<", "不足": "<",
    "至多": "<=", "不超过": "<=", "不大于": "<=", "小于等于": "<=", "小于或等于": "<=",
    "严格大于": ">", "严格小于": "<", "等于": "==", "不等于": "!=",
}
_THRESHOLD = re.compile(r"(?P<op>" + "|".join(sorted(_OPERATORS, key=len, reverse=True)) +
                        r")\s*(?P<n>-?[0-9]{1,8})(?![0-9.])")
_EXPLICIT = re.compile(r"(?<![\w.])x\s*(?:>=|<=|==|!=|>|<)\s*-?[0-9]{1,8}(?![0-9.])")


def interpretation(text):
    """局部原话只提出待确认解释。无法确定方向、多个阈值、反问等保持口述。"""
    if len(text) > 500 or re.search(r"[?？]|(?:并非|也许|可能|不确定|没说|不一定|不是|或者|我猜)", text):
        return None
    formal = _EXPLICIT.findall(text)
    if len(formal) == 1 and not _THRESHOLD.search(text):
        return formal[0], formal[0]
    hits = list(_THRESHOLD.finditer(text))
    if len(hits) != 1 or formal:
        return None
    hit = hits[0]
    clause = re.split(r"[。；！？\n]", text[:hit.start()])[-1] + text[hit.start():].split("。")[0]
    if re.search(r"不$|没$", text[:hit.start()]) or re.search(r"(?:不|没|[Ff]alse|为假|否则|除非|且|同时)", text[hit.end():]):
        return None
    if not re.search(r"才|就|时|返回|为真|[Tt]rue|条件|需要|满足", clause):
        return None
    return clause.strip(), "x " + _OPERATORS[hit["op"]] + " " + str(int(hit["n"]))


def attach(turn, probe):
    """只挂到本次有效回答。实际运行需要后续的独立授权。"""
    if (turn.get("control") or turn.get("next_action") != "clarify" or turn.get("source_check")
            or turn.get("rule_offer") or turn.get("move_to") or turn.get("correction_of")):
        return
    if any(len(t["input"]) != 1 for t in probe["project_task"]["tests"]):
        return
    answer = turn.get("answer") or ""
    proposed = interpretation(answer)
    if not proposed:
        return
    quote, expression = proposed
    if not quote or quote not in answer:
        return
    draft = {"rule_expression": expression, "rule_summary": f"条件为 {expression}",
             "retained_quote": quote, "verdict": "ungraded", "next_action": "clarify"}
    practice.offer_rule_check(draft, probe, answer)
    offer = draft.get("rule_offer")
    if not offer:
        turn["boundary_status"] = "no_witness"
        return
    call = f"{probe['symbol']}({offer['input']!r})"
    offer.update(call=call, original_snapshot=probe["assessment_snapshot"], mode="explicit")
    turn["rule_offer"] = offer
    # 保留真实主持问句和引用。可选核对单列，不把本地选出的输入冒充模型提问。


def resolve(probe, prior, choice, turns):
    if (not prior or prior.get("turn_id") != choice.source_turn or prior["turn_id"] not in answer_positions(turns)
            or prior.get("probe_id") != probe["probe_id"] or prior.get("stage_id") != "project"
            or any(t.get("boundary_of") == choice.source_turn for t in turns)):
        raise StateConflictError("本题已经变化，请核对最近的回答。")
    offer = prior.get("rule_offer") or {}
    rebuilt = {"answer": prior["answer"], "next_action": "clarify"}
    attach(rebuilt, probe)
    if not offer or rebuilt.get("rule_offer") != offer:
        raise StateConflictError("解释与原话或输入范围不一致。")
    if choice.action == "correct":
        return "correct", None
    if choice.action == "discuss":
        return "discuss", None
    try:
        decision = practice.plan_prediction(probe, prior, choice.prediction, available=True)
    except ValueError as exc:
        raise StateConflictError(str(exc)) from exc
    return decision["action"], decision


def check_snapshot(probe, offer, prediction):
    test = {"name": "口答新输入", "input": [offer["input"]], "expected": practice._parse_prediction(prediction)}
    task = {**probe["project_task"], "tests": [test]}
    return practice.run_snapshot(probe["lab_id"], task, probe["before_code"])


async def followup(probe, prior, choice, action, decision, run_id=None):
    offer = prior["rule_offer"]
    call = offer["call"]
    data = {
        "probe_id": probe["probe_id"], "probe_index": 0, "scan_id": prior["scan_id"],
        "boundary_of": prior["turn_id"], "control": True, "answer": "", "next_action": "clarify",
        "decision": {"intent": "boundary", "wording": "stage_prompt", "need": "discussion", "gate": "discussion",
                     "project_id": (prior.get("decision") or {}).get("project_id")},
        "verdict": "ungraded", "engine": "control", "workflow_trace": [], "evidence_ids": [],
        "usage": {"mode": "boundary_discussion"}, "strengths": [], "gaps": [], "rejected_false_gaps": [],
        "quote_alignments": [], "premise_status": "unchecked", "uncertainty": "",
        "rule_response": "correct" if action == "correct" else "unconfirmed" if action == "discuss" else "confirm",
        "parent_turn_id": prior["turn_id"], "boundary_status": action,
        "boundary_call": call, "boundary_prediction": choice.prediction,
    }
    if action == "verify_boundary" and run_id:
        try:
            check = await practice.check_rule_prediction(probe, prior, choice.prediction)
        except (ValueError, IndexError, KeyError, TypeError):
            check = {}
        valid = (
            check.get("execution") == "completed" and check.get("source_turn") == prior["turn_id"]
            and check.get("original_snapshot") == probe["assessment_snapshot"]
            and check.get("check_snapshot") == check_snapshot(probe, offer, choice.prediction)
            and check.get("call") == call and check.get("predicted") == decision["predicted"]
            and check.get("confirmed_rule") == offer["expression"] and type(check.get("matched")) is bool
            and bool(check.get("actual"))
        )
        data.update(engine="sandbox", usage={"mode": "boundary_check"}, case_decision=decision)
        if valid:
            data.update(new_input_check={**check, "run_id": run_id}, boundary_status="observed")
            label = "新输入核对"
            summary = f"你预测 {check['predicted']}，实测 {call} 返回 {check['actual']}。"
            prompt = "如果改成你最初说的规则，原来的样例能发现这个变化吗？"
        else:
            data["boundary_status"] = "unresolved"
            label, summary = "核对未决", "未取得可核对的同版回执。"
            prompt = "先按原函数推演，这个输入会走哪条分支？"
    elif action == "correct" or action == "explain_revision":
        label = "已更正解释" if action == "correct" else "已调整预测"
        summary = (f"你已把 {call} 的预测改成 {choice.prediction}。" if choice.prediction else "已撤销刚才的复述。")
        prompt = "原先的理解漏掉了哪个条件？"
    elif action == "clarify_value":
        label, summary = "核对预测", "预测与两种解释都不同，尚未运行。"
        prompt = f"你怎样推导出 {call} 的返回值？"
    else:
        label, summary = "只讨论边界", "已选择口述。"
        prompt = f"对照原来的样例，{call} 能区分哪两种情况？"
    data.update(control_label=label, summary=summary, next_step=summary + prompt, followup_question=summary + prompt)
    return data
