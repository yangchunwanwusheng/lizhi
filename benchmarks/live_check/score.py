"""从记录里数当场核对说对了几句、说错了几句。不联网，不用模型，只用标准库。

    python benchmarks/live_check/score.py            仓库里带的36句
    python benchmarks/live_check/score.py mine       自己跑的一批，存在out/mine.json
    加--json把数字原样打出来，加--lines逐句列出，加--by repo按清单里的某个字段分开数
"""

import argparse
import json
import math
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAID = ("对", "不对", "大体对")  # 下了结论的。另外两种是没结论、没去核对
STOPS = ("没听出来", "没收进档案", "没跑起来", "听出来了但没结论")


def load(name):
    for path in (HERE / "out" / f"{name}.json", HERE / "records" / f"{name}.json"):
        if path.is_file():
            return json.loads(path.read_text("utf-8"))["rows"]
    raise SystemExit(f"没有{name}这一批。")


def stop(row):
    """没有结论的停在哪一步。"""
    if row["result"] == "没结论":
        return "听出来了但没结论"
    if "没有收进档案" in row.get("why", ""):
        return "没收进档案"
    return "没跑起来" if row.get("trouble") else "没听出来"


def ceiling(wrong, total):
    """下了结论的里面，真实的错误率最高可能到多少（单侧95%）。假定每句互不相干。"""
    low, high = wrong / total, 1.0
    for _ in range(40):
        middle = (low + high) / 2
        chance = sum(math.comb(total, k) * middle**k * (1 - middle) ** (total - k) for k in range(wrong + 1))
        low, high = (middle, high) if chance > 0.05 else (low, middle)
    return round(high * 100, 1)


def tally(rows):
    """每句按他说得对不对分三组。没结论包括没听出来、跑不出来、拿不准不说。"""
    def count(truth, **kinds):
        part = [r["result"] for r in rows if r["truth"] == truth]
        found = {name: part.count(kind) for name, kind in kinds.items()}
        return {"共": len(part), **found, "没结论": sum(k not in SAID for k in part)}

    idle = [r for r in rows if r["truth"] == "无"]
    judged = [r for r in rows if r["truth"] != "无"]
    silent = [stop(r) for r in judged if r["result"] not in SAID]
    wrong = sum((r["truth"], r["result"]) in {("真", "不对"), ("假", "对")} for r in judged)
    took = sorted(r["ms"] / 1000 for r in rows if r["result"] in SAID)
    return {
        "说对的": count("真", 判对="对", 判错="不对", 说成大体对="大体对"),
        "说错的": count("假", 指出="不对", 放过="对", 说成大体对="大体对"),
        "没有可核对内容的": {"共": len(idle), "没有乱说": sum(r["result"] not in SAID for r in idle), "乱说": sum(r["result"] in SAID for r in idle)},
        "有对错的合起来": {"共": len(judged), "下了结论": len(judged) - len(silent), "结论反了": wrong, "没有结论": len(silent)},
        "没有结论的停在": {name: silent.count(name) for name in STOPS},
        "用时": {"有结论的": len(took), "中位": round(statistics.median(took), 1), "最慢": round(took[-1], 1)} if took else {"有结论的": 0},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?", default="dev")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--lines", action="store_true")
    ap.add_argument("--by", default="", help="清单里的字段名，按它的取值分开数")
    args = ap.parse_args()
    rows = load(args.name)
    if args.by:
        groups = {}
        for r in rows:
            groups.setdefault(str(r.get(args.by, "没写")), []).append(r)
        found = {name: tally(part) for name, part in groups.items()}
        if args.json:
            return print(json.dumps(found, ensure_ascii=False, indent=1))
        for name, part in groups.items():
            print(f"【{name}】{len(part)}句")
            show(found[name])
            print()
        return None
    found = tally(rows)
    if args.json:
        return print(json.dumps(found, ensure_ascii=False, indent=1))
    if args.lines:
        for r in rows:
            where = "" if r["result"] in SAID or r["truth"] == "无" else f"（{stop(r)}）"
            print(f"{r['id']}. [{r['truth']}] {r['answer']}\n   → {r['result']}{where}，{r['ms'] / 1000:.0f}秒。{r.get('line') or ''}")
        print()
    show(found)


def show(found):
    for name, part in found.items():
        unit = "秒" if name == "用时" else "句"
        print(f"{name}：" + "，".join(f"{k}{v}{'句' if k == '有结论的' else unit}" for k, v in part.items()))
    both = found["有对错的合起来"]
    if both["下了结论"]:
        print(f"下了结论的{both['下了结论']}句里结论反了{both['结论反了']}句，真实的错误率最高可能到{ceiling(both['结论反了'], both['下了结论'])}%（单侧95%，当每句互不相干）")


if __name__ == "__main__":
    main()
