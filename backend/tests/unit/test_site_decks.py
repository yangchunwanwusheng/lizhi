"""试看页的题是提前导出的。引擎、题目或口语题面改了却没重新导出，这里会提醒。"""

import importlib.util
import json
import random
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("export_site", ROOT / "scripts/export_site.py")
site = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(site)
STALE = "试看页的数据过时了，重新运行scripts/export_site.py"


def test_the_shelf_lists_the_exported_functions():
    assert json.loads(site.SHELF.read_text("utf-8")) == site.shelf(), STALE
    assert {path.stem for path in site.DECKS.glob("*.json")} == set(site.NAMES), STALE


@pytest.mark.parametrize("name", site.NAMES)
async def test_exported_deck_matches_the_engine(name):
    deck = await site.deal(name)
    saved = json.loads((site.DECKS / f"{name}.json").read_text("utf-8"))
    walked = {}
    for i, row in enumerate(saved["scenarios"]):
        walked[i, None] = row.pop("lines")
        walked |= {(i, cell[0]): cell.pop() for cell in row["cells"]}
    assert saved == json.loads(site.text(site.pack(name, deck))), STALE
    jobs = site.runs(deck)
    assert walked.keys() == set(jobs), STALE
    for job in random.Random(name).sample(jobs, 5):  # 全部重跑要几分钟，抽几遍
        assert await site.trace(name, deck, *job) == walked[job], STALE

    # 页面那边拿全部几百遍核对，这里确认前几遍仍是现在的引擎答出来的
    rounds = [r for r in json.loads(site.ROUNDS.read_text("utf-8")) if r["name"] == name]
    assert len(rounds) == site.TIMES
    for seed in range(6):
        assert json.loads(site.text(await site.play(name, deck, seed))) == rounds[seed], STALE
