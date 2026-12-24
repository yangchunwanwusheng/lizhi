"""拿一批真实函数复压：崩了几个，几个问不了，几个只看得到一种结果。不调用模型。改引擎之后、合并之前跑一遍。

    python tools/stress.py ../../backend/proofpilot --out after.json --against before.json
    python tools/stress.py <标准库或第三方包的目录> --count 100

同一个目录、同一个种子，每次取到的是同一批函数。--against给出上次存下的结果，逐个列出变了的。
"""

import argparse
import ast
import asyncio
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

from mindiff import NotAskable, build_bench, build_deck, witness

SKIP = {".venv", "node_modules", "__pycache__", "tests", "test", "migrations", "corpus"}


def functions(folder: Path):
    """六行到六十行的函数和方法，双下划线开头的不要。"""
    for path in sorted(folder.rglob("*.py")):
        inside = path.relative_to(folder)
        if SKIP & set(inside.parts) or "blind" in str(path):  # 盲测题不能拿来调试
            continue
        try:
            source = path.read_text("utf-8")
            tree = ast.parse(source)
        except (SyntaxError, UnicodeDecodeError, ValueError):
            continue
        for owner, body in [("", tree.body), *((c.name + ".", c.body) for c in tree.body if isinstance(c, ast.ClassDef))]:
            for node in body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("__") and 6 <= node.end_lineno - node.lineno <= 60:
                    yield inside.as_posix(), owner + node.name, source


async def measure(path: str, entry: str, source: str, gate) -> dict:
    async with gate:
        row, began = {"path": path, "entry": entry}, time.time()
        try:
            bench = await build_bench(source, entry)
            row.update(scenarios=len(bench.scenarios), kinds=len({s["base"] for s in bench.scenarios}), variants=len(bench.variants))
            told, blur = {}, 0
            for i in range(len(bench.scenarios)):  # 条件写得一样，结果却不一样，看的人没法判断
                seen = witness.record(bench, i)
                key = json.dumps([seen["conditions"], seen["defaults"]], ensure_ascii=False)
                blur += told.setdefault(key, seen["told"]) != seen["told"]
            row.update(blur=blur, state="可以" if row["kinds"] > 1 else "只有一种结果")
        except NotAskable as error:
            row.update(state="不能问", why=str(error))
        except Exception as error:  # noqa: BLE001  要数的就是这些
            row.update(state="崩了", why=f"{type(error).__name__}: {error}"[:200])
        if row["state"] == "可以":
            try:
                row["deck"] = len((await build_deck(source, entry)).variants)
            except NotAskable as error:
                row["deck"] = str(error)
            except Exception as error:  # noqa: BLE001
                row.update(state="崩了", why=f"出题 {type(error).__name__}: {error}"[:200])
        row["ms"] = round((time.time() - began) * 1000)
        return row


def compare(old: list[dict], new: list[dict]) -> None:
    before = {(r["path"], r["entry"]): r for r in old}

    def line(row):
        deck = row.get("deck", "-")
        return f"{row['state']} 情形{row.get('scenarios', '-')} 结果{row.get('kinds', '-')} 能考{deck if isinstance(deck, int) else '不出题' if deck != '-' else '-'} {row.get('why', '')}"

    for row in new:
        was = before.get((row["path"], row["entry"]))
        if was and (was["state"] != row["state"] or isinstance(was.get("deck"), int) != isinstance(row.get("deck"), int) or row.get("kinds", 0) < was.get("kinds", 0) / 2):
            print(f"{row['path']}::{row['entry']}\n    前 {line(was)}\n    后 {line(row)}")


async def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("folders", nargs="+", type=Path)
    ask.add_argument("--count", type=int, default=200, help="每个目录抽几个")
    ask.add_argument("--skip", type=int, default=0, help="跳过前几个，分几次跑时用")
    ask.add_argument("--seed", type=int, default=7)
    ask.add_argument("--jobs", type=int, default=5, help="同时跑几个")
    ask.add_argument("--out", type=Path, help="结果存到哪里")
    ask.add_argument("--against", type=Path, help="和哪一次的结果比")
    given = ask.parse_args()
    picked, gate, began = [], asyncio.Semaphore(given.jobs), time.time()
    for folder in given.folders:
        found = list(functions(folder))
        random.Random(given.seed).shuffle(found)
        picked += found[given.skip : given.skip + given.count]
        print(f"{folder}：{len(found)}个函数，取{len(found[given.skip : given.skip + given.count])}个", flush=True)
    rows = await asyncio.gather(*(measure(*item, gate) for item in picked))
    if given.out:
        given.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"共{len(rows)}个，用时{time.time() - began:.0f}秒：{dict(Counter(r['state'] for r in rows))}")
    print(f"能出题{sum(isinstance(r.get('deck'), int) for r in rows)}，条件写不清{sum(r.get('blur', 0) > 0 for r in rows)}")
    for (state, why), n in Counter((r["state"], r["why"]) for r in rows if "why" in r).most_common(20):
        print(f"    {state} {n}个 {why}")
    if given.against:
        compare(json.loads(given.against.read_text(encoding="utf-8")), rows)
    return sum(r["state"] == "崩了" for r in rows)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(min(asyncio.run(main()), 1))
