"""Find the last assistant message of a kiro-cli V3 session.

The Stop hook's stdin carries only session_id and cwd, so the text comes from the
session log kiro-cli writes before the hook fires:

    ~/.kiro/sessions/<workspace-hash>/<session_id>/messages.jsonl

Each line is {"id", "timestamp", "payload": {"type": "assistant", "content": ...}}.
"""

import json
from pathlib import Path
from typing import Optional

from aftertone_kiro.paths import kiro_sessions_dir

TAIL_BYTES = 512 * 1024


class AssistantMessage:
    __slots__ = ("id", "content", "timestamp")

    def __init__(self, id: str, content: str, timestamp: str) -> None:
        self.id = id
        self.content = content
        self.timestamp = timestamp


def messages_file(session_id: str, sessions_dir: Optional[Path] = None) -> Optional[Path]:
    base = sessions_dir or kiro_sessions_dir()
    if not session_id or "/" in session_id or session_id in (".", ".."):
        return None
    if not base.is_dir():
        return None
    # One glob over the workspace-hash dirs; ~1.5k entries is still milliseconds.
    for candidate in base.glob(f"*/{session_id}/messages.jsonl"):
        if candidate.is_file():
            return candidate
    return None


def _tail_lines(path: Path, max_bytes: int = TAIL_BYTES) -> list:
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        start = max(0, size - max_bytes)
        fh.seek(start)
        data = fh.read()
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if start > 0 and lines:
        lines = lines[1:]  # first line may be a partial record
    return lines


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                t = item.get("text")
                if isinstance(t, str):
                    parts.append(t)
        return "\n".join(parts)
    if isinstance(content, dict):
        t = content.get("text")
        return t if isinstance(t, str) else ""
    return ""


def last_assistant_message(path: Path) -> Optional[AssistantMessage]:
    try:
        lines = _tail_lines(path)
    except OSError:
        return None
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        payload = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(payload, dict) or payload.get("type") != "assistant":
            continue
        text = _content_text(payload.get("content")).strip()
        if not text:
            continue
        return AssistantMessage(
            id=str(row.get("id") or ""),
            content=text,
            timestamp=str(row.get("timestamp") or ""),
        )
    return None
