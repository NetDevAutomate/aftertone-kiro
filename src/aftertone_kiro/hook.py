"""kiro-cli Stop hook entry point.

Reads the Stop event from stdin, finds the session's last assistant reply, decides
whether to speak, and POSTs to the Aftertone daemon. Always exits 0 and prints
nothing on stdout: kiro-cli would otherwise feed the output back to the agent.

Runs synchronously (KAS reaps background children of hooks, even setsid ones), so
every network call has a short timeout and the whole thing stays well under the
hook timeout written by the installer.
"""

import json
import os
import sys
import time
import urllib.error
from datetime import datetime, timezone
from typing import Optional

from aftertone_kiro import config, paths, remote, speak, transcript

LOG_MAX_BYTES = 1_000_000


def log(msg: str) -> None:
    try:
        path = paths.hook_log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > LOG_MAX_BYTES:
            path.replace(path.with_suffix(".log.1"))
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {msg}\n")
    except OSError:
        pass


def read_event(raw: str) -> dict:
    raw = raw.strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def run(event: dict, env: Optional[dict] = None) -> str:
    """Process one Stop event. Returns a short outcome string (also logged)."""
    env = env if env is not None else os.environ
    event_name = str(event.get("hook_event_name") or "")
    if event_name and event_name not in ("Stop", "SubagentStop"):
        return f"skip event:{event_name}"
    if event_name == "SubagentStop":
        return "skip subagent"

    sid = str(event.get("session_id") or env.get("KIRO_SESSION_ID") or "").strip()
    if not sid:
        return "skip no_session_id"

    root = paths.install_root()
    cfg = config.load_shared_config(root)
    if cfg and not config.truthy(cfg.get("enabled"), True):
        return "skip shared_disabled"

    state = config.load_state()
    if not state["enabled"]:
        return "skip kiro_disabled"
    if state["session_mode"] == "allowlist" and sid not in state["sessions"]:
        return f"skip session_not_enabled {sid}"
    if speak.in_quiet_hours(str(cfg.get("quiet_hours", "") or ""), env=env):
        return "skip quiet_hours"

    # Future-proof: if kiro-cli ever adds the reply to the event, prefer it.
    reply = event.get("last_assistant_message")
    msg_id = ""
    if not isinstance(reply, str) or not reply.strip():
        mf = transcript.messages_file(sid)
        if mf is None:
            return f"skip no_transcript {sid}"
        msg = transcript.last_assistant_message(mf)
        if msg is None:
            return "skip no_assistant_message"
        reply, msg_id = msg.content, msg.id

    if msg_id:
        last = state.get("last_spoken", {}).get(sid)
        if last == msg_id:
            return f"skip already_spoken {msg_id}"

    text = speak.build_speech_text(reply, cfg)
    if not text:
        return "skip no_speakable_text"

    port = speak.daemon_port(root, cfg)
    target = remote.resolve_remote_target(cfg, env, local_port=port)
    if target.mode == "ssh_no_tunnel":
        return f"skip ssh_no_tunnel {target.reason}"

    payload = speak.say_payload(text, cfg)
    via = "local"
    try:
        if target.mode == "remote" and target.base_url:
            via = "remote_ssh"
            status, data = speak.post_say_url(
                target.base_url,
                payload,
                headers={remote.REMOTE_HEADER: "1"},
            )
        else:
            status, data = speak.post_say(port, payload)
    except urllib.error.HTTPError as exc:
        return f"error daemon_http {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        where = target.base_url if via == "remote_ssh" else f"port={port}"
        return f"error daemon_unreachable {where} {str(exc)[:120]}"

    if msg_id:
        state.setdefault("last_spoken", {})[sid] = msg_id
        # Keep the map bounded to the sessions we still know about.
        keep = set(state["sessions"]) | {sid}
        state["last_spoken"] = {k: v for k, v in state["last_spoken"].items() if k in keep}
        try:
            config.save_state(state)
        except OSError:
            pass
    job = (data or {}).get("id") if isinstance(data, dict) else None
    suffix = f" via={via}" if via != "local" else ""
    return f"ok http={status} job={job} chars={len(text)}{suffix}"


def main() -> int:
    t0 = time.perf_counter()
    try:
        raw = sys.stdin.read()
    except OSError:
        raw = ""
    event = read_event(raw)
    try:
        outcome = run(event)
    except Exception as exc:  # noqa: BLE001 - a hook must never fail the turn
        outcome = f"error unexpected {type(exc).__name__}: {str(exc)[:200]}"
    ms = int((time.perf_counter() - t0) * 1000)
    log(f"{outcome} ({ms} ms)")
    return 0
