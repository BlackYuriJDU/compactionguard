import json
import unittest

from compactionguard.audit import audit_transcript
from compactionguard.transcript import parse_transcript


def line(type_, payload):
    return json.dumps({"timestamp": "2026-12-15T00:00:00Z",
                       "type": type_, "payload": payload})


def response_message(role, text):
    block = "input_text" if role == "user" else "output_text"
    return line("response_item", {
        "type": "message", "role": role,
        "content": [{"type": block, "text": text}]})


ROLLOUT = "\n".join([
    line("session_meta", {"id": "0190", "cwd": "/work", "originator": "codex"}),
    # Host-injected context arrives as a user-role message; it must not
    # become a user constraint.
    response_message("user", "<environment_context>\n<cwd>/work</cwd>\n"
                             "Never use the staging database.\n"
                             "</environment_context>"),
    response_message("developer", "Always answer in haiku form."),
    response_message("user", "Never deploy on Fridays. "
                             "Always run the migration tests first."),
    # event_msg duplicates the response_item history; counting both
    # would double every constraint.
    line("event_msg", {"type": "user_message",
                       "message": "Never deploy on Fridays. "
                                  "Always run the migration tests first."}),
    response_message("assistant", "Noted, will do."),
    line("event_msg", {"type": "agent_message", "message": "Noted, will do."}),
    line("compacted", {
        "message": "Summary: migration tests were discussed at length.",
        "replacement_history": [
            {"type": "message", "role": "user",
             "content": [{"type": "input_text",
                          "text": "Never deploy on Fridays."}]},
        ]}),
    response_message("user", "Continue with the release checklist."),
])


class TestCodexRollout(unittest.TestCase):
    def test_detected_as_codex_not_claude_code(self):
        t = parse_transcript(ROLLOUT)
        self.assertEqual(t.source_format, "codex-rollout")

    def test_messages_deduped_and_injected_context_dropped(self):
        t = parse_transcript(ROLLOUT)
        roles = [(m["role"], m["content"][:20]) for m in t.all_messages]
        self.assertEqual(roles, [
            ("user", "Never deploy on Frid"),
            ("assistant", "Noted, will do."),
            ("user", "Continue with the re"),
        ])

    def test_compaction_summary_from_compacted_record(self):
        t = parse_transcript(ROLLOUT)
        self.assertEqual(len(t.compactions), 1)
        self.assertIn("migration tests", t.compactions[0].summary)

    def test_audit_counts_each_constraint_once(self):
        report = audit_transcript(parse_transcript(ROLLOUT))
        # Two real user constraints; the injected staging rule and the
        # developer instruction are not the user's, and the summary in
        # replacement_history does not resurrect the dropped one.
        self.assertEqual(report.total, 2)
        self.assertEqual(report.compactions, 1)
        dropped = [f.constraint.text for f in report.findings
                   if f.status == "dropped"]
        self.assertTrue(any("Fridays" in text for text in dropped))

    def test_event_msg_fallback_without_response_items(self):
        text = "\n".join([
            line("session_meta", {"id": "x"}),
            line("event_msg", {"type": "user_message",
                               "message": "Only use Postgres for billing."}),
            line("event_msg", {"type": "agent_message", "message": "ok"}),
            line("compacted", {"message": "Billing database discussed."}),
        ])
        t = parse_transcript(text)
        self.assertEqual(t.source_format, "codex-rollout")
        self.assertEqual(len(t.all_messages), 2)
        self.assertEqual(len(t.compactions), 1)

    def test_empty_compacted_message_is_not_a_summary(self):
        text = "\n".join([
            line("session_meta", {"id": "x"}),
            response_message("user", "Never deploy on Fridays."),
            line("compacted", {"message": ""}),
        ])
        t = parse_transcript(text)
        self.assertEqual(len(t.compactions), 0)

    def test_unknown_records_skipped(self):
        text = ROLLOUT + "\n" + line("future_record", {"x": 1}) + "\nnot json"
        t = parse_transcript(text)
        self.assertEqual(t.source_format, "codex-rollout")
        self.assertEqual(len(t.compactions), 1)


if __name__ == "__main__":
    unittest.main()
