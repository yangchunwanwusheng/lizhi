"""从获准的本地 JSON 读取合成或脱敏场次。只向标准输出写聚合量。"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from proofpilot.domain.agenda_policy_review import compare, summarize


def read(path):
    records = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError("需要场次数组")
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    args = parser.parse_args()
    try:
        baseline = read(args.baseline)
        result = compare(baseline, read(args.candidate)) if args.candidate else summarize(baseline)
    except (ValueError, TypeError, AttributeError, OSError):
        parser.error("输入不完整、分组重叠或留出配对不一致。请核对本地记录。")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
