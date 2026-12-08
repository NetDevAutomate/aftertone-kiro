# aftertone-kiro

[![CI](https://github.com/NetDevAutomate/aftertone-kiro/actions/workflows/ci.yml/badge.svg)](https://github.com/NetDevAutomate/aftertone-kiro/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

kiro-cli adapter for [Aftertone](https://github.com/omarelkhal/aftertone): speaks the
`<spoken_summary>` tag at the end of each agent reply through the local Aftertone
`tts_daemon`.

It lives **outside** the Aftertone checkout on purpose. Aftertone's `curl | bash`
installer does `git reset --hard origin/main && git clean -fd` on update, so anything
unpushed inside `~/aftertone` is wiped. This package only depends on the daemon's HTTP
API (`/say`, `/healthz`) and the shared `speak_summary.toml`, so reinstalling Aftertone
cannot break it.

Works on macOS and Linux (Debian/Ubuntu). Stdlib only; Python 3.9+.

## How it works

```mermaid
sequenceDiagram
    participant K as kiro-cli (KAS)
    participant T as ~/.kiro/sessions/<hash>/<sid>/messages.jsonl
    participant H as aftertone-kiro hook
    participant D as Aftertone tts_daemon :8765

    K->>T: append {"payload":{"type":"assistant","content":…}}
    K->>H: Stop hook, stdin {"session_id","cwd"} (no message text)
    H->>T: tail, last assistant row
    H->>H: allowlist? quiet hours? <spoken_summary> present?
    H->>D: POST /say {"text","speed","lang","totalStep","mode"}
    D-->>H: 202 {"id"}
    H-->>K: exit 0, no stdout
```

The Stop event kiro-cli sends carries only `session_id` and `cwd`, so the hook reads
the reply from the session log kiro-cli writes just before the hook fires. Session
on/off is keyed on `KIRO_SESSION_ID`, which kiro-cli exports to both the hook and the
agent's shell, so `@aftertone-on` registers the current session directly (no "pending"
handshake).

## Install

Prerequisites:

1. [uv](https://docs.astral.sh/uv/) and [kiro-cli](https://kiro.dev/) (V3).
2. Aftertone itself (daemon + ONNX voice assets) at `~/aftertone`, or point
   `AFTERTONE_INSTALL_DIR` at it. Aftertone's one-liner installs it and starts the daemon:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/omarelkhal/aftertone/main/scripts/install.sh \
     | bash -s -- --install-uv --start-daemon
   ```

Then:

```bash
uv tool install git+https://github.com/NetDevAutomate/aftertone-kiro   # or, from a clone: uv tool install .
aftertone-kiro install      # writes ~/.kiro/hooks/aftertone.json, @aftertone-* prompts, steering
aftertone-kiro doctor       # daemon up? hook registered? steering present? prompts shadowed?
```

Restart kiro-cli (global hooks load at session start) and, in a chat:

```
@aftertone-on        # this session speaks
@aftertone-status
@aftertone-off
@aftertone-toggle    # flip; also accepts a word: @aftertone-toggle on | off | status
```

Say `test` afterwards: the agent answers with a short `<spoken_summary>` and you should hear it.

> **kiro-cli picker quirk.** Once the `@` picker starts listing files it keeps only one
> file prompt, so you may only see `@aftertone-toggle`. That prompt therefore accepts
> `on`, `off` or `status` after it and routes to the same CLI subcommand; with no word
> it toggles. The other prompts still work when typed in full.

`aftertone-kiro on --all` speaks in every session; `aftertone-kiro off --all` mutes the
adapter without touching Aftertone's Cursor/Claude/Codex side.

### Linux notes

- Audio output is the daemon's job: it uses PortAudio/`sounddevice` or falls back to
  ALSA `aplay` (`apt install alsa-utils`). Start it with
  `cd ~/aftertone/py && uv run python tts_daemon_ctl.py start --repo-root ..`.
- Session logs live at `~/.kiro/sessions/` on Linux too. `KIRO_HOME` overrides.
- Python < 3.11 (Debian 11) has no `tomllib`; a flat key=value fallback reader is used.

### SSH / remote sessions

To run `kiro-cli` on a remote (even headless) host and hear summaries on your local machine:

1. Keep Aftertone's `tts_daemon` running on your **local** machine (`127.0.0.1:8765`).
2. Add a reverse port forward to your local `~/.ssh/config`:

   ```sshconfig
   Host my-remote-box
       RemoteForward 18765 127.0.0.1:8765
   ```

3. Install `aftertone-kiro` on the remote host (`uv tool install ... && aftertone-kiro install`).
   No local `~/aftertone` clone, ONNX weights, or audio packages are needed on the remote box.
4. Verify from the SSH session:

   ```bash
   aftertone-kiro doctor
   aftertone-kiro speak "SSH audio tunnel is live!!"
   ```

When `127.0.0.1:18765/healthz` answers (configurable via `ssh_forward_port` in `speak_summary.toml`
or `AFTERTONE_REMOTE_PORT` / `AFTERTONE_REMOTE_URL`), `aftertone-kiro` reads the remote transcript,
evaluates the remote session allowlist, and POSTs `/say` with `X-Aftertone-Remote: 1` through the
tunnel. Over SSH with no active tunnel, hooks fail open silently (`skip ssh_no_tunnel`).

## Files written

| Path | Purpose |
|---|---|
| `~/.kiro/hooks/aftertone.json` | global V1 `Stop` hook → `aftertone-kiro hook` (20 s timeout) |
| `~/.kiro/prompts/aftertone-{on,off,toggle,status}.md` | `@aftertone-*` prompts |
| `~/.kiro/steering/aftertone-spoken-summary.md` | tells agents to emit the tag (kept if you already have one) |
| `~/.config/aftertone-kiro/state.json` | enabled flag, session allowlist, last-spoken ids |
| `~/.config/aftertone-kiro/hook.log` | one line per Stop event (`ok …` / `skip …` / `error …`) |

Files are rewritten only when their content changed; the previous version is backed up as
`<name>.bak.<timestamp>`. Pre-adapter leftovers
(`~/.kiro/hooks/aftertone-speak.py`, `aftertone-kiro.json`) are moved to
`~/.config/aftertone-kiro/legacy/`.

Settings shared with Aftertone (read, never written): `enabled` (global kill switch),
`speed`, `lang`, `total_step`, `mode`, `quiet_hours`, `summary_mode` /
`only_speak_spoken_summary`, `spoken_summary_max_chars`, `port`.

## Troubleshooting

`aftertone-kiro doctor` exits non-zero and lists one line per problem:

- **daemon not reachable** — start it: `cd ~/aftertone/py && uv run python tts_daemon_ctl.py start --repo-root ..`
- **global Stop hook not installed** — `aftertone-kiro install`, then restart kiro-cli.
- **steering rule missing** — agents will not write the `<spoken_summary>` tag; re-run `install`.
- **skill … shadows the @aftertone-… prompt** — a `~/.kiro/skills/aftertone-*` entry (typically
  Aftertone's Codex skills symlinked from `~/.agents/skills`) hides the prompt and would
  register the wrong allowlist. Remove the symlink with the `rm` shown.
- **Nothing speaks but doctor is green** — check `aftertone-kiro status`:
  `this_session_speaks` must be `true`. `@aftertone-on` works by having the agent *run*
  `aftertone-kiro on`; if it merely says "on", the session is not registered.
  `~/.config/aftertone-kiro/hook.log` shows `skip session_not_enabled` in that case.

## Design constraints

- **Synchronous hook.** KAS reaps background children of hooks (even `setsid`), so the
  hook POSTs and returns; it never tries to start the daemon. `doctor` tells you how.
- **No per-agent JSON edits.** Most `~/.kiro/agents/*.json` are AIM-managed and get
  overwritten; one global hook covers every agent, including the built-in default.
- **Silent and exit 0.** Hook stdout is fed back to the agent as context, so nothing is
  printed; failures go to `hook.log`.
- **Dedupe.** The last spoken message id per session is stored, so a Stop that fires
  without a new reply does not repeat the previous one.

## Develop

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format .
```

Manual end-to-end: `aftertone-kiro speak "Hello from kiro!!"` or, inside a chat,
`aftertone-kiro speak` (speaks this session's last reply).

## Known upstream issues (Aftertone)

- `py/aftertone/sessions.py` `_ENABLED_LINE` uses `\s*(#.*)?$` with `re.MULTILINE`; `\s*`
  crosses the newline and pulls the next line's comment onto the `enabled = …` line,
  producing `enabled = true# Session scope: …` in `speak_summary.toml`. Fix: `[ \t]*`.
  Harmless for parsers, but it mangles the file on every `/aftertone_on`. Not yet filed.
