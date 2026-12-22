"""从标准输入读取经授权的合成场景，只输出动作、目标和实际引用编号。"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from proofpilot.domain.interview_policy import VERSIONS, recommend_action  # noqa: E402


def main():
    """一次只回放一版，独立评分端另读参照答案。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--policy", choices=VERSIONS, required=True)
    version = parser.parse_args().policy
    scenarios = json.load(sys.stdin)
    outputs = {}
    for item in scenarios:
        if item["case_id"] in outputs:
            raise ValueError("案例重复")
        outputs[item["case_id"]] = recommend_action(item["input"], version)
    print(json.dumps(outputs, ensure_ascii=False))


if __name__ == "__main__":
    main()
