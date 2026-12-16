"""Prevention loop: hooks that stop constraints being lost in the first place.

Claude Code hook contract (observed, versioned by fixture tests):
- PreCompact: hook stdout becomes preserve-instructions for the compaction
  summary (10k char cap); exit 2 blocks compaction.
- SessionStart with source "compact": hook stdout is injected into the
  fresh context, which is where dropped constraints get re-injected.

Other hosts without hook parity can use the same two commands manually or
from a wrapper script: `preserve` before compacting, `reinject` after.
"""

from __future__ import annotations

import json

from .extract import Constraint, extract_constraints
from .store import Store, reinjection_block
from .transcript import Transcript

PRESERVE_CAP = 10_000


def preserve_instructions(constraints: list[Constraint],
                          limit_chars: int = PRESERVE_CAP) -> str:
    """Instructions telling the compactor exactly what must survive.

    Rendered newest-first (reverse extraction order) so the cap drops the
    oldest constraints, not the most recently stated ones.
    """
    if not constraints:
        return ""
    header = ("When writing the compaction summary, preserve each of these "
              "user constraints verbatim, newest first; do not paraphrase "
              "or drop any:\n")
    lines, used, shown = [header], len(header), 0
    for c in reversed(constraints):
        line = f"- {c.text}\n"
        if used + len(line) > limit_chars:
            break
        lines.append(line)
        used += len(line)
        shown += 1
    if shown < len(constraints):
        lines.append(f"({len(constraints) - shown} further constraints are in "
                     "the compactionguard store and will be re-injected.)\n")
    return "".join(lines)


def precompact(transcript: Transcript, store: Store, source: str = "",
               *, limit_chars: int = PRESERVE_CAP) -> str:
    """Snapshot every constraint to the store, then emit preserve text."""
    constraints = extract_constraints(transcript.all_messages)
    store.add(constraints, source=source)
    return preserve_instructions(constraints, limit_chars=limit_chars)


def session_start(store: Store, *, limit_chars: int = PRESERVE_CAP) -> str:
    """Re-injection block for a post-compaction session start."""
    return reinjection_block(store.load(), limit_chars=limit_chars)


def claude_code_hook_config(transcript_glob_hint: str = "$CLAUDE_TRANSCRIPT") -> dict:
    """Settings snippet wiring both hooks (merge into ~/.claude/settings.json)."""
    return {
        "hooks": {
            "PreCompact": [{
                "hooks": [{
                    "type": "command",
                    "command": f"compactionguard preserve {transcript_glob_hint}",
                }],
            }],
            "SessionStart": [{
                "matcher": "compact",
                "hooks": [{
                    "type": "command",
                    "command": "compactionguard reinject",
                }],
            }],
        }
    }


def hook_config_json() -> str:
    return json.dumps(claude_code_hook_config(), indent=2)
