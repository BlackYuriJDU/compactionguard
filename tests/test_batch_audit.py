import contextlib
import csv
import datetime
import io
import json
import os
import sqlite3
import tempfile
import time
import unittest

from compactionguard.cli import main as cli_main


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


BOUNDARY = {"type": "system", "subtype": "compact_boundary",
            "compactMetadata": {"trigger": "auto", "preTokens": 1000,
                                "postTokens": 100}}

CLEAN = [
    user("Never deploy on Fridays. Always run the migration dry-run first."),
    BOUNDARY,
    user("Summary: never deploy on Fridays; always run the migration "
         "dry-run first."),
]
# Retention 0.5: one constraint survives, one is dropped.
HALF_LOST = [
    user("Never deploy on Fridays. Always run the migration dry-run first."),
    BOUNDARY,
    user("Summary: always run the migration dry-run first before applying."),
]


class TestBatchAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = os.path.join(self.tmp.name, "archive")
        os.makedirs(os.path.join(self.dir, "nested"))
        self.clean = self._write(os.path.join(self.dir, "clean.jsonl"), CLEAN)
        self.lossy = self._write(
            os.path.join(self.dir, "nested", "lossy.jsonl"), HALF_LOST)
        # Non-transcript files in the archive are ignored, not errors.
        with open(os.path.join(self.dir, "notes.md"), "w") as f:
            f.write("not a transcript")

    def _write(self, path, records):
        with open(path, "w") as f:
            f.write("\n".join(json.dumps(r) for r in records))
        return path

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main(["--store-path",
                           os.path.join(self.tmp.name, "store.jsonl"),
                           "audit", *argv])
        return rc, out.getvalue(), err.getvalue()

    def test_directory_aggregate_json(self):
        rc, out, _ = self.run_cli(self.dir, "--json")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual([os.path.basename(f["path"]) for f in payload["files"]],
                         ["clean.jsonl", "lossy.jsonl"])
        self.assertEqual(payload["totals"],
                         {"files": 2, "audited": 2, "excluded": 0,
                          "since_excluded": 0, "errors": 0,
                          "compactions": 2, "total": 4, "retained": 3,
                          "mutated": 0, "dropped": 1})
        self.assertEqual(payload["retention"], 0.75)
        self.assertIsNone(payload["passed"])
        self.assertEqual(payload["excluded"], [])
        by_name = {os.path.basename(f["path"]): f for f in payload["files"]}
        self.assertEqual(by_name["clean.jsonl"]["retention"], 1.0)
        self.assertEqual(by_name["lossy.jsonl"]["retention"], 0.5)

    def test_gate_fails_if_any_file_below_threshold(self):
        # Aggregate is 0.75, but the lossy file alone is 0.5: gate is per file.
        rc, out, err = self.run_cli(self.dir, "--json",
                                    "--min-retention", "0.6")
        self.assertEqual(rc, 2)
        self.assertFalse(json.loads(out)["passed"])
        self.assertIn("lossy.jsonl", err)
        rc, out, _ = self.run_cli(self.dir, "--json", "--min-retention", "0.5")
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["passed"])

    def test_unreadable_path_exit_1_rest_still_reported(self):
        missing = os.path.join(self.tmp.name, "gone.jsonl")
        rc, out, err = self.run_cli(self.clean, missing, self.lossy, "--json")
        self.assertEqual(rc, 1)
        self.assertIn(missing, err)
        payload = json.loads(out)
        self.assertEqual(payload["totals"]["audited"], 2)
        self.assertEqual(payload["totals"]["errors"], 1)
        errors = [f for f in payload["files"] if "error" in f]
        self.assertEqual([f["path"] for f in errors], [missing])

    def test_input_error_dominates_retention_gate(self):
        rc, out, _ = self.run_cli(self.lossy, "/nonexistent/x.jsonl",
                                  "--json", "--min-retention", "0.9")
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out)["passed"])

    def test_empty_directory_is_an_error_not_a_pass(self):
        empty = os.path.join(self.tmp.name, "empty")
        os.makedirs(empty)
        rc, out, err = self.run_cli(empty, "--json")
        self.assertEqual(rc, 1)
        self.assertIn(empty, err)
        self.assertEqual(json.loads(out)["totals"]["audited"], 0)

    def test_excluded_lossy_file_passes_gate_and_is_listed(self):
        rc, out, _ = self.run_cli(self.dir, "--json", "--min-retention", "0.9",
                                  "--exclude", "*/nested/*")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["excluded"], [self.lossy])
        self.assertEqual(payload["totals"]["excluded"], 1)
        self.assertEqual(payload["totals"]["audited"], 1)
        self.assertEqual(payload["totals"]["files"], 2)
        self.assertEqual([f["path"] for f in payload["files"]], [self.clean])

    def test_exclude_is_repeatable(self):
        rc, out, _ = self.run_cli(self.dir, "--json",
                                  "--exclude", "*/nested/*",
                                  "--exclude", "*/clean.jsonl")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(sorted(payload["excluded"]),
                         sorted([self.clean, self.lossy]))
        self.assertEqual(payload["totals"]["audited"], 0)
        self.assertEqual(payload["totals"]["excluded"], 2)

    def test_explicitly_named_path_is_never_excluded(self):
        # Same glob, but the lossy file is named explicitly alongside the dir:
        # the discovered copy is excluded, the explicit one is audited and gates.
        rc, out, err = self.run_cli(self.dir, self.lossy, "--json",
                                    "--min-retention", "0.9",
                                    "--exclude", "*/nested/*")
        self.assertEqual(rc, 2)
        payload = json.loads(out)
        self.assertEqual(payload["excluded"], [self.lossy])
        self.assertIn(self.lossy, [f["path"] for f in payload["files"]])
        self.assertIn("lossy.jsonl", err)
        # Single explicit file with a matching glob: audited normally.
        rc, out, _ = self.run_cli(self.lossy, "--json",
                                  "--exclude", "*/nested/*")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["retention"], 0.5)

    def test_excluded_listed_in_human_output(self):
        rc, out, _ = self.run_cli(self.dir, "--exclude", "*/nested/*")
        self.assertEqual(rc, 0)
        self.assertIn("excluded by --exclude", out)
        self.assertIn("files audited: 1/2", out)
        self.assertIn("excluded: 1", out)

    def test_csv_rows_match_json_totals(self):
        rc, out, _ = self.run_cli(self.dir, "--csv")
        self.assertEqual(rc, 0)
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual([os.path.basename(r["path"]) for r in rows],
                         ["clean.jsonl", "lossy.jsonl"])
        rc, out, _ = self.run_cli(self.dir, "--json")
        payload = json.loads(out)
        for row, entry in zip(rows, payload["files"]):
            self.assertEqual(row["path"], entry["path"])
            self.assertEqual(row["format"], entry["format"])
            self.assertEqual(int(row["compactions"]), entry["compactions"])
            for key in ("total", "retained", "mutated", "dropped"):
                self.assertEqual(int(row[key]), entry["totals"][key])
            self.assertEqual(float(row["retention"]), entry["retention"])
            self.assertEqual(row["status"], "ok")

    def test_csv_excluded_and_error_are_status_rows(self):
        missing = os.path.join(self.tmp.name, "gone.jsonl")
        rc, out, _ = self.run_cli(self.dir, missing, "--csv",
                                  "--exclude", "*/nested/*")
        self.assertEqual(rc, 1)  # error dominates, rows still printed
        rows = {r["path"]: r for r in csv.DictReader(io.StringIO(out))}
        self.assertEqual(rows[self.lossy]["status"], "excluded")
        self.assertEqual(rows[self.lossy]["retention"], "")
        self.assertTrue(rows[missing]["status"].startswith("error:"))
        self.assertEqual(rows[missing]["total"], "")
        self.assertEqual(rows[self.clean]["status"], "ok")

    def test_csv_with_json_errors_and_gate_unchanged(self):
        rc, out, err = self.run_cli(self.dir, "--csv", "--json")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("mutually exclusive", err)
        rc, out, err = self.run_cli(self.dir, "--csv",
                                    "--min-retention", "0.6")
        self.assertEqual(rc, 2)
        self.assertIn("lossy.jsonl", err)
        self.assertIn("path,format,compactions", out)

    def _age(self, path, days):
        old = time.time() - days * 86400
        os.utime(path, (old, old))

    def test_since_filters_old_file_and_lists_it(self):
        self._age(self.lossy, 30)
        rc, out, _ = self.run_cli(self.dir, "--json", "--since", "7d",
                                  "--min-retention", "0.9")
        self.assertEqual(rc, 0)  # old lossy file no longer gates
        payload = json.loads(out)
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["since"], "7d")
        self.assertEqual(payload["since_excluded"], [self.lossy])
        self.assertEqual(payload["totals"]["since_excluded"], 1)
        self.assertEqual(payload["totals"]["audited"], 1)
        self.assertEqual(payload["totals"]["files"], 2)
        self.assertEqual([f["path"] for f in payload["files"]], [self.clean])
        # Human output names it too.
        rc, out, _ = self.run_cli(self.dir, "--since", "7d")
        self.assertEqual(rc, 0)
        self.assertIn("excluded by --since 7d", out)
        self.assertIn("since_excluded: 1", out)

    def test_since_accepts_iso_date(self):
        self._age(self.lossy, 30)
        cutoff = (datetime.date.today()
                  - datetime.timedelta(days=7)).isoformat()
        rc, out, _ = self.run_cli(self.dir, "--json", "--since", cutoff)
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["since_excluded"], [self.lossy])
        self.assertEqual(payload["totals"]["audited"], 1)

    def test_since_never_filters_explicit_path(self):
        self._age(self.lossy, 30)
        # Discovered copy is filtered; the explicit one is audited + gates.
        rc, out, err = self.run_cli(self.dir, self.lossy, "--json",
                                    "--since", "7d",
                                    "--min-retention", "0.9")
        self.assertEqual(rc, 2)
        payload = json.loads(out)
        self.assertEqual(payload["since_excluded"], [self.lossy])
        self.assertIn(self.lossy, [f["path"] for f in payload["files"]])
        self.assertIn("lossy.jsonl", err)
        # Single explicit old file: audited normally.
        rc, out, _ = self.run_cli(self.lossy, "--json", "--since", "7d")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["retention"], 0.5)

    def test_since_invalid_value_exit_1(self):
        for bad in ("last week", "-3d", "2026-13-01", "7"):
            rc, out, err = self.run_cli(self.dir, "--json",
                                        f"--since={bad}")
            self.assertEqual(rc, 1, bad)
            self.assertEqual(out, "")
            self.assertIn("--since", err)

    def test_since_csv_status_row(self):
        self._age(self.lossy, 30)
        rc, out, _ = self.run_cli(self.dir, "--csv", "--since", "7d")
        self.assertEqual(rc, 0)
        rows = {r["path"]: r for r in csv.DictReader(io.StringIO(out))}
        self.assertEqual(rows[self.lossy]["status"], "since_excluded")
        self.assertEqual(rows[self.lossy]["retention"], "")
        self.assertEqual(rows[self.clean]["status"], "ok")

    def test_session_rejected_for_single_non_db(self):
        rc, out, err = self.run_cli(self.clean, "--session", "ses_a")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("--session", err)
        self.assertIn("clean.jsonl", err)

    def test_session_rejected_when_no_db_in_batch(self):
        rc, out, err = self.run_cli(
            self.clean, self.lossy, "--session", "ses_a", "--json")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("--session", err)

    def test_session_rejected_for_mixed_db_and_jsonl(self):
        db = os.path.join(self.tmp.name, "opencode.db")
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE t (x TEXT)")
        conn.commit()
        conn.close()
        rc, out, err = self.run_cli(
            db, self.clean, "--session", "ses_a")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("--session", err)
        self.assertIn("clean.jsonl", err)

    def test_session_with_db_still_audits(self):
        db = os.path.join(self.tmp.name, "opencode.db")
        conn = sqlite3.connect(db)
        conn.executescript(
            "CREATE TABLE session (id TEXT, directory TEXT,"
            " time_created INT, time_updated INT);"
            "CREATE TABLE message (id TEXT, session_id TEXT,"
            " time_created INT, data TEXT);"
            "CREATE TABLE part (id TEXT, message_id TEXT,"
            " session_id TEXT, data TEXT);")
        conn.execute("INSERT INTO message VALUES ('m1', 'ses_a', 1, ?)",
                     (json.dumps({"role": "user"}),))
        conn.execute("INSERT INTO part VALUES ('p1', 'm1', 'ses_a', ?)",
                     (json.dumps({"type": "text",
                                   "text": "Never deploy on Fridays."}),))
        conn.commit()
        conn.close()
        rc, out, err = self.run_cli(db, "--session", "ses_a")
        self.assertEqual(rc, 0, err)
        self.assertIn("format: opencode", out)

    def test_multiple_paths_human_output(self):
        rc, out, _ = self.run_cli(self.clean, self.lossy)
        self.assertEqual(rc, 0)
        self.assertIn("files audited: 2/2", out)
        self.assertIn("aggregate retention: 75%", out)


if __name__ == "__main__":
    unittest.main()
