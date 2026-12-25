"""数一数清单里每一批的判定，和README里的表核对。不联网，不用模型。

    python benchmarks/unseen_repos/tally.py            # 每批多少个对、多少个说错
    python benchmarks/unseen_repos/tally.py 说错       # 把说错的逐条列出来

batch开头的是核对一句话，questions开头的是出题，两样分开数。
"""

import json
import sys
from collections import Counter
from pathlib import Path


def rows(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def main(only=""):
    here = Path(__file__).parent
    for path in [*sorted(here.glob("batch*.jsonl")), *sorted(here.glob("questions*.jsonl"))]:
        batch, able = rows(path), "能核对" if path.name.startswith("batch") else "出得了题"
        count = Counter(row["verdict"] for row in batch)
        judged = len(batch) - count["没有下结论"]
        print(f"{path.name}：{len({row['repo'] for row in batch})}个仓库，挑出{len(batch)}个函数，{able}{judged}个，"
              f"说错{count['说错']}个（{count['说错'] / judged:.1%}），拿不准{count['拿不准']}个，对{count['对']}个"
              + (f"，两位判得不一样{split}个" if (split := sum(len(set(row.get("judges", ()))) > 1 for row in batch)) else ""))
        for row in batch if only else []:
            if row["verdict"] == only:
                print(f"  https://github.com/{row['repo']}/blob/{row['commit']}/{row['file']}#L{row['line']}  {row['function']}：{row['reason']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(*sys.argv[1:2])
