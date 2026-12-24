"""用一对“代码写法 → 以为的写法”描述一种误解。

规则是纯数据，不含可执行代码。人可以手写，智能体也可以提出，是否收录由 mindiff.exam 用真实执行决定。

    {"id": "or-default", "pattern": "$d.get($k, $v)", "rewrite": "($d.get($k) or $v)",
     "belief": "{d} 里的值为空或0时，也会换成 {v}", "fact": "只有键不存在时才用 {v}"}

$x 匹配一个表达式或名字，单独成行时匹配一条语句。$$x 单独成行，匹配零条或多条语句。
同名的记号必须匹配到相同的内容。
"""

import ast
import re
import textwrap
from dataclasses import asdict, dataclass, replace

from mindiff.analysis import NotAskable, Slice, parse, target_node
from mindiff.messages import Explained

META = re.compile(r"\$(\$?)([A-Za-z_]\w*)")
ONE, MANY = "_pm_", "_ps_"
MAX_SITES = 3
LOOSE = (ast.BinOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.UnaryOp, ast.Lambda, ast.NamedExpr, ast.Await)


class BadRule(Explained):
    """规则写法有误。信息可以直接反馈给提出者。"""


@dataclass(frozen=True)
class Rule:
    id: str
    pattern: str
    rewrite: str
    belief: str
    fact: str
    belief_en: str = ""
    fact_en: str = ""
    title: str = ""
    weight: float = 0.5
    origin: str = ""

    @classmethod
    def load(cls, data: dict) -> "Rule":
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
        missing = [k for k in ("id", "pattern", "rewrite", "belief", "fact") if not str(known.get(k, "")).strip()]
        if missing:
            raise BadRule("rule_missing", fields=", ".join(missing))
        rule = cls(**known)
        compile_rule(rule)
        return rule

    def dump(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v != ""}


def _encode(text: str) -> str:
    return META.sub(lambda m: (MANY if m[1] else ONE) + m[2], textwrap.dedent(text).strip("\n"))


def compile_rule(rule: Rule):
    """返回(语法节点列表, 是否为表达式)。"""
    if len(rule.pattern) > 1500 or len(rule.rewrite) > 1500:
        raise BadRule("rule_long")
    try:
        body = ast.parse(_encode(rule.pattern)).body
        new = ast.parse(_encode(rule.rewrite) or "pass").body
    except (SyntaxError, ValueError, RecursionError) as error:
        raise BadRule("rule_syntax", detail=str(error)[:160]) from error
    if not body:
        raise BadRule("rule_empty")
    single = len(body) == 1 and isinstance(body[0], ast.Expr)
    if single and isinstance(body[0].value, ast.Name) and body[0].value.id.startswith((ONE, MANY)):
        raise BadRule("rule_any")
    if single and not (len(new) == 1 and isinstance(new[0], ast.Expr)):
        single = False
    names = {m[2] for m in META.finditer(rule.pattern)}
    extra = {m[2] for m in META.finditer(rule.rewrite)} - names
    if extra:
        raise BadRule("rule_unbound", names=", ".join(sorted(extra)))
    if ast.dump(ast.parse(_encode(rule.pattern))) == ast.dump(ast.parse(_encode(rule.rewrite) or "pass")):
        raise BadRule("rule_same")
    return ([body[0].value] if single else body), single


def plain(node: ast.AST) -> str:
    """两处代码是不是同一回事，不计较一处在赋值、一处在读取。"""
    return re.sub(r"ctx=(Store|Del)\(\)", "ctx=Load()", ast.dump(node))


def _same(a, b) -> bool:
    if isinstance(a, ast.AST) and isinstance(b, ast.AST):
        return plain(a) == plain(b)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    names = [x.id if isinstance(x, ast.Name) else x for x in (a, b)]  # lambda的参数名在语法树里是文字，用到它的地方是节点
    return names[0] == names[1]


def _bind(bound, name, value) -> bool:
    if name in bound:
        return _same(bound[name], value)
    bound[name] = value
    return True


def _match(want, node, bound) -> bool:
    if isinstance(want, ast.Name) and want.id.startswith(ONE):
        return isinstance(node, ast.expr) and _bind(bound, want.id[len(ONE):], node)
    if isinstance(want, ast.Expr) and isinstance(want.value, ast.Name) and want.value.id.startswith(ONE):
        return isinstance(node, ast.stmt) and _bind(bound, want.value.id[len(ONE):], node)
    if type(want) is not type(node):
        return False
    for field in want._fields:
        if field in {"ctx", "type_comment", "kind", "returns", "annotation"}:
            continue
        a, b = getattr(want, field, None), getattr(node, field, None)
        if isinstance(a, list):
            if not isinstance(b, list) or not _match_list(a, b, bound):
                return False
        elif isinstance(a, ast.AST):
            if not isinstance(b, ast.AST) or not _match(a, b, bound):
                return False
        elif isinstance(a, str) and a.startswith(ONE):
            if not isinstance(b, str) or not _bind(bound, a[len(ONE):], b):
                return False
        elif a != b or type(a) is not type(b):
            return False
    return True


def _many(item):
    return isinstance(item, ast.Expr) and isinstance(item.value, ast.Name) and item.value.id.startswith(MANY)


def _match_list(want, nodes, bound) -> bool:
    if not want:
        return not nodes
    if _many(want[0]):
        name = want[0].value.id[len(MANY):]
        for size in range(len(nodes) + 1):
            trial = dict(bound)
            if _bind(trial, name, nodes[:size]) and _match_list(want[1:], nodes[size:], trial):
                bound.clear()
                bound.update(trial)
                return True
        return False
    if not nodes:
        return False
    trial = dict(bound)
    if _match(want[0], nodes[0], trial) and _match_list(want[1:], nodes[1:], trial):
        bound.clear()
        bound.update(trial)
        return True
    return False


def _sites(fn, body, single):
    """按出现顺序找出匹配的位置。"""
    if single:
        for node in ast.walk(fn):
            bound = {}
            if isinstance(node, ast.expr) and _match(body[0], node, bound):
                yield node, node, bound
        return
    for owner in ast.walk(fn):
        for name in ("body", "orelse", "finalbody"):
            block = getattr(owner, name, None)
            if not isinstance(block, list) or not block or not isinstance(block[0], ast.stmt):
                continue
            for start in range(len(block)):
                for size in range(len(block) - start, 0, -1):
                    bound = {}
                    if _match_list(body, block[start:start + size], bound):
                        yield block[start], block[start + size - 1], bound
                        break


def _spots(fn, tree, body, single):
    """先看目标函数里的，再看其余部分的。"""
    held = {id(n) for n in ast.walk(fn)}
    yield from _sites(fn, body, single)
    if tree is not None:
        yield from (spot for spot in _sites(tree, body, single) if id(spot[0]) not in held)


def _tight(text) -> set[str]:
    """哪些记号处在更大的表达式里，换回原代码时需要加括号。"""
    names = set()
    for node in ast.walk(ast.parse(_encode(text) or "pass")):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Name) and child.id.startswith(ONE) and isinstance(node, (*LOOSE, ast.Attribute, ast.Starred, ast.Subscript, ast.Call)):
                if isinstance(node, (ast.Subscript, ast.Call)) and child is not getattr(node, "value", getattr(node, "func", None)):
                    continue
                names.add(child.id[len(ONE):])
    return names


def _fill(src, text, bound) -> str:
    """把记号换回原代码。整行的语句记号按所在缩进重新排版。"""
    tight = _tight(text)

    def inline(m):
        value = bound[m[2]]
        if isinstance(value, str):
            return value
        shown = src.of(value)
        return f"({shown})" if m[2] in tight and isinstance(value, LOOSE) else shown

    out = []
    for line in textwrap.dedent(text).strip("\n").split("\n"):
        alone = META.fullmatch(line.strip())
        value = bound.get(alone[2]) if alone else None
        if alone and (isinstance(value, list) or isinstance(value, ast.stmt)):
            pad = line[: len(line) - len(line.lstrip())]
            for stmt in value if isinstance(value, list) else [value]:
                a, b = src.block(stmt.lineno, stmt.end_lineno)
                chunk = textwrap.dedent(src.text[a:b].rstrip("\n"))
                out.extend(pad + row if row else row for row in chunk.split("\n"))
            continue
        out.append(META.sub(inline, line))
    return "\n".join(out)


def _say(text, src, bound) -> str:
    """代入匹配到的代码，并标成代码片段。规则作者自己加过反引号的不重复加。"""
    def value(m):
        item = bound.get(m[2])
        if item is None:
            return m[0]
        shown = " ".join((item if isinstance(item, str) else src.of(item) if isinstance(item, ast.AST) else "").split()).replace("`", "'")
        return "`" + (shown if len(shown) <= 40 else shown[:39] + "…") + "`"

    return re.sub(r"(`?)\{([A-Za-z_]\w*)\}\1", value, text)


def apply_rule(rule: Rule, piece: Slice, lang: str = "zh", wide: bool = False) -> list:
    """在目标函数里找出每一处匹配，各生成一个改动版。wide表示函数里对不上时，再看初始化、同类的别的方法和用到的辅助函数。"""
    from mindiff.variants import Text, Variant

    body, single = compile_rule(rule)
    src, tree = Text(piece.text), parse(piece.text)
    fn = target_node(tree, piece.entry)
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    rows, seen = [], {piece.text}
    for first, last, bound in _spots(fn, tree if wide else None, body, single):
        filled = _fill(src, rule.rewrite, bound)
        if single:
            loose = isinstance(ast.parse(filled.strip(), mode="eval").body, LOOSE) and isinstance(parents.get(id(first)), ast.expr)
            a, b = src.span(first)
            text = src.edit((a, b, f"({filled})" if loose else filled))
        else:
            a, b = src.block(first.lineno, last.end_lineno)
            pad = " " * first.col_offset
            block = "\n".join(pad + row if row.strip() else row for row in (filled or "pass").split("\n")) + "\n"
            text = src.edit((a, b, block))
        if text in seen:
            continue
        try:
            ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        seen.add(text)
        belief = rule.belief if lang == "zh" or not rule.belief_en else rule.belief_en
        fact = rule.fact if lang == "zh" or not rule.fact_en else rule.fact_en
        line = first.lineno - piece.first_line + 1
        rows.append(Variant(f"rule:{rule.id}:{len(rows) + 1}", f"rule:{rule.id}", line, text, _say(belief, src, bound), _say(fact, src, bound), rule.weight))
        if len(rows) >= MAX_SITES:
            break
    return rows


def apply_rules(rules, piece: Slice, lang: str = "zh", wide: bool = False) -> list:
    out = []
    for rule in rules or ():
        try:
            rows = apply_rule(rule, piece, lang, wide)
            if piece.inner and not wide:  # 宽着找时辅助函数已经都看过了
                rows += [replace(v, id=f"{v.id}:in") for v in apply_rule(rule, replace(piece, entry=piece.inner, inner=""), lang) if v.text not in {r.text for r in rows}]
            out.extend(rows)
        except (BadRule, NotAskable, SyntaxError):
            continue
    return out
