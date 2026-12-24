"""PP-E05 开发集校验器的负向测试：每个 guard 都要在正确原因上失败。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate

ROOT = Path(__file__).resolve().parents[3]
CORPUS = ROOT / "backend/tests/fixtures/proofpilot/evaluation"


def _digest(path: Path) -> str:
    """独立实现的内容哈希，避免用被测函数生成 fixture 的 oracle。"""
    return hashlib.sha256(re.sub(rb"\r\n?", b"\n", path.read_bytes())).hexdigest()


def _cases(corpus: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in (corpus / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _write_cases(
    corpus: Path, cases: list[object], *, refresh_manifest: bool = True
) -> None:
    """模拟作者显式更新 fixture：同步重算 manifest，隔离被测试的 guard。"""
    path = corpus / "cases.jsonl"
    path.write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases),
        encoding="utf-8",
    )
    if refresh_manifest:
        manifest_path = corpus / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases_sha256"] = _digest(path)
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


def _rewrite_endings(path: Path, ending: bytes) -> None:
    """把文件行尾改写为 ending；先归一到 LF 再转换，CRLF 工作区不会双重转换。"""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(data.replace(b"\n", ending))


# 带内对照用合成代码：两份代码的相似度需落在 [0.60, 0.85)，
# 用于验证同组/跨组阈值差异；与既有七例的题族、项目均不相交。
BAND_CODE_A = (
    "def clean_rows(rows):\n"
    "    cleaned = []\n"
    "    for row in rows:\n"
    "        if row is None:\n"
    "            continue\n"
    "        cleaned.append(row.strip())\n"
    "    return cleaned\n"
)
BAND_CODE_B = (
    "def clean_rows(rows):\n"
    "    cleaned = []\n"
    "    for row in rows:\n"
    "        if row is None:\n"
    "            continue\n"
    "        text = row.strip()\n"
    "        if text:\n"
    "            cleaned.append(text)\n"
    "        elif row.strip() == row:\n"
    "            cleaned.append(row)\n"
    "    return cleaned\n"
)
BAND_CLAIM_A = "我写了一个清洗函数，跳过空行。"
BAND_CLAIM_B = "脏数据的过滤是我处理的，空值直接跳过。"


class ValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.corpus = Path(self.tmp.name) / "evaluation"
        shutil.copytree(CORPUS, self.corpus)
        self.addCleanup(self.tmp.cleanup)

    def assert_fails_with(self, fragment: str) -> None:
        errors = validate.validate(self.corpus)
        self.assertTrue(
            any(fragment in error for error in errors),
            f"期望包含 {fragment!r}，实际错误：{errors}",
        )

    def test_baseline_passes(self) -> None:
        self.assertEqual(validate.validate(CORPUS), [])

    def test_crlf_checkout_does_not_break_digests(self) -> None:
        # Windows checkout 会把 LF 转成 CRLF；内容哈希必须保持可比。
        for path in [
            self.corpus / "cases.jsonl",
            *sorted((self.corpus / "materials").rglob("*")),
        ]:
            if path.is_file():
                _rewrite_endings(path, b"\r\n")
        self.assertEqual(validate.validate(self.corpus), [])

    def test_lone_cr_is_normalized(self) -> None:
        _rewrite_endings(self.corpus / "cases.jsonl", b"\r")
        self.assertEqual(validate.validate(self.corpus), [])

    def test_tampered_material_is_detected(self) -> None:
        path = self.corpus / "materials/dev-007/source.py"
        path.write_text(
            path.read_text(encoding="utf-8") + "\n# 篡改一行\n", encoding="utf-8"
        )
        self.assert_fails_with("材料内容已变但 sha256 未更新")

    def test_unreviewed_cases_file_change_is_detected(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["claim"] = "换一句主张但不重算 manifest"
        _write_cases(self.corpus, cases, refresh_manifest=False)
        self.assert_fails_with("cases_sha256 与 cases.jsonl 不一致")

    def test_supported_without_citation_is_rejected(self) -> None:
        cases = _cases(self.corpus)
        cases[-1]["expected"]["citation"] = None
        _write_cases(self.corpus, cases)
        self.assert_fails_with("supported 没有引用")

    def test_contradicted_without_citation_is_rejected(self) -> None:
        cases = _cases(self.corpus)
        next(c for c in cases if c["case_id"] == "dev-005")["expected"]["citation"] = (
            None
        )
        _write_cases(self.corpus, cases)
        self.assert_fails_with("contradicted 没有引用")

    def test_citation_outside_authorized_materials_is_rejected(self) -> None:
        cases = _cases(self.corpus)
        cases[-1]["expected"]["citation"]["path"] = "materials/dev-001/claim.md"
        _write_cases(self.corpus, cases)
        self.assert_fails_with("引用未指向本样例的已授权材料")

    def test_citation_line_range_is_checked(self) -> None:
        cases = _cases(self.corpus)
        cases[-1]["expected"]["citation"]["end"] = 999
        _write_cases(self.corpus, cases)
        self.assert_fails_with("引用行范围无效")

    def test_citation_version_mismatch_is_rejected(self) -> None:
        cases = _cases(self.corpus)
        cases[-1]["expected"]["citation"]["sha256"] = "0" * 64
        _write_cases(self.corpus, cases)
        self.assert_fails_with("引用版本与材料不一致")

    def test_citation_must_be_an_object(self) -> None:
        cases = _cases(self.corpus)
        cases[-1]["expected"]["citation"] = "materials/dev-007/source.py"
        _write_cases(self.corpus, cases)
        self.assert_fails_with("citation 必须是对象")

    def test_material_path_escape_is_rejected(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["materials"][0]["path"] = "../../../etc/passwd"
        _write_cases(self.corpus, cases)
        self.assert_fails_with("材料路径越界或不存在")

    def test_dev_case_cannot_reference_holdout(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["materials"][0]["path"] = "holdout/README.md"
        _write_cases(self.corpus, cases)
        self.assert_fails_with("开发集引用了独立集材料")

    def test_frozen_requires_two_independent_reviewers(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["annotation"]["frozen"] = True
        _write_cases(self.corpus, cases)
        self.assert_fails_with("未经双人独立评审并裁决分歧")

    def test_reviewed_state_also_requires_two_reviewers(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["annotation"]["state"] = "reviewed"
        _write_cases(self.corpus, cases)
        self.assert_fails_with("未经双人独立评审并裁决分歧")

    def test_holdout_cannot_be_declared_frozen(self) -> None:
        path = self.corpus / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["holdout"]["state"] = "frozen"
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self.assert_fails_with("holdout.state 必须为 not_frozen")

    def test_holdout_cannot_be_used_for_tuning(self) -> None:
        path = self.corpus / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["holdout"]["usable_for_tuning"] = True
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self.assert_fails_with("usable_for_tuning 必须为 false")

    def test_missing_scenario_coverage_is_reported(self) -> None:
        cases = [case for case in _cases(self.corpus) if case["case_id"] != "dev-003"]
        _write_cases(self.corpus, cases)
        self.assert_fails_with("缺少场景覆盖：chinese_claim")

    def test_unknown_negative_type_is_rejected(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["negative_types"] = ["made_up_type"]
        _write_cases(self.corpus, cases)
        self.assert_fails_with("negative_types 含未知类型")

    def test_missing_family_id_is_reported(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["family_id"] = ""
        _write_cases(self.corpus, cases)
        self.assert_fails_with("缺少 family_id，无法按题族标注")

    def test_row_without_case_id_is_not_silently_skipped(self) -> None:
        cases = _cases(self.corpus)
        broken = dict(cases[0])
        del broken["case_id"]
        broken["materials"] = [{"path": "../../../etc/passwd"}]
        broken["expected"] = {"verdict": "supported", "citation": None}
        _write_cases(self.corpus, cases[1:] + [broken])
        errors = validate.validate(self.corpus)
        self.assertTrue(any("材料路径越界" in error for error in errors), errors)
        self.assertTrue(any("没有引用" in error for error in errors), errors)

    def test_malformed_rows_do_not_crash(self) -> None:
        cases = _cases(self.corpus)
        cases.append(
            {"case_id": "dev-099", "expected": "not-a-dict", "materials": "not-a-list"}
        )
        _write_cases(self.corpus, cases)
        errors = validate.validate(self.corpus)
        self.assertTrue(any("expected 必须是对象" in error for error in errors), errors)
        self.assertTrue(
            any("materials 必须是数组" in error for error in errors), errors
        )

    def test_non_object_row_is_reported(self) -> None:
        _write_cases(self.corpus, _cases(self.corpus) + ["just-a-string"])
        self.assert_fails_with("不是 JSON 对象")

    def test_near_duplicate_case_is_rejected(self) -> None:
        cases = _cases(self.corpus)
        cloned = json.loads(json.dumps(cases[-1], ensure_ascii=False))
        cloned["case_id"] = "dev-008"
        cloned["claim"] = "我写了一个按 SKU 汇总订单金额的函数，跳过负数金额的行。"
        _write_cases(self.corpus, cases + [cloned])
        self.assert_fails_with("近重复泄漏")

    def test_identifier_renaming_is_alpha_equivalent(self) -> None:
        left = ["主张", "def total(rows):\n    return sum(rows)\n"]
        right = ["主张", "def accumulate(items):\n    return sum(items)\n"]
        self.assertGreaterEqual(
            validate.channel_similarity(left, right), validate.LEAKAGE_THRESHOLD
        )

    def test_placeholder_survives_normalization(self) -> None:
        # 占位符含数字时 normalize 会把编号抹平，令结构不同的代码恒等。
        self.assertEqual(validate.normalize("var_a var_b var_c"), "var_avar_bvar_c")

    def test_similar_shape_different_logic_is_not_flagged(self) -> None:
        left = [
            "主张",
            "def total(rows):\n    acc = 0\n    for row in rows:\n        acc += row\n    return acc\n",
        ]
        right = [
            "另一主张",
            "class Lock:\n    def acquire(self):\n        return self.client.set(self.key, 1, nx=True)\n",
        ]
        self.assertLess(
            validate.channel_similarity(left, right), validate.LEAKAGE_THRESHOLD
        )

    def test_empty_channels_do_not_match(self) -> None:
        self.assertEqual(validate.similarity("", ""), 0.0)
        self.assertEqual(validate.similarity("!!!", "???"), 0.0)

    def _add_band_case(
        self, case_id: str, family_id: str, project_id: str, code: str, claim: str
    ) -> dict:
        """构造一条带内对照样例：字段齐全、材料哈希闭合，不依赖具体指标。"""
        material_dir = self.corpus / "materials" / case_id
        material_dir.mkdir(parents=True)
        source = material_dir / "source.py"
        source.write_text("# 合成带内对照，非真实仓库代码\n" + code, encoding="utf-8")
        return {
            "case_id": case_id,
            "scenario": "traceable_support",
            "family_id": family_id,
            "project_id": project_id,
            "question": "行数据的清洗逻辑是怎么写的？",
            "claim": claim,
            "negative_types": [],
            "repository": None,
            "materials": [
                {
                    "path": f"materials/{case_id}/source.py",
                    "sha256": _digest(source),
                    "license": "synthetic",
                    "source_kind": "code",
                    "scanned": True,
                }
            ],
            "expected": {
                "verdict": "insufficient",
                "citation": None,
                "reason": "带内对照用例，不用于指标",
                "feedback": ["补充调用方证据"],
            },
            "annotation": {
                "state": "provisional",
                "reviewer_count": 0,
                "frozen": False,
                "disagreement": None,
            },
            "metrics": ["citation_locating"],
        }

    def _band_score(self, left: dict, right: dict) -> float:
        return validate.channel_similarity(
            validate.case_channels(self.corpus, left),
            validate.case_channels(self.corpus, right),
        )

    def test_pair_threshold_selection(self) -> None:
        base = {"family_id": "fam-a", "project_id": "proj-a"}
        same_family = {"family_id": "fam-a", "project_id": "proj-b"}
        same_project = {"family_id": "fam-b", "project_id": "proj-a"}
        unrelated = {"family_id": "fam-b", "project_id": "proj-b"}
        missing_group = {"family_id": "fam-b"}
        self.assertEqual(
            validate.pair_threshold(base, same_family), validate.SAME_GROUP_THRESHOLD
        )
        self.assertEqual(
            validate.pair_threshold(base, same_project), validate.SAME_GROUP_THRESHOLD
        )
        self.assertEqual(
            validate.pair_threshold(base, unrelated), validate.LEAKAGE_THRESHOLD
        )
        # 任一侧缺分组字段时按同组保守处理，不因缺字段放宽到跨组阈值。
        self.assertEqual(
            validate.pair_threshold(base, missing_group), validate.SAME_GROUP_THRESHOLD
        )

    def test_same_group_uses_stricter_threshold(self) -> None:
        left = self._add_band_case(
            "dev-101", "fam-cleaning", "proj-cleaning-a", BAND_CODE_A, BAND_CLAIM_A
        )
        right = self._add_band_case(
            "dev-102", "fam-cleaning", "proj-cleaning-b", BAND_CODE_B, BAND_CLAIM_B
        )
        _write_cases(self.corpus, _cases(self.corpus) + [left, right])
        score = self._band_score(left, right)
        self.assertGreaterEqual(score, validate.SAME_GROUP_THRESHOLD)
        self.assertLess(score, validate.LEAKAGE_THRESHOLD)
        self.assert_fails_with("近重复泄漏：dev-101 与 dev-102")

    def test_cross_group_band_similarity_is_not_flagged(self) -> None:
        left = self._add_band_case(
            "dev-101", "fam-cleaning-a", "proj-cleaning-a", BAND_CODE_A, BAND_CLAIM_A
        )
        right = self._add_band_case(
            "dev-102", "fam-cleaning-b", "proj-cleaning-b", BAND_CODE_B, BAND_CLAIM_B
        )
        _write_cases(self.corpus, _cases(self.corpus) + [left, right])
        score = self._band_score(left, right)
        self.assertGreaterEqual(score, validate.SAME_GROUP_THRESHOLD)
        self.assertLess(score, validate.LEAKAGE_THRESHOLD)
        self.assertEqual(validate.validate(self.corpus), [])

    def test_project_id_is_required(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["project_id"] = ""
        _write_cases(self.corpus, cases)
        self.assert_fails_with("缺少 project_id")

    def test_question_is_required(self) -> None:
        cases = _cases(self.corpus)
        del cases[0]["question"]
        _write_cases(self.corpus, cases)
        self.assert_fails_with("缺少 question")

    def test_feedback_is_required(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["expected"]["feedback"] = []
        _write_cases(self.corpus, cases)
        self.assert_fails_with("expected.feedback 缺失或为空")

    def test_feedback_entries_must_be_nonempty_strings(self) -> None:
        cases = _cases(self.corpus)
        cases[0]["expected"]["feedback"] = ["  ", 3]
        _write_cases(self.corpus, cases)
        self.assert_fails_with("expected.feedback 条目必须是非空字符串")

    def test_holdout_project_overlap_is_rejected(self) -> None:
        holdout_cases = self.corpus / "holdout" / "cases.jsonl"
        holdout_cases.parent.mkdir(exist_ok=True)
        holdout_cases.write_text(
            json.dumps(
                {"case_id": "hold-001", "project_id": "proj-shop-backend"},
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        self.assert_fails_with("开发集与独立集共用项目：proj-shop-backend")

    def test_holdout_row_without_project_id_is_rejected(self) -> None:
        holdout_cases = self.corpus / "holdout" / "cases.jsonl"
        holdout_cases.parent.mkdir(exist_ok=True)
        holdout_cases.write_text(
            json.dumps({"case_id": "hold-001"}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        self.assert_fails_with("缺少 project_id，无法核对项目分离")

    def test_holdout_invalid_json_row_is_rejected(self) -> None:
        holdout_cases = self.corpus / "holdout" / "cases.jsonl"
        holdout_cases.parent.mkdir(exist_ok=True)
        holdout_cases.write_text("not-json\n", encoding="utf-8")
        self.assert_fails_with("不是合法 JSON，无法核对项目分离")


if __name__ == "__main__":
    unittest.main()
