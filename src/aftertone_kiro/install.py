"""Wire the adapter into kiro-cli: one global Stop hook, @aftertone-* prompts, steering rule.

Everything written is user-level (~/.kiro), never per-agent JSON (most agent files are
managed by AIM and get overwritten). Files we replace are backed up as <name>.bak.<ts>.
"""

import json
import os
import shlex
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

from aftertone_kiro import __version__, paths

HOOK_FILE = "aftertone.json"
HOOK_NAME = "aftertone-speak-on-stop"
HOOK_TIMEOUT_S = 20
STEERING_FILE = "aftertone-spoken-summary.md"
PROMPTS = ("on", "off", "toggle", "status")
MARKER = "managed by aftertone-kiro"

# Leftovers from the pre-adapter shim (deleted aftertone_harness.py). Broken; moved aside.
LEGACY_FILES = (
    ("hooks", "aftertone-speak.py"),
    ("hooks", "aftertone-kiro.json"),
)

STEERING_TEXT = """---
inclusion: always
---
# Aftertone spoken summary (kiro-cli)

When Aftertone TTS is active, end substantive replies with ONE line at the very end:

<spoken_summary>One or two short spoken sentences: what happened, plus a next move if it matters.</spoken_summary>

Rules:
- Exactly one tag, at the END of the message. Plain spoken prose only — no file paths, code, or markdown.
- Skip it for trivial acknowledgements or replies that are almost entirely code.
- For livelier delivery, end each sentence inside the tag with !! ?? ?! or !? (vary them).
"""

PROMPT_TEXT = {
    "on": (
        "Enable Aftertone spoken summaries for THIS kiro-cli session by running exactly this "
        "shell command, then confirm the result in one short line and end your reply with a "
        "<spoken_summary> tag:\n\n`{bin} on`\n"
    ),
    "off": (
        "Disable Aftertone spoken summaries for THIS kiro-cli session by running exactly this "
        "shell command, then confirm in one short line (no <spoken_summary> tag):\n\n`{bin} off`\n"
    ),
    "toggle": (
        "Aftertone spoken summaries for THIS kiro-cli session. Look at the word the user typed "
        "right after `@aftertone-toggle` in this message and run exactly ONE shell command, "
        "nothing else first:\n\n"
        "- `on`     → `{bin} on`\n"
        "- `off`    → `{bin} off`\n"
        "- `status` → `{bin} status`\n"
        "- no word (or anything else) → `{bin} toggle`\n\n"
        "Then confirm in one short line which state the session is now in (for `status`, "
        "summarise the JSON in one or two lines). End the reply with a <spoken_summary> tag "
        "only when the session ended up ON.\n"
    ),
    "status": (
        "Show the Aftertone (kiro-cli) status by running exactly this shell command, then "
        "summarise the JSON in one or two lines:\n\n`{bin} status`\n"
    ),
}


def _ts() -> str:
    return str(int(time.time()))


def _backup(path: Path, report: list) -> None:
    if path.exists():
        bak = path.with_name(f"{path.name}.bak.{_ts()}")
        shutil.copy2(path, bak)
        report.append(f"backup: {bak}")


def resolve_bin() -> str:
    """Command that runs this adapter, as an absolute path so hooks work without PATH."""
    env = os.environ.get("AFTERTONE_KIRO_BIN", "").strip()
    if env:
        return env
    found = shutil.which("aftertone-kiro")
    if found:
        return str(Path(found).resolve())
    argv0 = Path(sys.argv[0]) if sys.argv and sys.argv[0] else None
    if argv0 and argv0.name == "aftertone-kiro" and argv0.exists():
        return str(argv0.resolve())
    return f"{shlex.quote(sys.executable)} -m aftertone_kiro"


def _shell_cmd(bin_cmd: str) -> str:
    if bin_cmd.startswith(("'", '"')) or " -m " in bin_cmd:
        return bin_cmd
    return shlex.quote(bin_cmd)


def hook_command(bin_cmd: str) -> str:
    return f"{_shell_cmd(bin_cmd)} hook"


def hook_document(bin_cmd: str) -> dict:
    return {
        "version": "v1",
        "hooks": [
            {
                "name": HOOK_NAME,
                "description": (
                    f"Aftertone: speak the <spoken_summary> of each reply via the local "
                    f"tts_daemon ({MARKER} v{__version__})"
                ),
                "trigger": "Stop",
                "timeout": HOOK_TIMEOUT_S,
                "action": {"type": "command", "command": hook_command(bin_cmd)},
            }
        ],
    }


def _write(path: Path, text: str, report: list, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == text:
                report.append(f"unchanged: {path}")
                return
        except (OSError, UnicodeDecodeError):
            pass
    _backup(path, report)
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, mode)
    except OSError:
        pass
    report.append(f"wrote: {path}")


def shadowing_skills() -> list:
    """Skills in ~/.kiro/skills whose name equals one of our prompts.

    kiro-cli shows a skill instead of a same-named file prompt, and the ones seen in the
    wild are Aftertone's own Codex skills (``~/.agents/skills/aftertone-*``) symlinked in:
    they run ``python -m aftertone on`` against the Codex allowlist, so the kiro session
    stays silent. Returns the offending paths (symlinks or directories).
    """
    skills = paths.kiro_home() / "skills"
    found = []
    for name in PROMPTS:
        p = skills / f"aftertone-{name}"
        if p.is_symlink() or p.is_dir():
            found.append(p)
    return found


def install(bin_cmd: Optional[str] = None, clean_legacy: bool = True) -> list:
    report: list = []
    kiro = paths.kiro_home()
    bin_cmd = bin_cmd or resolve_bin()

    doc = hook_document(bin_cmd)
    _write(kiro / "hooks" / HOOK_FILE, json.dumps(doc, indent=2) + "\n", report)

    quoted_bin = _shell_cmd(bin_cmd)
    for name in PROMPTS:
        _write(
            kiro / "prompts" / f"aftertone-{name}.md",
            PROMPT_TEXT[name].format(bin=quoted_bin),
            report,
            mode=0o600,
        )

    steering = kiro / "steering" / STEERING_FILE
    if steering.is_file():
        report.append(f"kept existing steering: {steering}")
    else:
        _write(steering, STEERING_TEXT, report)

    if clean_legacy:
        for sub, name in LEGACY_FILES:
            legacy = kiro / sub / name
            if legacy.exists():
                dest = paths.state_dir() / "legacy" / f"{name}.{_ts()}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(legacy), str(dest))
                report.append(f"moved broken leftover: {legacy} -> {dest}")

    report.append(f"hook command: {hook_command(bin_cmd)}")
    for p in shadowing_skills():
        report.append(
            f"WARNING: skill {p} shadows the @{p.name} prompt (kiro-cli hides a file prompt "
            f"behind a same-named skill); remove it: rm {shlex.quote(str(p))}"
        )
    report.append("restart kiro-cli sessions to load the new global hook")
    return report


def uninstall(remove_steering: bool = False, remove_state: bool = False) -> list:
    report: list = []
    kiro = paths.kiro_home()
    hook = kiro / "hooks" / HOOK_FILE
    if hook.exists():
        hook.unlink()
        report.append(f"removed: {hook}")
    for name in PROMPTS:
        p = kiro / "prompts" / f"aftertone-{name}.md"
        if p.exists():
            p.unlink()
            report.append(f"removed: {p}")
    if remove_steering:
        s = kiro / "steering" / STEERING_FILE
        if s.exists():
            s.unlink()
            report.append(f"removed: {s}")
    if remove_state:
        sd = paths.state_dir()
        if sd.exists():
            shutil.rmtree(sd)
            report.append(f"removed: {sd}")
    if not report:
        report.append("nothing to remove")
    return report


def installed_hook() -> Optional[dict]:
    path = paths.kiro_home() / "hooks" / HOOK_FILE
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
