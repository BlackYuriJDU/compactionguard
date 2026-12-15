"""60-second demo on a synthetic transcript. All data is simulated and
labelled as such; it demonstrates the mechanism, not a measured result.

Run: python -m compactionguard.demo
"""

from __future__ import annotations

import json
import os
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


def main() -> int:
    print("compactionguard demo (simulated transcript, no real session data)\n")
    transcript = parse_transcript("\n".join(json.dumps(r) for r in _RECORDS))
    report = audit_transcript(transcript)
    print(report.render())
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(os.path.join(tmp, "store.jsonl"))
        print("\n--- PreCompact hook would emit (prevention) ---")
        print(precompact(transcript, store, source="demo"))
        print("--- SessionStart(compact) re-injection (recovery) ---")
        print(session_start(store))
    print("In a real session: `compactionguard audit <transcript>` for the "
          "report, `compactionguard hooks` for the prevention loop.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
