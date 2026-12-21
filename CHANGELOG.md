# Changelog

All notable changes to compactionguard. Format follows Keep a Changelog;
versioning is semver over the CLI surface and store format.

## [Unreleased]

### Fixed
- `preserve --session <id>` now exits 1 with the same error as
  `audit --session` (naming `--session`, nothing on stdout, store left
  untouched) when the transcript is not an OpenCode `.db` store,
  instead of silently ignoring the flag and preserving from the whole
  transcript. `preserve` on an OpenCode `.db` with `--session`, and
  `preserve` without `--session`, are unchanged. Closes #33.

## [0.16.5] - 2026-12-18

### Fixed
- `audit --session <id>` now exits 1 with an error naming `--session`
  (nothing on stdout) when any input is not an OpenCode `.db` store,
  including a mixed `.db` plus other-transcript batch, instead of
  silently ignoring the flag for non-OpenCode files. `--session`
  with a `.db` input and audits without `--session` are unchanged.
  Closes #25.

## [0.16.4] - 2026-12-17

### Fixed
- `preserve` and `audit --store` with an unreadable `--store-path`
  (e.g. a directory) now print a one-line stderr error naming the
  store path and exit 1 with nothing on stdout, instead of exposing
  a Python traceback from the store write, matching the store-read
  handling from #29. A missing store file still behaves as an empty
  store, and a readable store is unchanged. Closes #30.

## [0.16.3] - 2026-12-17

### Fixed
- `store`, `reinject`, and `store prune` with an unreadable
  `--store-path` (e.g. a directory) now print a one-line stderr
  error naming the store path and exit 1 instead of exposing a
  Python traceback, matching the transcript-path handling from
  #26/#28. A missing store file still behaves as an empty store,
  and a readable store is unchanged. Closes #29.

## [0.16.2] - 2026-12-17

### Fixed
- `anonymize --output` to an unwritable path (a directory, or inside a
  missing parent directory) now prints a one-line stderr error naming
  the output path and exits 1 instead of exposing a Python traceback,
  matching the unreadable-input handling from #26. Writing to a valid
  path or to stdout is unchanged. Closes #28.

## [0.16.1] - 2026-12-17

### Fixed
- `preserve` and `anonymize` now report an unreadable transcript as a
  one-line stderr error and exit 1 instead of exposing a Python traceback.
  Missing paths and directories are covered for both commands. Closes #26.

## [0.16.0] - 2026-12-16

### Added
- `store --json` prints one JSON object (`count` plus the stored
  constraints with kind/text/turn/role/hash) instead of `[kind] text`
  lines, so a script can read the recoverable store without scraping.
  An empty store prints valid JSON (`count: 0`); default text output,
  including the empty-store message, is unchanged. Closes #22.
- 1 more test (79 total): populated and empty JSON, default output
  is not JSON.

## [0.15.0] - 2026-12-16

### Added
- `demo --json` prints one JSON object with an explicit
  `simulated: true` label, the demo audit numbers (compactions,
  totals, retention, dropped constraints), and the PreCompact /
  SessionStart hook emits, so a script can verify the simulated
  result without scraping the text transcript. Default text output
  is unchanged. Closes #21.
- 2 more tests (78 total): JSON parses with the simulated label and
  headline numbers; default output is not JSON.

## [0.14.0] - 2026-12-16

### Added
- Top-level `--version` flag prints `compactionguard <version>` and
  exits 0 without a subcommand, transcript, or store. Contributed in
  #19 (Mugunth007), closing #18.
- 1 more test (76 total): exact version output and exit code.

## [0.13.0] - 2026-12-16

### Added
- `preserve` and `reinject` accept `--limit CHARS` (positive integer,
  default 10,000) for hosts with a smaller hook-output budget. The
  truncation notice is additional to the display budget, and
  `preserve` still stores every extracted constraint. Contributed in
  #17 (AndresBarriosProgramacion26), closing #16.
- 2 more tests (75 total): default output unchanged, smaller limit
  keeps the newest constraints, non-positive limits rejected.

## [0.12.0] - 2026-12-16

### Changed
- `preserve_instructions` now renders newest-first (reverse extraction
  order), matching `reinjection_block`: when a long session's constraints
  exceed the cap, the oldest are truncated instead of the most recently
  stated ones the compactor was never told to preserve. The header says
  "newest first" and the "(N further constraints...)" count stays exact;
  empty and under-cap behaviour is unchanged apart from order.

### Added
- 2 more tests (73 total): newest survives a small cap with the exact
  truncated count, ordering/empty/under-cap behaviour.

## [0.11.0] - 2026-12-16

### Changed
- `reinjection_block` now renders newest-first (reverse store order), so
  when the store exceeds the 10k hook cap the oldest constraints are the
  ones truncated — previously the newest recovered constraints were
  exactly the ones that never made it back into context. The header says
  "newest first" and the "...and N more" count stays exact; empty and
  under-cap behaviour is unchanged apart from order.

### Added
- 2 more tests (71 total): newest survives a small cap with the exact
  truncated count, ordering/empty/under-cap behaviour.

## [0.10.0] - 2026-12-16

### Added
- `store prune --older-than <N>d [--dry-run]`: removes recoverable-store
  records whose `stored_at` is more than N days old, so the append-only
  store no longer grows forever (and `reinject`'s 10k cap stops crowding
  out the newest constraints). Records without a parseable `stored_at`
  are kept and counted in the output, never silently dropped; surviving
  lines are preserved byte-for-byte via an atomic temp-file rename;
  `--dry-run` prints the same counts and changes nothing; an invalid
  value exits 1, consistent with `audit --since`.
- 7 more tests (69 total): old pruned / recent kept byte-for-byte,
  undated and non-JSON lines kept and counted, dry-run untouched,
  invalid values, cutoff boundary kept, missing store no-op, plain
  `store` listing unchanged.

## [0.9.0] - 2026-12-16

### Added
- Batch audit `--since <N>d|YYYY-MM-DD`: directory-discovered transcripts
  whose mtime is older than the cutoff are skipped for gating but never
  silently dropped — listed under `since_excluded` in `--json` (with the
  `since` value echoed), a `since_excluded` status row in `--csv`, named
  in the human report, counted in `totals.since_excluded`. Explicitly
  named paths are never filtered; invalid values exit 1. Lets CI audit
  only recent sessions instead of re-reading a whole archive.
- 5 more tests (62 total): old fixture filtered/listed and no longer
  gating, ISO-date form, explicit old path still audited (batch and
  single), invalid values, CSV status row.

## [0.8.0] - 2026-12-16

### Added
- Batch audit `--csv`: one row per file (`path,format,compactions,total,
  retained,mutated,dropped,retention,status`, sorted by path) for archive
  trend tracking. Excluded and unreadable files appear as status rows with
  empty metrics instead of being dropped. Mutually exclusive with `--json`
  (exit 1); gate exit codes unchanged (1 error dominates, 2 per-file gate).
- 3 more tests (57 total): CSV rows match the JSON totals for the same
  fixture dir, excluded/error status rows, `--csv --json` rejection and
  unchanged gate exit.

## [0.7.0] - 2026-12-15

### Added
- Batch audit `--exclude <glob>` (repeatable): directory-discovered files
  matching a glob are skipped for gating but never silently dropped —
  listed under `excluded` in `--json`, named in the human report, counted
  in `totals.excluded`. Explicitly named paths are never excluded.
- 4 more tests (54 total): excluded lossy fixture passes the gate with the
  count/list correct, repeatable globs, explicit path still audited (batch
  and single), human-output listing.

## [0.6.0] - 2026-12-15

### Added
- Batch audit: `audit` accepts multiple transcript paths or a directory
  (scanned recursively for `.jsonl`/`.json`/`.db`/`.txt`) and reports
  per-file retention plus aggregate totals, reusing the `--json` shape
  per file. The `--min-retention` gate is per file (exit 2 if any file
  is below it, even when the aggregate passes); an unreadable path is
  named on stderr with the rest still reported (exit 1, dominating the
  gate); an empty directory is an error, not a pass. Single-file
  behaviour unchanged.
- 6 more tests (50 total): directory aggregate, per-file gate both ways,
  unreadable path, error-over-gate precedence, empty directory, human
  batch output.

## [0.5.0] - 2026-12-15

### Added
- `audit --json`: one JSON object with per-compaction retention (each
  boundary scored on its own, so where a constraint was lost is visible),
  dropped/mutated constraints (text, kind, turn, overlap), totals, and
  the `--min-retention` verdict. Exit codes documented: 0 at/above the
  threshold, 2 below, 1 input error with nothing on stdout. Human
  output unchanged by default.
- 6 more tests (44 total): JSON shape, per-boundary split, exit codes
  both ways, input-error and out-of-range threshold paths.

## [0.4.0] - 2026-12-15

### Added
- OpenCode session-store parser: `audit`/`preserve` accept
  `~/.local/share/opencode/opencode.db` directly (SQLite, opened
  read-only, never created). Both observed layouts: 1.x
  `message`/`part` (compaction part + `summary=true` assistant
  message) and 2.x `session_message` (`type=compaction` rows).
  Most recent session by default, `--session <id>` to pick one;
  synthetic/ignored parts and host rows are excluded from constraint
  extraction. Unknown SQLite schemas raise instead of guessing.
- 4 more tests (38 total) with synthetic v1/v2 store fixtures.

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
