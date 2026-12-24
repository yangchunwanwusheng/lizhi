"""上架版和产品里的选题函数各有一份，这里保证两份对同一道题选出同一个输入。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "hub/references"
PYTHON = [sys.executable, "-B", "-E", "-s", "-S"]


def choose(script: Path, case: Path) -> dict:
    done = subprocess.run([*PYTHON, str(script), str(case)], check=False, capture_output=True, encoding="utf-8", timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture(scope="module")
def studio(tmp_path_factory):
    target = tmp_path_factory.mktemp("studio")
    subprocess.run([*PYTHON, str(ROOT / "prepare_hub.py"), str(target)], check=True, timeout=30)
    return target / "rule-contrast/scripts/select_input.py"


@pytest.mark.parametrize(("name", "chosen"), [("shipping", 100), ("status", 500), ("names", "Admin"),
                                              ("example", 2100)])
def test_published_and_studio_choose_the_same_input(studio, tmp_path, name, chosen):
    case = EXAMPLES / f"{name}.json"
    assert choose(ROOT / "hub/scripts/select_input.py", case) == {"status": "proposal", "input": chosen}
    record = json.loads(case.read_text(encoding="utf-8"))
    record.pop("candidates", None)  # 产品入口不收候选清单，去掉以后两份再比一次
    plain = tmp_path / "case.json"
    plain.write_text(json.dumps(record), encoding="utf-8")
    assert choose(studio, plain) == choose(ROOT / "hub/scripts/select_input.py", plain)


def test_bundled_checks_pass():
    done = subprocess.run([*PYTHON, str(EXAMPLES / "test_examples.py")], check=False, capture_output=True,
                          encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
