"""Offline tests for the installed wheel. Run with python -m unittest test_component."""

import unittest
from itertools import product

from jiuwen_receipt_review import ReceiptReview, compare


class DecisionTable(unittest.TestCase):
    def test_all_binary_combinations_and_inconclusive_observations(self):
        for predicted, observed, prior in product(
            ("pass", "fail", "unknown"), ("pass", "fail", "unknown"),
            ("supported", "contradicted", "insufficient"),
        ):
            run = {"predicted": predicted, "observed": observed}
            with self.subTest(run=run, prior=prior):
                self.assertEqual(compare(run, prior, "v1", "v2")[0], "unresolved")
                actual = compare(run, prior, "v1", "v1")[0]
                if "unknown" in run.values() or prior == "insufficient":
                    self.assertEqual(actual, "unresolved")
                else:
                    truth = "supported" if observed == predicted else "contradicted"
                    self.assertEqual(actual, "confirm" if prior == truth else "retract")

    def test_missing_version_is_never_a_match(self):
        for version in ("", "  ", None):
            self.assertEqual(compare({"predicted": "pass", "observed": "pass"}, "supported", version, version)[0],
                             "unresolved")


class ReceiptBoundary(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.node = ReceiptReview()
        self.inputs = {
            "checked": {"ok": True, "payload": {"evidence_ids": ["r"], "previous_change": "confirm"}},
            "receipt_ids": ["r"], "prior_verdict": "contradicted", "prior_snapshot": "s", "run_snapshot": "s",
            "comparison": {"receipt_id": "r", "predicted": "pass", "observed": "pass"},
        }

    async def test_rejects_wrong_missing_multiple_and_uncited_receipts(self):
        for ids in ([], ["x"], ["r", "x"]):
            reply = await self.node.invoke({**self.inputs, "receipt_ids": ids}, None, None)
            self.assertFalse(reply["verdict"]["ok"])
        for cited in (["other"], "other", None):
            checked = {"ok": True, "payload": {"evidence_ids": cited}}
            reply = await self.node.invoke({**self.inputs, "checked": checked}, None, None)
            self.assertFalse(reply["verdict"]["ok"])

    async def test_preserves_upstream_failure(self):
        failure = {"ok": False, "reason": "authorization_failed"}
        self.assertEqual((await self.node.invoke({"checked": failure}, None, None))["verdict"], failure)

    async def test_result_retains_the_initial_opinion(self):
        result = (await self.node.invoke(self.inputs, None, None))["verdict"]["payload"]
        self.assertEqual(result["previous_change"], "retract")
        self.assertEqual(result["workflow_previous_change"], "confirm")
        self.assertEqual(self.inputs["checked"]["payload"]["previous_change"], "confirm")
