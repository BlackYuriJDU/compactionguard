"""60-second demo on a synthetic transcript. All data is simulated and
labelled as such; it demonstrates the mechanism, not a measured result.

Run: python -m compactionguard demo [--json]
     python -m compactionguard.demo [--json]
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

from .audit import audit_transcript
from .hooks import precompact, session_start
from .store import Store
from .transcript import parse_transcript

# Simulated session: user states constraints, compaction summary keeps one.
_RECORDS = [
    {"type": "user", "message": {"role": "user", "content":
        "Never deploy on Fridays. Always run the migration dry-run first. "
        "We decided to use Postgres instead of MySQL for billing."}},
    {"type": "assistant", "message": {"role": "assistant", "content":
        "Understood, starting on the billing service."}},
    {"type": "user", "message": {"role": "user", "content":
        "Remember the API keys live in ~/secrets/billing.env and must not be "
        "committed. Only use the staging cluster for load tests."}},
    {"type": "assistant", "message": {"role": "assistant", "content":
        "Load test plan drafted against staging."}},
    {"type": "system", "subtype": "compact_boundary",
     "compactMetadata": {"trigger": "auto", "preTokens": 182000, "postTokens": 9000}},
    {"type": "user", "message": {"role": "user", "content":
        "Summary: building the billing service on Postgres. Load test plan "
        "drafted. Next: wire up the API endpoints."}},
]


def main(json_output: bool = False) -> int:
    transcript = parse_transcript("\n".join(json.dumps(r) for r in _RECORDS))
    report = audit_transcript(transcript)
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(os.path.join(tmp, "store.jsonl"))
        preserve_emit = precompact(transcript, store, source="demo")
        reinjection = session_start(store)
    if json_output:
        print(json.dumps({
            "simulated": True,
            "note": "simulated transcript, no real session data; "
                    "demonstrates the mechanism, not a measured result",
            "audit": report.to_dict(),
            "precompact_emit": preserve_emit,
            "session_start_reinjection": reinjection,
        }, indent=2))
        return 0
    print("compactionguard demo (simulated transcript, no real session data)\n")
    print(report.render())
    print("\n--- PreCompact hook would emit (prevention) ---")
    print(preserve_emit)
    print("--- SessionStart(compact) re-injection (recovery) ---")
    print(reinjection)
    print("In a real session: `compactionguard audit <transcript>` for the "
          "report, `compactionguard hooks` for the prevention loop.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(json_output="--json" in sys.argv[1:]))
