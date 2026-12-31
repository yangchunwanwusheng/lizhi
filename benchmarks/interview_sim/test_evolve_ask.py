import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import evolve
from evolve import bound_plan, confirm_pending, run_status
from evolve_ask_report import summarize


class AskEvaluationTests(unittest.TestCase):
    def test_only_actual_questions_are_answered_and_unknown_is_left_open(self):
        calls = []
        def api(method, path, body):
            calls.append((method, path, body))
            return {"state": "on" if body["action"] == "keep" else "off"}
        items = [
            {"id": "1", "state": "trying", "knob": "level", "value": 3, "tryout": {"question": {"rank": 0}}},
            {"id": "2", "state": "trying", "knob": "form", "value": "plain", "tryout": {"question": {"rank": 1}}},
            {"id": "3", "state": "trying", "knob": "other", "value": 1, "tryout": {"question": {"rank": 2}}},
            {"id": "4", "state": "trying", "knob": "level", "value": 3, "tryout": {"question": None}},
        ]
        decisions = confirm_pending(api, items, {"level": 3, "form": "short"}, where="review") + confirm_pending(api, items[1:], {"level": 3, "form": "short"}, where="before_start") + confirm_pending(api, items[2:], {}, where="other")
        self.assertEqual([x["action"] for x in decisions], ["keep", "drop", None])
        self.assertEqual([x[2]["action"] for x in calls], ["keep", "drop"])

    def test_bound_plan_reads_the_session_and_rejects_missing(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "a.db"
            with sqlite3.connect(db) as con:
                con.execute("CREATE TABLE proofpilot_records (kind TEXT, data TEXT)")
                con.execute("INSERT INTO proofpilot_records VALUES (?, ?)", ("interview_plan", json.dumps({"session_id": "s", "approaches": [{"id": "a"}]})))
            con.close()
            self.assertEqual(bound_plan(db, "s")["approaches"], [{"id": "a"}])
            with self.assertRaises(ValueError):
                bound_plan(db, "missing")

    def write_pair(self, folder, *, first_id="first", bad_session=False):
        for arm in ("none", "ask"):
            (folder / arm).mkdir(parents=True, exist_ok=True)
            first = {"person": "P", "first_session_id": first_id, "learning": {"progress": {"state": "done"}}, "frozen": {"approaches": []}}
            second = {"person": "P", "first_session_id": first_id, "ended_at": 1,
                      "finished_reason": "too_many_errors" if bad_session else "candidate_done", "errors": [], "turns": []}
            for name, row in (("s1", first), ("s2", second)):
                (folder / arm / f"P-{name}.json").write_text(json.dumps(row), encoding="utf-8")
        (folder / "shared").mkdir(exist_ok=True)
        (folder / "shared" / "P-s1.json").write_text(json.dumps({"person": "P", "first_session_id": first_id}), encoding="utf-8")

    def test_existing_pair_cannot_be_overwritten_by_default_arms(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            self.assertEqual(run_status(folder, "P", ["none", "ask"]), "new")
            self.write_pair(folder)
            self.assertEqual(run_status(folder, "P", ["none", "ask"]), "complete")
            self.assertEqual(run_status(folder, "P", ["none", "gated", "ungated"]), "partial")
            self.assertEqual(run_status(folder, "P", ["gated"]), "partial")

    def test_cli_refuses_default_group_after_ask_pair(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "batch"
            self.write_pair(folder)
            original = (folder / "none" / "P-s2.json").read_bytes()
            with patch.object(evolve, "OUT", root), patch.object(sys, "argv", ["evolve.py", "batch", "--people", "P"]), \
                 patch.object(evolve, "one_person") as run:
                with self.assertRaises(SystemExit):
                    evolve.main()
                run.assert_not_called()
            self.assertEqual((folder / "none" / "P-s2.json").read_bytes(), original)

    def test_partial_write_and_work_directory_are_not_reused(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            (folder / "work" / "P").mkdir(parents=True)
            self.assertEqual(run_status(folder, "P", ["none", "ask"]), "partial")
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            (folder / "shared").mkdir()
            (folder / "shared" / "P-s1.json").write_text("{}", encoding="utf-8")
            self.assertEqual(run_status(folder, "P", ["none", "ask"]), "partial")

    def test_report_rejects_missing_and_mismatched_first_identity(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            self.write_pair(folder)
            path = folder / "none" / "P-s2.json"
            row = json.loads(path.read_text(encoding="utf-8"))
            for value in (None, "other"):
                row["first_session_id"] = value
                path.write_text(json.dumps(row), encoding="utf-8")
                totals, result = summarize(folder, None, {"P": {"prefs": {}}})
                self.assertEqual(totals["invalid_pairing"], 1)
                self.assertNotIn("answered", totals)
                self.assertEqual(result, [])
            path.unlink()
            totals, result = summarize(folder, None, {"P": {"prefs": {}}})
            self.assertEqual(totals["incomplete_people"], 1)
            self.assertEqual(result, [])

    def test_failed_session_is_not_in_denominators(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            self.write_pair(folder, bad_session=True)
            totals, rows = summarize(folder, None, {"P": {"prefs": {}}})
            self.assertEqual(totals["invalid_people"], 1)
            self.assertNotIn("answered", totals)
            self.assertEqual(rows, [])

    def test_valid_pair_reaches_comparison(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            self.write_pair(folder)
            with patch("evolve_ask_report.styles", return_value={}), patch("evolve_ask_report.chances", return_value={}), \
                 patch("evolve_ask_report.compare", return_value=None), patch("evolve_ask_report.harm", return_value={}):
                totals, rows = summarize(folder, None, {"P": {"prefs": {}}})
            self.assertEqual(totals["no_opportunities"], 1)
            self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
