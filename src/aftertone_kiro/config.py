"""Read Aftertone's shared speak_summary.toml and this adapter's own state.json."""

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from aftertone_kiro.paths import shared_config_path, state_file

try:  # Python 3.11+
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover - Debian 11 / Python 3.9-3.10
    tomllib = None  # type: ignore[assignment]

_KV = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*=\s*(.+?)\s*$")

MAX_SESSIONS = 64
SESSION_MODES = ("all", "allowlist")


def _coerce(raw: str) -> Any:
    raw = raw.strip()
    if raw[:1] in ('"', "'"):
        quote = raw[0]
        end = raw.find(quote, 1)
        return raw[1:end] if end > 0 else raw.strip(quote)
    raw = raw.split("#", 1)[0].strip()
    low = raw.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def _parse_toml_fallback(text: str) -> dict:
    """Flat key=value reader for the simple TOML Aftertone writes (no tables needed)."""
    cfg: dict = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or line.lstrip().startswith("["):
            continue
        m = _KV.match(line)
        if m:
            cfg[m.group(1)] = _coerce(m.group(2))
    return cfg


def load_shared_config(root: Path) -> dict:
    path = shared_config_path(root)
    if not path.is_file():
        return {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    if tomllib is not None:
        try:
            return tomllib.loads(text)
        except Exception:  # noqa: BLE001 - fall through to the forgiving reader
            pass
    return _parse_toml_fallback(text)


def truthy(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def cfg_int(cfg: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(cfg.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def cfg_float(cfg: dict, key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(cfg.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


# --- adapter state --------------------------------------------------------


def default_state() -> dict:
    return {
        "enabled": True,
        "session_mode": "allowlist",
        "sessions": [],
        "last_spoken": {},
        "updated": 0.0,
    }


def load_state() -> dict:
    path = state_file()
    state = default_state()
    if not path.is_file():
        return state
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return state
    if not isinstance(data, dict):
        return state
    state["enabled"] = truthy(data.get("enabled"), True)
    mode = str(data.get("session_mode", "allowlist")).strip().lower()
    state["session_mode"] = mode if mode in SESSION_MODES else "allowlist"
    raw = data.get("sessions")
    if isinstance(raw, list):
        seen: set = set()
        out = []
        for sid in raw:
            s = str(sid).strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        state["sessions"] = out[-MAX_SESSIONS:]
    if isinstance(data.get("last_spoken"), dict):
        state["last_spoken"] = data["last_spoken"]
    try:
        state["updated"] = float(data.get("updated") or 0.0)
    except (TypeError, ValueError):
        pass
    return state


def save_state(state: dict) -> None:
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    state = dict(state)
    state["sessions"] = state.get("sessions", [])[-MAX_SESSIONS:]
    state["updated"] = time.time()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def current_session_id(explicit: Optional[str] = None) -> Optional[str]:
    """kiro-cli exports KIRO_SESSION_ID to the agent's shell and to hooks."""
    sid = (explicit or os.environ.get("KIRO_SESSION_ID", "")).strip()
    return sid or None
