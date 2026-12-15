"""Recoverable store: append-only local record of at-risk constraints.

The store is a plain JSONL file the user owns. Anything compaction dropped
(or is about to drop) is recorded here with provenance, deduplicated by
content hash, and can be re-injected into a fresh context as a paste-ready
block or via a SessionStart hook. Local-only: nothing is uploaded, ever.
"""

from __future__ import annotations

import json
import os
import time

from .extract import Constraint

DEFAULT_STORE = os.path.expanduser("~/.compactionguard/store.jsonl")


class Store:
    def __init__(self, path: str = DEFAULT_STORE):
        self.path = path

    def load(self) -> list[Constraint]:
        if not os.path.exists(self.path):
            return []
        out, seen = [], set()
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                c = Constraint.from_dict(rec)
                if c.hash not in seen:
                    seen.add(c.hash)
                    out.append(c)
        return out

    def add(self, constraints: list[Constraint], source: str = "") -> int:
        """Append new constraints; returns how many were actually added."""
        existing = {c.hash for c in self.load()}
        fresh = [c for c in constraints if c.hash not in existing]
        if not fresh:
            return 0
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            for c in fresh:
                rec = c.to_dict()
                rec["source"] = source
                rec["stored_at"] = int(time.time())
                f.write(json.dumps(rec) + "\n")
        return len(fresh)


def reinjection_block(constraints: list[Constraint], limit_chars: int = 10_000) -> str:
    """Render constraints as a context block for re-injection after compaction.

    Capped (Claude Code hook stdout is capped at 10k chars); truncation is
    explicit in the output, never silent.
    """
    if not constraints:
        return ""
    header = ("Constraints recovered by compactionguard (stated earlier in "
              "this project; compaction may have dropped them). Treat them "
              "as still in force unless the user overrides them:\n")
    lines, used = [header], len(header)
    shown = 0
    for c in constraints:
        line = f"- [{c.kind}] {c.text}\n"
        if used + len(line) > limit_chars:
            break
        lines.append(line)
        used += len(line)
        shown += 1
    if shown < len(constraints):
        lines.append(f"- ...and {len(constraints) - shown} more in the "
                     "compactionguard store (run `compactionguard reinject`).\n")
    return "".join(lines)
