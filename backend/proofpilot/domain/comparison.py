"""可供用户核对的两侧源码片段；仓库审核本身不决定比较哪两段。"""

from pathlib import PurePosixPath
import io
import re
import tokenize

from proofpilot.domain import sources


def _location(data: dict) -> tuple:
    return data.get("commit"), data.get("path"), data.get("excerpt")


def _code_excerpt(data: dict) -> bool:
    """排除普通文档和只有注释或说明字符串的片段，是否同一主题由读者核对。"""
    suffix = PurePosixPath(data.get("path") or "").suffix.lower()
    excerpt = data.get("excerpt") or ""
    if suffix not in sources.IMPLEMENTATION_SUFFIXES or not excerpt.strip():
        return False
    if suffix == ".py":
        try:
            tokens = tokenize.generate_tokens(io.StringIO(excerpt).readline)
            return any(
                token.type == tokenize.OP
                and token.string in {"(", "=", "+=", "-=", ":="}
                or token.type == tokenize.NAME
                and token.string in {"return", "yield", "raise", "if", "for", "while", "with", "match"}
                for token in tokens
            )
        except (tokenize.TokenError, IndentationError):
            # 对截断且无法识别的片段保留来源阅读，不安排实现对照。
            return False
    uncommented = re.sub(r"/\*.*?(?:\*/|$)", "", excerpt, flags=re.DOTALL)
    return any(
        line.strip()
        and not line.lstrip().startswith(("//", "--", "*", "/*"))
        and re.search(r"\w.*[({=;]|\b(?:select|insert|update|delete|merge|with|return)\b", line, re.IGNORECASE)
        for line in uncommented.splitlines()
    )


def comparison_options(records: list[dict]) -> list[dict]:
    """按同一条真实主张分组。说明文档保留在来源页，但不作为实现对照候选。"""
    by_id = {row["id"]: row for row in records}
    claims = {row["id"]: {"claim_id": row["id"], "personal_ids": [], "reference_ids": []} for row in records if row["kind"] == "claim"}
    for row in records:
        if row["kind"] != "evidence":
            continue
        data = row["data"]
        source = by_id.get(data.get("source_id"))
        if not source or source["kind"] != "source" or not sources.admitted_to_catalog(source["data"]):
            continue
        metadata = source["data"]
        if sources.source_kind(metadata) == "user_project" and sources.supports_evidence(metadata):
            side = "personal_ids"
        elif sources.is_comparison_reference(metadata):
            side = "reference_ids"
        else:
            continue
        if (
            not metadata.get("commit")
            or data.get("commit") != metadata["commit"]
            or not _code_excerpt(data)
            or type(data.get("line_start")) is not int
            or type(data.get("line_end")) is not int
            or not 1 <= data["line_start"] <= data["line_end"]
        ):
            continue
        for claim_id in dict.fromkeys(data.get("claim_ids") or []):
            if claim_id in claims:
                claims[claim_id][side].append(row["id"])
    options = []
    for group in claims.values():
        for side, other_side in (("personal_ids", "reference_ids"), ("reference_ids", "personal_ids")):
            other_locations = {_location(by_id[key]["data"]) for key in group[other_side]}
            if len(other_locations) == 1:
                group[side] = [key for key in group[side] if _location(by_id[key]["data"]) not in other_locations]
        if group["personal_ids"] and group["reference_ids"]:
            options.append(group)
    return options


def comparison_evidence(records: list[dict], ids: list[str], *, claim_id: str | None = None) -> tuple | None:
    """仅在原始两条记录仍适合对应角色、共同主张且来源位置不同的时候返回。"""
    if len(ids) != 2 or ids[0] == ids[1]:
        return None
    relevant = [row for row in records if row["kind"] in {"claim", "source"} or row["id"] in ids]
    if not any(
        (claim_id is None or group["claim_id"] == claim_id) and ids[0] in group["personal_ids"] and ids[1] in group["reference_ids"]
        for group in comparison_options(relevant)
    ):
        return None
    by_id = {row["id"]: row for row in relevant if row["kind"] == "evidence"}
    return by_id[ids[0]], by_id[ids[1]]
