import contextlib
import io
import json
import os
import tempfile
import unittest

from compactionguard.cli import main as cli_main


def claude_jsonl(records):
    return "\n".join(json.dumps(r) for r in records)


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


BOUNDARY = {"type": "system", "subtype": "compact_boundary",
            "compactMetadata": {"trigger": "auto", "preTokens": 1000, "postTokens": 100}}

# Retention 0.5: one constraint survives the summary, one is dropped.
HALF_LOST = [
    user("Never deploy on Fridays. Always run the migration dry-run first."),
    BOUNDARY,
    user("Summary: always run the migration dry-run first before applying."),
]


class TestAuditJson(unittest.TestCase):
    def run_cli(self, records, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.jsonl")
            with open(path, "w") as f:
                f.write(claude_jsonl(records))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cli_main(["--store-path", os.path.join(tmp, "store.jsonl"),
                               "audit", path, *extra])
            return rc, out.getvalue(), err.getvalue()

    def test_json_shape_and_totals(self):
        rc, out, _ = self.run_cli(HALF_LOST, "--json")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["compactions"], 1)
        self.assertEqual(payload["totals"],
                         {"total": 2, "retained": 1, "mutated": 0, "dropped": 1})
        self.assertEqual(payload["retention"], 0.5)
        self.assertIsNone(payload["min_retention"])
        self.assertIsNone(payload["passed"])
        dropped = payload["dropped_constraints"]
        self.assertEqual(len(dropped), 1)
        self.assertIn("Fridays", dropped[0]["text"])
        self.assertEqual(dropped[0]["kind"], "prohibition")
        self.assertEqual(dropped[0]["status"], "dropped")

    def test_json_per_compaction_distinguishes_boundaries(self):
        rc, out, _ = self.run_cli([
            user("Never deploy on Fridays."), BOUNDARY,
            user("Summary: never deploy on Fridays."),
            user("More work happened here today."), BOUNDARY,
            user("Summary: work continued."),
        ], "--json")
        self.assertEqual(rc, 0)
        per = json.loads(out)["per_compaction"]
        self.assertEqual([c["index"] for c in per], [1, 2])
        self.assertEqual(per[0]["retention"], 1.0)
        self.assertEqual(per[0]["dropped_constraints"], [])
        self.assertEqual(per[1]["retention"], 0.0)
        self.assertEqual(len(per[1]["dropped_constraints"]), 1)

    def test_json_exit_codes_both_ways(self):
        rc, out, _ = self.run_cli(HALF_LOST, "--json", "--min-retention", "0.5")
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["passed"])
        rc, out, _ = self.run_cli(HALF_LOST, "--json", "--min-retention", "0.8")
        self.assertEqual(rc, 2)
        self.assertFalse(json.loads(out)["passed"])

    def test_input_error_exit_1_no_json_on_stdout(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main(["audit", "/nonexistent/session.jsonl", "--json"])
        self.assertEqual(rc, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("error:", err.getvalue())

    def test_min_retention_out_of_range_exit_1(self):
        rc, out, err = self.run_cli(HALF_LOST, "--json", "--min-retention", "1.5")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("--min-retention", err)

    def test_human_output_unchanged_by_default(self):
        rc, out, _ = self.run_cli(HALF_LOST)
        self.assertEqual(rc, 0)
        self.assertIn("compactions audited: 1", out)
        self.assertIn("retention: 50%", out)
        self.assertIn("DROPPED:", out)


if __name__ == "__main__":
    unittest.main()
