"""aftertone-kiro command line."""

import argparse
import json
import shlex
import sys
from typing import Optional

from aftertone_kiro import __version__, config, install, paths, remote, speak, transcript


def _print(obj: dict) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True))


def _session(args: argparse.Namespace) -> Optional[str]:
    return config.current_session_id(getattr(args, "session", None))


def cmd_on(args: argparse.Namespace) -> int:
    state = config.load_state()
    state["enabled"] = True
    sid = _session(args)
    if args.all:
        state["session_mode"] = "all"
        hint = "Spoken summaries on for every kiro-cli session."
    elif sid:
        state["session_mode"] = "allowlist"
        if sid not in state["sessions"]:
            state["sessions"].append(sid)
        hint = "Spoken summaries on for this session only. Use `on --all` for every session."
    else:
        config.save_state(state)
        _print(
            {
                "ok": False,
                "error": "no_session_id",
                "hint": "KIRO_SESSION_ID is not set. Run inside a kiro-cli chat, pass "
                "--session <id>, or use --all.",
            }
        )
        return 2
    config.save_state(state)
    _print(
        {
            "ok": True,
            "enabled": True,
            "session_mode": state["session_mode"],
            "session": sid,
            "hint": hint,
        }
    )
    return 0


def cmd_off(args: argparse.Namespace) -> int:
    state = config.load_state()
    sid = _session(args)
    if args.all:
        state["enabled"] = False
        hint = "Spoken summaries off for kiro-cli everywhere (session list kept)."
    elif sid:
        state["sessions"] = [s for s in state["sessions"] if s != sid]
        if state["session_mode"] == "all":
            state["session_mode"] = "allowlist"
            hint = "Switched to per-session mode; this session is silent, others need `on` again."
        else:
            hint = "This session is silent."
    else:
        _print({"ok": False, "error": "no_session_id", "hint": "Pass --session <id> or --all."})
        return 2
    config.save_state(state)
    _print(
        {
            "ok": True,
            "enabled": state["enabled"],
            "session_mode": state["session_mode"],
            "session": sid,
            "hint": hint,
        }
    )
    return 0


def cmd_toggle(args: argparse.Namespace) -> int:
    state = config.load_state()
    sid = _session(args)
    if not sid:
        _print({"ok": False, "error": "no_session_id", "hint": "Pass --session <id>."})
        return 2
    if state["session_mode"] == "all" and state["enabled"]:
        args.all = False
        return cmd_off(args)
    if sid in state["sessions"] and state["enabled"]:
        args.all = False
        return cmd_off(args)
    args.all = False
    return cmd_on(args)


def _status(include_sessions: bool = True) -> dict:
    root = paths.install_root()
    cfg = config.load_shared_config(root)
    state = config.load_state()
    port = speak.daemon_port(root, cfg)
    target = remote.resolve_remote_target(cfg, local_port=port)
    if target.mode == "remote":
        health = target.health
    elif target.mode == "ssh_no_tunnel":
        health = None
    else:
        health = speak.daemon_health(port)
    quiet_now = speak.in_quiet_hours(str(cfg.get("quiet_hours", "") or ""))
    sid = config.current_session_id()
    hook_doc = install.installed_hook()
    out = {
        "version": __version__,
        "install_root": str(root),
        "shared_config": str(paths.shared_config_path(root)),
        "shared_config_found": bool(cfg),
        "shared_enabled": config.truthy(cfg.get("enabled"), True) if cfg else None,
        "summary_mode": "tag_only" if speak.tag_only(cfg) else "heuristic",
        "lang": cfg.get("lang", "en"),
        "speed": cfg.get("speed", 1.0),
        "quiet_hours": cfg.get("quiet_hours", ""),
        "in_quiet_hours": quiet_now,
        "kiro_enabled": state["enabled"],
        "session_mode": state["session_mode"],
        "this_session": sid,
        "this_session_speaks": bool(
            state["enabled"]
            and not quiet_now
            and (cfg == {} or config.truthy(cfg.get("enabled"), True))
            and (state["session_mode"] == "all" or (sid and sid in state["sessions"]))
        ),
        "daemon_port": port,
        "daemon_up": health is not None,
        "daemon": health,
        "remote_mode": target.mode,
        "ssh_session": target.ssh_detected,
        "global_hook": str(paths.kiro_home() / "hooks" / install.HOOK_FILE),
        "global_hook_registered": hook_doc is not None,
        "state_file": str(paths.state_file()),
        "hook_log": str(paths.hook_log_file()),
    }
    if target.base_url:
        out["remote_target"] = target.base_url
    if include_sessions:
        out["sessions"] = state["sessions"]
    return out


def cmd_status(args: argparse.Namespace) -> int:
    _print(_status())
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    s = _status(include_sessions=False)
    issues = []
    is_remote_flow = s["remote_mode"] != "local"
    if not s["shared_config_found"] and not is_remote_flow:
        issues.append(
            f"shared config missing: {s['shared_config']} (is Aftertone installed "
            f"at {s['install_root']}? set AFTERTONE_INSTALL_DIR)"
        )
    if s["remote_mode"] == "ssh_no_tunnel":
        fwd = remote.ssh_forward_port(config.load_shared_config(paths.install_root())) or (
            remote.DEFAULT_SSH_FORWARD_PORT
        )
        issues.append(
            f"SSH tunnel not reachable (add `RemoteForward {fwd} 127.0.0.1:8765` to your "
            f"local ~/.ssh/config and ensure tts_daemon is running locally)"
        )
    elif not s["daemon_up"]:
        issues.append(
            f"daemon not reachable on 127.0.0.1:{s['daemon_port']} — start it: "
            f"cd {s['install_root']}/py && uv run python tts_daemon_ctl.py start --repo-root .."
        )
    if not s["global_hook_registered"]:
        issues.append("global Stop hook not installed — run: aftertone-kiro install")
    if s["shared_enabled"] is False:
        issues.append("Aftertone is globally disabled in speak_summary.toml (enabled=false)")
    if not s["kiro_enabled"]:
        issues.append("kiro adapter disabled — run: aftertone-kiro on")
    steering = paths.kiro_home() / "steering" / install.STEERING_FILE
    if not steering.is_file():
        issues.append(f"steering rule missing: {steering} (agents won't emit the tag)")
    if not paths.kiro_sessions_dir().is_dir():
        issues.append(f"kiro sessions dir missing: {paths.kiro_sessions_dir()} (CLI V3 only)")
    for p in install.shadowing_skills():
        issues.append(
            f"skill {p} shadows the @{p.name} prompt — kiro-cli hides a file prompt behind a "
            f"same-named skill, and the Codex skill of that name registers the wrong "
            f"allowlist; remove it: rm {shlex.quote(str(p))}"
        )
    log = paths.hook_log_file()
    last = None
    if log.is_file():
        try:
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
            last = lines[-1] if lines else None
        except OSError:
            pass
    _print({"ok": not issues, "issues": issues, "last_hook_log": last, **s})
    return 0 if not issues else 1


def cmd_hook(args: argparse.Namespace) -> int:
    from aftertone_kiro.hook import main as hook_main

    return hook_main()


def cmd_speak(args: argparse.Namespace) -> int:
    """Speak text now (or a session's last reply) — a quick end-to-end test."""
    root = paths.install_root()
    cfg = config.load_shared_config(root)
    text = " ".join(args.text).strip()
    if not text:
        sid = _session(args)
        if not sid:
            _print({"ok": False, "error": "no_text_or_session"})
            return 2
        mf = transcript.messages_file(sid)
        msg = transcript.last_assistant_message(mf) if mf else None
        if msg is None:
            _print({"ok": False, "error": "no_assistant_message", "session": sid})
            return 1
        text = speak.build_speech_text(msg.content, cfg) or ""
        if not text:
            _print(
                {
                    "ok": False,
                    "error": "no_speakable_text",
                    "session": sid,
                    "hint": "reply has no <spoken_summary> tag and summary_mode is tag_only",
                }
            )
            return 1
    port = speak.daemon_port(root, cfg)
    target = remote.resolve_remote_target(cfg, local_port=port)
    if target.mode == "ssh_no_tunnel":
        fwd = target.port or remote.DEFAULT_SSH_FORWARD_PORT
        _print(
            {
                "ok": False,
                "error": f"ssh_no_tunnel: {target.reason}",
                "hint": f"Add `RemoteForward {fwd} 127.0.0.1:8765` to your local ~/.ssh/config",
            }
        )
        return 1
    try:
        if target.mode == "remote" and target.base_url:
            status, data = speak.post_say_url(
                target.base_url,
                speak.say_payload(text, cfg),
                headers={remote.REMOTE_HEADER: "1"},
            )
        else:
            status, data = speak.post_say(port, speak.say_payload(text, cfg))
    except OSError as exc:
        where = target.base_url if target.mode == "remote" else f"port={port}"
        _print({"ok": False, "error": f"daemon_unreachable {where}: {exc}"})
        return 1
    out = {"ok": True, "http": status, "response": data, "text": text}
    if target.mode == "remote" and target.base_url:
        out["remote_target"] = target.base_url
    _print(out)
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    for line in install.install(bin_cmd=args.bin, clean_legacy=not args.keep_legacy):
        print(line)
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    for line in install.uninstall(remove_steering=args.steering, remove_state=args.state):
        print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="aftertone-kiro",
        description="kiro-cli adapter for Aftertone spoken summaries",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def with_session(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--session", help="kiro session id (default: $KIRO_SESSION_ID)")

    sp = sub.add_parser("on", help="enable for this session (or --all)")
    with_session(sp)
    sp.add_argument("--all", action="store_true", help="speak in every kiro-cli session")
    sp.set_defaults(func=cmd_on)

    sp = sub.add_parser("off", help="silence this session (or --all)")
    with_session(sp)
    sp.add_argument("--all", action="store_true", help="disable the kiro adapter entirely")
    sp.set_defaults(func=cmd_off)

    sp = sub.add_parser("toggle", help="flip this session on/off")
    with_session(sp)
    sp.set_defaults(func=cmd_toggle)

    sp = sub.add_parser("status", help="show config, daemon and session state as JSON")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("doctor", help="health checks; exit 1 if anything is wrong")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("hook", help="Stop hook entry (reads kiro event on stdin)")
    sp.set_defaults(func=cmd_hook)

    sp = sub.add_parser("speak", help="speak TEXT now, or this session's last reply")
    with_session(sp)
    sp.add_argument("text", nargs="*")
    sp.set_defaults(func=cmd_speak)

    sp = sub.add_parser("install", help="write ~/.kiro hook, prompts and steering")
    sp.add_argument("--bin", help="command path to embed in the hook (default: auto)")
    sp.add_argument(
        "--keep-legacy",
        action="store_true",
        help="do not move the old aftertone-speak.py / aftertone-kiro.json aside",
    )
    sp.set_defaults(func=cmd_install)

    sp = sub.add_parser("uninstall", help="remove the ~/.kiro hook and prompts")
    sp.add_argument("--steering", action="store_true", help="also remove the steering rule")
    sp.add_argument("--state", action="store_true", help="also remove ~/.config/aftertone-kiro")
    sp.set_defaults(func=cmd_uninstall)
    return p


def main(argv: Optional[list] = None) -> int:
    args = build_parser().parse_args(argv if argv is not None else sys.argv[1:])
    return int(args.func(args))
