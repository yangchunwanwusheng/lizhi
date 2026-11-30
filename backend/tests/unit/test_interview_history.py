from types import SimpleNamespace

from proofpilot.api.routers.studio import _interview_turns


def test_legacy_turns_bind_only_to_one_preceding_candidate():
    first = SimpleNamespace(kind="studio_scan", id="s1", data={"counterfactual_probes": [{"probe_id": "p"}]})
    second = SimpleNamespace(kind="studio_scan", id="s2", data={"counterfactual_probes": [{"probe_id": "p"}]})
    legacy = SimpleNamespace(kind="counterfactual_turn", id="old", data={"probe_id": "p"})
    unbound = SimpleNamespace(kind="counterfactual_turn", id="api", data={"probe_id": "p", "scan_id": None})
    scoped = SimpleNamespace(kind="counterfactual_turn", id="bound", data={"probe_id": "p", "scan_id": "s2", "probe_index": 0})

    turns = _interview_turns([first, legacy, unbound, second, legacy, scoped])
    assert [(t.get("scan_id"), t.get("probe_index")) for t in turns] == [("s1", 0), (None, None), (None, None), ("s2", 0)]
    assert "scan_id" not in legacy.data


def test_same_probe_id_in_two_files_stays_separate():
    scan = SimpleNamespace(kind="studio_scan", id="s", data={"counterfactual_probes": [{"probe_id": "p"}, {"probe_id": "p"}]})
    old = SimpleNamespace(kind="counterfactual_turn", id="old", data={"probe_id": "p"})
    scoped = SimpleNamespace(kind="counterfactual_turn", id="new", data={"probe_id": "p", "probe_index": 1, "scan_id": "s"})
    turns = _interview_turns([scan, old, scoped])
    assert "scan_id" not in turns[0]
    assert turns[1]["probe_index"] == 1
