from proofpilot.domain.studio_interview import next_probe


def test_same_time_and_source_choose_different_next_steps_from_observed_answers():
    scan = {"scan_id": "s", "counterfactual_probes": [{}, {}]}
    completed = {"scan_id": "s", "probe_index": 0, "gaps": [], "answer_seconds": 300}
    fast = next_probe(60, 45 * 60, [completed], scan)
    slow = next_probe(60, 45 * 60, [{**completed, "answer_seconds": 1200}], scan)
    gap = next_probe(60, 45 * 60, [{**completed, "gaps": ["仍需验证提交顺序"]}], scan)
    assert (fast["kind"], fast["probe_index"]) == ("advance", 1)
    assert (slow["kind"], slow["probe_index"]) == ("focus", 0)
    assert (gap["kind"], gap["probe_index"]) == ("probe", 0)
