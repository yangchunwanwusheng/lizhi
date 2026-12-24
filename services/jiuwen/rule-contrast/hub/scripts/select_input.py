"""Read a bounded JSON case. Never import, compile or run the supplied program."""

import argparse
import json
import sys
from pathlib import Path

from contrast import distinguish_rule


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field")
    return result


def _in_range(value):
    return ((type(value) is int and abs(value) <= 10**8)
            or (type(value) is str and len(value) <= 64))


def select(case: dict, *, explain: bool = False, show_outputs: bool = False) -> dict:
    """只输出输入及可选的分组统计，保留双方预测供独立核对。"""
    fields = {"source", "function", "expression", "samples"}
    if type(case) is not dict or set(case) - {"candidates"} != fields:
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
        if not _in_range(value):
            raise ValueError("Expected a short string or a bounded integer input")
        if tests and type(value) is not type(tests[0]["input"][0]):
            raise ValueError("All inputs must have the same type")
        if type(sample["expected"]) not in (bool, int, str, type(None)):
            raise ValueError("Expected a scalar result")
        tests.append({"input": [value], "expected": sample["expected"]})
    task = {"function": case["function"], "tests": tests}
    candidates = case.get("candidates")
    if "candidates" in case:
        kind = type(samples[0]["input"])
        if (type(candidates) is not list or not 1 <= len(candidates) <= 128 or
                any(type(v) is not kind or not _in_range(v) for v in candidates)):
            raise ValueError("Expected 1 to 128 candidate inputs matching the sample type and limits")
    proposal = distinguish_rule(case["source"], task, case["expression"], candidates)
    if proposal["status"] == "unresolved":
        return proposal
    result = {"status": "proposal", "input": proposal["input"]}
    if explain:
        result["selection"] = proposal["selection"]
    if show_outputs:
        result["outputs"] = proposal["outputs"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("case", type=Path)
    parser.add_argument("--explain", action="store_true", help="Include finite behavior partition counts")
    parser.add_argument("--show-outputs", action="store_true", help="Include both static predictions for review")
    args = parser.parse_args()
    try:
        with args.case.open("rb") as handle:
            raw = handle.read(32769)
        if len(raw) > 32768:
            raise ValueError("Input exceeds 32 KiB")
        record = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
        result = select(record, explain=args.explain, show_outputs=args.show_outputs)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        print("Cannot read a bounded UTF-8 JSON case", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Invalid input: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
