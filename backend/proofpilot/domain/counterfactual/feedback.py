"""区分自由作答记录、可核验的预测和模型评审。"""

from __future__ import annotations

from typing import Any


def ungraded_feedback(answer: str, points: list[str], evidence_id: str, usage: dict, trace: list[dict]) -> dict:
    """返回自查材料与可观察的追问，保留实际调用用量。"""
    quote = answer.strip()[:60]
    return {
        "verdict": "ungraded",
        "premise_status": "unchecked",
        "summary": "本轮回答已记录，语义评审未完成。可对照题目与参考要点复盘。",
        "reference_points": list(points),
        "strengths": [],
        "gaps": [],
        "rejected_false_gaps": [],
        "quote_alignments": [],
        "evidence_ids": [evidence_id],
        "uncertainty": "本轮自由回答未计入能力评分。",
        "next_step": "",
        "followup_question": f"你提到「{quote}」。请给一个具体输入或故障条件，说明观察到什么结果会让你修改这一判断。",
        "workflow_trace": trace,
        "usage": usage,
    }


def apply_prediction(result: dict, prediction: dict) -> None:
    """向用户出示追问，发布时保留答案和解释在服务端。"""
    result["followup_question"] = prediction["question"]
    result["verify_prompt"] = {key: prediction[key] for key in ("question", "choices")}


def assess_prediction(answer: str, prediction: dict, evidence_id: str) -> dict:
    """仅判定已发出的选项所指可观察结果。改写为自由回答时保留原话。"""
    usage = {"mode": "code_prediction", "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    result = ungraded_feedback(answer, [], evidence_id, usage, [])
    choice = next((c for c in prediction["choices"] if c["label"] == answer.strip()), None)
    if choice is not None:
        correct = choice["id"] == prediction["answer_id"]
        result.update(
            verdict="prediction_correct" if correct else "prediction_incorrect",
            summary=prediction["explanation"],
            uncertainty="本次只核对题设中的两项队列结果。",
        )
    else:
        result["summary"] = "已记录你对本题的自由解释。只有明确选择的预测选项可以自动核对。"
    result["followup_question"] = "若把失败点改到入队操作，原版和改版分别可能留下哪一项已完成的操作？你会怎样验证？"
    return result


def review_view(data: dict[str, Any]) -> dict[str, Any]:
    """统一当前反馈与历史回读。等待补充或旧版词块评分都不进入能力观测。"""
    if data.get("receipt_review") and data.get("verdict") != "ungraded":
        return {
            **data, "verdict": "ungraded", "strengths": [], "gaps": [],
            "summary": "这次回场说明单独记录。执行结果见原始回执，口头解释未计分。",
            "uncertainty": "一次运行不能独立验证解释。",
        }
    if data.get("next_action") == "wait" and data.get("verdict") not in (None, "ungraded"):
        return {
            **data,
            "deferred_verdict": data["verdict"],
            "verdict": "ungraded",
            "summary": "等你说完再判断，这一轮不计分。",
            "strengths": [],
            "gaps": [],
            "uncertainty": "等待本人补充，暂不评价技术能力。",
        }
    if data.get("verdict") == "ungraded" or (data.get("usage") or {}).get("mode") not in {
        "offline_deterministic",
        "llm_fallback",
    }:
        return data
    return {
        **data,
        "verdict": "ungraded",
        "summary": "这次历史作答使用了旧版文字匹配规则，现保留为未评分练习。",
        "premise_status": "unchecked",
        "strengths": [],
        "gaps": [],
        "quote_alignments": [],
        "rejected_false_gaps": [],
        "next_step": "",
        "uncertainty": "旧版规则成绩不计入能力评分。",
        "workflow_trace": [],
    }
