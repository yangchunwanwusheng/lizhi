"""近重复检测的有效性对照：合成改写样本上的检出率与误报率。

显式运行，不进入 CI oracle，不参与任何质量评测结论。
用法：python benchmarks/legacy_eval/proofpilot_evidence/leakage_probe.py
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORPUS = ROOT / "backend/tests/fixtures/proofpilot/evaluation"

_spec = importlib.util.spec_from_file_location(
    "pp_validate", Path(__file__).with_name("validate.py")
)
validate = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(validate)


def _cases() -> list[dict]:
    return [
        json.loads(line)
        for line in (CORPUS / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


BASE_CASE = next(case for case in _cases() if case["case_id"] == "dev-007")
BASE = validate.case_channels(CORPUS, BASE_CASE)
CLAIM_MD, CODE = BASE[1], BASE[2]

REWRITTEN_CLAIM = "这个函数按商品编号汇总金额，并且会过滤掉负数金额的记录。"
RENAMED_CODE = (
    CODE.replace("total_by_sku", "sum_by_sku")
    .replace("orders", "items")
    .replace("totals", "acc")
    .replace("order", "entry")
)
COMMENTED_CODE = (
    "# 合成样例，仅增加注释与空行\n"
    + CODE.replace("    ", "  ").replace("\n", "\n\n")
    + "\n# 结束\n"
)

NEAR_DUPLICATES = {
    "完全一致": BASE,
    "改变量名": [BASE[0], CLAIM_MD, RENAMED_CODE],
    "加空白与注释": [BASE[0], CLAIM_MD, COMMENTED_CODE],
    "改写中文主张但代码不变": [REWRITTEN_CLAIM, CLAIM_MD, CODE],
    "改阈值常量": [BASE[0], CLAIM_MD, CODE.replace("< 0", "<= 0")],
}

# 结构相近、语义不同的代码：用于压住标识符归一退化导致的确定性误报。
SIMILAR_SHAPE_OTHER_CODE = [
    "另一个主张",
    "另一份材料说明",
    (
        "def compute(values):\n"
        "    result = 0\n"
        "    for value in values:\n"
        "        if value > 0:\n"
        "            result += value\n"
        "    return result\n"
    ),
]


def main() -> None:
    cases = _cases()
    others = [case for case in cases if case["case_id"] != BASE_CASE["case_id"]]
    self_threshold = validate.pair_threshold(BASE_CASE, BASE_CASE)
    print(
        f"基准题目 = {BASE_CASE['case_id']}（3 通道），"
        f"同组阈值 = {validate.SAME_GROUP_THRESHOLD:.2f}，"
        f"跨组阈值 = {validate.LEAKAGE_THRESHOLD:.2f}"
    )
    print("比较口径：全文 + 逐通道 + 标识符 α-等价，取最大 Jaccard 相似度\n")
    print(f"{'样本':<28}{'阈值':>7}{'相似度':>9}{'判定':>10}")
    print("-" * 56)
    caught = 0
    for name, channels in NEAR_DUPLICATES.items():
        score = validate.channel_similarity(BASE, channels)
        hit = score >= self_threshold
        caught += int(hit)
        print(
            f"{name:<28}{self_threshold:>7.2f}{score:>9.3f}"
            f"{'检出泄漏' if hit else '漏检':>10}"
        )
    print("-" * 56)
    false_positives = 0
    controls = {
        case["case_id"]: validate.case_channels(CORPUS, case) for case in others
    }
    controls["结构相近的不同代码"] = SIMILAR_SHAPE_OTHER_CODE
    for name, channels in controls.items():
        if name.startswith("dev-"):
            case = next(item for item in others if item["case_id"] == name)
            threshold = validate.pair_threshold(BASE_CASE, case)
        else:
            threshold = validate.LEAKAGE_THRESHOLD
        score = validate.channel_similarity(BASE, channels)
        hit = score >= threshold
        false_positives += int(hit)
        label = name if name.startswith("dev-") else name + "（合成对照）"
        print(
            f"{label:<28}{threshold:>7.2f}{score:>9.3f}"
            f"{'误报' if hit else '正常':>10}"
        )
    same_best, cross_best = 0.0, 0.0
    same_pairs = cross_pairs = 0
    for index, left in enumerate(cases):
        left_channels = validate.case_channels(CORPUS, left)
        for right in cases[index + 1 :]:
            score = validate.channel_similarity(
                left_channels, validate.case_channels(CORPUS, right)
            )
            if validate.pair_threshold(left, right) == validate.SAME_GROUP_THRESHOLD:
                same_pairs += 1
                same_best = max(same_best, score)
            else:
                cross_pairs += 1
                cross_best = max(cross_best, score)
    total = len(cases) * (len(cases) - 1) // 2
    print("-" * 56)
    print(
        f"近重复检出 {caught}/{len(NEAR_DUPLICATES)}，"
        f"不同题目误报 {false_positives}/{len(controls)}"
    )
    print(
        f"开发集全两两 {total} 对：同组 {same_pairs} 对最高 {same_best:.3f}"
        f"（阈值 {validate.SAME_GROUP_THRESHOLD:.2f}），"
        f"跨组 {cross_pairs} 对最高 {cross_best:.3f}"
        f"（阈值 {validate.LEAKAGE_THRESHOLD:.2f}）"
    )
    print("范围说明：合成改写上的有限对照，仅作方法有效性探测，不构成质量评估。")


if __name__ == "__main__":
    main()
