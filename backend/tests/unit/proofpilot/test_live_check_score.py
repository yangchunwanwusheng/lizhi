"""当场核对的记录：数出来要和文档写的一样。"""

import importlib.util
import json
from pathlib import Path

import pytest

BENCH = Path(__file__).parents[4] / "benchmarks/live_check"


@pytest.fixture
def score():
    if not BENCH.exists():
        pytest.skip("仅挂载backend目录时无法读取benchmarks/live_check")
    spec = importlib.util.spec_from_file_location("live_check_score", BENCH / "score.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_published_numbers(score):
    rows = score.load("dev")
    assert score.tally(rows) == {
        "说对的": {"共": 14, "判对": 14, "判错": 0, "说成大体对": 0, "没结论": 0},
        "说错的": {"共": 14, "指出": 13, "放过": 0, "说成大体对": 1, "没结论": 0},
        "没有可核对内容的": {"共": 8, "没有乱说": 8, "乱说": 0},
        "用时": {"有结论的": 28, "中位": 24.8, "最慢": 42.1},
    }
    old = score.load("dev_1225")
    assert score.tally(old)["说错的"]["指出"] == 14 and score.tally(old)["用时"] == {"有结论的": 28, "中位": 25.5, "最慢": 63.3}
    cases = json.loads((BENCH / "cases.json").read_text("utf-8"))
    for kept in (rows, old):
        assert [{k: r[k] for k in c} for c, r in zip(cases, kept, strict=True)] == cases


def test_the_sample_sentence_before_and_after():
    path = BENCH / "records/demo.json"
    if not path.exists():
        pytest.skip("仅挂载backend目录时无法读取benchmarks/live_check")
    found = json.loads(path.read_text("utf-8"))
    assert [r["kind"] for r in found["before"]["rows"]] == ["没结论"] * 5 and [r["kind"] for r in found["after"]["rows"]] == ["fails"] * 5
    assert sorted(r["check_seconds"] for r in found["after"]["rows"]) == [30.5, 33.9, 36.6, 39.9, 44]
    assert all("没有重试" in r["told"] for r in found["after"]["rows"])


def test_published_numbers_on_unseen_code(score):
    cases = json.loads((BENCH / "unseen_cases.json").read_text("utf-8"))
    assert [c["truth"] for c in cases].count("真") == [c["truth"] for c in cases].count("假") == 8 and len(cases) == 24
    found = {}
    for name in ("unseen", "unseen_gateway"):
        rows = score.load(name)
        assert [{k: r[k] for k in c if k != "reason"} for c, r in zip(cases[:len(rows)], rows, strict=True)] == [{k: v for k, v in c.items() if k != "reason"} for c in cases[:len(rows)]]
        found[name] = score.tally(rows)
    assert found["unseen"] == {
        "说对的": {"共": 8, "判对": 5, "判错": 0, "说成大体对": 0, "没结论": 3},
        "说错的": {"共": 8, "指出": 5, "放过": 0, "说成大体对": 0, "没结论": 3},
        "没有可核对内容的": {"共": 8, "没有乱说": 8, "乱说": 0},
        "用时": {"有结论的": 10, "中位": 31.4, "最慢": 46.9},
    }
    assert found["unseen_gateway"] == {
        "说对的": {"共": 8, "判对": 2, "判错": 0, "说成大体对": 0, "没结论": 6},
        "说错的": {"共": 8, "指出": 4, "放过": 0, "说成大体对": 0, "没结论": 4},
        "没有可核对内容的": {"共": 7, "没有乱说": 7, "乱说": 0},
        "用时": {"有结论的": 6, "中位": 72.3, "最慢": 123.9},
    }


def test_wrong_and_missing_conclusions_are_not_hidden(score):
    said = [("真", "不对"), ("真", "大体对"), ("真", "没去核对"), ("假", "对"), ("假", "没结论"), ("无", "对"), ("无", "没去核对")]
    found = score.tally([{"truth": t, "result": r, "ms": 1000} for t, r in said])
    assert found["说对的"] == {"共": 3, "判对": 0, "判错": 1, "说成大体对": 1, "没结论": 1}
    assert found["说错的"] == {"共": 2, "指出": 0, "放过": 1, "说成大体对": 0, "没结论": 1}
    assert found["没有可核对内容的"] == {"共": 2, "没有乱说": 1, "乱说": 1}
