"""SSH session detection and reverse-tunnel target resolution for aftertone-kiro.

Matches Aftertone's SSH reverse-forward contract (default localhost:18765 -> source :8765
via `RemoteForward 18765 127.0.0.1:8765`, header `X-Aftertone-Remote: 1`).
"""

import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Callable, Optional

from aftertone_kiro.config import truthy

DEFAULT_SSH_FORWARD_PORT = 18765
REMOTE_HEADER = "X-Aftertone-Remote"

_DISABLED_TOKENS = frozenset({"0", "off", "false", "no", "none"})


@dataclass(frozen=True)
class RemoteTarget:
    """Resolved transport mode: 'local', 'remote', or 'ssh_no_tunnel'."""

    mode: str
    base_url: Optional[str] = None
    port: Optional[int] = None
    ssh_detected: bool = False
    health: Optional[dict] = None
    reason: str = ""


def is_ssh_session(env: Optional[Mapping[str, str]] = None) -> bool:
    """Return True when OpenSSH session markers are present in the environment."""
    source = os.environ if env is None else env
    return any(
        bool((source.get(key) or "").strip()) for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")
    )


def _parse_optional_port(raw: Any, default: Optional[int]) -> Optional[int]:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return None if not raw else default
    if isinstance(raw, int):
        if raw == 0:
            return None
        return raw if 1 <= raw <= 65535 else default
    text = str(raw).strip().lower()
    if not text:
        return default
    if text in _DISABLED_TOKENS:
        return None
    if text.isdigit():
        val = int(text)
        if val == 0:
            return None
        if 1 <= val <= 65535:
            return val
    return default


def ssh_forward_port(
    cfg: Optional[Mapping[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[int]:
    """Resolve the reverse-forwarded localhost port, or None if explicitly disabled."""
    source = os.environ if env is None else env
    env_raw = source.get("AFTERTONE_REMOTE_PORT")
    if env_raw is not None and env_raw.strip() != "":
        return _parse_optional_port(env_raw, DEFAULT_SSH_FORWARD_PORT)
    if cfg and "ssh_forward_port" in cfg:
        return _parse_optional_port(cfg.get("ssh_forward_port"), DEFAULT_SSH_FORWARD_PORT)
    return DEFAULT_SSH_FORWARD_PORT


def remote_target_url(
    cfg: Optional[Mapping[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Resolve an explicit remote daemon URL from env or shared TOML."""
    source = os.environ if env is None else env
    raw = (source.get("AFTERTONE_REMOTE_URL") or "").strip()
    if not raw and cfg:
        cfg_val = cfg.get("remote_url")
        if isinstance(cfg_val, str):
            raw = cfg_val.strip()
    if not raw or raw.lower() in _DISABLED_TOKENS:
        return None
    return raw.rstrip("/")


def ssh_allow_local_fallback(cfg: Optional[Mapping[str, Any]] = None) -> bool:
    if not cfg:
        return False
    return truthy(cfg.get("ssh_allow_local_fallback"), False)


def probe_healthz_url(base_url: str, timeout: float = 0.35) -> Optional[dict]:
    """GET `<base_url>/healthz`; return parsed JSON dict on 200, else None."""
    url = f"{base_url.rstrip('/')}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            return data if isinstance(data, dict) else {"ready": True}
    except (urllib.error.URLError, OSError, ValueError):
        return None


def resolve_remote_target(
    cfg: Optional[Mapping[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
    *,
    local_port: Optional[int] = None,
    probe: Optional[Callable[[str], Optional[dict]]] = None,
) -> RemoteTarget:
    """Decide whether to send speech locally, over an SSH reverse tunnel, or skip."""
    probe_fn = probe or probe_healthz_url
    ssh = is_ssh_session(env)

    explicit_url = remote_target_url(cfg, env)
    if explicit_url:
        health = probe_fn(explicit_url)
        if health is not None:
            return RemoteTarget(
                mode="remote",
                base_url=explicit_url,
                ssh_detected=ssh,
                health=health,
                reason="remote_url_ok",
            )
        return RemoteTarget(
            mode="ssh_no_tunnel",
            base_url=explicit_url,
            ssh_detected=ssh,
            reason="remote_url_unreachable",
        )

    fwd_port = ssh_forward_port(cfg, env)
    should_probe_fwd = fwd_port is not None and (
        local_port is None or fwd_port != local_port or ssh
    )
    if should_probe_fwd and fwd_port is not None:
        base_url = f"http://127.0.0.1:{fwd_port}"
        health = probe_fn(base_url)
        if health is not None:
            return RemoteTarget(
                mode="remote",
                base_url=base_url,
                port=fwd_port,
                ssh_detected=ssh,
                health=health,
                reason="ssh_tunnel_ok",
            )
        if ssh and not ssh_allow_local_fallback(cfg):
            return RemoteTarget(
                mode="ssh_no_tunnel",
                base_url=base_url,
                port=fwd_port,
                ssh_detected=True,
                reason="ssh_tunnel_unreachable",
            )
    elif ssh and not ssh_allow_local_fallback(cfg):
        return RemoteTarget(
            mode="ssh_no_tunnel",
            port=fwd_port,
            ssh_detected=True,
            reason="ssh_forward_disabled",
        )

    return RemoteTarget(
        mode="local",
        port=local_port,
        ssh_detected=ssh,
        reason="local_default",
    )
