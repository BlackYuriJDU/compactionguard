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
`compact_boundary` records), generic `{"role", "content"}` JSONL, and
plain-text transcripts. Deterministic core, stdlib only, no API key.

**Local-only by design.** Transcripts can contain secrets. compactionguard
makes no network calls and uploads nothing; the store is a plain JSONL file
you own (`~/.compactionguard/store.jsonl`).

## 60-second demo

```bash
git clone https://github.com/aniketatgithub/compactionguard && cd compactionguard
python -m compactionguard demo   # simulated transcript, labelled as such; PyPI pending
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
compactionguard audit <transcript> --store --min-retention 0.8  # exit 2 below 80%
```

## Prevention loop (Claude Code)

```bash
compactionguard hooks   # prints the settings snippet to merge
```

This wires `preserve` to PreCompact (stdout becomes compaction-summary
instructions) and `reinject` to SessionStart(compact). Hosts without hook
parity can run the same two commands manually around a compaction.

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
  never silent.

## Honest limits

- Extraction is rule-based: it catches explicit rules and decisions, not
  every implied preference. An optional LLM extraction pass is on the
  roadmap; the deterministic core will always work offline.
- Overlap matching can misjudge a faithful paraphrase as mutated. The
  report shows overlap per constraint so you can judge.
- Host transcript formats are observed behaviour, not contracts; parsers
  are fixture-tested and skip unknown records instead of failing.

## Development

```bash
python3 -m unittest discover -s tests   # 21 tests, stdlib only
python3 -m compactionguard.demo
```

MIT licensed. Issues and anonymized transcript fixtures welcome.

## Related

- [shardeval](https://github.com/aniketatgithub/shardeval) — measure how much accuracy your evals lose when tasks arrive shard-by-shard
- [camelguard](https://github.com/aniketatgithub/camelguard) — plan-then-execute runtime so untrusted tool output cannot steer agent control flow
- [oncall-skills](https://github.com/aniketatgithub/oncall-skills) — change-safety checks for production changes, as agent skills + CI gate
