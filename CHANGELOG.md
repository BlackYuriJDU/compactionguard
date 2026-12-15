# Changelog

All notable changes to compactionguard. Format follows Keep a Changelog;
versioning is semver over the CLI surface and store format.

## [0.1.0] - 2026-12-15

### Added
- Prevention loop: `preserve` (PreCompact hook entry point: snapshot
  constraints to the recoverable store + emit preserve-instructions) and
  `reinject` (SessionStart(compact) re-injection from the store).
- `audit`: retained / mutated / dropped constraint report with retention
  score across every compaction boundary; `--min-retention` exit-2 gate;
  `--store` saves dropped/mutated constraints for recovery.
- `hooks`: prints the Claude Code settings snippet wiring both hooks.
- Transcript parsers: Claude Code JSONL with `compact_boundary` records,
  generic role/content JSONL, plain text. Unknown records skipped.
- Deterministic constraint extraction (prohibition / requirement /
  decision / preference / path) from user turns, with provenance.
- Append-only recoverable store (JSONL, hash-deduplicated), 10k-char
  capped re-injection blocks with explicit truncation.
- Simulated demo (`compactionguard demo`), labelled as simulated.
- 21 deterministic unit tests; CI matrix Python 3.10-3.13.
