"""Adapt one host-authorized pytest JUnit result. No test code is executed."""
from xml.etree import ElementTree as ET


def _parse_report(path):
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("report_too_large")
    text = raw.decode("utf-8-sig")
    if "<!DOCTYPE" in text or "<!ENTITY" in text or "\0" in text:
        raise ValueError("unsupported_xml")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("invalid_xml") from exc
    if root.tag not in ("testsuites", "testsuite"):
        raise ValueError("unsupported_report")
    return root


def _property(suite, key):
    values = [p.get("value") for p in suite.findall("./properties/property") if p.get("name") == key]
    if len(values) != 1 or not values[0] or not values[0].strip():
        raise ValueError("missing_or_ambiguous_" + key)
    return values[0]


def _outcome(test):
    # A setup/teardown error can coexist with a test failure.
    tags = [c.tag for c in test if c.tag not in {"properties", "system-out", "system-err"}]
    if test.get("status") not in (None, "run") or test.get("result") not in (None, "completed"):
        return "unknown"
    if not tags:
        return "pass"
    if tags == ["failure"]:
        return "fail"
    return "unknown"


def from_junit(prior, path):
    fields = {"receipt_id", "prior_snapshot", "prior_verdict", "predicted", "classname", "name"}
    if type(prior) is not dict or set(prior) != fields:
        raise ValueError("unexpected_prior_fields")
    if not all(isinstance(prior[k], str) and prior[k].strip() for k in ("receipt_id", "classname", "name")):
        raise ValueError("invalid_selector")
    root = _parse_report(path)
    matches = [(s, t) for s in root.iter("testsuite") for t in s.findall("testcase")
               if t.get("classname") == prior["classname"] and t.get("name") == prior["name"]]
    if len(matches) != 1:
        raise ValueError("test_not_found" if not matches else "ambiguous_test")
    suite, case = matches[0]
    run_id = _property(suite, "receipt_id")
    if run_id != prior["receipt_id"]:
        raise ValueError("receipt_mismatch")
    return {
        "receipt_id": run_id, "authorized_receipt_ids": [prior["receipt_id"]], "cited_ids": [run_id],
        "predicted": prior["predicted"], "observed": _outcome(case),
        "prior_verdict": prior["prior_verdict"], "prior_snapshot": prior["prior_snapshot"],
        "run_snapshot": _property(suite, "run_snapshot"),
    }
