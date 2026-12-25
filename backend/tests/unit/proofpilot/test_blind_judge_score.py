"""考官知不知道哪句是新的：仓库里带的记录，数出来要和文档写的一样。"""

import importlib.util
import json
from pathlib import Path

import pytest

BENCH = Path(__file__).parents[4] / "benchmarks/blind_judge"


def test_published_numbers():
    if not BENCH.exists():
        pytest.skip("仅挂载backend目录时无法读取benchmarks/blind_judge")
    spec = importlib.util.spec_from_file_location("blind_judge_run", BENCH / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.score() == {
        "pairs": 60,
        "blind": {"new": 57, "old": 53, "same": 10, "wins": 17, "losses": 17},
        "told": {"new": 92, "old": 22, "same": 6, "wins": 42, "losses": 7},
    }
    # 两种条件给考官看的话，只差最后那一句出处。
    for pair in json.loads(module.PAIRS.read_text("utf-8")):
        for first in module.ORDERS:
            blind, told = module.material(pair, first, False), module.material(pair, first, True)
            assert told.startswith(blind) and pair["line"] in told[len(blind):] and pair["line"] not in blind
