"""命令行：非交互输入也能走完，退出码可用于提交前检查。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_engine import ORDER, RETRY

from mindiff.cli import main


@pytest.fixture
def orders(tmp_path):
    path = tmp_path / "orders.py"
    path.write_text(ORDER + RETRY, encoding="utf-8")
    return path


def feed(monkeypatch, *lines):
    it = iter(lines)
    monkeypatch.setattr("builtins.input", lambda *_: next(it))


def test_quiz_finishes_and_writes_json(orders, monkeypatch, capsys, tmp_path):
    feed(monkeypatch, *["?"] * 7)
    out = tmp_path / "result.json"
    assert main(["--lang", "en", f"{orders}::place_order", "--json", str(out)]) == 0
    shown = capsys.readouterr().out
    assert "Question 1" in shown and "none of these" in shown
    assert json.loads(out.read_text(encoding="utf-8"))[0]["kind"] == "unclear"


def test_bad_input_is_asked_again(orders, monkeypatch, capsys):
    feed(monkeypatch, "zz", *["?"] * 7)
    main(["--lang", "zh", f"{orders}::with_retry"])
    assert "没看懂这个输入" in capsys.readouterr().out


def test_check_exit_codes(orders):
    assert main(["check", f"{orders}::place_order", "--when", 'given("db.get_order") == "present" and not repeated', "--expect", 'count("db.insert_order") == 0']) == 0
    assert main(["check", f"{orders}::place_order", "--when", 'count("queue.enqueue") > 0', "--expect", 'before("db.commit", "queue.enqueue")']) == 2


def test_unknown_function_is_explained(orders, capsys):
    assert main(["--lang", "en", f"{orders}::nothing"]) == 1
    assert "was not found" in capsys.readouterr().out


def test_diff_picks_changed_functions(tmp_path, monkeypatch, capsys):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    path = tmp_path / "orders.py"
    path.write_text(ORDER + RETRY, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "first")
    path.write_text(ORDER + RETRY.replace("timeout=10", "timeout=20"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    feed(monkeypatch, *["?"] * 7)
    assert main(["--lang", "en", "--diff"]) == 0
    shown = capsys.readouterr().out
    assert "with_retry" in shown and "place_order" not in shown


def test_runs_as_a_module():
    done = subprocess.run([sys.executable, "-m", "mindiff", "--version"], capture_output=True, text=True, env={"PYTHONPATH": str(Path(__file__).parents[1] / "src"), "SYSTEMROOT": "C:\\Windows"})
    assert done.stdout.strip() == "0.1.0"
