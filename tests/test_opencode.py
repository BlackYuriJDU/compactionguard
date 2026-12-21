"""OpenCode SQLite store fixtures (synthetic, shapes observed 1.x/2.x)."""

import json
import os
import sqlite3
import tempfile
import unittest

from compactionguard.audit import audit_transcript
from compactionguard.transcript import load_transcript, parse_opencode_db


def make_v1(path):
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE session (id TEXT, directory TEXT, time_created INT,"
        " time_updated INT);"
        "CREATE TABLE message (id TEXT, session_id TEXT, time_created INT,"
        " data TEXT);"
        "CREATE TABLE part (id TEXT, message_id TEXT, session_id TEXT,"
        " data TEXT);")
    msgs = [
        ("m1", "ses_a", 1, {"role": "user"}),
        ("m2", "ses_a", 2, {"role": "assistant"}),
        ("m3", "ses_a", 3, {"role": "user"}),          # compaction marker
        ("m4", "ses_a", 4, {"role": "assistant", "summary": True}),
        ("m5", "ses_a", 5, {"role": "user"}),
        ("m9", "ses_old", 0, {"role": "user"}),
    ]
    parts = [
        ("p1", "m1", "ses_a", {"type": "text",
         "text": "Never deploy on Fridays. Always use staging."}),
        ("p1b", "m1", "ses_a", {"type": "text", "synthetic": True,
         "text": "Never trust synthetic host text."}),
        ("p2", "m2", "ses_a", {"type": "text", "text": "Understood."}),
        ("p3", "m3", "ses_a", {"type": "compaction", "auto": True}),
        ("p4", "m4", "ses_a", {"type": "text",
         "text": "Summary: deploy carefully, staging mentioned."}),
        ("p5", "m5", "ses_a", {"type": "text", "text": "Continue."}),
        ("p9", "m9", "ses_old", {"type": "text", "text": "Old session."}),
    ]
    conn.executemany("INSERT INTO message VALUES (?,?,?,?)",
                     [(i, s, t, json.dumps(d)) for i, s, t, d in msgs])
    conn.executemany("INSERT INTO part VALUES (?,?,?,?)",
                     [(i, m, s, json.dumps(d)) for i, m, s, d in parts])
    conn.commit()
    conn.close()


def make_v2(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT,"
        " seq INT, time_created INT, time_updated INT, data TEXT)")
    rows = [
        ("a", "ses_b", "user", 1, 1, 1,
         {"text": "Never deploy on Fridays."}),
        ("b", "ses_b", "assistant", 2, 2, 2,
         {"content": [{"type": "reasoning", "text": "thinking"},
                      {"type": "text", "text": "Noted."}]}),
        ("c", "ses_b", "compaction", 3, 3, 3,
         {"summary": "Summary with no rules kept."}),
        ("d", "ses_b", "synthetic", 4, 4, 4, {"text": "host noise"}),
        ("e", "ses_b", "user", 5, 5, 5, {"text": "Go on."}),
    ]
    conn.executemany("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                     [(i, s, t, q, c, u, json.dumps(d))
                      for i, s, t, q, c, u, d in rows])
    conn.commit()
    conn.close()


class OpenCodeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_v1_latest_session_and_audit(self):
        path = os.path.join(self.dir, "opencode.db")
        make_v1(path)
        transcript = load_transcript(path)  # most recent session wins
        self.assertEqual(transcript.source_format, "opencode")
        self.assertEqual(len(transcript.compactions), 1)
        texts = [m["content"] for m in transcript.all_messages]
        self.assertNotIn("Old session.", texts)
        self.assertFalse(any("synthetic" in t for t in texts))
        report = audit_transcript(transcript)
        self.assertEqual(report.total, 2)
        self.assertEqual(sum(report.count(x) for x in
                             ('retained', 'mutated', 'dropped')), 2)

    def test_v1_explicit_session(self):
        path = os.path.join(self.dir, "opencode.db")
        make_v1(path)
        transcript = parse_opencode_db(path, session_id="ses_old")
        self.assertEqual([m["content"] for m in transcript.all_messages],
                         ["Old session."])
        self.assertEqual(transcript.compactions, [])

    def test_v2_layout(self):
        path = os.path.join(self.dir, "opencode.db")
        make_v2(path)
        transcript = load_transcript(path)
        self.assertEqual(len(transcript.compactions), 1)
        self.assertEqual(transcript.compactions[0].summary,
                         "Summary with no rules kept.")
        report = audit_transcript(transcript)
        self.assertEqual((report.total, report.count('dropped')), (1, 1))

    def test_unknown_sqlite_raises_not_guesses(self):
        path = os.path.join(self.dir, "other.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE t (x TEXT)")
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            load_transcript(path)


if __name__ == "__main__":
    unittest.main()


class PreserveSessionTests(unittest.TestCase):
    """preserve --session is rejected for non-OpenCode inputs (#33)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = os.path.join(self.tmp.name, "store.jsonl")

    def run_cli(self, *argv):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        from compactionguard.cli import main as cli_main
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli_main(["--store-path", self.store, "preserve", *argv])
        return rc, out.getvalue(), err.getvalue()

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_session_rejected_for_non_opencode_inputs(self):
        jsonl = self.write("t.jsonl", json.dumps(
            {"type": "user", "message": {
                "role": "user", "content": "Never deploy on Fridays."}}) + "\n")
        text = self.write("t.txt", "user: Never deploy on Fridays.\n")
        for path in (jsonl, text):
            with self.subTest(path=os.path.basename(path)):
                rc, out, err = self.run_cli(path, "--session", "ses_abc")
                self.assertEqual(rc, 1)
                self.assertEqual(out, "")
                self.assertIn("--session", err)
                self.assertIn(path, err)
                self.assertNotIn("Traceback", err)
                self.assertFalse(os.path.exists(self.store))

    def test_controls_unchanged(self):
        # Without --session a JSONL transcript is preserved as before.
        jsonl = self.write("t.jsonl", json.dumps(
            {"type": "user", "message": {
                "role": "user", "content": "Never deploy on Fridays."}}) + "\n")
        rc, out, err = self.run_cli(jsonl)
        self.assertEqual(rc, 0, err)
        self.assertIn("Never deploy on Fridays", out)
        # With --session an OpenCode .db still preserves that session.
        db = os.path.join(self.tmp.name, "opencode.db")
        make_v1(db)
        rc, out, err = self.run_cli(db, "--session", "ses_a")
        self.assertEqual(rc, 0, err)
        self.assertIn("Never deploy on Fridays", out)
