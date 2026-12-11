"""Conditional results for simple Python string transformations in cited excerpts."""

import ast
import re

_CALL = re.compile(r"""\b([a-zA-Z_]\w*)\(\s*('(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")\s*\)""")
_METHODS = {f.__name__: f for f in (
    str.strip, str.lstrip, str.rstrip, str.removeprefix, str.removesuffix,
    str.startswith, str.endswith, str.count, str.find,
)}


def _call(node: ast.AST, name: str, arity: int) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name
            and len(node.args) == arity and not node.keywords)


def _indexed_prefix_count(expr: ast.Call, parameter: str, value: str, shadowed: set[str]) -> str:
    if not _call(expr, "sum", 1) or {"sum", "len", "range"} & (shadowed | {parameter}):
        return ""
    gen = expr.args[0]
    if not isinstance(gen, ast.GeneratorExp) or len(gen.generators) != 1:
        return ""
    loop = gen.generators[0]
    if loop.ifs or loop.is_async or not isinstance(loop.target, ast.Name) or loop.target.id == parameter:
        return ""
    positions = loop.iter
    if not _call(positions, "range", 1) or not _call(positions.args[0], "len", 1):
        return ""
    seq = positions.args[0].args[0]
    check = gen.elt
    if (not isinstance(seq, ast.Name) or seq.id != parameter or not isinstance(check, ast.Call)
            or check.keywords or len(check.args) != 2 or not isinstance(check.func, ast.Attribute)
            or check.func.attr != "startswith" or not isinstance(check.func.value, ast.Name)
            or check.func.value.id != parameter):
        return ""
    needle, index = check.args
    if (not isinstance(needle, ast.Constant) or not isinstance(needle.value, str)
            or not isinstance(index, ast.Name) or index.id != loop.target.id):
        return ""
    return repr(sum(value.startswith(needle.value, i) for i in range(len(value))))


def _apply_literal_call(expr: ast.expr | None, parameter: str, value: str, shadowed: set[str]) -> str:
    if not isinstance(expr, ast.Call) or expr.keywords:
        return ""
    if (isinstance(expr.func, ast.Attribute) and isinstance(expr.func.value, ast.Name)
            and expr.func.value.id == parameter and expr.func.attr in _METHODS and len(expr.args) == 1
            and isinstance(expr.args[0], ast.Constant) and isinstance(expr.args[0].value, str)):
        return repr(_METHODS[expr.func.attr](value, expr.args[0].value))
    if ("int" not in shadowed and parameter != "int" and _call(expr, "int", 2)
            and isinstance(expr.args[0], ast.Name) and expr.args[0].id == parameter
            and isinstance(expr.args[1], ast.Constant) and type(expr.args[1].value) is int):
        try:
            return repr(int(value, expr.args[1].value))
        except ValueError:
            return "ValueError"
    return _indexed_prefix_count(expr, parameter, value, shadowed)


def literal_probe(question: str, evidence: dict) -> str:
    if evidence.get("source_type") != "repository" or evidence.get("repository_role") == "reference_project":
        return ""
    if not evidence.get("path", "").endswith(".py"):
        return ""
    calls = _CALL.findall(question)
    if len(calls) != 1 or len(calls[0][1]) > 256:
        return ""
    entry, literal = calls[0]
    try:
        value = ast.literal_eval(literal)
        module = ast.parse(evidence["excerpt"])
    except (ValueError, SyntaxError, RecursionError):
        return ""
    body = module.body
    shadowed = set()
    for node in ast.walk(module):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            shadowed.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            shadowed.add(node.name)
        elif isinstance(node, ast.alias):
            shadowed.add(node.asname or node.name.split(".")[0])
    if "*" in shadowed:
        shadowed.update(("int", "sum", "range", "len"))
    # Only the queried function or an alias defined in this excerpt provides context.
    if not any((isinstance(n, ast.FunctionDef) and n.name == entry) or
               (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == entry for t in n.targets))
               for n in body):
        return ""
    results = []
    for fn in body:
        if (not isinstance(fn, ast.FunctionDef) or fn.decorator_list or len(fn.body) != 1
                or not isinstance(fn.body[0], ast.Return) or len(fn.args.args) != 1
                or fn.args.posonlyargs or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg):
            continue
        result = _apply_literal_call(fn.body[0].value, fn.args.args[0].arg, value, shadowed)
        if result:
            results.append(f"{fn.name}({literal}) = {result}")
    if not results:
        return ""
    note = f"按 [{evidence['id']}] 所示函数体和Python内置语义独立代入字面量（部署绑定仍须从原文核对）：" + "；".join(results)
    for stmt in body:
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                and stmt.targets[0].id == entry and isinstance(stmt.value, ast.Subscript)):
            lookup = ast.unparse(stmt.value)
            note += f"。片段中有赋值 {entry} = {lookup}；若双方指的是当前部署，表项的取值属于该环境的待核事实。"
    return note
