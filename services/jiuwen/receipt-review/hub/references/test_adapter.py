"""Run with python -B references/test_adapter.py. Standard library only."""
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from junit_record import from_junit
from review import workflow_input


class JUnitChecks(unittest.TestCase):
    def setUp(self):
        self.prior = json.loads((HERE / "prior.json").read_text(encoding="utf-8"))
        self.xml = (HERE / "example.xml").read_text(encoding="utf-8")
        self.test = '<testcase classname="test_shipping" name="test_minimum"/>'

    def parse(self, xml):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.xml"
            path.write_text(xml, encoding="utf-8")
            return from_junit(self.prior, path)

    def test_uses_the_named_case_not_suite_totals(self):
        result = self.parse(self.xml)
        self.assertEqual(result["observed"], "pass")
        self.assertEqual(workflow_input(result)["receipt_ids"], ["delivery-58-attempt-1"])

    def test_failure_and_incomplete_states(self):
        for body, expected in [("<failure/>", "fail"), ("<error/>", "unknown"),
                               ("<skipped/>", "unknown"), ("<failure/><error/>", "unknown"),
                               ("<flakyFailure/>", "unknown")]:
            with self.subTest(body=body):
                tag = self.test[:-2] + ">" + body + "</testcase>"
                self.assertEqual(self.parse(self.xml.replace(self.test, tag))["observed"], expected)

    def test_rejects_unbound_inputs(self):
        for xml, reason in [(self.xml.replace(self.test, ""), "test_not_found"),
                            (self.xml.replace(self.test, self.test * 2), "ambiguous_test"),
                            (self.xml.replace("attempt-1", "attempt-2"), "receipt_mismatch"),
                            (self.xml.replace("run_snapshot", "other"), "missing_or_ambiguous_run_snapshot"),
                            ("<testsuite>", "invalid_xml"),
                            ("<!DOCTYPE testsuite><testsuite/>", "unsupported_xml")]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.parse(xml)


if __name__ == "__main__":
    unittest.main()
