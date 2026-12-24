"""上架版自带一份复核节点。这里保证它和产品工作流里的那份逐行一致，并照说明书跑一遍。"""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
HUB = ROOT / "hub"
PYTHON = [sys.executable, "-X", "utf8", "-B"]


def definitions(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name: ast.dump(node) for node in tree.body if isinstance(node, (ast.ClassDef, ast.FunctionDef))}


def test_published_component_matches_the_workflow():
    published = definitions(HUB / "scripts/receipt_review.py")
    product = definitions(ROOT.parent / "workflows/receipt_review.py")
    assert published == {name: product[name] for name in ("ReceiptReview", "compare")}


@pytest.mark.parametrize("arguments", [
    ["references/prior.json", "--junit", "references/example.xml"],
    ["references/example.json"],
])
def test_documented_commands_retract_the_prior_verdict(arguments):
    done = subprocess.run([*PYTHON, "scripts/review.py", *arguments], check=False, cwd=HUB, capture_output=True,
                          encoding="utf-8", timeout=180)
    assert done.returncode == 0, done.stderr[-600:]
    result = json.loads(done.stdout)
    assert (result["ok"], result["observed"], result["basis"], result["change"]) == (True, "pass", "matched", "retract")


def test_bundled_adapter_checks_pass():
    done = subprocess.run([*PYTHON, "references/test_adapter.py"], check=False, cwd=HUB, capture_output=True,
                          encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
