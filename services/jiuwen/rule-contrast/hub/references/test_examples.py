"""Independent expectations for the bundled examples. No input code is executed."""
import calendar
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from select_input import select


def example(name):
    return json.loads((HERE / (name + ".json")).read_text(encoding="utf-8"))


class RuleChecks(unittest.TestCase):
    def test_proposed_inputs_separate_both_predictions(self):
        pairs = [
            ("example", calendar.isleap, lambda x: x % 4 == 0),
            ("shipping", lambda x: x >= 100, lambda x: x > 100),
            ("status", lambda x: x in {429, 502, 503, 504}, lambda x: x == 429 or 500 <= x < 600),
            ("names", lambda x: x.lower() == "admin", lambda x: x == "admin"),
        ]
        for key, implementation, hypothesis in pairs:
            with self.subTest(key=key):
                case = example(key)
                proposal = select(case, show_outputs=True, explain=True)
                x = proposal["input"]
                self.assertNotIn(x, [s["input"] for s in case["samples"]])
                if "candidates" in case:
                    self.assertIn(x, case["candidates"])
                self.assertNotEqual(implementation(x), hypothesis(x))
                self.assertEqual(proposal["outputs"], {"function": implementation(x), "rule": hypothesis(x)})
                self.assertNotIn("outputs", select(case))
                stats = proposal["selection"]
                self.assertLessEqual(stats["max_remaining"], stats["nearest_remaining"])

    def test_respects_allowlist(self):
        case = example("shipping")
        case["candidates"] = [0, 50, 101, 200]
        self.assertEqual(select(case), {"status": "unresolved", "reason": "no_witness"})
        case["candidates"] = [100, "200"]
        with self.assertRaises(ValueError):
            select(case)

    def test_incompatible_samples(self):
        case = example("shipping")
        case["samples"] = [{"input": 100, "expected": True}]
        self.assertEqual(select(case)["reason"], "rule_mismatch")
        case["samples"] = [{"input": 101, "expected": 1}]
        self.assertEqual(select(case)["reason"], "sample_mismatch")

    def test_boolean_and_number_are_distinct(self):
        case = example("shipping")
        case["expression"] = "1 if x == 100 else x >= 100"
        self.assertEqual(select(case)["input"], 100)

    def test_abstains_on_unknown_syntax(self):
        case = example("shipping")
        case["expression"] = "other_function(x)"
        self.assertEqual(select(case)["reason"], "unsupported_rule")
        case["source"] = "def free_shipping(x): return helper(x)"
        self.assertEqual(select(case)["reason"], "unsupported_source")

    def test_negative_threshold(self):
        case = dict(source="def cold(t): return t <= -18", function="cold", expression="x < -18",
                    samples=[{"input": 10, "expected": False}])
        self.assertEqual(select(case)["input"], -18)


if __name__ == "__main__":
    unittest.main()
