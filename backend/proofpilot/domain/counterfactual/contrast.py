"""从仍能解释本轮样例的边界变体中，选出区分力最高的一次新观察。"""

import ast
import copy
import operator
from collections import Counter
from functools import partial

_FLIP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt}
_COMPARE = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
            ast.Eq: operator.eq, ast.NotEq: operator.ne,
            ast.In: lambda item, items: item in items, ast.NotIn: lambda item, items: item not in items}
_STRING_METHODS = {method.__name__: method for method in (str.lower, str.upper, str.startswith, str.endswith)}
_RULE_ERRORS = (ValueError, TypeError, ArithmeticError, LookupError, RecursionError, SyntaxError)
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
               ast.Mult: operator.mul, ast.BitAnd: operator.and_}


def project_outputs(source: str, values: list) -> list | None:
    """对完整且受支持的函数体做静态推演，任何一项无法核对则整组保留未决。"""
    result = _project(source, values)
    return result[2] if result else None


def _project(source, values):
    """静态核对与变式选择共用同一语义和运算范围。"""
    if not values:
        return None
    kind = type(values[0])
    if kind not in (int, str) or any(type(v) is not kind for v in values):
        return None
    try:
        (fn,) = ast.parse(source).body
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list or fn.args.defaults:
            return None
        (param,) = [*fn.args.posonlyargs, *fn.args.args]
        if fn.args.vararg or fn.args.kwarg or fn.args.kwonlyargs or {param.arg, fn.name} & {"min", "max", "len"}:
            return None
        nodes = list(ast.walk(fn))
        if len(nodes) > 120 or any(isinstance(n, ast.stmt) and not isinstance(
                n, (ast.FunctionDef, ast.If, ast.Return, ast.Expr)) for n in nodes):
            return None
        if any(isinstance(n, ast.Expr) and not isinstance(n.value, ast.Constant) for n in nodes):
            return None
        if any(type(n.value) is int and abs(n.value) > 10**8 for n in nodes if isinstance(n, ast.Constant)):
            return None
        if any(abs(v) > 10**8 if kind is int else len(v) > 64 for v in values):
            return None
        original = [_evaluate(fn.body, param.arg, v) for v in values]
        if any(type(v) not in (int, bool, type(None), str) for v in original):
            return None
        return fn, param, original
    except _RULE_ERRORS:
        return None


def choose_contrast(source: str, task: dict) -> dict | None:
    """先排除原样例已区分的变体，再按可区分变体数、改动距离和稳定次序选一个输入。"""
    tests = task["tests"]
    if not tests or any(len(t["input"]) != 1 for t in tests):
        return None
    values = [t["input"][0] for t in tests]
    projected = _project(source, values)
    if not projected:
        return None
    fn, param, original = projected
    if fn.name != task["function"] or original != [t["expected"] for t in tests]:
        return None
    try:
        variants = []
        for variant, label in _variants(fn):
            if [_evaluate(variant.body, param.arg, v) for v in values] == original:
                variants.append((variant, label))
        if not variants:
            return None
        return _select(fn, param.arg, values, variants)
    except _RULE_ERRORS:
        return None


def distinguish_rule(source: str, task: dict, expression: str, *, allowed_inputs=None) -> dict | None:
    """先保证能区分本人说法和原函数，再用有限行为分组选择最能缩小歧义的新输入。"""
    tests = task["tests"]
    if not expression or len(expression) > 180 or any(len(t["input"]) != 1 for t in tests):
        return None
    values = [t["input"][0] for t in tests]
    parsed = _project(source, values)
    if not parsed:
        return None
    fn, param, original = parsed
    if fn.name != task["function"] or original != [t["expected"] for t in tests]:
        return None
    try:
        rule = ast.parse(expression.strip(), mode="eval").body
        if not _valid_rule(rule) or [_expr(rule, "x", v) for v in values] != original:
            return None
    except _RULE_ERRORS:
        return None
    cases = []
    for value in _rule_inputs(fn, rule, values):
        if allowed_inputs is not None and value not in allowed_inputs:
            continue
        try:
            expected = _expr(rule, "x", value)
            actual = _evaluate(fn.body, param.arg, value)
        except _RULE_ERRORS:
            continue
        if (type(expected) in (str, int, bool, type(None)) and type(actual) in (str, int, bool, type(None))
                and expected != actual and len(repr(actual)) <= 120 and len(repr(expected)) <= 120):
            cases.append((value, actual, expected))
    if not cases:
        return None
    # 同一组候选输入上完全相同的变体只算一种。变体不是候选人的主张。
    behaviors = {tuple(c[1] for c in cases), tuple(c[2] for c in cases)}
    if len(cases) > 1:
        for tree in (fn, rule):
            for variant, _ in _variants(tree):
                try:
                    predict = partial(_evaluate, variant.body, param.arg) if tree is fn else partial(_expr, variant, "x")
                    if [predict(v) for v in values] != original:
                        continue
                    outputs = tuple(predict(case[0]) for case in cases)
                except _RULE_ERRORS:
                    continue
                if all(type(v) in (str, int, bool, type(None)) and len(repr(v)) <= 120 for v in outputs):
                    behaviors.add(outputs)
    # 最小化最坏情况下剩下的组大小，再最大化区分开的行为对。平手沿用近邻顺序。
    def separation(i):
        groups = Counter(row[i] for row in behaviors)
        pairs = (len(behaviors) ** 2 - sum(n * n for n in groups.values())) // 2
        return -max(groups.values()), pairs

    index = max(range(len(cases)), key=separation)
    worst, pairs = separation(index)
    return {
        "input": cases[index][0], "expression": ast.unparse(rule),
        "selection": {
            "eligible_inputs": len(cases), "behaviors": len(behaviors),
            "max_remaining": -worst, "separated_pairs": pairs,
            "nearest_remaining": -separation(0)[0],
        },
    }


def rule_output(expression: str, value) -> object:
    """仅在已校验的表达式范围内核算用户确认过的解释，拒绝不可求值的结果。"""
    try:
        rule = ast.parse(expression, mode="eval").body
        if _valid_rule(rule):
            return _expr(rule, "x", value)
    except _RULE_ERRORS as exc:
        raise ValueError("无法复核这条解释") from exc
    raise ValueError("无法复核这条解释")


def _valid_rule(rule):
    """先核对表达式的所有分支，再用同一套纯表达式解释器做静态代入。"""
    for node in ast.walk(rule):
        if isinstance(node, ast.Compare):
            for i, comparator in enumerate(node.comparators):
                if (isinstance(node.ops[i], (ast.In, ast.NotIn)) and isinstance(comparator, (ast.List, ast.Set))
                        and all(isinstance(v, ast.Constant) for v in comparator.elts)):
                    node.comparators[i] = ast.Tuple(elts=comparator.elts, ctx=ast.Load())
    nodes = list(ast.walk(rule))
    allowed = (ast.Name, ast.Load, ast.Constant, ast.IfExp, ast.Compare, ast.BinOp, ast.BoolOp, ast.And, ast.Or,
               ast.UnaryOp, ast.Not, ast.USub, ast.Call, ast.Attribute, ast.Tuple, ast.Subscript, ast.Slice,
               *_COMPARE, *_ARITHMETIC)
    if len(nodes) > 80 or not any(isinstance(n, ast.Name) and n.id == "x" for n in nodes):
        return False
    for node in nodes:
        if not isinstance(node, allowed):
            return False
        if isinstance(node, ast.Name) and node.id not in {"x", "len", "min", "max"}:
            return False
        if isinstance(node, ast.Attribute) and node.attr not in _STRING_METHODS:
            return False
        if isinstance(node, ast.Call) and not isinstance(node.func, ast.Attribute):
            if not isinstance(node.func, ast.Name) or node.func.id not in {"len", "min", "max"}:
                return False
        if isinstance(node, ast.Constant):
            if type(node.value) not in (int, str, bool, type(None)):
                return False
            if type(node.value) is int and abs(node.value) > 10**8:
                return False
    return True


def _rule_inputs(fn, rule, values):
    """枚举近邻、分支边界和相邻周期，按距已知样例的距离排序。"""
    nodes = [*ast.walk(fn), *ast.walk(rule)]
    numbers = {int(n.value) for n in nodes if isinstance(n, ast.Constant)
               and type(n.value) in (int, float) and abs(n.value) <= 10**8 and int(n.value) == n.value}
    if type(values[0]) is str:
        lengths = {len(v) for v in values}
        sizes = {s + d for s in lengths | numbers for d in range(-4, 5) if 0 <= s + d <= 64}
        pool = {v[:s].ljust(s, "a") for s in sizes for v in values}
        pool.update(n.value for n in nodes if isinstance(n, ast.Constant) and type(n.value) is str
                    and len(n.value) <= 64 and n.value != ast.get_docstring(fn, clean=False))
        for v in values:
            pool.update((v[1:], v[:-1], v[:1] * len(v)))
        pool.update(v.swapcase() for v in values)
        pool.update({v + " " for v in values if len(v) < 64})
        return sorted(pool.difference(values), key=lambda v: (min(abs(len(v)-len(x)) for x in values), v))
    centers = numbers.union(values)
    for node in nodes:
        if (isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.FloorDiv))
                and isinstance(node.right, ast.Constant) and type(node.right.value) is int and node.right.value > 0):
            period = node.right.value
            for v in values:
                centers.update((v // period + i) * period for i in (-1, 0, 1))
    pool = {v + d for v in centers for d in (-1, 0, 1) if abs(v + d) <= 10**8}
    return sorted(pool.difference(values), key=lambda v: (min(abs(v-x) for x in values), v))


def _variants(fn):
    """一次只更换一个比较运算符或一个算术常量，不编译或执行变体代码。"""
    for index, node in enumerate(ast.walk(fn)):
        if isinstance(node, ast.Compare):
            for position, op in enumerate(node.ops):
                if type(op) in _FLIP:
                    variant = copy.deepcopy(fn)
                    edited = list(ast.walk(variant))[index]
                    edited.ops[position] = _FLIP[type(op)]()
                    yield variant, f"L{node.lineno} {ast.unparse(node)} → {ast.unparse(edited)}"
        elif (isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.FloorDiv, ast.Mod))
              and isinstance(node.right, ast.Constant) and type(node.right.value) is int):
            for delta in (-1, 1):
                value = node.right.value + delta
                if value == 0 and isinstance(node.op, (ast.FloorDiv, ast.Mod)):
                    continue
                variant = copy.deepcopy(fn)
                edited = list(ast.walk(variant))[index]
                edited.right.value = value
                yield variant, f"L{node.lineno} {ast.unparse(node)} → {ast.unparse(edited)}"


def _select(fn, name, values, variants):
    """新输入与原样例使用相同类型。字符串只改变长度，整数优先考虑相邻边界。"""
    if type(values[0]) is int:
        numbers = {int(n.value) for n in ast.walk(fn) if isinstance(n, ast.Constant)
                   and type(n.value) in (int, float) and abs(n.value) <= 10**8 and int(n.value) == n.value}
        pool = {v + d for v in numbers.union(values) for d in (-1, 0, 1)}
        def distance(x):
            return min(abs(v - x) for v in values)
    else:
        pool = {v[:-d] for v in values for d in range(1, 5)}
        pool.update(v + "a" * d for v in values for d in range(1, 5))
        def distance(x):
            return min(abs(len(x) - len(v)) for v in values if x.startswith(v) or v.startswith(x))
    best = None
    for value in sorted(pool.difference(values), key=lambda x: (distance(x), x)):
        try:
            actual = _evaluate(fn.body, name, value)
            differences = [label for v, label in variants if _evaluate(v.body, name, value) != actual]
        except _RULE_ERRORS:
            continue
        if differences and (not best or len(differences) > best["separated"]):
            best = {"input": value, "separated": len(differences), "survivors": len(variants),
                    "distance": distance(value), "contrast": differences[0]}
    return best


def _evaluate(statements, name, value, *, nested=False):
    """解释有限的无副作用语句；实际运行和静态推演分别留证。"""
    for stmt in statements:
        if isinstance(stmt, ast.Return):
            return _expr(stmt.value, name, value) if stmt.value else None
        if isinstance(stmt, ast.If):
            branch = stmt.body if _expr(stmt.test, name, value) else stmt.orelse
            if branch:
                result = _evaluate(branch, name, value, nested=True)
                if result is not _CONTINUE:
                    return result
        elif not isinstance(stmt, ast.Expr):
            raise ValueError("unsupported statement")
    return _CONTINUE if nested else None


_CONTINUE = object()


def _expr(node, name, value):
    """只允许标量、整数运算、比较和三个无副作用的内置函数。"""
    def read(part):
        return _expr(part, name, value)

    if isinstance(node, ast.Name) and node.id == name:
        return value
    if isinstance(node, ast.Constant) and type(node.value) in (int, float, str, type(None), bool):
        return node.value
    if isinstance(node, ast.Tuple):
        return tuple(read(part) for part in node.elts)
    if isinstance(node, ast.BoolOp):
        for term in node.values:
            current = read(term)
            if bool(current) == isinstance(node.op, ast.Or):
                break
        return current
    if isinstance(node, ast.Subscript):
        sequence = read(node.value)
        if type(sequence) is str and not isinstance(node.slice, ast.Slice):
            return sequence[read(node.slice)]
        if type(sequence) is str and node.slice.step is None:
            start = read(node.slice.lower) if node.slice.lower else None
            end = read(node.slice.upper) if node.slice.upper else None
            return sequence[start:end]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not read(node.operand)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -read(node.operand)
    if isinstance(node, ast.IfExp):
        return read(node.body if read(node.test) else node.orelse)
    if isinstance(node, ast.Compare):
        left = read(node.left)
        for op, expr in zip(node.ops, node.comparators, strict=True):
            right = read(expr)
            if not _COMPARE[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BinOp):
        left, right = read(node.left), read(node.right)
        if type(left) is int and type(right) is int:
            result = _ARITHMETIC[type(node.op)](left, right)
            if abs(result) > 10**12:
                raise ValueError("integer limit")
            return result
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and not node.keywords:
        value_arg = read(node.func.value)
        if type(value_arg) is str:
            return _STRING_METHODS[node.func.attr](value_arg, *(read(arg) for arg in node.args))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        fn = {"min": min, "max": max, "len": len}[node.func.id]
        return fn(*(read(arg) for arg in node.args))
    raise ValueError("unsupported expression")
