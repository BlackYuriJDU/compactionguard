"""Host-agnostic transcript parsing.

Supported inputs:
- Claude Code session JSONL (~/.claude/projects/<project>/<session>.jsonl),
  including `compact_boundary` system records and the summary record that
  follows. Compaction does not rewrite the file, so pre-compaction messages
  remain available for audit and recovery.
- Generic JSONL: one {"role": ..., "content": ...} object per line
  (Codex/opencode exports and hand-rolled logs fit this shape).
- Plain text with `user:` / `assistant:` turn markers.

Parsers are versioned by fixture tests; host formats are observed behaviour,
not documented contracts, so unknown record shapes are skipped, never fatal.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field


@dataclass
class Segment:
    """Messages before one compaction, plus the summary that replaced them."""

    messages: list[dict] = field(default_factory=list)
    summary: str | None = None
    trigger: str | None = None
    pre_tokens: int | None = None
    post_tokens: int | None = None


@dataclass
class Transcript:
    segments: list[Segment]
    source_format: str

    @property
    def all_messages(self) -> list[dict]:
        out: list[dict] = []
        for seg in self.segments:
            out.extend(seg.messages)
        return out

    @property
    def compactions(self) -> list[Segment]:
        return [s for s in self.segments if s.summary is not None]


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return ""


def parse_claude_code(lines: list[str]) -> Transcript:
    segments: list[Segment] = [Segment()]
    pending_summary = False
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("type") == "system" and rec.get("subtype") == "compact_boundary":
            meta = rec.get("compactMetadata") or {}
            segments[-1].trigger = meta.get("trigger")
            segments[-1].pre_tokens = meta.get("preTokens")
            segments[-1].post_tokens = meta.get("postTokens")
            pending_summary = True
            continue
        msg = rec.get("message")
        if isinstance(msg, dict) and msg.get("role") in ("user", "assistant"):
            text = _text_of(msg.get("content"))
            if pending_summary and msg["role"] == "user" and segments[-1].summary is None:
                segments[-1].summary = text
                pending_summary = False
                segments.append(Segment())
                continue
            if text:
                segments[-1].messages.append({"role": msg["role"], "content": text})
    return Transcript(segments=segments, source_format="claude-code")


def parse_generic_jsonl(lines: list[str]) -> Transcript:
    segments: list[Segment] = []
    seg = Segment()
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("type") == "compaction" or "summary" in rec and rec.get("role") == "system":
            seg.summary = _text_of(rec.get("summary") or rec.get("content"))
            seg.trigger = rec.get("trigger")
            segments.append(seg)
            seg = Segment()
            continue
        role = rec.get("role")
        if role in ("user", "assistant"):
            text = _text_of(rec.get("content"))
            if text:
                seg.messages.append({"role": role, "content": text})
    segments.append(seg)
    return Transcript(segments=segments, source_format="generic-jsonl")


def parse_plain_text(text: str) -> Transcript:
    segments: list[Segment] = []
    seg = Segment()
    current: dict | None = None
    marker = re.compile(r"^(user|assistant|system)\s*:\s*(.*)$", re.I)
    for line in text.splitlines():
        m = marker.match(line)
        if m:
            role, rest = m.group(1).lower(), m.group(2)
            if role == "system" and rest.lower().startswith("compaction summary"):
                seg.summary = rest.split(":", 1)[-1].strip()
                segments.append(seg)
                seg = Segment()
                current = None
                continue
            current = {"role": role, "content": rest}
            if role in ("user", "assistant"):
                seg.messages.append(current)
        elif current is not None:
            current["content"] += "\n" + line
    segments.append(seg)
    return Transcript(segments=segments, source_format="plain-text")


def parse_transcript(text: str) -> Transcript:
    lines = text.splitlines()
    jsonl = [ln for ln in lines if ln.strip().startswith("{")]
    if jsonl and len(jsonl) >= max(1, len([ln for ln in lines if ln.strip()]) // 2):
        if any('"compact_boundary"' in ln or '"message"' in ln for ln in jsonl[:50]):
            return parse_claude_code(lines)
        return parse_generic_jsonl(lines)
    return parse_plain_text(text)


def load_transcript(path: str) -> Transcript:
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_transcript(f.read())
