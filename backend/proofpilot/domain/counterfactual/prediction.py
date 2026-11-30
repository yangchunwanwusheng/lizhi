"""从可确认的提交与入队顺序变化构造预测题。"""

import ast
import copy


def build_order_prediction(probe: dict) -> dict | None:
    """仅在两个版本唯一互换相邻操作时生成假设性预测题。"""
    before, after = probe.get("before_code"), probe.get("after_code")
    if not isinstance(before, str) or not isinstance(after, str):
        return None
    try:
        original, changed = ast.parse(before), ast.parse(after)
    except (SyntaxError, ValueError):
        return None

    matches = []
    for function in original.body:
        if not isinstance(function, ast.AsyncFunctionDef):
            continue
        for index in range(len(function.body) - 1):
            first = _operation(function.body[index])
            second = _operation(function.body[index + 1])
            if {first, second} == {"commit", "enqueue"}:
                matches.append((function, index, first))
    if len(matches) != 1:
        return None
    function, index, first = matches[0]
    # 同名操作即使位于其他函数或嵌套结构中，也不能排除其影响。
    calls = [_call_kind(node) for node in ast.walk(original) if isinstance(node, ast.Call)]
    if calls.count("commit") != 1 or calls.count("enqueue") != 1:
        return None
    swapped = copy.deepcopy(original)
    target = swapped.body[original.body.index(function)]
    target.body[index], target.body[index + 1] = target.body[index + 1], target.body[index]
    if ast.dump(swapped, include_attributes=False) != ast.dump(changed, include_attributes=False):
        return None

    before_has_message = first == "enqueue"
    answer_id = "yes_no" if before_has_message else "no_yes"
    explanation = (
        "原版先入队、再提交；改版先提交、再入队。" if before_has_message else "原版先提交、再入队；改版先入队、再提交。"
    )
    return {
        "question": (
            "假设队列初始为空且独立于数据库，入队立即生效且成功；两版均执行到这两条语句，"
            "本次commit抛错并中止函数，其他代码不改变队列，且无并发、消息消费、重试或外部干扰。"
            "失败后原版和改版的队列分别是否留有消息？这只是题设推演，不代表实际生产结果。"
        ),
        "choices": [
            {"id": "yes_yes", "label": "原版有，改版有"},
            {"id": "yes_no", "label": "原版有，改版无"},
            {"id": "no_yes", "label": "原版无，改版有"},
            {"id": "no_no", "label": "原版无，改版无"},
        ],
        "answer_id": answer_id,
        "explanation": explanation + "提交失败会中止后续语句；独立队列中已入队的消息不会被数据库回滚。",
    }


def _call_kind(node: ast.Call) -> str | None:
    """识别指定对象上的两个操作。"""
    func = node.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if (func.value.id, func.attr) in {("db", "commit"), ("queue", "enqueue")}:
            return func.attr
    return None


def _operation(node: ast.stmt) -> str | None:
    """仅识别独立的await调用语句。"""
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Await) and isinstance(node.value.value, ast.Call):
        return _call_kind(node.value.value)
    return None
