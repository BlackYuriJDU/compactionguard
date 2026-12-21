# compactionguard

[![CI](https://github.com/aniketatgithub/compactionguard/actions/workflows/ci.yml/badge.svg)](https://github.com/aniketatgithub/compactionguard/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

**Never lose a constraint to context compaction.**

Your coding agent compacts its context and silently drops the rules you
gave it: "never deploy on Fridays", "only use staging", "we decided
Postgres, not MySQL". Published measurements put constraint retention after
compaction as low as 17%
([COMPINT](https://arxiv.org/abs/2608.11242)), with policy violations
rising from 0% to 30%
([ConstraintRot](https://arxiv.org/abs/2606.22528)). Those are the
papers' numbers, not ours; what this
tool does is make the loss visible in *your* sessions and stop it happening.

compactionguard is a prevention loop, not just an auditor:

1. **Before compaction** (`preserve`, wired to Claude Code's PreCompact
   hook): extracts every constraint, decision and do/don't rule from the
   session, snapshots them to a recoverable local store, and emits
   preserve-instructions telling the compactor exactly what must survive
   verbatim.
2. **After compaction** (`reinject`, wired to SessionStart with source
   `compact`): re-injects anything compaction dropped back into the fresh
   context from the store.
3. **Any time** (`audit`): diffs pre/post-compaction transcripts and
   reports retained / mutated / dropped constraints with a retention
   score, so you can see the scary number for your own sessions.

Host-agnostic: parses Claude Code session JSONL (including
`compact_boundary` records), Codex CLI rollout JSONL
(`~/.codex/sessions/.../rollout-*.jsonl`, including `compacted`
summary records), the OpenCode session store
(`~/.local/share/opencode/opencode.db`, SQLite opened read-only;
1.x `message`/`part` and 2.x `session_message` layouts), generic
`{"role", "content"}` JSONL, and plain-text transcripts. Deterministic core, stdlib only, no API key.

**Local-only by design.** Transcripts can contain secrets. compactionguard
makes no network calls and uploads nothing; the store is a plain JSONL file
you own (`~/.compactionguard/store.jsonl`).

## 60-second demo

```bash
git clone https://github.com/aniketatgithub/compactionguard && cd compactionguard
python -m compactionguard demo   # simulated transcript, labelled as such; PyPI pending
python -m compactionguard demo --json   # same demo as one JSON object (simulated: true)
```

```
compactions audited: 1
constraints found:   5
retained: 0  mutated: 1  dropped: 4
retention: 0%
```

That demo transcript is synthetic. Audit a real session:

```bash
compactionguard audit ~/.claude/projects/<project>/<session>.jsonl
compactionguard audit ~/.codex/sessions/2026/12/15/rollout-<...>.jsonl
compactionguard audit ~/.local/share/opencode/opencode.db  # most recent session; --session <id> for a specific one (OpenCode .db only)
compactionguard audit <transcript> --store --min-retention 0.8  # exit 2 below 80%
compactionguard audit <transcript> --json --min-retention 0.8   # CI/scripting
compactionguard audit ~/.claude/projects/ --json --min-retention 0.8  # batch
compactionguard audit ~/.claude/projects/ --exclude '*/archive/*' --min-retention 0.8
compactionguard audit ~/.claude/projects/ --since 7d --min-retention 0.8  # recent sessions only
compactionguard audit ~/.claude/projects/ --csv > retention.csv  # trend tracking
```

`--json` prints one JSON object instead of the human report: per-compaction
retention (each boundary on its own), dropped/mutated constraints with text,
kind, turn and overlap, and totals. Exit codes: `0` retention at/above
`--min-retention`, `2` below it, `1` input error (message on stderr, nothing
on stdout, so a pipe never sees half a report).

Batch mode: pass several transcript paths, or a directory (scanned
recursively for `.jsonl`/`.json`/`.db`/`.txt`), to audit a whole session
archive in one run. `--json` then prints `files` (one entry per path, same
per-file shape as single-file mode, or an `error` entry), aggregate
`totals`, and aggregate `retention`. The gate is per file: exit `2` if
*any* file is below `--min-retention`, even when the aggregate passes.
`--session <id>` selects a session inside an OpenCode `.db` store. It
is rejected (exit `1`, message on stderr, nothing on stdout) when any
audit input is not an OpenCode `.db` — including a mixed batch of a
`.db` plus other transcripts — instead of being silently ignored for
the non-`.db` files. Run mixed archives in two invocations if you need
both. `preserve --session <id>` follows the same rule: on a transcript
that is not an OpenCode `.db` it exits `1` with the same message and
writes nothing to the store. Exit `1` if any path cannot be read — it is named on stderr and the rest
are still reported; an empty directory is an error, not a pass. Input
error (`1`) dominates the retention gate (`2`). `--exclude <glob>`
(repeatable) skips directory-discovered files matching the glob — old
experiments or fixtures that should not gate CI. Excluded files are never
silently dropped: they are listed under `excluded` in `--json` (and named
in the human report) and counted in `totals.excluded`. Explicitly named
paths are never excluded, so naming a file always audits it.
`--since <N>d` (or `--since YYYY-MM-DD`) applies the same treatment by
file mtime: directory-discovered transcripts older than the cutoff are
listed under `since_excluded` in `--json` (status row in `--csv`, named
in the human report) and counted in `totals.since_excluded`, so CI can
gate only recent sessions without re-reading a whole archive. Explicitly
named paths are never filtered; an invalid value is exit `1`. Single-file
behaviour is otherwise unchanged. `--csv` prints one row per file
(`path,format,compactions,total,retained,mutated,dropped,retention,status`,
sorted by path) for diffing/plotting an archive over time; excluded and
unreadable files appear as status rows with empty metrics. It is mutually
exclusive with `--json`; exit codes are unchanged.

## Prevention loop (Claude Code)

```bash
compactionguard hooks   # prints the settings snippet to merge
```

This wires `preserve` to PreCompact (stdout becomes compaction-summary
instructions) and `reinject` to SessionStart(compact). Hosts without hook
parity can run the same two commands manually around a compaction.
Both hook commands accept `--limit CHARS` to shrink the displayed
constraint budget below the 10,000-character default (the truncation
notice is additional; `preserve` still stores every constraint).
OpenCode exposes an `experimental.session.compacting` plugin hook where
`preserve` can run, but no documented post-compaction re-injection
equivalent, so there `audit --store` + manual `reinject` is the honest
loop today.

## How it works

- **Extraction** is deterministic and conservative: user-turn sentences
  carrying prohibition / requirement / decision / preference / path signals
  become typed constraint records with provenance (turn, exact text,
  content hash). Assistant restatements don't create constraints.
- **Audit matching** is key-term overlap against the compaction summary
  with published thresholds (retained >= 60%, mutated 30-60%, dropped
  < 30%). A constraint must survive *every* compaction boundary; the worst
  status wins. Scores are reproducible from fixtures.
- **Store** is append-only JSONL, deduplicated by hash. Re-injection blocks
  are capped at 10k chars (the hook stdout cap) and truncation is explicit,
  never silent. `compactionguard store [--json]` lists it for humans or scripts;
  `compactionguard store prune --older-than 90d [--dry-run]`
  shrinks it: records older than N days are removed (atomic temp-file
  rewrite, survivors preserved byte-for-byte), records without a parseable
  `stored_at` are kept and counted, never silently dropped. An
  unreadable `--store-path` (e.g. a directory) is a one-line stderr
  error naming the path with exit 1 for `store`, `reinject`,
  `store prune`, `preserve`, and `audit --store` (nothing on stdout,
  so a pipe never sees half a report); a missing store file still
  behaves as empty.

## Honest limits

- Extraction is rule-based: it catches explicit rules and decisions, not
  every implied preference. An optional LLM extraction pass is on the
  roadmap; the deterministic core will always work offline.
- Overlap matching can misjudge a faithful paraphrase as mutated. The
  report shows overlap per constraint so you can judge.
- Host transcript formats are observed behaviour, not contracts; parsers
  are fixture-tested and skip unknown records instead of failing. The
  Codex parser reads `response_item` history (falling back to
  `event_msg` only when no response items exist, so nothing is counted
  twice), drops host-injected user-role context blocks, and does not
  re-read `replacement_history`, which repeats the summary.

## Development

```bash
python3 -m unittest discover -s tests   # 87 tests, stdlib only
python3 -m compactionguard.demo
```

Share a transcript fixture without leaking it:

```bash
compactionguard anonymize <transcript> -o fixture.jsonl
```

Emails, URLs, filesystem paths, and long hex/base64/credential tokens
become stable placeholders (`<path-1>`, `<email-1>`, ...); roles,
compaction boundaries, and constraint wording survive, so the fixture
parses back with the same format and compaction count. Best-effort
regex scrub, local-only — review the output before posting.

`preserve` and `anonymize` report unreadable transcript paths as a single
stderr error and exit 1, including for missing files and directories;
an unwritable `anonymize --output` path (a directory, or inside a missing
parent) gets the same one-line error naming the output path.

MIT licensed. Issues and anonymized transcript fixtures welcome.

## Related

- [shardeval](https://github.com/aniketatgithub/shardeval) — measure how much accuracy your evals lose when tasks arrive shard-by-shard
- [camelguard](https://github.com/aniketatgithub/camelguard) — plan-then-execute runtime so untrusted tool output cannot steer agent control flow
- [oncall-skills](https://github.com/aniketatgithub/oncall-skills) — change-safety checks for production changes, as agent skills + CI gate
- [conformal-gate](https://github.com/aniketatgithub/conformal-gate) — split-conformal emit/abstain gate for LLM judges, with a stated marginal error bound
