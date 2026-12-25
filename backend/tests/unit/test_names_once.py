"""同一个模块里，一个名字只起一次。

正则和常量多了以后，后面再写一个同名的，前面用它的函数就悄悄换了规则，不报错。2026年12月25日一天里碰上两回。
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
FOLDERS = ("backend/proofpilot", "services/jiuwen/agents", "services/jiuwen/evolve", "services/jiuwen/workflows", "packages/mindiff/src", "integrations", "scripts")


def named_twice(source):
    seen, again = {}, []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [] if any(getattr(d, "attr", getattr(d, "id", "")) in {"overload", "setter"} for d in node.decorator_list) else [node.name]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            # X = f(X)是接着改它自己，不是另起一个。
            reads = {n.id for n in ast.walk(node.value) if isinstance(n, ast.Name)}
            names = [t.id for t in targets if isinstance(t, ast.Name) and t.id not in reads]
        else:
            continue
        for name in names:
            if name != "_" and name in seen:
                again.append(f"{name}（第{seen[name]}行和第{node.lineno}行）")
            seen[name] = node.lineno
    return again


def test_the_check_itself():
    assert named_twice("A = 1\ndef f(): return A\nA = 2\n") == ["A（第1行和第3行）"]
    assert named_twice("A = 1\nA = A + 1\n") == []


@pytest.mark.parametrize("folder", FOLDERS)
def test_no_name_is_given_twice_in_one_module(folder):
    found = {path.relative_to(ROOT).as_posix(): again for path in sorted((ROOT / folder).rglob("*.py"))
             if ".venv" not in path.parts and "node_modules" not in path.parts and (again := named_twice(path.read_text("utf-8")))}
    assert not found, found
