"""重新计算示例语料的索引：每个函数能考哪几类误解。改动语料或误解目录之后运行一次。"""

import asyncio
import json
import sys
from pathlib import Path

from mindiff import Diagnosis, NotAskable, build_deck, next_question

ROOT = Path(__file__).resolve().parents[1] / "src" / "mindiff" / "corpus"


async def main(write: bool) -> int:
    path = ROOT / "index.json"
    rows, bad = json.loads(path.read_text(encoding="utf-8")), 0
    for row in rows:
        source = (ROOT / row["file"]).read_text(encoding="utf-8")
        try:
            deck = await build_deck(source, row["entry"])
        except NotAskable as error:
            bad += 1
            print(f"{row['name']:22} 不能出题：{error}")
            continue
        row["families"] = sorted({f for v in deck.variants for f in (v["family"], *(m["family"] for m in v["same"]))})
        asked = next_question(deck, Diagnosis())
        size = len(json.dumps(deck.dump(), ensure_ascii=False).encode()) // 1024
        bad += asked is None
        print(f"{row['name']:22} 误解{len(deck.variants):3} 场景{len(deck.scenarios):4} {deck.ms:5}ms {size:4}KB {'' if asked else '没有可问的题'} {' '.join(row['families'])}")
    if write:
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return bad


if __name__ == "__main__":
    sys.exit(asyncio.run(main("--check" not in sys.argv)))
