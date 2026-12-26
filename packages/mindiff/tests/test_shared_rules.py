"""大家写的误解规则，每一条都照收录的标准重新检验一遍。"""

import asyncio
import json
from pathlib import Path

import pytest

from mindiff import Rule, examine, list_functions

FOLDERS = sorted(p for p in (Path(__file__).parents[1] / "rules").iterdir() if p.is_dir())


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: p.name)
def test_every_shared_rule_still_earns_its_place(folder):
    rule = Rule.load(json.loads((folder / "rule.json").read_text("utf-8")))
    assert rule.id == folder.name
    source = (folder / "samples.py").read_text("utf-8")
    report = asyncio.run(examine(rule, [{"name": f["name"], "entry": f["name"], "source": source} for f in list_functions(source)]))
    assert report["status"] == "admitted", report["checks"]
