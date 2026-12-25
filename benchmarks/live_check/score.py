"""从记录里数当场核对说对了几句、说错了几句。不联网，不用模型，只用标准库。

    python benchmarks/live_check/score.py            仓库里带的36句
    python benchmarks/live_check/score.py mine       自己跑的一批，存在out/mine.json
    加--json把数字原样打出来，加--lines逐句列出
"""

import argparse
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAID = ("对", "不对", "大体对")  # 下了结论的。另外两种是没结论、没去核对


def load(name):
    for path in (HERE / "out" / f"{name}.json", HERE / "records" / f"{name}.json"):
        if path.is_file():
            return json.loads(path.read_text("utf-8"))["rows"]
    raise SystemExit(f"没有{name}这一批。")


def tally(rows):
    """每句按他说得对不对分三组。没结论包括没听出来、跑不出来、拿不准不说。"""
    def count(truth, **kinds):
        part = [r["result"] for r in rows if r["truth"] == truth]
        found = {name: part.count(kind) for name, kind in kinds.items()}
        return {"共": len(part), **found, "没结论": sum(k not in SAID for k in part)}

    idle = [r for r in rows if r["truth"] == "无"]
    took = sorted(r["ms"] / 1000 for r in rows if r["result"] in SAID)
    return {
        "说对的": count("真", 判对="对", 判错="不对", 说成大体对="大体对"),
        "说错的": count("假", 指出="不对", 放过="对", 说成大体对="大体对"),
        "没有可核对内容的": {"共": len(idle), "没有乱说": sum(r["result"] not in SAID for r in idle), "乱说": sum(r["result"] in SAID for r in idle)},
        "用时": {"有结论的": len(took), "中位": round(statistics.median(took), 1), "最慢": round(took[-1], 1)} if took else {"有结论的": 0},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?", default="dev")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--lines", action="store_true")
    args = ap.parse_args()
    rows = load(args.name)
    found = tally(rows)
    if args.json:
        return print(json.dumps(found, ensure_ascii=False, indent=1))
    if args.lines:
        for r in rows:
            print(f"{r['id']}. [{r['truth']}] {r['answer']}\n   → {r['result']}，{r['ms'] / 1000:.0f}秒。{r.get('line') or ''}")
        print()
    for name, part in found.items():
        unit = "秒" if name == "用时" else "句"
        print(f"{name}：" + "，".join(f"{k}{v}{'句' if k == '有结论的' else unit}" for k, v in part.items()))


if __name__ == "__main__":
    main()
