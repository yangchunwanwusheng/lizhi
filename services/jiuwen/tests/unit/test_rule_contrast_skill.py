"""The portable package must match Studio and work without site packages."""

import json
import subprocess
import sys
from pathlib import Path


def test_isolated_rule_contrast_skill(tmp_path):
    root = Path(__file__).resolve().parents[2]
    subprocess.run([sys.executable, "-I", "-B", str(root / "rule-contrast/prepare_hub.py"), str(tmp_path)],
                   check=True, timeout=10)
    skill = tmp_path / "rule-contrast"
    selector = root.parents[1] / "backend/proofpilot/domain/counterfactual/contrast.py"
    assert (skill / "scripts/contrast.py").read_bytes() == selector.read_bytes()
    base = json.loads((skill / "references/example.json").read_text(encoding="utf-8"))

    def run(code=0, explain=False, **changes):
        case = tmp_path / "case.json"
        case.write_text(json.dumps({**base, **changes}), encoding="utf-8")
        result = subprocess.run([sys.executable, "-B", "-E", "-s", "-S", str(skill / "scripts/select_input.py"),
                                 str(case), *(["--explain"] if explain else [])], cwd=tmp_path, capture_output=True, check=False, timeout=10)
        assert result.returncode == code, result.stderr
        return json.loads(result.stdout) if result.stdout else None

    assert run() == {"status": "proposal", "input": 2100}
    result = run(explain=True, source="def pages(n):\n    return (n + 2) // 3", function="pages",
                 samples=[{"input": 3, "expected": 1}], expression="x // 3")
    assert set(result) == {"status", "input", "selection"} and result["input"] == 4
    assert result["selection"]["max_remaining"] < result["selection"]["nearest_remaining"]
    assert run(expression="x % 4 == 0 and x % 100 != 0") == {"status": "proposal", "input": 2000}
    assert run(expression="x % 4 == 0 and (x % 100 != 0 or x % 400 == 0)") == {"status": "unresolved"}
    assert run(source="raise RuntimeError()\n" + base["source"]) == {"status": "unresolved"}
    assert run(code=2, samples=[]) is None
