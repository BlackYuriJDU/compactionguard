# Changelog

All notable changes to compactionguard. Format follows Keep a Changelog;
versioning is semver over the CLI surface and store format.

## [0.3.0] - 2026-12-15

### Added
- `anonymize` command for shareable transcript fixtures: emails, URLs,
  filesystem paths, and long hex/base64/credential tokens replaced by
  deterministic placeholders (same value, same placeholder), preserving
  roles, compaction boundaries, and constraint wording. Output parses
  back with the same source format and compaction count. Local-only;
  best-effort scrub, review before sharing.
- 6 more tests (34 total): redaction coverage, determinism, round-trip
  parse for Claude Code and generic JSONL, constraint survival.

## [0.2.0] - 2026-12-15

### Added
- Codex CLI rollout parser (`~/.codex/sessions/.../rollout-*.jsonl`):
  `response_item` message history with `event_msg` fallback only when
  no response items exist (never double-counted), `compacted` records
  as compaction boundaries, host-injected user-role context blocks
  (environment context, AGENTS.md instructions, permissions) excluded
  from constraint extraction, and `replacement_history` deliberately
  not re-read since it repeats the summary. `audit` and `preserve`
  work on rollout files unchanged.
- 7 more tests (28 total) with a fixture rollout covering detection,
  deduplication, injected-context filtering, and audit counting.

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
