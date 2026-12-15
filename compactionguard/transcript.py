"""Host-agnostic transcript parsing.

Supported inputs:
- Claude Code session JSONL (~/.claude/projects/<project>/<session>.jsonl),
  including `compact_boundary` system records and the summary record that
  follows. Compaction does not rewrite the file, so pre-compaction messages
  remain available for audit and recovery.
- Codex CLI rollout JSONL (~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl):
  session_meta / response_item / event_msg / compacted records. The
  `compacted` record's payload.message is the summary; its
  replacement_history is deliberately not re-read (it repeats the
  summary and retained user turns, which would double-count
  constraints and fake retention).
- OpenCode session store (~/.local/share/opencode/opencode.db, SQLite,
  opened read-only): 1.x message/part tables (a user message carrying a
  `compaction` part, followed by an assistant message with summary=true)
  and 2.x session_message rows (type=compaction). The database holds
  every session; the most recently updated one is read unless a session
  id is given. Synthetic/ignored parts are host text, never constraints.
- Generic JSONL: one {"role": ..., "content": ...} object per line.
- Plain text with `user:` / `assistant:` turn markers.

Parsers are versioned by fixture tests; host formats are observed behaviour,
not documented contracts, so unknown record shapes are skipped, never fatal.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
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


# Codex injects host context as user-role messages. Those are not user
# constraints, and extracting from them would invent rules the user never
# gave, so known injected prefixes are dropped. Unknown shapes are kept:
# a missed filter costs a false constraint, a wrong filter loses a real one.
_CODEX_INJECTED_PREFIXES = (
    "<environment_context>",
    "<permissions instructions>",
    "<collaboration_mode>",
    "<user_instructions>",
    "# AGENTS.md instructions",
    "## AGENTS.md instructions",
)


def _codex_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") in (
                    "input_text", "output_text", "text"):
                parts.append(block.get("text", ""))
        return "\n".join(p for p in parts if p)
    return ""


def _is_codex_record(rec) -> bool:
    return isinstance(rec, dict) and rec.get("type") in (
        "session_meta", "response_item", "event_msg", "compacted",
        "turn_context") and isinstance(rec.get("payload"), dict)


def parse_codex_rollout(lines: list[str]) -> Transcript:
    records = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if _is_codex_record(rec):
            records.append(rec)
    # response_item messages are the canonical history; event_msg
    # user_message/agent_message duplicate them. Use event_msg only
    # when a rollout carries no response_item messages at all, so a
    # constraint is never counted twice.
    has_response_messages = any(
        rec["type"] == "response_item"
        and rec["payload"].get("type") == "message"
        and rec["payload"].get("role") in ("user", "assistant")
        for rec in records)
    segments: list[Segment] = [Segment()]
    for rec in records:
        payload = rec["payload"]
        if rec["type"] == "compacted":
            summary = payload.get("message")
            if isinstance(summary, str) and summary.strip():
                segments[-1].summary = summary.strip()
                segments[-1].trigger = "compacted"
                segments.append(Segment())
            continue
        role = text = None
        if has_response_messages:
            if rec["type"] == "response_item" \
                    and payload.get("type") == "message":
                role = payload.get("role")
                text = _codex_text(payload.get("content"))
        elif rec["type"] == "event_msg":
            if payload.get("type") == "user_message":
                role, text = "user", payload.get("message", "")
            elif payload.get("type") == "agent_message":
                role, text = "assistant", payload.get("message", "")
        if role not in ("user", "assistant") or not text:
            continue
        if role == "user" and text.lstrip().startswith(
                _CODEX_INJECTED_PREFIXES):
            continue
        segments[-1].messages.append({"role": role, "content": text})
    return Transcript(segments=segments, source_format="codex-rollout")


def _json_or_empty(raw) -> dict:
    try:
        value = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except (json.JSONDecodeError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _opencode_text_parts(parts) -> str:
    texts = []
    for part in parts or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text" and not part.get("synthetic") \
                and not part.get("ignored"):
            texts.append(part.get("text", ""))
    return "\n".join(t for t in texts if t)


def _finish_summary(segments: list[Segment], summary: str) -> None:
    if summary.strip():
        segments[-1].summary = summary.strip()
        segments[-1].trigger = "opencode-compaction"
        segments.append(Segment())


def _parse_opencode_v1(conn, session_id: str) -> Transcript:
    rows = conn.execute(
        "SELECT m.id, m.data FROM message m WHERE m.session_id = ? "
        "ORDER BY m.time_created, m.id", (session_id,)).fetchall()
    segments: list[Segment] = [Segment()]
    for message_id, raw in rows:
        message = _json_or_empty(raw)
        parts = [_json_or_empty(r[0]) for r in conn.execute(
            "SELECT data FROM part WHERE message_id = ? ORDER BY id", (message_id,))]
        if any(part.get("type") == "compaction" for part in parts):
            continue  # boundary marker; the summary message follows
        text = _opencode_text_parts(parts)
        if message.get("summary"):
            _finish_summary(segments, text)
            continue
        role = message.get("role")
        if role in ("user", "assistant") and text:
            segments[-1].messages.append({"role": role, "content": text})
    return Transcript(segments=segments, source_format="opencode")


def _parse_opencode_v2(conn, session_id: str) -> Transcript:
    rows = conn.execute(
        "SELECT type, data FROM session_message WHERE session_id = ? "
        "ORDER BY seq, time_created, id", (session_id,)).fetchall()
    segments: list[Segment] = [Segment()]
    for kind, raw in rows:
        data = _json_or_empty(raw)
        if kind == "compaction":
            summary = data.get("summary") or data.get("text") or \
                _opencode_text_parts(data.get("content"))
            _finish_summary(segments, summary if isinstance(summary, str) else "")
            continue
        if kind == "user":
            text = data.get("text") or _opencode_text_parts(data.get("content"))
        elif kind == "assistant":
            text = _opencode_text_parts(data.get("content")) or data.get("text", "")
        else:
            continue  # synthetic/system/shell/... is the host talking to itself
        if isinstance(text, str) and text:
            segments[-1].messages.append({"role": kind, "content": text})
    return Transcript(segments=segments, source_format="opencode")


def parse_opencode_db(path: str, session_id: str | None = None) -> Transcript:
    """Read one session from an OpenCode SQLite store, read-only.

    The schema is an internal, unstable format (observed, not a
    contract): unknown tables/rows are skipped, and a store with
    neither layout raises ValueError instead of guessing.
    """
    uri = "file:" + os.path.abspath(path) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "session_message" in tables:
            sid = session_id or _latest_session(conn, "session_message")
            if sid and conn.execute(
                    "SELECT 1 FROM session_message WHERE session_id = ? LIMIT 1",
                    (sid,)).fetchone():
                return _parse_opencode_v2(conn, sid)
        if {"message", "part"} <= tables:
            sid = session_id or _latest_session(conn, "message")
            if sid:
                return _parse_opencode_v1(conn, sid)
        raise ValueError(
            f"{path} has no OpenCode session tables "
            "(expected session_message or message/part)")
    finally:
        conn.close()


def _latest_session(conn, table: str) -> str | None:
    row = conn.execute(
        f"SELECT session_id FROM {table} "  # table name is a fixed literal
        "ORDER BY time_created DESC LIMIT 1").fetchone()
    return row[0] if row else None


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
        # Codex first: its payloads also contain "message", which would
        # otherwise route a rollout to the Claude Code parser.
        for ln in jsonl[:50]:
            try:
                if _is_codex_record(json.loads(ln)):
                    return parse_codex_rollout(lines)
            except json.JSONDecodeError:
                continue
        if any('"compact_boundary"' in ln or '"message"' in ln for ln in jsonl[:50]):
            return parse_claude_code(lines)
        return parse_generic_jsonl(lines)
    return parse_plain_text(text)


def load_transcript(path: str, session_id: str | None = None) -> Transcript:
    with open(path, "rb") as f:
        magic = f.read(16)
    if magic.startswith(b"SQLite format 3"):
        return parse_opencode_db(path, session_id=session_id)
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_transcript(f.read())
