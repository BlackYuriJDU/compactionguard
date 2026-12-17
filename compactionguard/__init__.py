"""compactionguard: never lose a constraint to context compaction.

Prevention loop for coding agents: extract the constraints, decisions and
do/don't rules from a session transcript, emit preserve-instructions before
compaction, keep a recoverable local store of anything compaction dropped,
and re-inject it after. The audit report is the proof surface.

Local-only by design: transcripts never leave the machine. No network calls,
no API key required for the deterministic core.
"""

__version__ = "0.16.1"
