"""Command line interface.

  compactionguard audit <transcript> [--min-retention 0.8] [--store]
  compactionguard preserve <transcript>   # PreCompact hook: snapshot + emit
  compactionguard reinject                # SessionStart hook: emit recovery
  compactionguard store                   # list the recoverable store
  compactionguard hooks                   # print Claude Code hook config
  compactionguard anonymize <transcript>  # shareable redacted fixture
  compactionguard demo                    # simulated 60-second demo

Exit codes: 0 ok, 2 retention below --min-retention (CI/hook gate), 1 error.
Local-only: no network, no uploads, transcripts never leave the machine.
"""

from __future__ import annotations

import argparse
import sys

from .anonymize import anonymize_text
from .audit import audit_transcript
from .hooks import hook_config_json, precompact, session_start
from .store import DEFAULT_STORE, Store
from .transcript import load_transcript


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="compactionguard", description=__doc__)
    parser.add_argument("--store-path", default=DEFAULT_STORE,
                        help="recoverable store path (default ~/.compactionguard/store.jsonl)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="audit a transcript for compaction loss")
    p_audit.add_argument("transcript")
    p_audit.add_argument("--min-retention", type=float, default=None,
                         help="exit 2 if retention is below this fraction")
    p_audit.add_argument("--session", default=None,
                         help="OpenCode session id (default: most recent in the .db)")
    p_audit.add_argument("--store", action="store_true",
                         help="save dropped/mutated constraints to the recoverable store")

    p_preserve = sub.add_parser("preserve", help="PreCompact hook entry point")
    p_preserve.add_argument("transcript")
    p_preserve.add_argument("--session", default=None,
                            help="OpenCode session id (default: most recent)")

    sub.add_parser("reinject", help="SessionStart(compact) hook entry point")
    sub.add_parser("store", help="list constraints in the recoverable store")
    sub.add_parser("hooks", help="print Claude Code hook settings snippet")
    sub.add_parser("demo", help="run the simulated demo")

    p_anon = sub.add_parser(
        "anonymize", help="redact paths/emails/URLs/tokens for sharing")
    p_anon.add_argument("transcript")
    p_anon.add_argument("-o", "--output", default=None,
                        help="write here instead of stdout")

    args = parser.parse_args(argv)
    store = Store(args.store_path)

    if args.command == "demo":
        from .demo import main as demo_main
        return demo_main()
    if args.command == "hooks":
        print(hook_config_json())
        return 0
    if args.command == "reinject":
        sys.stdout.write(session_start(store))
        return 0
    if args.command == "store":
        items = store.load()
        if not items:
            print("store is empty")
        for c in items:
            print(f"[{c.kind}] {c.text}")
        return 0
    if args.command == "preserve":
        transcript = load_transcript(args.transcript, session_id=args.session)
        sys.stdout.write(precompact(transcript, store, source=args.transcript))
        return 0
    if args.command == "anonymize":
        with open(args.transcript, encoding="utf-8", errors="replace") as f:
            redacted, counts = anonymize_text(f.read())
        if args.output:
            with open(args.output, "w", encoding="utf-8") as f:
                f.write(redacted)
        else:
            sys.stdout.write(redacted)
        summary = ", ".join(f"{n} {kind}(s)" for kind, n in sorted(counts.items()))
        print(f"redacted: {summary or 'nothing matched'}; "
              "review before sharing", file=sys.stderr)
        return 0
    if args.command == "audit":
        transcript = load_transcript(args.transcript, session_id=args.session)
        report = audit_transcript(transcript)
        print(f"format: {transcript.source_format}")
        print(report.render())
        if args.store and report.dropped:
            added = store.add(report.dropped, source=args.transcript)
            print(f"\nsaved {added} dropped/mutated constraint(s) to {store.path}")
            print("recover them with: compactionguard reinject")
        if args.min_retention is not None and report.retention < args.min_retention:
            print(f"\nretention {report.retention:.0%} below "
                  f"threshold {args.min_retention:.0%}", file=sys.stderr)
            return 2
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
