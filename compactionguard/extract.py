"""Deterministic constraint extraction from transcript messages.

A constraint is a typed record with provenance: the exact sentence the user
wrote, which turn it came from, and a stable content hash. Extraction is
deliberately conservative and rule-based so every result is reproducible and
auditable; an LLM pass can be layered on later, but the core never needs one.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

# Sentence-level signals that a user statement is meant to survive compaction.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("prohibition", re.compile(r"\b(never|do not|don't|must not|no longer|stop)\b", re.I)),
    ("requirement", re.compile(r"\b(always|must|make sure|ensure|required|only use|only ever)\b", re.I)),
    ("decision", re.compile(r"\b(we decided|decided to|going with|use .+ instead of|switch(ed)? to)\b", re.I)),
    ("preference", re.compile(r"\b(remember|prefer|from now on|going forward|note that)\b", re.I)),
    ("path", re.compile(r"(?<![\w.])(?:~|\.)?/[\w.\-]+(?:/[\w.\-]+)+")),
]

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_STOPWORDS = frozenset(
    "the a an and or to of in on for with is are be it this that you i we "
    "please just also when then than so as at by from into not no".split()
)


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def content_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode()).hexdigest()[:16]


def key_terms(text: str) -> set[str]:
    """Content-bearing tokens used for retention matching."""
    tokens = re.findall(r"[a-z0-9][a-z0-9_.\-/]*", normalize(text))
    return {t.strip(".-/") for t in tokens if t not in _STOPWORDS and len(t) > 2}


@dataclass(frozen=True)
class Constraint:
    text: str
    kind: str
    turn: int
    role: str = "user"
    hash: str = field(default="")

    def __post_init__(self) -> None:
        if not self.hash:
            object.__setattr__(self, "hash", content_hash(self.text))

    def to_dict(self) -> dict:
        return {"text": self.text, "kind": self.kind, "turn": self.turn,
                "role": self.role, "hash": self.hash}

    @classmethod
    def from_dict(cls, d: dict) -> "Constraint":
        return cls(text=d["text"], kind=d.get("kind", "requirement"),
                   turn=int(d.get("turn", 0)), role=d.get("role", "user"),
                   hash=d.get("hash", ""))


def extract_from_text(text: str, turn: int, role: str = "user") -> list[Constraint]:
    found: list[Constraint] = []
    seen: set[str] = set()
    for sentence in _SENTENCE_SPLIT.split(text):
        s = sentence.strip(" -*\t")
        if len(s) < 12 or len(s) > 400:
            continue
        for kind, pattern in _PATTERNS:
            if pattern.search(s):
                h = content_hash(s)
                if h not in seen:
                    seen.add(h)
                    found.append(Constraint(text=s, kind=kind, turn=turn, role=role))
                break
    return found


def extract_constraints(messages: list[dict]) -> list[Constraint]:
    """Extract from user turns only: constraints are what the user imposed.

    Assistant restatements are evidence of retention, not new constraints,
    so they are deliberately excluded here.
    """
    out: list[Constraint] = []
    seen: set[str] = set()
    for i, msg in enumerate(messages):
        if msg.get("role") != "user":
            continue
        for c in extract_from_text(msg.get("content", ""), turn=i):
            if c.hash not in seen:
                seen.add(c.hash)
                out.append(c)
    return out
