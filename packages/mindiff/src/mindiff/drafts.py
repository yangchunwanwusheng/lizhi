"""从一处改动提炼出换个函数也用得上的规则。

改动前后各是一份完整代码。先找到真正不同的那一小块，再把这段代码自己的名字、取值，和两边都一样的部分换成记号。
块越小规则越通用，也越容易对上不相干的代码，所以从小到大给出几条，收哪一条由mindiff.exam检验了再定。
每一条都先放回原处试过，改出来和当初那处改动一模一样才给出来。
"""

import ast
import builtins
import copy
import re

from mindiff.analysis import Slice
from mindiff.rules import ONE, BadRule, Rule, apply_rule, plain

DEEP = 4  # 名字没有着落时，最多往前后多带几条语句
TELLING = {0, 1, 2, -1, None, ""}  # 换掉就不是那回事的取值，原样留着
BUILTIN = set(dir(builtins))


def _fields(a: ast.AST, b: ast.AST) -> list[str]:
    """两个同类节点在哪几项上不同。"""
    def same(x, y):
        if isinstance(x, ast.AST) and isinstance(y, ast.AST):
            return plain(x) == plain(y)
        if isinstance(x, list) and isinstance(y, list):
            return len(x) == len(y) and all(same(p, q) for p, q in zip(x, y, strict=True))
        return x == y and type(x) is type(y)

    return [f for f in a._fields if not same(getattr(a, f, None), getattr(b, f, None))]


def _middle(a: list, b: list) -> tuple[int, int, int]:
    """两串语句从哪里开始不同：相同的开头有几条，不同的部分各到哪里为止。"""
    start = 0
    while start < min(len(a), len(b)) and plain(a[start]) == plain(b[start]):
        start += 1
    i, j = len(a), len(b)
    while i > start and j > start and plain(a[i - 1]) == plain(b[j - 1]):
        i, j = i - 1, j - 1
    return start, i, j


def _regions(a, b) -> list[tuple]:
    """不同的那一块，从最小的开始往外。表达式是(旧, 新)，语句是(旧的整串, 起, 旧的止, 新的整串, 新的止)。"""
    if isinstance(a, list):
        if not all(isinstance(x, ast.stmt) for x in (*a, *b)):
            start, i, j = _middle(a, b)
            return _regions(a[start], b[start]) if i - start == j - start == 1 else []
        start, i, j = _middle(a, b)
        inner = _regions(a[start], b[start]) if i - start == j - start == 1 else []
        whole = any(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for x in a[start:i])
        return inner if whole else [*inner, (a, start, i, b, j)]
    if not isinstance(a, ast.AST) or not isinstance(b, ast.AST):
        return []
    inner = []
    if type(a) is type(b) and len(spots := _fields(a, b)) == 1:
        inner = _regions(getattr(a, spots[0]), getattr(b, spots[0]))
    return [*inner, (a, b)] if isinstance(a, ast.expr) and isinstance(b, ast.expr) else inner


class _Blur(ast.NodeTransformer):
    """把名字、取值和两边都有的部分换成记号。同样的内容始终用同一个记号。"""

    def __init__(self, own: set[str], shared: set[str]):
        self.own, self.shared, self.marks, self.root = own, shared, {}, None

    def mark(self, node) -> ast.Name:
        key = plain(node)
        name = self.marks.setdefault(key, (f"{ONE}{chr(97 + len(self.marks))}", node))[0]
        return ast.Name(name, getattr(node, "ctx", ast.Load()))

    def mine(self, node) -> bool:
        if isinstance(node, ast.Name):
            return node.id in self.own
        if isinstance(node, ast.Attribute):
            return isinstance(node.value, ast.Name) and node.value.id == "self"
        return isinstance(node, ast.JoinedStr) or isinstance(node, ast.Constant) and not (type(node.value) in (int, bool, str, type(None)) and node.value in TELLING)

    def called(self, node):
        """调用的是哪个方法要留着：把get换成任意函数，就不是同一种误解了。自己写的函数照样换成记号。"""
        if isinstance(node.func, ast.Attribute) and not self.mine(node.func):
            node.func.value = self.visit(node.func.value)
        elif not isinstance(node.func, ast.Name) or self.mine(node.func):
            node.func = self.visit(node.func)
        node.args = [self.visit(a) for a in node.args]
        node.keywords = [self.visit(k) for k in node.keywords]
        return node

    def visit(self, node):
        if isinstance(node, ast.expr) and node is not self.root and not isinstance(node, (ast.Starred, ast.Slice)):
            key = plain(node)
            if key in self.marks or self.mine(node) or key in self.shared and not isinstance(node, (ast.Constant, ast.Name)):
                return self.mark(node)
        if isinstance(node, ast.arg) and node.arg in self.own:
            node.arg = self.mark(ast.Name(node.arg, ast.Load())).id
            node.annotation = None
            return node
        if isinstance(node, ast.ExceptHandler) and node.name in self.own:
            node.name = self.mark(ast.Name(node.name, ast.Load())).id
        return self.called(node) if isinstance(node, ast.Call) else self.generic_visit(node)


def _stored(top) -> tuple[set[str], set[str]]:
    """一段代码里起的名字，推导式里的另外给。那些只在推导式里有效，和外面同名的不是一回事。"""
    inside = {n.id for c in ast.walk(top) if isinstance(c, ast.comprehension) for n in ast.walk(c.target) if isinstance(n, ast.Name)}
    return {n.id for n in ast.walk(top) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} - inside, inside


def _own(*texts: str) -> set[str]:
    """这段代码自己起的名字。导入的模块和内置函数不算。"""
    names, taken = set(), set()
    for text in texts:
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                taken |= {(a.asname or a.name).split(".")[0] for a in node.names}
            elif isinstance(node, ast.arg):
                names.add(node.arg)
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)) and node.name:
                names.add(node.name)
    return names - taken - BUILTIN


def _text(nodes: list) -> str:
    return "\n".join(ast.unparse(n) for n in nodes).replace(ONE, "$")


def _write(old: list, new: list, own: set[str], held: set[str]) -> dict | None:
    """一块改动写成规则。两边都有的部分折成一个记号，新写法还要单独用到里面的名字时就摊开。
    摊到底还有名字没着落，说明带的上下文不够，返回空。held是原来那段代码里已有的名字：改写时用到它们，就得在原写法里找得到。"""
    shared = {plain(n) for top in new for n in ast.walk(top) if isinstance(n, ast.expr)}
    fresh = {name for top in new for given, inside in [_stored(top)] for name in (given - held) | inside}
    single = len(old) == 1 and isinstance(old[0], ast.expr)
    while True:
        blur, before, after = _Blur(own, shared), copy.deepcopy(old), copy.deepcopy(new)
        blur.root = before[0] if single else None
        before = [blur.visit(n) for n in before]
        met = set(blur.marks)
        blur.shared, blur.root = set(), after[0] if single else None
        after = [blur.visit(n) for n in after]
        extra = {key: pair for key, pair in blur.marks.items() if key not in met}  # 新写法里才出现的
        needed = {key for key, (_, node) in extra.items() if not (isinstance(node, ast.Constant) or isinstance(node, ast.Name) and node.id in fresh)}
        if not needed:
            break
        folded = {plain(n) for top in old for n in ast.walk(top) if isinstance(n, ast.expr) and plain(n) in shared and any(plain(x) in needed for x in ast.walk(n))}
        if not folded:
            return None
        shared -= folded
    text = _text(after)
    for name, node in extra.values():  # 新写法自己带来的名字和取值，照原样写
        text = re.sub(re.escape(name.replace(ONE, "$")) + r"\b", lambda _, node=node: ast.unparse(node), text)
    return {"pattern": _text(before), "rewrite": text}


def _windows(olds: list, start: int, i: int, news: list, j: int):
    """不同的那几条，加上前后几条，从少到多。"""
    for extra in range(DEEP + 1):
        for back in range(extra, -1, -1):
            a, b = start - back, i + extra - back
            if 0 <= a < b <= len(olds):
                yield olds[a:b], news[a:j + extra - back]


def _restores(row: dict, piece: Slice, after: str) -> bool:
    """放回原来的代码里，改出来的是不是当初那处改动。"""
    try:
        made = apply_rule(Rule.load({"id": "draft", "belief": "-", "fact": "-", **row}), piece, wide=True)
    except BadRule:
        return False
    want = plain(ast.parse(after))
    return any(plain(ast.parse(v.text)) == want for v in made)


def distill(piece: Slice, after: str) -> list[dict]:
    """piece是改动前的代码，after是改动后的全文。返回几条写法，从通用到具体，每条是{pattern, rewrite}。"""
    a, b = ast.parse(piece.text), ast.parse(after)
    own, held, out = _own(piece.text, after), _own(piece.text), []
    for region in _regions(a.body, b.body):
        for old, new in [([region[0]], [region[1]])] if len(region) == 2 else _windows(*region):
            if (row := _write(old, new, own, held)) and _restores(row, piece, after):
                if row not in out:
                    out.append(row)
                break
    return out
