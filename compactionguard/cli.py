"""Command line interface.

  compactionguard audit <transcript> [<transcript> ... | <directory>]
                        [--min-retention 0.8] [--exclude <glob>]
                        [--since 7d|YYYY-MM-DD] [--store] [--json|--csv]
  compactionguard preserve <transcript>   # PreCompact hook: snapshot + emit
  compactionguard reinject                # SessionStart hook: emit recovery
  compactionguard store [--json]          # list the recoverable store
  compactionguard store prune --older-than 90d [--dry-run]
  compactionguard hooks                   # print Claude Code hook config
  compactionguard anonymize <transcript>  # shareable redacted fixture
  compactionguard demo [--json]           # simulated 60-second demo

Exit codes: 0 ok (retention at/above --min-retention when given),
2 retention below --min-retention (CI/hook gate), 1 input error.
Local-only: no network, no uploads, transcripts never leave the machine.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import fnmatch
import json
import os
import re
import sys
import time

from . import __version__
from .anonymize import anonymize_text
from .audit import audit_transcript
from .hooks import PRESERVE_CAP, hook_config_json, precompact, session_start
from .store import DEFAULT_STORE, Store
from .transcript import load_transcript


_BATCH_EXTS = {".jsonl", ".json", ".db", ".txt"}


def _is_opencode_db(path: str) -> bool:
    """True for an OpenCode store: a SQLite file, or a `.db` path.

    `load_transcript` selects the OpenCode parser by SQLite magic, so
    either signal means `--session` would actually be forwarded. The
    suffix check keeps a `.db` input on the parse-error path (named
    file, exit 1) rather than the `--session` rejection below.
    """
    if os.path.splitext(path)[1].lower() == ".db":
        return True
    try:
        with open(path, "rb") as f:
            return f.read(16).startswith(b"SQLite format 3")
    except OSError:
        return False


def _session_rejection(paths: list[str]) -> str:
    named = ", ".join(paths) if paths else "no OpenCode .db input"
    return (f"error: --session only applies to OpenCode .db inputs; "
            f"refusing to silently ignore it for: {named}")


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a positive integer") from None
    if parsed <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return parsed


def _parse_since(value: str, now: float | None = None) -> float:
    """Parse a --since value to an mtime cutoff (epoch seconds).

    Accepts `<N>d` (modified within the last N days) or `YYYY-MM-DD`
    (modified on/after that local date). Raises ValueError otherwise.
    """
    match = re.fullmatch(r"(\d+)d", value.strip())
    if match:
        return (time.time() if now is None else now) \
            - int(match.group(1)) * 86400
    try:
        day = datetime.date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(
            f"invalid --since {value!r}: use <N>d (e.g. 7d) or "
            f"YYYY-MM-DD") from None
    return datetime.datetime.combine(day, datetime.time.min).timestamp()


def _expand_paths(paths: list[str],
                  exclude: tuple[str, ...] = (),
                  since_cutoff: float | None = None,
                  ) -> tuple[list[str], list[tuple[str, str]], list[str],
                             list[str]]:
    """Expand directories (recursive, sorted) to transcript files.

    Returns (files, errors, excluded, since_excluded); a
    missing/unreadable path or an empty directory is an error entry,
    never silently skipped. A directory-discovered file matching any
    --exclude glob (fnmatch on the path as discovered) goes to
    `excluded`, and one whose mtime is older than the --since cutoff
    goes to `since_excluded` (glob wins if both match); neither is
    silently dropped. Explicitly named paths are never filtered.
    """
    files: list[str] = []
    errors: list[tuple[str, str]] = []
    excluded: list[str] = []
    since_excluded: list[str] = []
    for path in paths:
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() in _BATCH_EXTS:
                        found.append(os.path.join(root, name))
            if found:
                for candidate in found:
                    if any(fnmatch.fnmatch(candidate, glob)
                           for glob in exclude):
                        excluded.append(candidate)
                    elif since_cutoff is not None and \
                            os.path.getmtime(candidate) < since_cutoff:
                        since_excluded.append(candidate)
                    else:
                        files.append(candidate)
            else:
                errors.append((path, "no transcripts "
                                      "(.jsonl/.json/.db/.txt) found"))
        elif os.path.exists(path):
            files.append(path)
        else:
            errors.append((path, "no such file or directory"))
    return files, errors, excluded, since_excluded


def _audit_batch(args, store) -> int:
    """Batch audit: aggregate over every readable file, report the rest.

    Exit 1 if any path could not be read (named on stderr, remaining
    files still reported); else 2 if any file is below --min-retention;
    else 0. Input error dominates the retention gate.
    """
    files, errors, excluded, since_excluded = _expand_paths(
        args.transcript, tuple(args.exclude or ()),
        getattr(args, "since_cutoff", None))
    if getattr(args, "session", None) is not None:
        non_db = [p for p in files if not _is_opencode_db(p)]
        if non_db or not files:
            # Mixed or .db-less inputs: reject before any report so
            # --session is never silently dropped for part of a batch.
            print(_session_rejection(non_db), file=sys.stderr)
            return 1
    entries: list[dict] = []
    totals = {"files": len(files) + len(errors) + len(excluded)
              + len(since_excluded),
              "audited": 0, "excluded": len(excluded),
              "since_excluded": len(since_excluded),
              "errors": len(errors), "compactions": 0, "total": 0,
              "retained": 0, "mutated": 0, "dropped": 0}
    below: list[str] = []
    for path, message in errors:
        print(f"error: cannot audit {path}: {message}", file=sys.stderr)
        entries.append({"path": path, "error": message})
    for path in files:
        try:
            transcript = load_transcript(path, session_id=args.session)
        except (OSError, ValueError) as e:
            print(f"error: cannot audit {path}: {e}", file=sys.stderr)
            entries.append({"path": path, "error": str(e)})
            totals["errors"] += 1
            continue
        report = audit_transcript(transcript)
        entry = {"path": path}
        entry.update(report.to_dict(source_format=transcript.source_format,
                                    min_retention=args.min_retention))
        if args.store and report.dropped:
            try:
                entry["stored"] = store.add(report.dropped, source=path)
            except OSError as e:
                print(f"error: cannot write store {store.path}: {e}",
                      file=sys.stderr)
                return 1
        entries.append(entry)
        totals["audited"] += 1
        totals["compactions"] += report.compactions
        totals["total"] += report.total
        for status in ("retained", "mutated", "dropped"):
            totals[status] += report.count(status)
        if (args.min_retention is not None
                and report.retention < args.min_retention):
            below.append(path)
    entries.sort(key=lambda e: e["path"])
    retention = (totals["retained"] / totals["total"]
                 if totals["total"] else 1.0)
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(["path", "format", "compactions", "total",
                         "retained", "mutated", "dropped", "retention",
                         "status"])
        rows = []
        for entry in entries:
            if "error" in entry:
                rows.append([entry["path"], "", "", "", "", "", "", "",
                             f"error: {entry['error']}"])
            else:
                t = entry["totals"]
                rows.append([entry["path"], entry["format"] or "",
                             entry["compactions"], t["total"],
                             t["retained"], t["mutated"], t["dropped"],
                             entry["retention"], "ok"])
        for path in excluded:
            rows.append([path, "", "", "", "", "", "", "", "excluded"])
        for path in since_excluded:
            rows.append([path, "", "", "", "", "", "", "",
                         "since_excluded"])
        for row in sorted(rows, key=lambda r: r[0]):
            writer.writerow(row)
    elif args.json:
        print(json.dumps({
            "files": entries,
            "excluded": sorted(excluded),
            "since_excluded": sorted(since_excluded),
            "since": args.since,
            "totals": totals,
            "retention": round(retention, 4),
            "min_retention": args.min_retention,
            "passed": (None if args.min_retention is None
                       else not below and totals["errors"] == 0),
        }, indent=2))
    else:
        for entry in entries:
            print(f"\n== {entry['path']}")
            if "error" in entry:
                print(f"error: {entry['error']}")
            else:
                print(f"format: {entry['format']}")
                t = entry["totals"]
                print(f"compactions audited: {entry['compactions']}")
                print(f"constraints found:   {t['total']}")
                print(f"retained: {t['retained']}  mutated: {t['mutated']}  "
                      f"dropped: {t['dropped']}")
                print(f"retention: {entry['retention']:.0%}")
        for path in sorted(excluded):
            print(f"\n== {path}\nexcluded by --exclude")
        for path in sorted(since_excluded):
            print(f"\n== {path}\nexcluded by --since {args.since} "
                  f"(mtime older than cutoff)")
        print(f"\nfiles audited: {totals['audited']}/{totals['files']}  "
              f"errors: {totals['errors']}  excluded: {totals['excluded']}  "
              f"since_excluded: {totals['since_excluded']}")
        print(f"constraints: {totals['total']}  "
              f"retained: {totals['retained']}  "
              f"mutated: {totals['mutated']}  dropped: {totals['dropped']}")
        print(f"aggregate retention: {retention:.0%}")
    if totals["errors"]:
        return 1
    if below:
        print(f"\nretention below threshold {args.min_retention:.0%} in: "
              + ", ".join(below), file=sys.stderr)
        return 2
    return 0



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="compactionguard", description=__doc__)
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    parser.add_argument("--store-path", default=DEFAULT_STORE,
                        help="recoverable store path (default ~/.compactionguard/store.jsonl)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="audit a transcript for compaction loss")
    p_audit.add_argument("transcript", nargs="+",
                         help="transcript file(s), or directorie(s) scanned "
                              "recursively for .jsonl/.json/.db/.txt transcripts")
    p_audit.add_argument("--min-retention", type=float, default=None,
                         help="exit 2 if retention is below this fraction")
    p_audit.add_argument("--exclude", action="append", default=None,
                         metavar="GLOB",
                         help="skip directory-discovered files matching this "
                              "glob (repeatable; explicitly named paths are "
                              "never excluded; skipped files are listed)")
    p_audit.add_argument("--since", default=None, metavar="7d|YYYY-MM-DD",
                         help="only audit directory-discovered files "
                              "modified within the last <N>d days, or "
                              "on/after YYYY-MM-DD (explicitly named paths "
                              "are never filtered; skipped files are "
                              "listed as since_excluded)")
    p_audit.add_argument("--session", default=None,
                         help="OpenCode session id (default: most recent in the .db; "
                              "rejected when any audit input is not an OpenCode .db)")
    p_audit.add_argument("--store", action="store_true",
                         help="save dropped/mutated constraints to the recoverable store")
    p_audit.add_argument("--json", action="store_true",
                         help="print one JSON object (per-compaction retention, "
                              "dropped constraints, totals) instead of the human report")
    p_audit.add_argument("--csv", action="store_true",
                         help="print one CSV row per file (path, format, "
                              "compactions, totals, retention, status) for "
                              "archive trend tracking; excluded/error files "
                              "appear as status rows. Mutually exclusive "
                              "with --json")

    p_preserve = sub.add_parser("preserve", help="PreCompact hook entry point")
    p_preserve.add_argument("transcript")
    p_preserve.add_argument("--session", default=None,
                            help="OpenCode session id (default: most recent)")

    p_reinject = sub.add_parser("reinject", help="SessionStart(compact) hook entry point")
    for hook_parser in (p_preserve, p_reinject):
        hook_parser.add_argument(
            "--limit", type=_positive_int, default=PRESERVE_CAP, metavar="CHARS",
            help="character budget for displayed constraints (default: %(default)s; "
                 "truncation notice is additional)",
        )
    p_store = sub.add_parser(
        "store", help="list constraints in the recoverable store")
    p_store.add_argument("--json", action="store_true",
                         help="print one JSON object (count + constraints) "
                              "instead of text lines")
    store_sub = p_store.add_subparsers(dest="store_command")
    p_prune = store_sub.add_parser(
        "prune", help="remove store records older than <N>d")
    p_prune.add_argument("--older-than", required=True, metavar="<N>d",
                         help="remove records whose stored_at is more "
                              "than N days old (e.g. 90d)")
    p_prune.add_argument("--dry-run", action="store_true",
                         help="print the counts and change nothing")
    sub.add_parser("hooks", help="print Claude Code hook settings snippet")
    p_demo = sub.add_parser("demo", help="run the simulated demo")
    p_demo.add_argument("--json", action="store_true",
                        help="print one JSON object (simulated: true, "
                             "audit numbers, hook emits) instead of "
                             "the text transcript")

    p_anon = sub.add_parser(
        "anonymize", help="redact paths/emails/URLs/tokens for sharing")
    p_anon.add_argument("transcript")
    p_anon.add_argument("-o", "--output", default=None,
                        help="write here instead of stdout")

    args = parser.parse_args(argv)
    store = Store(args.store_path)

    if args.command == "demo":
        from .demo import main as demo_main
        return demo_main(json_output=args.json)
    if args.command == "hooks":
        print(hook_config_json())
        return 0
    if args.command == "reinject":
        try:
            block = session_start(store, limit_chars=args.limit)
        except OSError as e:
            print(f"error: cannot read store {args.store_path}: {e}",
                  file=sys.stderr)
            return 1
        sys.stdout.write(block)
        return 0
    if args.command == "store" and getattr(args, "store_command", None) == "prune":
        match = re.fullmatch(r"(\d+)d", args.older_than.strip())
        if not match:
            print(f"error: invalid --older-than {args.older_than!r}: "
                  f"use <N>d (e.g. 90d)", file=sys.stderr)
            return 1
        try:
            result = store.prune(int(match.group(1)), dry_run=args.dry_run)
        except OSError as e:
            print(f"error: cannot read store {args.store_path}: {e}",
                  file=sys.stderr)
            return 1
        verb = "would remove" if args.dry_run else "removed"
        print(f"{verb} {result['removed']} record(s) older than "
              f"{args.older_than.strip()}; {result['kept']} remain "
              f"({result['undated']} without a parseable stored_at, "
              f"kept)")
        return 0
    if args.command == "store":
        try:
            items = store.load()
        except OSError as e:
            print(f"error: cannot read store {args.store_path}: {e}",
                  file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({
                "count": len(items),
                "constraints": [c.to_dict() for c in items],
            }, indent=2))
            return 0
        if not items:
            print("store is empty")
        for c in items:
            print(f"[{c.kind}] {c.text}")
        return 0
    if args.command == "preserve":
        # Same rule as `audit` (#25): --session only reaches the OpenCode
        # parser, so on any other input it would be dropped silently and
        # the constraints preserved from the wrong source.
        if args.session is not None and not _is_opencode_db(args.transcript):
            print(_session_rejection([args.transcript]), file=sys.stderr)
            return 1
        try:
            transcript = load_transcript(args.transcript, session_id=args.session)
        except (OSError, ValueError) as e:
            print(f"error: cannot preserve {args.transcript}: {e}", file=sys.stderr)
            return 1
        try:
            block = precompact(transcript, store, source=args.transcript,
                               limit_chars=args.limit)
        except OSError as e:
            print(f"error: cannot write store {args.store_path}: {e}",
                  file=sys.stderr)
            return 1
        sys.stdout.write(block)
        return 0
    if args.command == "anonymize":
        try:
            with open(args.transcript, encoding="utf-8", errors="replace") as f:
                redacted, counts = anonymize_text(f.read())
        except OSError as e:
            print(f"error: cannot anonymize {args.transcript}: {e}", file=sys.stderr)
            return 1
        if args.output:
            try:
                with open(args.output, "w", encoding="utf-8") as f:
                    f.write(redacted)
            except OSError as e:
                print(f"error: cannot write {args.output}: {e}",
                      file=sys.stderr)
                return 1
        else:
            sys.stdout.write(redacted)
        summary = ", ".join(f"{n} {kind}(s)" for kind, n in sorted(counts.items()))
        print(f"redacted: {summary or 'nothing matched'}; "
              "review before sharing", file=sys.stderr)
        return 0
    if args.command == "audit":
        if args.min_retention is not None and not 0.0 <= args.min_retention <= 1.0:
            print(f"error: --min-retention must be between 0 and 1, "
                  f"got {args.min_retention}", file=sys.stderr)
            return 1
        if args.json and args.csv:
            print("error: --csv and --json are mutually exclusive",
                  file=sys.stderr)
            return 1
        args.since_cutoff = None
        if args.since is not None:
            try:
                args.since_cutoff = _parse_since(args.since)
            except ValueError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
        if len(args.transcript) > 1 or os.path.isdir(args.transcript[0]) \
                or args.csv:
            return _audit_batch(args, store)
        args.transcript = args.transcript[0]
        if args.session is not None and not _is_opencode_db(args.transcript):
            print(_session_rejection([args.transcript]), file=sys.stderr)
            return 1
        try:
            transcript = load_transcript(args.transcript, session_id=args.session)
        except (OSError, ValueError) as e:
            print(f"error: cannot audit {args.transcript}: {e}", file=sys.stderr)
            return 1
        report = audit_transcript(transcript)
        stored = None
        if args.store and report.dropped:
            try:
                stored = store.add(report.dropped, source=args.transcript)
            except OSError as e:
                print(f"error: cannot write store {args.store_path}: {e}",
                      file=sys.stderr)
                return 1
        if args.json:
            payload = report.to_dict(source_format=transcript.source_format,
                                     min_retention=args.min_retention)
            if stored is not None:
                payload["stored"] = stored
            print(json.dumps(payload, indent=2))
        else:
            print(f"format: {transcript.source_format}")
            print(report.render())
            if stored is not None:
                print(f"\nsaved {stored} dropped/mutated constraint(s) to {store.path}")
                print("recover them with: compactionguard reinject")
        if args.min_retention is not None and report.retention < args.min_retention:
            print(f"\nretention {report.retention:.0%} below "
                  f"threshold {args.min_retention:.0%}", file=sys.stderr)
            return 2
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
