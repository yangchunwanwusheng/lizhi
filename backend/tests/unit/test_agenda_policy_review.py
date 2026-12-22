"""面试策略离线审阅的分组与计数契约。"""
import json

import pytest

from proofpilot.domain.agenda_policy_review import summarize


def turn(key, **decision):
    return {"turn_id": key, "session_id": "secret-session",
            "stage_id": "design", "question": "private-question-" + key,
            "answer": "private-answer-" + key, "decision": {"intent": "ask", **decision}}


def session(key, project, split, turns):
    return {"session_id": key, "project_key": project, "split": split, "turns": [{**t, "session_id": key} for t in turns]}


def replay_pair(prefix):
    return [{**turn(prefix + "1", intent="repeat", wording_reason="interrupted_question"), "question_id": prefix},
            {**turn(prefix + "2", intent="repeat", wording_reason="interrupted_question"), "question_id": prefix}]


def test_counts_and_privacy():
    turns = [
        *replay_pair("r"),
        turn("d", depth=3, asked_target="private-target", next_target="private-target"),
        turn("d2", depth=3, asked_target="one", next_target="two"),
        turn("q", wording_reason="repeated_question"),
        turn("c", intent="clarify_scope", control=True),
    ]
    report = summarize([session("secret-session", "private-project", "development", turns)])
    dev = report["development"]
    assert dev["sessions"] == 1 and dev["projects"] == 1
    assert dev["replay_loops"] == 1
    assert dev["deep_chains"] == 1
    assert dev["repeated_questions"] == 1
    assert dev["scope_requests"] == 1
    assert not report["proposals"]
    raw = json.dumps(report, ensure_ascii=False)
    for secret in ("private-question", "private-answer", "private-target", "private-project", "secret-session"):
        assert secret not in raw


def test_development_only_proposals():
    dev1 = session("a", "project-a", "development", replay_pair("a"))
    dev2 = session("b", "project-b", "development", replay_pair("b"))
    hold = session("c", "project-c", "holdout", replay_pair("c"))
    one = summarize([dev1, hold])
    assert not one["proposals"]
    two = summarize([dev1, dev2, hold])
    assert two["proposals"]
    assert two["proposals"] == summarize([dev1, dev2])["proposals"]
    assert two["holdout"]["sessions"] == 1
    assert two["holdout"]["replay_loops"] == 1


def test_nonconsecutive_replays_do_not_count_as_loop():
    turns = [replay_pair("a")[0], turn("normal"), replay_pair("b")[1]]
    assert summarize([session("a", "p", "development", turns)])["development"]["replay_loops"] == 0


@pytest.mark.parametrize("sessions", [
    [session("a", "p", "development", []), session("a", "q", "holdout", [])],
    [session("a", "p", "development", []), session("b", "p", "holdout", [])],
    [session("a", "p", "development", []), session("a", "p", "development", [])],
])
def test_rejects_split_contamination_and_duplicate_sessions(sessions):
    with pytest.raises(ValueError):
        summarize(sessions)


def held(key, project, digest="digest-1", case="case-1", flags=None):
    row = turn("turn-" + key)
    row["review_flags"] = flags or {}
    return {**session(key, project, "holdout", [row]), "case_id": case, "input_digest": digest}


@pytest.mark.parametrize("flag", ["cross_project_errors", "invalid_credits"])
def test_compare_blocks_flagged_candidate(flag):
    from proofpilot.domain.agenda_policy_review import compare
    base = [held("base", "project")]
    candidate = [held("candidate", "project", flags={flag: True})]
    report = compare(base, candidate)
    assert report["status"] == "blocked"
    assert report["paired_cases"] == 1
    assert report["holdout_delta"][flag] == 1


def test_compare_clean_requires_review():
    from proofpilot.domain.agenda_policy_review import compare
    assert compare([held("base", "project")], [held("candidate", "project")])["status"] == "needs_review"


@pytest.mark.parametrize("candidate", [
    [held("c", "other")],
    [held("c", "project", digest="changed")],
    [held("c", "project", case="changed")],
    [held("c", "project", digest="")],
    [held("c", "project"), held("d", "project")],
    [],
])
def test_compare_rejects_unpaired_or_duplicate_cases(candidate):
    from proofpilot.domain.agenda_policy_review import compare
    with pytest.raises(ValueError):
        compare([held("base", "project")], candidate)


def test_multiple_cases_same_project_report_independent_projects():
    from proofpilot.domain.agenda_policy_review import compare
    base = [held("b1", "same", case="one"), held("b2", "same", case="two", digest="digest-2")]
    candidate = [held("c1", "same", case="one"), held("c2", "same", case="two", digest="digest-2")]
    result = compare(base, candidate)
    assert result["paired_cases"] == 2
    assert result["candidate_holdout"]["projects"] == 1


def test_compare_rejects_duplicate_triples_with_distinct_sessions():
    from proofpilot.domain.agenda_policy_review import compare
    with pytest.raises(ValueError):
        compare([held("b1", "p"), held("b2", "p")], [held("c1", "p"), held("c2", "p")])


def test_compare_rejects_project_crossing_splits():
    from proofpilot.domain.agenda_policy_review import compare
    mixed = [session("dev", "p", "development", []), held("hold", "p")]
    with pytest.raises(ValueError):
        compare(mixed, [held("candidate", "p")])
