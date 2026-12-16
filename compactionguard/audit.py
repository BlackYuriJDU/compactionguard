"""Pre/post-compaction audit: retained / dropped / mutated constraints.

Matching is deterministic key-term overlap between each extracted constraint
and the compaction summary (plus any post-compaction messages, where a
restated constraint also counts as retained). Thresholds are published
constants, not tuned per run, so scores are reproducible from fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .extract import Constraint, extract_constraints, key_terms
from .transcript import Transcript

RETAINED_AT = 0.6   # >=60% of key terms present: retained
MUTATED_AT = 0.3    # 30-60%: partially present, treat as mutated


@dataclass
class Finding:
    constraint: Constraint
    status: str  # retained | mutated | dropped
    overlap: float


def _finding_dict(f: Finding) -> dict:
    return {
        "text": f.constraint.text,
        "kind": f.constraint.kind,
        "turn": f.constraint.turn,
        "status": f.status,
        "overlap": round(f.overlap, 4),
    }


@dataclass
class CompactionAudit:
    """One compaction boundary: every constraint seen so far vs its summary."""

    index: int  # 1-based, in transcript order
    findings: list[Finding] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.findings)

    def count(self, status: str) -> int:
        return sum(1 for f in self.findings if f.status == status)

    @property
    def retention(self) -> float:
        if not self.findings:
            return 1.0
        return self.count("retained") / len(self.findings)

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "total": self.total,
            "retained": self.count("retained"),
            "mutated": self.count("mutated"),
            "dropped": self.count("dropped"),
            "retention": round(self.retention, 4),
            "dropped_constraints": [
                _finding_dict(f) for f in self.findings if f.status != "retained"
            ],
        }


@dataclass
class AuditReport:
    findings: list[Finding] = field(default_factory=list)
    compactions: int = 0
    per_compaction: list[CompactionAudit] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.findings)

    def count(self, status: str) -> int:
        return sum(1 for f in self.findings if f.status == status)

    @property
    def retention(self) -> float:
        """Fraction fully retained. 1.0 when there is nothing to lose."""
        if not self.findings:
            return 1.0
        return self.count("retained") / len(self.findings)

    @property
    def dropped(self) -> list[Constraint]:
        return [f.constraint for f in self.findings if f.status != "retained"]

    def to_dict(self, source_format: str | None = None,
                min_retention: float | None = None) -> dict:
        """Machine-readable report for CI/scripting (audit --json).

        Overall findings carry the worst status per constraint across all
        boundaries; per_compaction shows each boundary on its own, so a
        constraint lost at compaction 2 is distinguishable from one lost
        at compaction 1.
        """
        return {
            "format": source_format,
            "compactions": self.compactions,
            "per_compaction": [c.to_dict() for c in self.per_compaction],
            "totals": {
                "total": self.total,
                "retained": self.count("retained"),
                "mutated": self.count("mutated"),
                "dropped": self.count("dropped"),
            },
            "retention": round(self.retention, 4),
            "min_retention": min_retention,
            "passed": (None if min_retention is None
                       else self.retention >= min_retention),
            "dropped_constraints": [
                _finding_dict(f) for f in self.findings if f.status != "retained"
            ],
        }

    def render(self) -> str:
        lines = [
            f"compactions audited: {self.compactions}",
            f"constraints found:   {self.total}",
            f"retained: {self.count('retained')}  "
            f"mutated: {self.count('mutated')}  "
            f"dropped: {self.count('dropped')}",
            f"retention: {self.retention:.0%}",
        ]
        for status in ("dropped", "mutated"):
            items = [f for f in self.findings if f.status == status]
            if items:
                lines.append(f"\n{status.upper()}:")
                for f in items:
                    lines.append(f"  [{f.constraint.kind} turn {f.constraint.turn}] "
                                 f"{f.constraint.text} (overlap {f.overlap:.0%})")
        return "\n".join(lines)


def classify(constraint: Constraint, surviving_text: str) -> Finding:
    terms = key_terms(constraint.text)
    if not terms:
        return Finding(constraint, "retained", 1.0)
    surviving = key_terms(surviving_text)
    overlap = len(terms & surviving) / len(terms)
    if overlap >= RETAINED_AT:
        status = "retained"
    elif overlap >= MUTATED_AT:
        status = "mutated"
    else:
        status = "dropped"
    return Finding(constraint, status, overlap)


def audit_transcript(transcript: Transcript) -> AuditReport:
    """Audit every compaction boundary in the transcript.

    Constraints accumulate across segments: a constraint stated before the
    first compaction must survive every later summary too, so each boundary
    is checked against all constraints seen up to that point, and the worst
    status per constraint wins.
    """
    report = AuditReport(compactions=len(transcript.compactions))
    seen: dict[str, Constraint] = {}
    worst: dict[str, Finding] = {}
    rank = {"retained": 0, "mutated": 1, "dropped": 2}
    offset = 0
    for seg in transcript.segments:
        for c in extract_constraints(seg.messages):
            seen.setdefault(c.hash, Constraint(c.text, c.kind, c.turn + offset))
        offset += len(seg.messages)
        if seg.summary is None:
            continue
        boundary = CompactionAudit(index=len(report.per_compaction) + 1)
        for c in sorted(seen.values(), key=lambda c: c.turn):
            f = classify(c, seg.summary)
            boundary.findings.append(f)
            prev = worst.get(c.hash)
            if prev is None or rank[f.status] > rank[prev.status]:
                worst[c.hash] = f
        report.per_compaction.append(boundary)
    if not worst and seen:
        # No compaction yet: everything is trivially retained. Report it so
        # `preserve`/`audit` on a live session still shows what is at stake.
        worst = {h: Finding(c, "retained", 1.0) for h, c in seen.items()}
    report.findings = sorted(worst.values(), key=lambda f: f.constraint.turn)
    return report
