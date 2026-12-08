"""Tests for SSH reverse-tunnel detection and remote /say routing in aftertone-kiro."""

import json

from conftest import FakeDaemon, assistant_row, write_session, write_toml

from aftertone_kiro import cli, config, hook, install, remote

SID = "sess_ssh"
REPLY = "Built cleanly.\n\n<spoken_summary>Remote kiro finished!!</spoken_summary>"


def _enable(sid: str = SID) -> None:
    st = config.load_state()
    st["enabled"] = True
    st["session_mode"] = "allowlist"
    st["sessions"] = [sid]
    config.save_state(st)


def test_is_ssh_session_markers():
    assert remote.is_ssh_session({}) is False
    assert remote.is_ssh_session({"SSH_CONNECTION": "10.0.0.5 52311 10.0.0.2 22"}) is True
    assert remote.is_ssh_session({"SSH_CLIENT": "10.0.0.5 52311 22"}) is True
    assert remote.is_ssh_session({"SSH_TTY": "/dev/pts/1"}) is True


def test_ssh_forward_port_precedence_and_disable():
    assert remote.ssh_forward_port({}, {}) == remote.DEFAULT_SSH_FORWARD_PORT
    assert remote.ssh_forward_port({"ssh_forward_port": 19001}, {}) == 19001
    assert (
        remote.ssh_forward_port({"ssh_forward_port": 19001}, {"AFTERTONE_REMOTE_PORT": "17777"})
        == 17777
    )
    assert remote.ssh_forward_port({"ssh_forward_port": 0}, {}) is None
    assert remote.ssh_forward_port({}, {"AFTERTONE_REMOTE_PORT": "off"}) is None


def test_resolve_remote_target_cases():
    # Normal local session
    r = remote.resolve_remote_target({}, {}, local_port=8765, probe=lambda _u: None)
    assert r.mode == "local"

    # SSH with live tunnel on 18765
    r = remote.resolve_remote_target(
        {},
        {"SSH_CONNECTION": "10.0.0.1 1 10.0.0.2 22"},
        local_port=8765,
        probe=lambda u: {"ready": True} if u == "http://127.0.0.1:18765" else None,
    )
    assert r.mode == "remote" and r.base_url == "http://127.0.0.1:18765"

    # tmux pane started locally, later reattached over SSH with RemoteForward 18765
    r = remote.resolve_remote_target(
        {},
        {},
        local_port=8765,
        probe=lambda u: {"ready": True} if u == "http://127.0.0.1:18765" else None,
    )
    assert r.mode == "remote" and r.ssh_detected is False

    # SSH with no tunnel -> fail open unless local fallback opted in
    r = remote.resolve_remote_target(
        {},
        {"SSH_CONNECTION": "10.0.0.1 1 10.0.0.2 22"},
        local_port=8765,
        probe=lambda _u: None,
    )
    assert r.mode == "ssh_no_tunnel"

    r_fallback = remote.resolve_remote_target(
        {"ssh_allow_local_fallback": True},
        {"SSH_CONNECTION": "10.0.0.1 1 10.0.0.2 22"},
        local_port=8765,
        probe=lambda _u: None,
    )
    assert r_fallback.mode == "local"

    # Same port as local daemon only counts as remote when SSH env is present
    r_local_same = remote.resolve_remote_target(
        {"ssh_forward_port": 8765},
        {},
        local_port=8765,
        probe=lambda _u: {"ready": True},
    )
    assert r_local_same.mode == "local"


def test_hook_routes_over_ssh_tunnel_with_remote_header(env):
    tunnel = FakeDaemon().start()
    try:
        write_session(env["kiro"], SID, [assistant_row("m1", REPLY)])
        _enable()
        ssh_env = {
            "SSH_CONNECTION": "100.64.0.1 51234 100.64.0.2 22",
            "AFTERTONE_REMOTE_PORT": str(tunnel.port),
        }
        out = hook.run({"hook_event_name": "Stop", "session_id": SID}, env=ssh_env)
        assert out.startswith("ok ") and "via=remote_ssh" in out
        assert len(tunnel.calls) == 1
        assert tunnel.calls[0]["text"] == "Remote kiro finished!!"
        assert tunnel.headers[0].get(remote.REMOTE_HEADER.lower()) == "1"
    finally:
        tunnel.stop()


def test_hook_ssh_without_tunnel_skips_cleanly(env):
    write_session(env["kiro"], SID, [assistant_row("m1", REPLY)])
    _enable()
    ssh_env = {
        "SSH_CONNECTION": "100.64.0.1 51234 100.64.0.2 22",
        "AFTERTONE_REMOTE_PORT": "0",
    }
    out = hook.run({"hook_event_name": "Stop", "session_id": SID}, env=ssh_env)
    assert out == "skip ssh_no_tunnel ssh_forward_disabled"


def test_doctor_and_speak_over_ssh_tunnel_without_local_aftertone_install(env, monkeypatch, capsys):
    tunnel = FakeDaemon().start()
    try:
        install.install(bin_cmd="/opt/bin/aftertone-kiro")
        capsys.readouterr()

        monkeypatch.setenv("SSH_CONNECTION", "100.64.0.1 51234 100.64.0.2 22")
        monkeypatch.setenv("AFTERTONE_REMOTE_PORT", str(tunnel.port))
        # No speak_summary.toml on the headless remote box — doctor should still pass!
        rc = cli.main(["doctor"])
        doc = json.loads(capsys.readouterr().out)
        assert rc == 0, doc
        assert doc["remote_mode"] == "remote"
        assert doc["remote_target"] == f"http://127.0.0.1:{tunnel.port}"

        rc_speak = cli.main(["speak", "Hello", "via", "SSH!!"])
        sp = json.loads(capsys.readouterr().out)
        assert rc_speak == 0
        assert sp["remote_target"] == f"http://127.0.0.1:{tunnel.port}"
        assert tunnel.calls[-1]["text"] == "Hello via SSH!!"
        assert tunnel.headers[-1].get(remote.REMOTE_HEADER.lower()) == "1"
    finally:
        tunnel.stop()


def test_doctor_reports_actionable_ssh_tunnel_issue_when_down(env, monkeypatch, capsys):
    install.install(bin_cmd="/opt/bin/aftertone-kiro")
    capsys.readouterr()
    monkeypatch.setenv("SSH_CONNECTION", "100.64.0.1 51234 100.64.0.2 22")
    monkeypatch.setenv("AFTERTONE_REMOTE_PORT", "1")
    rc = cli.main(["doctor"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["remote_mode"] == "ssh_no_tunnel"
    assert any("RemoteForward" in issue for issue in doc["issues"])
    assert not any("shared config missing" in issue for issue in doc["issues"])


def test_status_reflects_quiet_hours_in_this_session_speaks(env, daemon, monkeypatch, capsys):
    write_toml(env["root"], 'enabled = true\nquiet_hours = "00:00-23:59"\n')
    monkeypatch.setenv("KIRO_SESSION_ID", SID)
    cli.main(["on"])
    capsys.readouterr()

    cli.main(["status"])
    st = json.loads(capsys.readouterr().out)
    assert st["in_quiet_hours"] is True
    assert st["this_session_speaks"] is False

    monkeypatch.setenv("SPEAK_SUMMARY_IGNORE_QUIET", "1")
    cli.main(["status"])
    st2 = json.loads(capsys.readouterr().out)
    assert st2["in_quiet_hours"] is False
    assert st2["this_session_speaks"] is True
