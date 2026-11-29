"""Path resolution: Aftertone install root, kiro-cli home, and this adapter's state dir.

Works on macOS and Linux. Nothing here touches the network or writes files.
"""

import os
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("AFTERTONE_KIRO_HOME_OVERRIDE") or Path.home())


def install_root() -> Path:
    """Where the Aftertone checkout lives (daemon, speak_summary.toml, assets).

    Order: $AFTERTONE_INSTALL_DIR, the marker Aftertone's own installer writes
    (~/.cursor/hooks/aftertone-install-dir), then ~/aftertone.
    """
    env = os.environ.get("AFTERTONE_INSTALL_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    marker = home() / ".cursor" / "hooks" / "aftertone-install-dir"
    if marker.is_file():
        try:
            text = marker.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if text:
            return Path(text).expanduser()
    return home() / "aftertone"


def shared_config_path(root: Path) -> Path:
    """Aftertone's shared TOML (voice, speed, lang, quiet hours, global enabled)."""
    return root / ".cursor" / "hooks" / "speak_summary.toml"


def daemon_port_file(root: Path) -> Path:
    return root / ".cursor" / "hooks" / "state" / "tts-daemon.port"


def kiro_home() -> Path:
    return Path(os.environ.get("KIRO_HOME", "").strip() or (home() / ".kiro"))


def kiro_sessions_dir() -> Path:
    return kiro_home() / "sessions"


def state_dir() -> Path:
    """This adapter's own state (enable flag, session allowlist, hook log)."""
    env = os.environ.get("AFTERTONE_KIRO_STATE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else home() / ".config"
    return base / "aftertone-kiro"


def state_file() -> Path:
    return state_dir() / "state.json"


def hook_log_file() -> Path:
    return state_dir() / "hook.log"
