import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated HOME, Aftertone install root, kiro home and adapter state dir."""
    home = tmp_path / "home"
    root = tmp_path / "aftertone"
    kiro = home / ".kiro"
    state = tmp_path / "state"
    (root / ".cursor" / "hooks" / "state").mkdir(parents=True)
    (kiro / "sessions").mkdir(parents=True)
    monkeypatch.setenv("AFTERTONE_KIRO_HOME_OVERRIDE", str(home))
    monkeypatch.setenv("AFTERTONE_INSTALL_DIR", str(root))
    monkeypatch.setenv("KIRO_HOME", str(kiro))
    monkeypatch.setenv("AFTERTONE_KIRO_STATE_DIR", str(state))
    monkeypatch.delenv("KIRO_SESSION_ID", raising=False)
    monkeypatch.delenv("AFTERTONE_KIRO_BIN", raising=False)
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_CLIENT", raising=False)
    monkeypatch.delenv("SSH_TTY", raising=False)
    monkeypatch.delenv("AFTERTONE_REMOTE_PORT", raising=False)
    monkeypatch.delenv("AFTERTONE_REMOTE_URL", raising=False)
    monkeypatch.delenv("SPEAK_SUMMARY_IGNORE_QUIET", raising=False)
    return {"home": home, "root": root, "kiro": kiro, "state": state}


def write_toml(root: Path, body: str) -> Path:
    p = root / ".cursor" / "hooks" / "speak_summary.toml"
    p.write_text(body, encoding="utf-8")
    return p


def write_session(kiro: Path, sid: str, rows: list, ws_hash: str = "abc123") -> Path:
    d = kiro / "sessions" / ws_hash / sid
    d.mkdir(parents=True, exist_ok=True)
    p = d / "messages.jsonl"
    with p.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return p


def assistant_row(mid: str, content: str) -> dict:
    return {
        "id": mid,
        "timestamp": "2026-11-29T11:50:31.345Z",
        "payload": {"type": "assistant", "content": content, "operationType": "Say"},
    }


class FakeDaemon:
    """Minimal stand-in for tts_daemon: records /say bodies, answers /healthz."""

    def __init__(self) -> None:
        self.calls: list = []
        self.headers: list = []
        daemon = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401
                return

            def _json(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.startswith("/healthz"):
                    self._json(200, {"ready": True, "port": daemon.port})
                else:
                    self.send_error(404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/say":
                    daemon.calls.append(body)
                    daemon.headers.append({k.lower(): v for k, v in self.headers.items()})
                    self._json(202, {"id": f"job-{len(daemon.calls)}"})
                else:
                    self.send_error(404)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def daemon(env):
    d = FakeDaemon().start()
    (env["root"] / ".cursor" / "hooks" / "state" / "tts-daemon.port").write_text(str(d.port))
    yield d
    d.stop()


@pytest.fixture
def no_quiet(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    os.environ["TZ"] = "UTC"
