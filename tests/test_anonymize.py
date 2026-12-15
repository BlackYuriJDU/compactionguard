import json
import unittest

from compactionguard.anonymize import anonymize_text
from compactionguard.extract import extract_constraints
from compactionguard.transcript import parse_transcript

SECRET = "sk-1234567890abcdefghijklmnopqrstuv"
HEX = "deadbeef" * 6
UUID = "123e4567-e89b-12d3-a456-426614174000"


def claude_fixture() -> str:
    records = [
        {"type": "user", "sessionId": UUID,
         "message": {"role": "user", "content":
                     "Never deploy on Fridays. Config lives in "
                     "/home/someone/project/config/settings.yaml and "
                     "notes at ~/private/notes.md; mail me at "
                     "dev@example.com or see https://internal.example.com/runbook. "
                     f"Key {SECRET}, build {HEX}."}},
        {"type": "assistant",
         "message": {"role": "assistant", "content": "Understood."}},
        {"type": "system", "subtype": "compact_boundary",
         "compactMetadata": {"trigger": "auto", "preTokens": 1000,
                             "postTokens": 100}},
        {"type": "user",
         "message": {"role": "user", "content":
                     "Summary: config in /home/someone/project/config/settings.yaml."}},
    ]
    return "\n".join(json.dumps(r) for r in records)


class TestAnonymize(unittest.TestCase):
    def test_redacts_secrets_paths_emails_urls(self):
        out, counts = anonymize_text(claude_fixture())
        for leaked in (SECRET, HEX, UUID, "dev@example.com",
                       "internal.example.com", "/home/someone",
                       "~/private", "settings.yaml"):
            self.assertNotIn(leaked, out)
        self.assertGreaterEqual(counts["token"], 3)
        self.assertEqual(counts["email"], 1)
        self.assertEqual(counts["url"], 1)
        self.assertGreaterEqual(counts["path"], 2)

    def test_deterministic_same_value_same_placeholder(self):
        out, _ = anonymize_text(
            "a /home/x/project/f.py b /home/x/project/f.py c /home/y/other/g.py")
        self.assertEqual(out.count("<path-1>"), 2)
        self.assertEqual(out.count("<path-2>"), 1)
        again, _ = anonymize_text(claude_fixture())
        self.assertEqual(again, anonymize_text(claude_fixture())[0])

    def test_round_trip_parse_same_format_and_compactions(self):
        original = parse_transcript(claude_fixture())
        out, _ = anonymize_text(claude_fixture())
        redacted = parse_transcript(out)
        self.assertEqual(redacted.source_format, original.source_format)
        self.assertEqual(len(redacted.compactions), len(original.compactions))
        self.assertEqual(len(redacted.all_messages),
                         len(original.all_messages))

    def test_constraint_survives_and_is_extracted(self):
        out, _ = anonymize_text(claude_fixture())
        constraints = extract_constraints(parse_transcript(out).all_messages)
        texts = [c.text for c in constraints]
        self.assertTrue(any("Never deploy on Fridays" in t for t in texts),
                        texts)

    def test_plain_wording_and_short_tokens_untouched(self):
        text = "Only use staging. The committee reviewed configuration."
        out, counts = anonymize_text(text)
        self.assertEqual(out, text)
        self.assertEqual(sum(counts.values()), 0)

    def test_generic_jsonl_round_trip(self):
        raw = "\n".join([
            json.dumps({"role": "user",
                        "content": "Always run tests in /srv/app/tests first."}),
            json.dumps({"type": "compaction", "summary": "tests first"}),
        ])
        out, _ = anonymize_text(raw)
        parsed = parse_transcript(out)
        self.assertEqual(parsed.source_format, "generic-jsonl")
        self.assertEqual(len(parsed.compactions), 1)
        self.assertNotIn("/srv/app", out)


if __name__ == "__main__":
    unittest.main()
