"""以真实检索入口检查单个输入能否与固定摘录中的返回值核对。"""

from types import SimpleNamespace

import pytest

from proofpilot.api.routers.studio import _build_evidence_graph, _read_scan, _split_claims
from proofpilot.domain.retrieval.bilingual_ast import audit_claim_evidence, retrieve_from_local_files


def assess(files, claim, top_k=3):
    units = retrieve_from_local_files(files, claim, top_k=top_k)
    return audit_claim_evidence(claim, units).to_dict()


@pytest.mark.parametrize(
    ("definition", "claim", "outcome"),
    [
        ("def f(x):\n    return 4 - x", "assert f(4) == 0", "matches"),
        ("def f(x):\n    return 4 - x", "assert f(4) == 8", "differs"),
        ("def f(x):\n    return x and lookup()", "assert f(False) == False", "matches"),
        ("def f(x):\n    return x and lookup()", "assert f(True) == True", "unknown"),
        ("def f(x):\n    return x['key']", "assert f({}) == 1", "unknown"),
        ("def f(x):\n    return 1 if x else (yield 2)", "assert f(True) == 1", "unknown"),
        ("def f(x=3):\n    return x", "assert f() == 3", "unknown"),
        ("def f(x):\n    return x", "assert f(x=3) == 3", "unknown"),
        ("@wrapped\ndef f(x): return x", "assert f(2) == 2", "unknown"),
        ("async def f(x): return x", "assert f(2) == 2", "unknown"),
        ("class C:\n    def f(self, x): return x", "assert f(2) == 2", "unknown"),
        ("def f(x,x): return x", "assert f(2,3) == 3", "unknown"),
        ("def f(x): return read_file(x)", "assert f('file') == 3", "unknown"),
    ],
)
def test_static_example(definition, claim, outcome):
    checked = assess({"src/calc.py": "# source\n" + definition}, claim)["example_check"]
    assert checked["status"] == outcome
    if outcome != "unknown":
        assert checked["path"] == "src/calc.py"
        assert checked["line"] == 3


def test_incomplete_or_ambiguous_excerpt():
    definition = "def pick(x):\n    return x"
    claim = "assert pick(2) == 2"
    repeated = {"src/a.py": definition, "src/b.py": definition}
    assert assess(repeated, claim, top_k=1)["example_check"]["status"] == "unknown"
    too_long = definition.replace("    return", "    # " + "s" * 4500 + "\n    return")
    assert assess({"src/a.py": too_long}, claim)["example_check"]["status"] == "unknown"
    assert assess({}, claim)["risk_type"] == "insufficient_evidence"


def test_plain_claim_does_not_inherit_example_result():
    result = assess({"src/calc.py": "def balance(x): return x"}, "balance returns the original value")
    assert result["risk_type"] == "source_candidate"
    assert result["example_check"] is None
    assert _split_claims("1. assert balance(3) == 3\n- assert balance(0) == 0") == [
        "assert balance(3) == 3",
        "assert balance(0) == 0",
    ]


def test_history_keeps_original_record_and_claim_status_after_probe_passes():
    span = {"path": "f.py", "symbol": "pick", "kind": "function", "line_start": 1, "line_end": 2, "url": "old"}
    original = {
        "audits": [
            {"risk_type": "verified_implementation", "claim": "pick returns 3", "evidence": [span]},
            {"risk_type": "ghost_claim", "claim": "latency fell 25%", "evidence": []},
        ]
    }
    scan = _read_scan([SimpleNamespace(id="old-scan", kind="studio_scan", data=original)])
    assert scan["evidence_origin"] == "legacy"
    assert [a["risk_type"] for a in scan["audits"]] == ["source_candidate", "insufficient_evidence"]
    assert original["audits"][0]["risk_type"] == "verified_implementation"
    graph = _build_evidence_graph(
        scan["audits"], [{**span, "probe_id": "p", "mutation_label": "改变条件"}], passed_probes={"p"}, legacy=True
    )
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes["p"]["status"] == "resolved"
    assert nodes["claim-1"]["status"] == "source_candidate"
    assert "line_start" not in nodes["sym-f.py:pick"]["meta"]
    assert "line_start" not in nodes["p"]["meta"]
    assert all(e["label"] != "L1-2" for e in graph["edges"])
