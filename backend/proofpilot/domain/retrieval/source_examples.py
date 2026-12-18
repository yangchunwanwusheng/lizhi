"""用显式输入核对固定 Python 函数摘录中的单个返回表达式。"""

from __future__ import annotations

import ast
import operator
from typing import Any


def parse_return_assertion(claim: str) -> tuple[str, list, Any]:
    """只解析一行直接调用与字面量的等式，不执行上传内容。"""
    if len(claim) > 768:
        raise ValueError("assertion too long")
    (statement,) = ast.parse(claim).body
    if not isinstance(statement, ast.Assert) or statement.msg is not None:
        raise ValueError("expected one assertion")
    test = statement.test
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq):
        raise ValueError("expected equality")
    call = test.left
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.keywords:
        raise ValueError("expected a direct positional call")
    return call.func.id, [_literal(arg) for arg in call.args], _literal(test.comparators[0])


def check_return_example(claim: str, evidence: list[dict]) -> dict | None:
    """解析用户的一行等式断言，仅对唯一匹配且完整的普通函数摘录做静态代入。"""
    if not claim.startswith("assert "):
        return None
    unknown = {"status": "unknown", "summary": "样例尚不能核对。请使用一个普通函数、字面量实参和预期值。"}
    if len(claim) > 768:
        return unknown
    try:
        symbol, inputs, expected = parse_return_assertion(claim)
        matches = [e for e in evidence if e.get("symbol") == symbol]
        if len(matches) != 1 or not matches[0].get("complete_python_function"):
            return {"status": "unknown", "summary": "本次摘录未唯一定位到可核对的完整 Python 函数。"}
        span = matches[0]
        parsed = ast.parse(span["excerpt"])
        compile(parsed, "<source excerpt>", "exec", dont_inherit=True)
        (fn,) = parsed.body
        if not isinstance(fn, ast.FunctionDef) or fn.name != symbol or fn.decorator_list:
            return unknown
        args = fn.args
        if args.vararg or args.kwarg or args.kwonlyargs:
            return unknown
        names = [a.arg for a in (*args.posonlyargs, *args.args)]
        if len(names) != len(inputs):
            return unknown
        body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
        if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
            return unknown
        expression = body[0].value
        parts = list(ast.walk(expression))
        if len(parts) > 128 or any(isinstance(n, (ast.Yield, ast.YieldFrom, ast.Await)) for n in parts):
            return unknown
        actual = _value(expression, dict(zip(names, inputs, strict=True)))
    except (ValueError, TypeError, LookupError, SyntaxError, RecursionError, OverflowError):
        return {"status": "unknown", "summary": "该样例依赖未提供的信息，或超出可静态代入的表达式范围。"}
    matches_expected = actual == expected
    outcome = "与预期一致" if matches_expected else "与预期不符"
    return {
        "status": "matches" if matches_expected else "differs",
        "summary": f"按这段函数体代入，得到 {actual!r}，{outcome}（预期 {expected!r}）。",
        "actual": repr(actual),
        "expected": repr(expected),
        "path": span["path"],
        "line": span["line_start"] + body[0].lineno - 1,
    }


def _literal(node: ast.expr) -> Any:
    """读取有界的常见标量及容器字面量。"""
    for part in ast.walk(node):
        if isinstance(part, ast.Constant) and type(part.value) not in (str, int, bool, type(None)):
            raise ValueError("unsupported literal")
        if not isinstance(
            part, (ast.Constant, ast.UnaryOp, ast.USub, ast.UAdd, ast.Load, ast.Tuple, ast.List, ast.Dict)
        ):
            raise ValueError("unsupported literal")
    return ast.literal_eval(node)


def _value(node: ast.expr, inputs: dict) -> Any:
    """对内置字面值解释选中的表达式分支，保留 Python 短路语义。"""
    match node:
        case ast.Name(id=name):
            return inputs[name]
        case ast.IfExp(test=condition, body=body, orelse=other):
            return _value(body if _value(condition, inputs) else other, inputs)
        case ast.BoolOp(op=op, values=values):
            for part in values:
                result = _value(part, inputs)
                if bool(result) == isinstance(op, ast.Or):
                    break
            return result
        case ast.Subscript(value=base, slice=index):
            return _value(base, inputs)[_value(index, inputs)]
        case ast.BinOp(left=left, op=op, right=right) if isinstance(op, (ast.Add, ast.Sub)):
            a, b = _value(left, inputs), _value(right, inputs)
            if type(a) is not int or type(b) is not int:
                raise ValueError("integer arithmetic only")
            return a + b if isinstance(op, ast.Add) else a - b
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            compare = {
                ast.Eq: operator.eq,
                ast.NotEq: operator.ne,
                ast.Lt: operator.lt,
                ast.LtE: operator.le,
                ast.Gt: operator.gt,
                ast.GtE: operator.ge,
            }
            return compare[type(op)](_value(left, inputs), _value(right, inputs))
        case ast.Call(func=ast.Attribute(value=base, attr="get"), args=args, keywords=[]) if len(args) in (1, 2):
            data = _value(base, inputs)
            if type(data) is not dict:
                raise ValueError("dict required")
            return data.get(*(_value(arg, inputs) for arg in args))
        case _:
            return _literal(node)
