"""Deterministic transcript anonymization for shareable fixtures.

Real transcript fixtures are how parser support stays honest, but
transcripts contain secrets and paths, so nobody can just attach one.
`anonymize` rewrites the raw transcript text in place: emails, URLs,
filesystem paths, and long hex/base64/credential tokens are replaced by
stable placeholders (`<email-1>`, `<url-1>`, `<path-1>`, `<token-1>`).
The same original value always maps to the same placeholder within one
run, so cross-references in the transcript stay readable.

Structure is preserved on purpose: roles, compaction boundaries, record
shapes, and constraint-bearing sentence wording survive, so the output
parses back through `parse_transcript` with the same source format and
compaction count, and a constraint that survived anonymization is still
extracted. Redaction is regex-based and local-only; it is a best-effort
scrub for sharing, not a guarantee — review the output before posting.
"""

from __future__ import annotations

import re
from collections import Counter

# Order matters: URLs and emails first (they contain path-like and
# token-like substrings), credential shapes before generic long tokens,
# paths before bare hex (paths can end in a hex-looking segment).
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("url", re.compile(r"https?://[^\s\"'<>)\]}]+")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    # Well-known credential shapes.
    ("token", re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|"
        r"github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|"
        r"xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,})\b")),
    ("token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}")),
    # UUIDs (session ids) before generic hex.
    ("token", re.compile(
        r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")),
    # Windows paths, then home/absolute unix paths with >=2 segments,
    # then ~/... and relative paths with a file-like final segment.
    ("path", re.compile(r"[A-Za-z]:\\(?:[^\s\"'<>|]+)")),
    ("path", re.compile(r"(?<![\w~])/(?:[\w.@+-]+/)+[\w.@+-]*")),
    ("path", re.compile(r"~/(?:[\w.@+-]+/)*[\w.@+-]+")),
    ("path", re.compile(
        r"(?<![\w./-])(?:[\w.@+-]+/)+[\w.@+-]+\."
        r"(?:py|js|ts|tsx|json|jsonl|md|txt|ya?ml|toml|sh|go|rs|java|"
        r"c|cpp|h|html|css|sql|log)\b")),
    # Long hex (>=24) and long base64-ish tokens (>=32, mixed classes so
    # ordinary long words and constraint wording are not eaten).
    ("token", re.compile(r"\b[0-9a-fA-F]{24,}\b")),
    ("token", re.compile(
        r"\b(?=[A-Za-z0-9+/=_-]{32,}\b)"
        r"(?=.*[a-z])(?=.*[A-Z])(?=.*[0-9])[A-Za-z0-9+/=_-]{32,}\b")),
]


def anonymize_text(text: str) -> tuple[str, Counter]:
    """Return (anonymized text, counts by placeholder kind)."""
    seen: dict[tuple[str, str], str] = {}
    counts: Counter = Counter()

    def placeholder(kind: str, value: str) -> str:
        key = (kind, value)
        if key not in seen:
            counts[kind] += 1
            seen[key] = f"<{kind}-{counts[kind]}>"
        return seen[key]

    out = text
    for kind, pattern in _PATTERNS:
        out = pattern.sub(lambda m, k=kind: placeholder(k, m.group(0)), out)
    return out, counts
