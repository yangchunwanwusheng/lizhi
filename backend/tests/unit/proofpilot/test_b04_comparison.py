"""对照来源只能用于有出处的比较，不改变既有来源准入。"""

from types import SimpleNamespace

import pytest

from proofpilot.domain import sources
from proofpilot.domain.comparison import comparison_evidence, comparison_options
from proofpilot.domain.contracts import validate_command
from proofpilot.domain.model_context import source_admissibility
from proofpilot.core.errors import InvalidInputError


def _rows():
    rows = [{"id": "claim", "kind": "claim", "data": {"text": "合成主张"}}]
    for kind, identity, purpose in (("user_project", "own", "claim_evidence"), ("reference_project", "ref", "background")):
        rows.append({"id": identity, "kind": "source", "data": sources.normalise(kind, purpose, review_status="reviewed", commit="a" * 40)})
        rows.append(
            {
                "id": f"e-{identity}",
                "kind": "evidence",
                "data": {
                    "source_id": identity,
                    "claim_ids": ["claim"],
                    "commit": "a" * 40,
                    "path": f"{identity}.py",
                    "excerpt": f"return {identity}(value)",
                    "line_start": 1,
                    "line_end": 2,
                },
            }
        )
    return rows


def test_comparison_pair_is_traceable_but_reference_is_not_assessment_evidence():
    rows = _rows()
    assert comparison_options(rows) == [{"claim_id": "claim", "personal_ids": ["e-own"], "reference_ids": ["e-ref"]}]
    assert [row["id"] for row in comparison_evidence(rows, ["e-own", "e-ref"], claim_id="claim")] == ["e-own", "e-ref"]
    assert comparison_evidence(rows, ["e-ref", "e-own"], claim_id="claim") is None
    assert comparison_evidence(rows, ["e-own", "e-ref"], claim_id="different") is None
    reference = next(row for row in rows if row["id"] == "ref")
    assert source_admissibility(SimpleNamespace(kind="source", data=reference["data"])) == (False, "reviewed")


def test_comparison_requires_both_authorized_sides_and_matching_snapshot():
    for identity, field, value in (
        ("own", "review_status", "draft"),
        ("ref", "purpose", "claim_evidence"),
        ("e-ref", "commit", "different"),
        ("e-ref", "claim_ids", ["other"]),
        ("e-ref", "line_start", 0),
    ):
        rows = _rows()
        next(row for row in rows if row["id"] == identity)["data"][field] = value
        assert comparison_options(rows) == []


def test_picker_excludes_fragment_with_only_an_identical_counterpart():
    rows = _rows()
    reference = rows[-1]["data"]
    rows.append({"id": "copy", "kind": "evidence", "data": {**reference, "source_id": "own"}})
    assert comparison_options(rows)[0]["personal_ids"] == ["e-own"]
    assert comparison_evidence(rows, ["copy", "e-ref"], claim_id="claim") is None


@pytest.mark.parametrize(
    ("path", "excerpt"),
    [("README.md", "[![version](badge.svg)](url)"), ("settings.py", "# run(config)"), ("settings.py", '"""return the displayed value"""')],
)
def test_description_only_cannot_start_a_code_comparison(path, excerpt):
    rows = _rows()
    rows[-1]["data"].update(path=path, excerpt=excerpt)
    assert comparison_options(rows) == []


def test_interview_choice_accepts_only_track_not_caller_identity_or_cost():
    for track in ("foundational", "project_deep_dive", "reference_compare"):
        validate_command("interview", {"track": track})
    for payload in (
        {"track": "fake"},
        {"track": []},
        {"track": "foundational", "skill_id": "fake"},
        {"cost": 0},
        {"track": "foundational", "claim_id": "claim", "comparison_ids": ["a", "b"]},
        {"track": "reference_compare", "claim_id": "claim", "comparison_ids": ["a", "a"]},
    ):
        with pytest.raises(InvalidInputError):
            validate_command("interview", payload)
