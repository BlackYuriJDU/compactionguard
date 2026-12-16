import contextlib
import io
import json
import os
import tempfile
import time
import unittest

from compactionguard.cli import main
from compactionguard.store import Store

DAY = 86400


def record(text, stored_at="missing"):
    rec = {"kind": "requirement", "text": text, "source": "fixture"}
    if stored_at != "missing":
        rec["stored_at"] = stored_at
    return json.dumps(rec) + "\n"


class TestStorePrune(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "store.jsonl")
        self.now = float(int(time.time()))
        self.old = record("old constraint", int(self.now - 100 * DAY))
        self.recent = record("recent constraint", int(self.now - 1 * DAY))
        self.undated = record("undated constraint")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, *lines):
        with open(self.path, "w", encoding="utf-8") as f:
            f.writelines(lines)

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = main(["--store-path", self.path, *argv])
        return code, out.getvalue(), err.getvalue()

    def test_old_pruned_recent_kept_byte_for_byte(self):
        self.write(self.old, self.recent)
        result = Store(self.path).prune(90, now=self.now)
        self.assertEqual(result, {"removed": 1, "kept": 1, "undated": 0})
        self.assertEqual(self.read(), self.recent)

    def test_missing_stored_at_kept_and_counted(self):
        self.write(self.old, self.undated, "not json at all\n")
        code, out, _ = self.run_cli("store", "prune", "--older-than", "90d")
        self.assertEqual(code, 0)
        self.assertIn("removed 1", out)
        self.assertIn("2 remain", out)
        self.assertIn("2 without a parseable stored_at", out)
        self.assertEqual(self.read(), self.undated + "not json at all\n")

    def test_dry_run_leaves_file_untouched(self):
        self.write(self.old, self.recent)
        before = self.read()
        code, out, _ = self.run_cli(
            "store", "prune", "--older-than", "90d", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would remove 1", out)
        self.assertEqual(self.read(), before)

    def test_invalid_older_than_exits_1(self):
        self.write(self.old)
        for bad in ("90", "soon", "2026-01-01"):
            code, _, err = self.run_cli(
                "store", "prune", "--older-than", bad)
            self.assertEqual(code, 1, bad)
            self.assertIn("invalid --older-than", err)
        code, _, err = self.run_cli(
            "store", "prune", "--older-than=-3d")
        self.assertEqual(code, 1)
        self.assertIn("invalid --older-than", err)
        self.assertEqual(self.read(), self.old)

    def test_boundary_record_exactly_at_cutoff_is_kept(self):
        boundary = record("boundary", int(self.now - 90 * DAY))
        self.write(boundary)
        result = Store(self.path).prune(90, now=self.now)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(self.read(), boundary)

    def test_missing_store_is_a_clean_no_op(self):
        code, out, _ = self.run_cli("store", "prune", "--older-than", "90d")
        self.assertEqual(code, 0)
        self.assertIn("removed 0", out)
        self.assertFalse(os.path.exists(self.path))

    def test_store_json_populated_and_empty(self):
        self.write(self.recent, self.undated)
        code, out, _ = self.run_cli("store", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["count"], 2)
        self.assertEqual(
            [(c["kind"], c["text"]) for c in payload["constraints"]],
            [("requirement", "recent constraint"),
             ("requirement", "undated constraint")])
        code, out, _ = self.run_cli("store")
        self.assertEqual(code, 0)
        with self.assertRaises(json.JSONDecodeError):
            json.loads(out)
        os.unlink(self.path)
        code, out, _ = self.run_cli("store", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"count": 0, "constraints": []})
        code, out, _ = self.run_cli("store")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "store is empty")

    def test_store_listing_still_works(self):
        self.write(self.recent)
        code, out, _ = self.run_cli("store")
        self.assertEqual(code, 0)
        self.assertIn("recent constraint", out)


if __name__ == "__main__":
    unittest.main()
