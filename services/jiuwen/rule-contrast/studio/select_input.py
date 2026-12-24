"""Read a bounded JSON case. Never import, compile or run the supplied program."""

import argparse
import json
import sys
from pathlib import Path

from contrast import distinguish_rule


def select(case: dict, *, explain: bool = False) -> dict:
    """只输出输入及可选的分组统计，保留双方预测供独立核对。"""
    fields = {"source", "function", "expression", "samples"}
    if type(case) is not dict or set(case) != fields:
        raise ValueError("Expected source, function, expression and samples")
    if not all(type(case[k]) is str and case[k].strip() for k in fields - {"samples"}):
        raise ValueError("Expected nonempty source, function and expression strings")
    if len(case["source"]) > 8000 or len(case["expression"]) > 180 or not case["function"].isidentifier():
        raise ValueError("Invalid source length, expression length or function name")
    samples = case["samples"]
    if type(samples) is not list or not 1 <= len(samples) <= 4:
        raise ValueError("Expected one to four samples")
    tests = []
    for sample in samples:
        if type(sample) is not dict or set(sample) != {"input", "expected"}:
            raise ValueError("Each sample needs input and expected")
        value = sample["input"]
        if not ((type(value) is int and abs(value) <= 10**8) or (type(value) is str and len(value) <= 64)):
            raise ValueError("Expected a short string or a bounded integer input")
        if tests and type(value) is not type(tests[0]["input"][0]):
            raise ValueError("All inputs must have the same type")
        if type(sample["expected"]) not in (bool, int, str, type(None)):
            raise ValueError("Expected a scalar result")
        tests.append({"input": [value], "expected": sample["expected"]})
    task = {"function": case["function"], "tests": tests}
    proposal = distinguish_rule(case["source"], task, case["expression"])
    if not proposal:
        return {"status": "unresolved"}
    result = {"status": "proposal", "input": proposal["input"]}
    if explain:
        result["selection"] = proposal["selection"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("case", type=Path)
    parser.add_argument("--explain", action="store_true", help="Include finite behavior partition counts")
    args = parser.parse_args()
    try:
        with args.case.open("rb") as handle:
            raw = handle.read(32769)
        if len(raw) > 32768:
            raise ValueError("Input exceeds 32 KiB")
        result = select(json.loads(raw.decode("utf-8")), explain=args.explain)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Invalid input: {type(exc).__name__}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
