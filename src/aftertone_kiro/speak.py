"""Turn an assistant reply into a /say payload and send it to the Aftertone daemon."""

import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Optional

from aftertone_kiro.config import cfg_float, cfg_int, truthy
from aftertone_kiro.paths import daemon_port_file

DEFAULT_PORT = 8765

_OPEN_SPOKEN_TAG = re.compile(r"<spoken_summary(?:\s[^>]*)?>", re.IGNORECASE)
_CLOSE_SPOKEN_TAG = re.compile(r"</spoken_summary>", re.IGNORECASE)

_MD_RULES = [
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"`{1,3}([^`]*)`{1,3}"), r"\1"),
    (re.compile(r"!\[[^\]]*\]\([^)]*\)"), " "),
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), r"\1"),
    (re.compile(r"<[^>]{1,40}>"), " "),
    (re.compile(r"^\s{0,3}#{1,6}\s*", re.M), ""),
    (re.compile(r"[*_~>|]+"), ""),
]


def extract_spoken_summary(text: str) -> Optional[str]:
    """Return the body of the LAST <spoken_summary>…</spoken_summary> block, or None."""
    close_match = None
    for m in _CLOSE_SPOKEN_TAG.finditer(text):
        close_match = m
    if close_match is None:
        return None
    open_match = None
    for m in _OPEN_SPOKEN_TAG.finditer(text, 0, close_match.start()):
        open_match = m
    if open_match is None:
        return None
    body = text[open_match.end() : close_match.start()].strip()
    return body or None


def strip_markdown(text: str) -> str:
    for rx, rep in _MD_RULES:
        text = rx.sub(rep, text)
    return re.sub(r"\s+", " ", text).strip()


def first_sentences(text: str, n: int) -> str:
    body = strip_markdown(text)
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", body) if p.strip()]
    return " ".join(parts[:n]).strip()


def cap_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    # Prefer ending on a sentence boundary when one is reasonably close.
    m = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if m >= max_chars // 2:
        return cut[: m + 1].strip()
    return cut.rstrip() + "…"


def in_quiet_hours(
    spec: str,
    now: Optional[datetime] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    source = os.environ if env is None else env
    if (source.get("SPEAK_SUMMARY_IGNORE_QUIET") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return False
    spec = (spec or "").strip()
    if not spec or "-" not in spec:
        return False
    try:
        a, b = spec.split("-", 1)
        ah, am = (int(x) for x in a.split(":"))
        bh, bm = (int(x) for x in b.split(":"))
    except ValueError:
        return False
    now = now or datetime.now()
    cur = now.hour * 60 + now.minute
    start, end = ah * 60 + am, bh * 60 + bm
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


def tag_only(cfg: dict) -> bool:
    mode = str(cfg.get("summary_mode", "") or "").strip().lower()
    if mode:
        return mode == "tag_only"
    return truthy(cfg.get("only_speak_spoken_summary"), True)


def build_speech_text(reply: str, cfg: dict) -> Optional[str]:
    """What to speak for this reply, or None to stay silent."""
    spoken = extract_spoken_summary(reply)
    if spoken is not None:
        text = strip_markdown(spoken)
        limit = cfg_int(cfg, "spoken_summary_max_chars", 360, 40, 2000)
    elif tag_only(cfg):
        return None
    else:
        n = cfg_int(cfg, "heuristic_max_sentences", 2, 1, 3)
        text = first_sentences(reply, n)
        limit = cfg_int(cfg, "max_chars", 2000, 40, 4000)
    min_chars = cfg_int(cfg, "min_chars", 5, 1, 200)
    if len(text) < min_chars:
        return None
    return cap_text(text, limit)


def say_payload(text: str, cfg: dict) -> dict:
    mode = str(cfg.get("mode", "queue") or "queue").lower()
    return {
        "text": text,
        "totalStep": cfg_int(cfg, "total_step", 8, 1, 32),
        "speed": cfg_float(cfg, "speed", 1.0, 0.5, 3.0),
        "lang": str(cfg.get("lang", "en") or "en"),
        "mode": mode if mode in ("queue", "interrupt") else "queue",
        "source": "kiro-cli",
    }


def daemon_port(root: Path, cfg: dict) -> int:
    port = cfg_int(cfg, "port", DEFAULT_PORT, 1, 65535)
    pf = daemon_port_file(root)
    if pf.is_file():
        try:
            port = int(pf.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass
    return port


def daemon_health_url(base_url: str, timeout: float = 2.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/healthz", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def daemon_health(port: int, timeout: float = 2.0) -> Optional[dict]:
    return daemon_health_url(f"http://127.0.0.1:{port}", timeout=timeout)


def post_say_url(
    base_url: str,
    payload: dict,
    timeout: float = 8.0,
    headers: Optional[Mapping[str, str]] = None,
) -> tuple:
    """POST /say to `base_url`. Returns (http_status, response_json_or_None)."""
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/say",
        data=body,
        headers=req_headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        try:
            data = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            data = None
        return resp.status, data


def post_say(
    port: int,
    payload: dict,
    timeout: float = 8.0,
    headers: Optional[Mapping[str, str]] = None,
) -> tuple:
    """POST /say. Returns (http_status, response_json_or_None). Raises on connection failure."""
    return post_say_url(f"http://127.0.0.1:{port}", payload, timeout=timeout, headers=headers)
