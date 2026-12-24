"""将单文件预测绑定到工作台的固定训练检查，禁止跨版本推翻原判。"""

import ast
import hashlib
import json

from proofpilot.core.errors import StateConflictError
from proofpilot.domain.counterfactual.contrast import distinguish_rule, project_outputs, rule_output
from proofpilot.domain.retrieval.source_examples import parse_return_assertion
from proofpilot.domain.sandbox_runner import SAFE_BUILTINS, execute, validate_function

ORAL_QUESTION = "这次先口头讨论。请给一个能检验你刚才判断的输入，并说说预期结果。"
PREDICTIONS = {"我预测全部通过。": "pass", "我预测至少一项不通过。": "fail"}
CONSENT = "我同意实战验证。"


def file_assertions(source: str) -> list[str]:
    """只提取文件最外层的断言文字。原模块、断言表达式和其他语句均不执行。"""
    try:
        nodes=[node for node in ast.parse(source).body if isinstance(node,ast.Assert)]
        if not 1<=len(nodes)<=4:
            return []
        return [ast.unparse(node) for node in nodes]
    except (TypeError,SyntaxError,ValueError,RecursionError):
        return []


def project_probe(filename: str, source: str, claims: list[str]) -> dict | None:
    """从项目文件定位单个顶层函数；无法完整承载时不截取部分样例判分。"""
    assertions = [line.strip() for line in claims if line.strip().startswith("assert ")]
    if not assertions:
        assertions=file_assertions(source)
    if not 1 <= len(assertions) <= 4:
        return None
    try:
        examples = [parse_return_assertion(line) for line in assertions]
        symbol = examples[0][0]
        tree = ast.parse(source)
        (fn,) = [node for node in tree.body if getattr(node, "name", None) == symbol]
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list or fn.args.kwonlyargs:
            return None
        snippet = ast.get_source_segment(source, fn)
        if not snippet or len(snippet) > 1800 or fn.args.vararg or fn.args.kwarg:
            return None
        validate_function(snippet, symbol)
        local = {a.arg for a in (*fn.args.posonlyargs, *fn.args.args)}
        arity = len(local)
        local.update(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        if any(isinstance(n, ast.Name) and n.id not in local and n.id not in SAFE_BUILTINS for n in ast.walk(fn)):
            return None
        tests = []
        for i, (name, args, expected) in enumerate(examples, 1):
            if name != symbol or len(args) != arity:
                return None
            if any(type(v) not in (int, str, bool, type(None)) for v in [*args, expected]):
                return None
            tests.append({"name": f"项目样例{i}", "input": args, "expected": expected})
    except (ValueError, TypeError, SyntaxError, RecursionError, OverflowError):
        return None
    digest = hashlib.sha256(source.encode()).hexdigest()
    label = f"{filename} 第{fn.lineno}至{fn.end_lineno}行"
    input_facts = [
        f"样例{i}的第{j}个字符串实参的Python len值为{len(value)}"
        for i, case in enumerate(tests, 1) for j, value in enumerate(case["input"], 1)
        if isinstance(value, str)
    ]
    task = {
        "title": f"项目样例 · {symbol}", "skill": "项目样例核对", "skill_id": "programming-api",
        "family_id": "project-example", "kind": "python", "split": "train", "independent_retest": False, "difficulty": "intermediate",
        "expected_minutes": 3, "function": symbol, "tests": tests, "grade_version": "example-v1:" + digest,
        "prompt": f"单独运行{label}的函数，不加载其他项目代码。以下预期由你提供，不计入独立复测。\n"
                  + "\n".join(assertions),
    }
    lab_id = "project-" + run_snapshot("examples", task, snippet).removeprefix("suite:")[:24]
    return {
        "probe_id": lab_id, "mutation_type": "project_example", "mutation_label": "项目样例预测",
        "path": filename, "symbol": symbol, "line_start": fn.lineno, "line_end": fn.end_lineno,
        "before_code": snippet, "after_code": "", "unified_diff": snippet,
        "question": f"单独运行{symbol}，你提供的{len(tests)}个项目样例会全部通过吗？请先预测，再核对边界。",
        "deterministic_oracle": "", "expected_reasoning_points": [], "skill_domain": task["skill_id"],
        "ast_verified": True, "lab_id": lab_id, "project_task": task, "lab_prompt": task["prompt"],
        "input_facts": input_facts,
        "practice_goal": f"只核对{label}的{symbol}与本轮{len(tests)}个样例。",
        "assessment_snapshot": run_snapshot(lab_id, task, snippet),
    }


def make_probe(filename: str, source: str, labs: dict) -> dict | None:
    """只为能完整交给模型和训练沙盒的独立函数生成原样验证题。"""
    if len(source) > 1800:
        return None
    for lab_id, task in labs.items():
        if task["split"] != "train" or task["kind"] != "python" or not task.get("tests"):
            continue
        try:
            validate_function(source, task["function"])
        except (ValueError, SyntaxError):
            continue
        n = len(task["tests"])
        goal = f"原样运行{task['function']}，核对「{task['title']}」的{n}项训练检查能否全部通过。"
        return {
            "probe_id": f"source-{lab_id}",
            "mutation_type": "source_run",
            "mutation_label": "原文件运行预测",
            "path": filename,
            "symbol": task["function"],
            "line_start": 1,
            "line_end": len(source.splitlines()),
            "before_code": source,
            "after_code": "",
            "unified_diff": source,
            "question": f"请预测这份原文件能否通过「{task['title']}」的全部{n}项训练检查。你最想核对哪个边界？",
            "deterministic_oracle": "",
            "expected_reasoning_points": [],
            "skill_domain": task["skill_id"],
            "ast_verified": True,
            "lab_id": lab_id,
            "lab_prompt": task["prompt"],
            "practice_goal": goal,
            "assessment_snapshot": run_snapshot(lab_id, task, source),
        }
    return None


def run_snapshot(lab_id: str, task: dict, source: str) -> str:
    """对实际源码字节、入口、评分版本和有序用例一起取摘要。"""
    conditions = [lab_id, task["function"], task["grade_version"], task["tests"], source]
    payload = json.dumps(conditions, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "suite:" + hashlib.sha256(payload.encode()).hexdigest()


async def check_original(plan,stage,scan,question,body,labs):
    """运行本场冻结的一份独立函数与已登记样例；不接受前端传入代码、预期值或成绩。"""
    frozen=stage.get("probe") or {}
    original=frozen.get("question") or ""
    probes=(scan or {}).get("counterfactual_probes",[])
    probe=probes[0] if probes else {}
    kind=probe.get("mutation_type")
    file_hash=(scan or {}).get("source_file_sha256")
    material=plan["material"]
    if (kind not in {"project_example","source_run"} or not file_hash or file_hash!=material.get("commit")
        or frozen.get("probe_id")!=probe.get("probe_id") or frozen.get("before_code")!=probe.get("before_code")
        or body.source_check.snapshot!=frozen.get("assessment_snapshot")
        # 从别的环节转过来时，原题前面有一句接话。原题本身一个字都不能变。
        or not original or not question.endswith(original)):
        raise StateConflictError("核对请求与已确认的源码题不一致。")
    task=probe.get("project_task") if kind=="project_example" else labs.get(probe.get("lab_id"))
    if (not task or task.get("split")!="train" or task.get("kind")!="python" or task.get("independent_retest")
        or not task.get("tests") or task["function"]!=probe["symbol"]
        or run_snapshot(probe["lab_id"],task,probe["before_code"])!=body.source_check.snapshot):
        raise StateConflictError("当前样例或函数版本已经变化，请重新准备。")
    raw=await execute(task,probe["before_code"])
    completed=raw["execution"]=="completed"
    passed=sum(bool(t["passed"]) for t in raw["tests"])
    prediction=body.source_check.prediction
    matched=(bool(raw["passed"])==(prediction=="pass")) if completed else None
    decision="预测全部通过" if prediction=="pass" else "预测有样例失败"
    # 只展示本人输入的样例。题库内部检查只公开汇总。
    tests=raw["tests"] if kind=="project_example" else []
    count=len(raw["tests"]) if completed else len(task["tests"])
    check={"source_hash":file_hash,"snapshot":body.source_check.snapshot,"prediction":prediction,
           "matches_prediction":matched,"passed_count":passed if completed else None,
           "total_count":count,"execution":raw["execution"],"tests":tests,"feedback":raw["feedback"]}
    if completed:
        comparison="和你的预测一致" if matched else "和你的预测不同"
        summary=f"按本场源码运行，{count}项中通过{passed}项，{comparison}。"
        line=summary+("哪个输入最能检验这段判断？" if matched else "你想先检查哪个条件？")
    else:
        summary="本次运行没有完成，保留预测，不判对错。"
        line=summary+"你会从哪一步排查？"
    return {
      "engine":"sandbox","usage":{"mode":"source_check"},"evidence_ids":[probe["probe_id"]],
      "workflow_trace":[],"answer":decision+("。"+body.answer.strip() if body.answer.strip()!=decision else "。"),
      "question":question,"stage_id":stage["id"],"stage_title":stage["title"],"host":stage["host"],
      "interaction_mode":body.interaction_mode,"scan_id":material["scan_id"],"probe_index":0,
      "probe_id":probe["probe_id"],"skill_domain":probe["skill_domain"],"source_check":check,
      "next_action":"clarify","decision":{"intent":"source_check","need":"discussion","gate":"discussion"},
      "next_step":line,"followup_question":line,"summary":summary,"verdict":"ungraded",
      "uncertainty":"仅代表这份函数和这些样例，不计为独立能力成绩。","premise_status":"unchecked",
      "strengths":[],"gaps":[],"quote_alignments":[],"rejected_false_gaps":[]}


def offer_rule_check(draft: dict, probe: dict, answer: str) -> None:
    """把工作流的规则复述作为待确认草稿，不凭模型对原话的解释直接判分。"""
    expression = draft.pop("rule_expression", "").strip()
    summary = draft.pop("rule_summary", "").strip().rstrip("。！？")
    quote = (draft.get("retained_quote") or "").strip()
    if (not summary or not quote or quote not in answer or not probe.get("project_task")
            or draft.get("next_action") == "wait" or draft.get("static_review")):
        return
    case = distinguish_rule(probe["before_code"], probe["project_task"], expression)
    if not case:
        return
    confirmation = f"我理解的是，{summary}。是这个意思吗？"
    question = confirmation + f"如果是，请预测{probe['symbol']}({case['input']!r})的返回值，并解释依据。复述有误可以直接更正。"
    draft.update(
        rule_offer={**case, "quote": quote, "confirmation": confirmation,
                    "model_verdict": draft["verdict"], "model_action": draft["next_action"]},
        route_basis="check_interpretation", next_action="clarify", followup_question=question, next_step=question,
        verdict="ungraded", strengths=[], gaps=[], retained_quote="",
        summary="我先核对自己对这句话的理解，再听你解释新输入。",
        change_reason="候选人尚未确认复述，暂不评分。", uncertainty="复述及表达式可能有误。",
    )


async def run_contrast(probe: dict, receipt: dict, prediction: str) -> dict:
    """将当前回答的预测与原函数的一次新执行比对，不复用或改写原样例的回执。"""
    return await _check_value(probe, receipt["contrast"], prediction, source_receipt=receipt["attempt_id"])


async def check_rule_prediction(probe: dict, prior: dict, prediction: str) -> dict:
    """只运行用户在本题授权核对的原函数，模型生成的表达式从不进入执行器。"""
    return await _check_value(probe, prior["rule_offer"], prediction, source_turn=prior["turn_id"])


def plan_prediction(probe: dict, prior: dict, prediction: str, *, available: bool) -> dict:
    """比较本人预测、已确认的复述和原实现，只向工作流提出当前合适的一种取证动作。"""
    offer = prior["rule_offer"]
    value = offer["input"]
    proposed = _parse_prediction(prediction)
    original = project_outputs(probe["before_code"], [value])
    interpretation = rule_output(offer["expression"], value)
    if not original or original[0] == interpretation:
        raise ValueError("当前输入已经不能区分这两种解释，请重新核对本题。")
    call = f"{probe['symbol']}({value!r})"
    if proposed == original[0]:
        action = "explain_revision"
        reason = "预测与源码推演一致，但与刚确认的规则不同。先听你解释变化，无需运行。"
    elif proposed != interpretation:
        action = "clarify_value"
        reason = "预测与复述、源码推演都不同。先确认返回值和推理过程，避免验证错对象。"
    elif available:
        action = "verify_boundary"
        reason = "原样例下两种解释都能成立。换到这个输入，你的预测与刚才的规则一致，却与源码推演不同。"
    else:
        action = "discuss_boundary"
        reason = "本轮先口头核对分歧，暂不进入实战。"
    return {
        "action": action, "reason": reason, "call": call, "input": value, "predicted": repr(proposed),
        "source_turn": prior["turn_id"], "original_snapshot": probe["assessment_snapshot"],
    }


def focused_task(probe: dict, decision: dict) -> dict:
    """用服务端保存的原函数、追问输入和本人预测建立单独的训练检查。"""
    if decision["original_snapshot"] != probe["assessment_snapshot"]:
        raise ValueError("选题与原始项目版本已不一致")
    return {
        **probe["project_task"],
        "title": f"边界核对 · {decision['call']}",
        "prompt": (f"只运行 {decision['call']}，核对你的预测 {decision['predicted']}。"
                   "先保留原代码。修改后只能说明新版本的行为。"),
        "tests": [{"name": "本轮边界预测", "input": [decision["input"]],
                   "expected": _parse_prediction(decision["predicted"])}],
    }


def apply_plan(result: dict, probe: dict, plan: dict) -> None:
    """工作流确认取证动作后绑定判据，准备中的口答不得算作技术错误。"""
    call, predicted = plan["call"], plan["predicted"]
    action = result.get("route_basis")
    if result.get("next_action") == "wait":
        result.update(verdict="ungraded", strengths=[], gaps=[], retained_quote="", next_step="请继续想，准备好再告诉我。",
                      summary="等你说完再判断，这一轮不计分。")
        return
    if (action != plan["action"] and action != "discuss_boundary") or (
        action == "verify_boundary" and result.get("next_action") != "challenge"
    ):
        # The service must opt into the same action. Never open the generic lab by accident.
        action = "discuss_boundary"
    questions = {
        "explain_revision": f"你对 {call} 的预测是 {predicted}。刚才复述的规则会给出不同结果，你补上了哪个条件？",
        "clarify_value": f"你填的 {predicted} 是 {call} 的最终返回值吗？能按执行顺序说说怎么算出来的吗？",
        "discuss_boundary": f"先不运行。只看 {call}，你会从哪个条件开始推导返回值？",
        "verify_boundary": f"你预测 {call} 返回 {predicted}。要保留原函数跑这一例，还是先口头推演？",
    }
    if action != plan["action"]:
        plan = {**plan, "action": action, "reason": "本轮先听你解释，不自动安排运行。"}
    invite = action == "verify_boundary"
    if invite:
        task = focused_task(probe, plan)
        result["assessment_snapshot"] = run_snapshot(probe["lab_id"], task, probe["before_code"])
        result["challenge_goal"] = task["prompt"]
    plan = {**plan, "readiness": result.pop("boundary_readiness", "unspecified")}
    result.update(
        case_decision=plan, route_basis=action, next_action="challenge" if invite else "clarify",
        verdict="contradicted" if invite else "ungraded", next_step=questions[action],
        summary=plan["reason"], change_reason=plan["reason"], strengths=[], gaps=[],
        uncertainty="仅静态推演这一例，尚未取得实际执行回执。", retained_quote="",
    )


def _parse_prediction(prediction: str):
    """解析用户提交的单个标量，拒绝表达式或程序。"""
    try:
        expected = ast.literal_eval(prediction.strip())
    except (ValueError, SyntaxError, RecursionError) as exc:
        raise ValueError("请填写一个Python返回值，字符串须加引号，也可以留空。") from exc
    if type(expected) not in (bool, str, int, type(None)):
        raise ValueError("预测支持整数、字符串、布尔值或None。")
    if isinstance(expected, str) and any(0xD800 <= ord(c) <= 0xDFFF for c in expected):
        raise ValueError("预测字符串含无效字符。")
    return expected


async def _check_value(probe: dict, case: dict, prediction: str, **source) -> dict:
    """将给出的返回值与本轮冻结输入的实际输出比较。"""
    task = probe["project_task"]
    expected = _parse_prediction(prediction)
    label = "口答新输入" if "source_turn" in source else "回场新输入"
    test = {"name": label, "input": [case["input"]], "expected": expected}
    check_task = {**task, "tests": [test]}
    result = await execute(check_task, probe["before_code"])
    observation = {
        "call": f"{task['function']}({case['input']!r})", "predicted": repr(expected),
        **source, "execution": result["execution"],
        "check_snapshot": run_snapshot(probe["lab_id"], check_task, probe["before_code"]),
        "original_snapshot": probe["assessment_snapshot"],
    }
    if "expression" in case:
        observation["confirmed_rule"] = case["expression"]
    else:
        observation.update(separated=case["separated"], survivors=case["survivors"], contrast=case["contrast"])
    if result["execution"] == "completed":
        check = result["tests"][0]
        observation.update(actual=check["actual_preview"], matched=check["passed"])
    return observation


def check_first_prediction(draft: dict, probe: dict, answer: str, *, allow_invitation: bool = False) -> None:
    """仅复核已明确选择的原始样例预测；不根据返回值判定口头解释。"""
    predicted = PREDICTIONS.get(answer.strip().removesuffix(CONSENT).strip())
    task = probe.get("project_task")
    if not task or not predicted or draft.get("next_action") == "wait":
        return
    tests = task["tests"]
    if any(len(t["input"]) != 1 for t in tests):
        return
    inputs = [t["input"][0] for t in tests]
    outputs = project_outputs(probe["before_code"], inputs)
    if outputs is None:
        return
    failures = [i for i, t in enumerate(tests) if outputs[i] != t["expected"]]
    agrees = (predicted == "pass") == (not failures)
    index = failures[0] if failures else 0
    detail = (f"{task['function']}({inputs[index]!r})推得{outputs[index]!r}，"
              f"样例预期为{tests[index]['expected']!r}。")
    review = {
        "model_verdict": draft["verdict"], "model_action": draft.get("next_action"),
        "checked": len(tests), "failed": len(failures), "basis": "bounded_ast",
    }
    permitted = allow_invitation or answer.strip().endswith(CONSENT)
    invitation = not agrees and permitted and draft.get("next_action") == "challenge"
    action = "advance" if agrees else "challenge" if invitation else "clarify"
    question = ("这组样例的预测已经核对。想继续验证其他边界，还是进入下一题？" if agrees
                else "这次推演和你的预测有分歧。要原样运行一次吗？" if invitation
                else "能按代码顺序解释一下这个输入的结果吗？")
    draft.update(
        static_review=review, verdict="supported" if agrees else "contradicted",
        next_action=action, next_step=question, followup_question=question,
        summary=f"按函数体静态推演，{len(tests)}项中有{len(tests)-len(failures)}项符合样例预期。{detail}",
        strengths=[], gaps=[] if agrees else ["整组预测与静态推演不同。"],
        uncertainty="尚未执行。这次只核对样例预测，不据此判断是否理解实现。",
        change_reason="静态核对只覆盖此次提交的明确样例。", route_basis="bounded_project_prediction",
    )


def comparison_input(prior: dict, receipt: dict) -> dict:
    """只对用户明确选择的整组预测裁决，保留自由回答的语义不确定性。"""
    answer = prior["answer"].strip().removesuffix(CONSENT).strip()
    return {
        "receipt_id": receipt["attempt_id"],
        "predicted": "pass" if (prior.get("case_decision") or {}).get("action") == "verify_boundary"
        else PREDICTIONS.get(answer, "unknown"),
        "observed": {True: "pass", False: "fail"}.get(receipt.get("suite_passed"), "unknown"),
    }


def explain_review(review: dict) -> str:
    """将工作流核对结果显示为具体判断，区分整组检查与其他输入的正确性。"""
    basis = review["basis"]
    if basis == "scope_mismatch":
        return "本次提交或检查条件与原判不同，不能据此改判。"
    if basis == "incomplete_execution":
        return "本次没有取得全部训练检查的执行结果。"
    if basis == "no_binary_prior":
        return "原回答或面试官原判未明确断言整组检查的结果，保留本次运行事实。"
    outcome = "全部通过" if review["observed"] == "pass" else "至少一项未通过"
    relation = "一致" if basis == "matched" else "不符"
    return f"同一源码、同一组检查实际{outcome}，与原预测{relation}。本次只核对运行预测，解释和其他边界仍需验证。"
