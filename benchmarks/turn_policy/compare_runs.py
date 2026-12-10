"""Combine explicitly selected arms across runs, checking pair completeness and input hashes."""

import argparse
import json
from pathlib import Path

from score import read, score


def combine(root, out, selections, audio=None):
    ids = {row["id"] for row in read(root / "holdout-inputs.jsonl")}
    if audio:
        ids &= set(json.loads(audio.read_text(encoding="utf8")))
    expected = {
        (i, stage)
        for i in ids
        for stage in (["before"] if audio else ["before", "after"])
    }
    with out.open("x", encoding="utf8") as target:
        for path, source, name in selections:
            chosen = [row for row in read(Path(path)) if row["arm"] == source]
            if {(r["id"], r["stage"]) for r in chosen} != expected or len(
                chosen
            ) != len(expected):
                raise ValueError(f"incomplete arm: {path} / {source}")
            for row in chosen:
                target.write(
                    json.dumps({**row, "arm": name}, ensure_ascii=False) + "\n"
                )
    report = score(root, "holdout", out, audio)
    out.with_suffix(".scores.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(
        json.dumps(
            {k: v for k, v in report.items() if k != "details"}, ensure_ascii=False
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument(
        "--take",
        nargs=3,
        action="append",
        required=True,
        metavar=("FILE", "SOURCE_ARM", "REPORT_NAME"),
    )
    p.add_argument("--audio", type=Path)
    a = p.parse_args()
    combine(a.root, a.out, a.take, a.audio)
