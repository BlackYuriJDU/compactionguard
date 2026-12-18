import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from compactionguard.audit import audit_transcript, classify
from compactionguard.cli import main as cli_main
from compactionguard.extract import Constraint, extract_constraints, extract_from_text
from compactionguard.hooks import (
    claude_code_hook_config,
    precompact,
    preserve_instructions,
    session_start,
)
from compactionguard.store import Store, reinjection_block
from compactionguard.transcript import parse_transcript


def claude_jsonl(records):
    return "\n".join(json.dumps(r) for r in records)


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def assistant(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": text}}


BOUNDARY = {"type": "system", "subtype": "compact_boundary",
            "compactMetadata": {"trigger": "auto", "preTokens": 1000, "postTokens": 100}}


class TestExtract(unittest.TestCase):
    def test_prohibition_and_requirement(self):
        cs = extract_from_text("Never deploy on Fridays. Always run tests first.", turn=0)
        kinds = {c.kind for c in cs}
        self.assertIn("prohibition", kinds)
        self.assertIn("requirement", kinds)

    def test_plain_statement_not_extracted(self):
        self.assertEqual(extract_from_text("The build finished in two minutes.", 0), [])

    def test_only_user_turns_count(self):
        msgs = [{"role": "assistant", "content": "Never deploy on Fridays, noted."},
                {"role": "user", "content": "Never deploy on Fridays."}]
        cs = extract_constraints(msgs)
        self.assertEqual(len(cs), 1)
        self.assertEqual(cs[0].turn, 1)

    def test_dedupe_by_hash(self):
        msgs = [{"role": "user", "content": "Never deploy on Fridays."}] * 2
        self.assertEqual(len(extract_constraints(msgs)), 1)

    def test_path_constraint(self):
        cs = extract_from_text("Config lives in ~/secrets/billing.env always.", 0)
        self.assertTrue(cs)


class TestTranscript(unittest.TestCase):
    def test_claude_code_compact_boundary(self):
        t = parse_transcript(claude_jsonl([
            user("Never deploy on Fridays."), assistant("ok"), BOUNDARY,
            user("Summary: general progress."), user("Continue please."),
        ]))
        self.assertEqual(t.source_format, "claude-code")
        self.assertEqual(len(t.compactions), 1)
        self.assertEqual(t.compactions[0].summary, "Summary: general progress.")
        self.assertEqual(t.compactions[0].pre_tokens, 1000)

    def test_generic_jsonl(self):
        text = "\n".join(json.dumps(r) for r in [
            {"role": "user", "content": "Always use staging for load tests."},
            {"type": "compaction", "summary": "Load tests discussed."},
        ])
        t = parse_transcript(text)
        self.assertEqual(t.source_format, "generic-jsonl")
        self.assertEqual(len(t.compactions), 1)

    def test_plain_text(self):
        t = parse_transcript("user: Never deploy on Fridays.\nassistant: ok\n")
        self.assertEqual(t.source_format, "plain-text")
        self.assertEqual(len(t.all_messages), 2)

    def test_garbage_lines_skipped(self):
        t = parse_transcript(claude_jsonl([user("Never deploy on Fridays.")]) + "\nnot json\n")
        self.assertEqual(len(t.all_messages), 1)


class TestAudit(unittest.TestCase):
    def test_dropped_vs_retained(self):
        t = parse_transcript(claude_jsonl([
            user("Never deploy on Fridays. Always run the migration dry-run first."),
            BOUNDARY,
            user("Summary: always run the migration dry-run first before applying."),
        ]))
        report = audit_transcript(t)
        self.assertEqual(report.total, 2)
        self.assertEqual(report.count("retained"), 1)
        self.assertEqual(report.count("dropped"), 1)
        self.assertEqual(report.retention, 0.5)

    def test_no_compaction_all_retained(self):
        t = parse_transcript(claude_jsonl([user("Never deploy on Fridays.")]))
        report = audit_transcript(t)
        self.assertEqual(report.retention, 1.0)
        self.assertEqual(report.compactions, 0)

    def test_constraint_must_survive_every_compaction(self):
        t = parse_transcript(claude_jsonl([
            user("Never deploy on Fridays."), BOUNDARY,
            user("Summary: never deploy on Fridays."),
            user("More work happened here today."), BOUNDARY,
            user("Summary: work continued."),
        ]))
        report = audit_transcript(t)
        self.assertEqual(report.count("dropped"), 1)

    def test_classify_mutated_band(self):
        c = Constraint("Always run migration dry-run before production deploy", "requirement", 0)
        f = classify(c, "migration dry-run production")
        self.assertEqual(f.status, "mutated")


class TestStoreAndHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "sub", "store.jsonl"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_store_roundtrip_dedupe(self):
        cs = [Constraint("Never deploy on Fridays.", "prohibition", 0)]
        self.assertEqual(self.store.add(cs), 1)
        self.assertEqual(self.store.add(cs), 0)
        loaded = self.store.load()
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].text, "Never deploy on Fridays.")

    def test_reinjection_block_cap_is_explicit(self):
        cs = [Constraint(f"Never do thing number {i} in production.", "prohibition", i)
              for i in range(50)]
        block = reinjection_block(cs, limit_chars=500)
        self.assertLessEqual(len(block), 700)
        self.assertIn("more in the", block)

    def test_reinjection_newest_survives_cap(self):
        cs = [Constraint(f"Never do thing number {i} in production.", "prohibition", i)
              for i in range(50)]
        block = reinjection_block(cs, limit_chars=500)
        self.assertIn("number 49", block)
        self.assertNotIn("number 0 ", block)
        shown = block.count("- [prohibition]")
        self.assertIn(f"...and {50 - shown} more", block)

    def test_reinjection_order_and_empty(self):
        self.assertEqual(reinjection_block([]), "")
        cs = [Constraint("Always run the full test suite.", "requirement", 0),
              Constraint("Never deploy on Fridays.", "prohibition", 1)]
        block = reinjection_block(cs)
        self.assertLess(block.index("Fridays"), block.index("test suite"))
        self.assertNotIn("more in the", block)

    def test_precompact_snapshots_and_emits(self):
        t = parse_transcript(claude_jsonl([user("Never deploy on Fridays.")]))
        out = precompact(t, self.store, source="test")
        self.assertIn("Never deploy on Fridays.", out)
        self.assertIn("preserve", out.lower())
        self.assertEqual(len(self.store.load()), 1)

    def test_session_start_reinjects(self):
        self.store.add([Constraint("Never deploy on Fridays.", "prohibition", 0)])
        self.assertIn("Never deploy on Fridays.", session_start(self.store))

    def test_preserve_cap(self):
        cs = [Constraint(f"Always check item {i} before merging anything.", "requirement", i)
              for i in range(100)]
        out = preserve_instructions(cs, limit_chars=1000)
        self.assertLess(len(out), 1300)
        self.assertIn("further constraints", out)

    def test_preserve_newest_survives_cap(self):
        cs = [Constraint(f"Always check item {i} before merging anything.", "requirement", i)
              for i in range(100)]
        out = preserve_instructions(cs, limit_chars=1000)
        self.assertIn("item 99", out)
        self.assertNotIn("item 0 ", out)
        shown = out.count("- Always check item")
        self.assertIn(f"({100 - shown} further constraints", out)

    def test_preserve_order_and_empty(self):
        self.assertEqual(preserve_instructions([]), "")
        cs = [Constraint("Always run the full test suite.", "requirement", 0),
              Constraint("Never deploy on Fridays.", "prohibition", 1)]
        out = preserve_instructions(cs)
        self.assertLess(out.index("Fridays"), out.index("test suite"))
        self.assertNotIn("further constraints", out)

    def test_hook_config_shape(self):
        cfg = claude_code_hook_config()
        self.assertIn("PreCompact", cfg["hooks"])
        self.assertEqual(cfg["hooks"]["SessionStart"][0]["matcher"], "compact")


class TestCli(unittest.TestCase):
    def test_audit_exit_code_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.jsonl")
            with open(path, "w") as f:
                f.write(claude_jsonl([
                    user("Never deploy on Fridays. Always run tests first."),
                    BOUNDARY, user("Summary: progress made."),
                ]))
            store = os.path.join(tmp, "store.jsonl")
            rc = cli_main(["--store-path", store, "audit", path,
                           "--min-retention", "0.8", "--store"])
            self.assertEqual(rc, 2)
            self.assertTrue(Store(store).load())

    def test_hook_cli_limits_keep_default_and_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.jsonl")
            store = os.path.join(tmp, "store.jsonl")
            older = "Never deploy on Fridays " + "without approval " * 16 + "again."
            newer = "Always run the test suite."
            with open(path, "w", encoding="utf-8") as f:
                f.write(claude_jsonl([user(older), user(newer)]))

            def run(argv):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cli_main(["--store-path", store, *argv]), 0)
                return out.getvalue()

            for argv, notice in [
                (["preserve", path], "further constraints"),
                (["reinject"], "more in the"),
            ]:
                with self.subTest(command=argv[0]):
                    default = run(argv)
                    self.assertIn("Never deploy on Fridays", default)
                    self.assertEqual(run([*argv, "--limit", "10000"]), default)
                    limited = run([*argv, "--limit", "300"])
                    self.assertIn(newer, limited)
                    self.assertNotIn("Never deploy on Fridays", limited)
                    self.assertIn(notice, limited)
            self.assertEqual(len(Store(store).load()), 2)

    def test_hook_cli_rejects_nonpositive_limits(self):
        for argv in (["preserve", "missing.jsonl"], ["reinject"]):
            for limit in ("0", "-1"):
                with self.subTest(command=argv[0], limit=limit):
                    err = io.StringIO()
                    with redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                        cli_main([*argv, "--limit", limit])
                    self.assertEqual(cm.exception.code, 2)
                    self.assertIn("positive", err.getvalue())

    def test_preserve_and_anonymize_report_unreadable_inputs_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "missing.jsonl")
            for command in ("preserve", "anonymize"):
                for path in (missing, tmp):
                    with self.subTest(command=command, path=path):
                        result = subprocess.run(
                            [sys.executable, "-m", "compactionguard", command, path],
                            capture_output=True, text=True, check=False,
                        )
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(result.stdout, "")
                        self.assertEqual(result.stderr.count("\n"), 1)
                        self.assertIn(f"error: cannot {command} {path}:", result.stderr)
                        self.assertNotIn("Traceback", result.stderr)

    def test_anonymize_reports_unwritable_output_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "t.jsonl")
            with open(src, "w", encoding="utf-8") as f:
                f.write('{"type": "user", "message": '
                        '{"content": "mail a@b.com"}}\n')
            for output in (tmp, os.path.join(tmp, "no-such-dir", "out.txt")):
                with self.subTest(output=output):
                    result = subprocess.run(
                        [sys.executable, "-m", "compactionguard",
                         "anonymize", src, "-o", output],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr.count("\n"), 1)
                    self.assertIn(f"error: cannot write {output}:",
                                  result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            # Control: a valid output path still writes the redaction.
            out_path = os.path.join(tmp, "fixture.jsonl")
            result = subprocess.run(
                [sys.executable, "-m", "compactionguard",
                 "anonymize", src, "-o", out_path],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(out_path, encoding="utf-8") as f:
                written = f.read()
            self.assertNotIn("a@b.com", written)
            self.assertIn("<email-1>", written)

    def test_unreadable_store_path_reports_cleanly(self):
        commands = (["store"], ["reinject"],
                    ["store", "prune", "--older-than", "90d"])
        with tempfile.TemporaryDirectory() as tmp:
            for argv in commands:
                with self.subTest(command=argv):
                    result = subprocess.run(
                        [sys.executable, "-m", "compactionguard",
                         "--store-path", tmp, *argv],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr.count("\n"), 1)
                    self.assertIn(f"error: cannot read store {tmp}:",
                                  result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            # Control: a missing store file is the normal first-run
            # state and still behaves as an empty store.
            missing = os.path.join(tmp, "store.jsonl")
            for argv in commands:
                with self.subTest(command=argv, store="missing"):
                    result = subprocess.run(
                        [sys.executable, "-m", "compactionguard",
                         "--store-path", missing, *argv],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_preserve_and_audit_store_unreadable_store_path_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write(claude_jsonl([
                    user("Never deploy on Fridays. "
                         "Always use staging for load tests."),
                    assistant("ok"), BOUNDARY,
                    user("Summary: general progress was made."),
                ]) + "\n")
            other = os.path.join(tmp, "t2.jsonl")
            with open(other, "w", encoding="utf-8") as f:
                with open(path, encoding="utf-8") as src:
                    f.write(src.read())
            commands = (["preserve", path],
                        ["audit", path, "--store"],
                        ["audit", path, other, "--store"])
            for argv in commands:
                with self.subTest(command=argv):
                    result = subprocess.run(
                        [sys.executable, "-m", "compactionguard",
                         "--store-path", tmp, *argv],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr.count("\n"), 1)
                    self.assertIn(f"error: cannot write store {tmp}:",
                                  result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            # Control: a missing store file is the normal first-run
            # state and still behaves as an empty store for both.
            for i, argv in enumerate(commands):
                with self.subTest(command=argv, store="missing"):
                    missing = os.path.join(tmp, f"store-{i}.jsonl")
                    result = subprocess.run(
                        [sys.executable, "-m", "compactionguard",
                         "--store-path", missing, *argv],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(result.stdout)
                    self.assertTrue(os.path.exists(missing))

    def test_demo_runs(self):
        from compactionguard.demo import main as demo_main
        self.assertEqual(demo_main(), 0)

    def test_demo_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli_main(["demo", "--json"]), 0)
        payload = json.loads(out.getvalue())
        self.assertIs(payload["simulated"], True)
        audit = payload["audit"]
        self.assertEqual(audit["compactions"], 1)
        self.assertEqual(audit["totals"], {"total": 5, "retained": 0,
                                           "mutated": 1, "dropped": 4})
        self.assertEqual(audit["retention"], 0.0)
        self.assertIn("Never deploy on Fridays.",
                      payload["precompact_emit"])
        self.assertIn("Never deploy on Fridays.",
                      payload["session_start_reinjection"])

    def test_demo_default_output_is_not_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli_main(["demo"]), 0)
        self.assertTrue(out.getvalue().startswith(
            "compactionguard demo (simulated transcript"))
        with self.assertRaises(json.JSONDecodeError):
            json.loads(out.getvalue())

    def test_version_flag(self):
        from compactionguard import __version__
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            cli_main(["--version"])
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"compactionguard {__version__}")


if __name__ == "__main__":
    unittest.main()
