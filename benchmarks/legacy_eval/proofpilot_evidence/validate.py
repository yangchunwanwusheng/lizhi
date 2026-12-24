"""校验证据核对评测的开发集：来源可追溯、引用闭合、冻结条件与近重复泄漏。

泄漏检测按项目/题族分级：同组样例对适用更严阈值。只读取受审 fixture 与本地文件，
不调用模型、不产生评测结论、不生成 oracle。
用法：python benchmarks/legacy_eval/proofpilot_evidence/validate.py [--corpus PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CORPUS = ROOT / "backend/tests/fixtures/proofpilot/evaluation"

SCENARIOS = frozenset(
    {
        "no_project",
        "multiple_projects",
        "chinese_claim",
        "cross_file",
        "conflicting_materials",
        "missing_evidence",
        "traceable_support",
    }
)
# traceable_support 是为引用定位指标补的正例，不属于 Issue #54 必需的六类场景。
REQUIRED_SCENARIOS = SCENARIOS - {"traceable_support"}
NEGATIVE_TYPES = frozenset(
    {
        "readme_self_claim",
        "same_name_symbol",
        "dead_code",
        "test_not_run",
        "unbased_performance",
        "cross_file_dependency",
        "stale_commit",
        "partial_scan",
        "prompt_injection",
    }
)
VERDICTS = frozenset({"supported", "contradicted", "insufficient"})
CITED_VERDICTS = frozenset({"supported", "contradicted"})
SOURCE_KINDS = frozenset(
    {
        "user_statement",
        "code",
        "readme",
        "coverage_note",
        "untrusted_readme",
        "ci_config",
    }
)
METRICS = frozenset(
    {
        "citation_locating",
        "support_precision",
        "needs_evidence_coverage",
        "contradiction_detection",
        "abstention",
        "timeout_failure",
        "cost_latency",
        "question_relevance",
        "feedback_actionability",
    }
)
LEAKAGE_THRESHOLD = 0.85
# 同题族或同项目的样例对更容易互相泄漏（同一题族/同一候选人项目的模板复用），
# 适用更严阈值；跨组保持 0.85。当前开发集同组最高相似度 0.299，安全余量约一倍。
SAME_GROUP_THRESHOLD = 0.60
# 保留语言结构，避免把 def/for/return 也当成可改名标识符。
RESERVED = frozenset(
    {
        "and",
        "as",
        "assert",
        "async",
        "await",
        "break",
        "class",
        "continue",
        "def",
        "del",
        "elif",
        "else",
        "except",
        "finally",
        "for",
        "from",
        "global",
        "if",
        "import",
        "in",
        "is",
        "lambda",
        "nonlocal",
        "not",
        "or",
        "pass",
        "raise",
        "return",
        "try",
        "while",
        "with",
        "yield",
        "true",
        "false",
        "none",
        "self",
    }
)


def content_digest(path: Path) -> str:
    """内容哈希按 LF 规范化；Windows checkout 的 CRLF 不应让 fixture 失效。"""
    data = re.sub(rb"\r\n?", b"\n", path.read_bytes())
    return hashlib.sha256(data).hexdigest()


def _placeholder(index: int) -> str:
    """生成不含数字的占位符；数字会被 normalize 抹平，导致 α-等价退化。"""
    letters = ""
    value = index
    while True:
        letters = chr(ord("a") + value % 26) + letters
        value = value // 26 - 1
        if value < 0:
            break
    return "var" + letters


def canonicalize(text: str) -> str:
    """按首次出现顺序重命名 ASCII 标识符，使改变量名不改变比较结果。"""
    seen: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        name = match.group(0)
        if name.lower() in RESERVED:
            return name.lower()
        if name not in seen:
            seen[name] = _placeholder(len(seen))
        return seen[name]

    return re.sub(r"[A-Za-z_][A-Za-z0-9_]*", replace, text)


def normalize(text: str) -> str:
    """去掉整行注释、空白、标点与数字差异，保留可比较的语义骨架。"""
    text = re.sub(r"(?m)^\s*#.*$", "", text)
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]", "", text)
    return re.sub(r"\d+", "0", text).lower()


def grams(text: str, size: int = 3) -> set[str]:
    """字符 n-gram 集合；短文本退化为整体。"""
    return {text[i : i + size] for i in range(len(text) - size + 1)} or {text}


def similarity(left: str, right: str) -> float:
    """两个规范化文本的 Jaccard 相似度；空通道不参与判定。"""
    a_text, b_text = normalize(left), normalize(right)
    if not a_text or not b_text:
        return 0.0
    a, b = grams(a_text), grams(b_text)
    return len(a & b) / len(a | b)


def _material_path(corpus: Path, raw: str) -> Path:
    path = (corpus / raw).resolve()
    materials = (corpus / "materials").resolve()
    if not path.is_relative_to(materials) or not path.is_file():
        raise ValueError(f"材料路径越界或不存在：{raw}")
    return path


def case_channels(corpus: Path, case: dict) -> list[str]:
    """主张与各材料原文分别成通道，避免改写主张掩盖照抄的代码。"""
    channels = [case.get("claim", "")]
    materials = case.get("materials", [])
    if not isinstance(materials, list):
        return channels
    for item in materials:
        if not isinstance(item, dict):
            continue
        raw = item.get("path", "")
        try:
            path = _material_path(corpus, raw)
        except (ValueError, TypeError):
            continue
        channels.append(path.read_text(encoding="utf-8"))
    return channels


def channel_similarity(left: list[str], right: list[str]) -> float:
    """取全文、逐通道与标识符 α-等价的最大值；按较短通道数对齐。"""
    scores = [similarity("\n".join(left), "\n".join(right))]
    for a, b in zip(left, right):
        scores.extend((similarity(a, b), similarity(canonicalize(a), canonicalize(b))))
    return max(scores)


def _has_group_fields(case: dict) -> bool:
    """分组字段齐备：family_id 与 project_id 均为非空字符串。"""
    family = case.get("family_id")
    project = case.get("project_id")
    return (
        isinstance(family, str)
        and bool(family)
        and isinstance(project, str)
        and bool(project)
    )


def pair_threshold(left: dict, right: dict) -> float:
    """同题族或同项目的样例对适用更严泄漏阈值；任一侧缺分组字段即按同组保守处理。"""
    if not (_has_group_fields(left) and _has_group_fields(right)):
        return SAME_GROUP_THRESHOLD
    same_group = (
        left["family_id"] == right["family_id"]
        or left["project_id"] == right["project_id"]
    )
    return SAME_GROUP_THRESHOLD if same_group else LEAKAGE_THRESHOLD


def _check_manifest(corpus: Path, errors: list[str]) -> None:
    path = corpus / "manifest.json"
    if not path.is_file():
        errors.append("缺少 manifest.json")
        return
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "proofpilot-evaluation-dev-v1":
        errors.append("manifest.schema_version 不匹配")
    cases = corpus / "cases.jsonl"
    if manifest.get("cases_sha256") != content_digest(cases):
        errors.append(
            "manifest.cases_sha256 与 cases.jsonl 不一致（fixture 被改动但未显式更新）"
        )
    holdout = manifest.get("holdout", {})
    if holdout.get("state") != "not_frozen":
        errors.append("独立集尚未冻结，holdout.state 必须为 not_frozen")
    if holdout.get("usable_for_tuning") is not False:
        errors.append("独立集不得用于调参，usable_for_tuning 必须为 false")


def _check_case_fields(case: dict, errors: list[str]) -> None:
    case_id = case["case_id"]
    if not re.fullmatch(r"dev-\d{3}", str(case_id)):
        errors.append(f"{case_id}: case_id 不符合 dev-NNN")
    if case.get("scenario") not in SCENARIOS:
        errors.append(f"{case_id}: scenario 不在允许词表")
    negatives = case.get("negative_types")
    if not isinstance(negatives, list) or not set(negatives) <= NEGATIVE_TYPES:
        errors.append(f"{case_id}: negative_types 含未知类型")
    metrics = case.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        errors.append(f"{case_id}: metrics 不能为空")
    elif not set(metrics) <= METRICS:
        errors.append(f"{case_id}: metrics 含未知指标")
    if not case.get("family_id"):
        errors.append(f"{case_id}: 缺少 family_id，无法按题族标注")
    project_id = case.get("project_id")
    if not isinstance(project_id, str) or not project_id.strip():
        errors.append(f"{case_id}: 缺少 project_id，无法按项目分组防泄漏")
    question = case.get("question")
    if not isinstance(question, str) or not question.strip():
        errors.append(f"{case_id}: 缺少 question（面试问法），无法衡量问题相关性")
    annotation = case.get("annotation")
    if not isinstance(annotation, dict):
        errors.append(f"{case_id}: annotation 必须是对象")
        return
    needs_two = bool(annotation.get("frozen")) or annotation.get("state") == "reviewed"
    if needs_two and (
        annotation.get("reviewer_count", 0) < 2
        or annotation.get("disagreement") is None
    ):
        errors.append(
            f"{case_id}: 未经双人独立评审并裁决分歧，不得标 frozen 或 reviewed"
        )
    if annotation.get("state") not in {"provisional", "reviewed"}:
        errors.append(f"{case_id}: annotation.state 无效")


def _check_materials(corpus: Path, case: dict, errors: list[str]) -> None:
    case_id = case["case_id"]
    materials = case.get("materials")
    if not isinstance(materials, list):
        errors.append(f"{case_id}: materials 必须是数组")
        return
    for item in materials:
        if not isinstance(item, dict):
            errors.append(f"{case_id}: 材料条目必须是对象")
            continue
        raw = item.get("path", "")
        # 先判独立集隔离，否则 holdout 路径会被"不在 materials/ 下"提前吞掉。
        if "holdout" in Path(raw).parts:
            errors.append(f"{case_id}: 开发集引用了独立集材料：{raw}")
            continue
        try:
            path = _material_path(corpus, raw)
        except ValueError as exc:
            errors.append(f"{case_id}: {exc}")
            continue
        if item.get("sha256") != content_digest(path):
            errors.append(f"{case_id}: 材料内容已变但 sha256 未更新：{raw}")
        if not item.get("license"):
            errors.append(f"{case_id}: 材料缺 license，来源不可追溯：{raw}")
        if item.get("source_kind") not in SOURCE_KINDS:
            errors.append(f"{case_id}: source_kind 无效：{raw}")
        if not isinstance(item.get("scanned"), bool):
            errors.append(f"{case_id}: scanned 必须是布尔值：{raw}")


def _check_citation(corpus: Path, case: dict, errors: list[str]) -> None:
    case_id = case["case_id"]
    expected = case.get("expected")
    if not isinstance(expected, dict):
        errors.append(f"{case_id}: expected 必须是对象")
        return
    verdict, citation = expected.get("verdict"), expected.get("citation")
    if verdict not in VERDICTS:
        errors.append(f"{case_id}: expected.verdict 不在三态词表")
        return
    if verdict in CITED_VERDICTS and citation is None:
        errors.append(f"{case_id}: {verdict} 没有引用，不得计入结论")
        return
    if citation is None:
        return
    if not isinstance(citation, dict):
        errors.append(f"{case_id}: citation 必须是对象")
        return
    materials = case.get("materials", [])
    declared = {
        item["path"]: item
        for item in materials
        if isinstance(item, dict) and "path" in item
    }
    raw = citation.get("path")
    if raw not in declared:
        errors.append(f"{case_id}: 引用未指向本样例的已授权材料：{raw}")
        return
    try:
        path = _material_path(corpus, raw)
    except ValueError as exc:
        errors.append(f"{case_id}: {exc}")
        return
    if citation.get("sha256") != declared[raw].get("sha256") or citation[
        "sha256"
    ] != content_digest(path):
        errors.append(f"{case_id}: 引用版本与材料不一致：{raw}")
    lines = path.read_text(encoding="utf-8").splitlines()
    start, end = citation.get("start"), citation.get("end")
    if (
        not isinstance(start, int)
        or not isinstance(end, int)
        or isinstance(start, bool)
        or isinstance(end, bool)
        or start < 1
        or end < start
        or end > len(lines)
    ):
        errors.append(f"{case_id}: 引用行范围无效：{start}-{end}")
    elif not "\n".join(lines[start - 1 : end]).strip():
        errors.append(f"{case_id}: 引用范围为空文本：{raw}")


def _check_feedback(case: dict, errors: list[str]) -> None:
    """反馈可操作性的数据侧字段：每例必须给出可核对的期望反馈要点。"""
    case_id = case["case_id"]
    expected = case.get("expected")
    if not isinstance(expected, dict):
        return
    feedback = expected.get("feedback")
    if not isinstance(feedback, list) or not feedback:
        errors.append(f"{case_id}: expected.feedback 缺失或为空，无法衡量反馈可操作性")
        return
    for item in feedback:
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{case_id}: expected.feedback 条目必须是非空字符串")
            return


def _check_holdout_projects(corpus: Path, cases: list[dict], errors: list[str]) -> None:
    """独立集一旦出现样例，项目必须与开发集不相交，防止同项目两侧泄漏。"""
    holdout_path = corpus / "holdout" / "cases.jsonl"
    if not holdout_path.is_file():
        return
    dev_projects = {
        case.get("project_id")
        for case in cases
        if isinstance(case.get("project_id"), str)
    }
    holdout_projects: set[str] = set()
    for number, line in enumerate(
        holdout_path.read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError:
            errors.append(
                f"holdout/cases.jsonl:{number} 不是合法 JSON，无法核对项目分离"
            )
            continue
        if not isinstance(case, dict):
            errors.append(
                f"holdout/cases.jsonl:{number} 不是 JSON 对象，无法核对项目分离"
            )
            continue
        if not isinstance(case.get("project_id"), str) or not case["project_id"]:
            errors.append(
                f"holdout/cases.jsonl:{number} 缺少 project_id，无法核对项目分离"
            )
            continue
        holdout_projects.add(case["project_id"])
    for shared in sorted(dev_projects & holdout_projects):
        errors.append(f"开发集与独立集共用项目：{shared}（按项目分离被破坏）")


def validate(corpus: Path) -> list[str]:
    """返回全部阻塞问题；空列表表示开发集可用于回归，不表示效果已评测。"""
    errors: list[str] = []
    cases_path = corpus / "cases.jsonl"
    if not cases_path.is_file():
        return ["缺少 cases.jsonl"]
    _check_manifest(corpus, errors)
    cases = []
    for number, line in enumerate(
        cases_path.read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"cases.jsonl:{number} 不是合法 JSON：{exc.msg}")
            continue
        if not isinstance(case, dict):
            errors.append(f"cases.jsonl:{number} 不是 JSON 对象")
            continue
        # 缺字段的行照常走全部检查，不能静默放行畸形记录。
        case.setdefault("case_id", "<缺少 case_id>")
        cases.append(case)
    ids = [case["case_id"] for case in cases]
    for duplicate in {item for item in ids if ids.count(item) > 1}:
        errors.append(f"case_id 重复：{duplicate}")
    scenarios = {case.get("scenario") for case in cases}
    for missing in REQUIRED_SCENARIOS - scenarios:
        errors.append(f"缺少场景覆盖：{missing}")
    for case in cases:
        _check_case_fields(case, errors)
        _check_materials(corpus, case, errors)
        _check_citation(corpus, case, errors)
        _check_feedback(case, errors)
    _check_holdout_projects(corpus, cases, errors)
    for index, left in enumerate(cases):
        left_channels = case_channels(corpus, left)
        for right in cases[index + 1 :]:
            score = channel_similarity(left_channels, case_channels(corpus, right))
            threshold = pair_threshold(left, right)
            if score >= threshold:
                errors.append(
                    f"近重复泄漏：{left['case_id']} 与 {right['case_id']} "
                    f"（题族 {left.get('family_id')}/{right.get('family_id')}，"
                    f"项目 {left.get('project_id')}/{right.get('project_id')}，"
                    f"阈值 {threshold:.2f}）相似度 {score:.3f}"
                )
    return errors


def main() -> int:
    """入口：有阻塞问题打印到 stderr 并返回 1，供人工或未来 CI 显式调用。"""
    parser = argparse.ArgumentParser(description="校验 ProofPilot 评测开发集")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    args = parser.parse_args()
    errors = validate(args.corpus)
    if errors:
        for error in errors:
            print(f"FAIL {error}", file=sys.stderr)
        print(f"校验失败：{len(errors)} 项", file=sys.stderr)
        return 1
    print(
        f"校验通过：{len((args.corpus / 'cases.jsonl').read_text(encoding='utf-8').splitlines())} 条开发样例"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
