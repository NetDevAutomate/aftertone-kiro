import io
import json

import pytest
from conftest import assistant_row, write_session, write_toml

from aftertone_kiro import cli, config, hook, install, paths

SID = "sess_hook"
REPLY = "Did the thing.\n\n<spoken_summary>All done!! Next, run the tests??</spoken_summary>"


def _enable(sid=SID, mode="allowlist"):
    st = config.load_state()
    st["enabled"] = True
    st["session_mode"] = mode
    if mode == "allowlist":
        st["sessions"] = [sid]
    config.save_state(st)


def _event(sid=SID):
    return {"hook_event_name": "Stop", "session_id": sid, "cwd": "/tmp", "running_jobs": []}


def test_hook_speaks_from_transcript(env, daemon):
    write_toml(env["root"], 'enabled = true\nspeed = 1.15\nlang = "en"\n')
    write_session(env["kiro"], SID, [assistant_row("m1", REPLY)])
    _enable()
    out = hook.run(_event(), env={})
    assert out.startswith("ok "), out
    assert daemon.calls == [
        {
            "text": "All done!! Next, run the tests??",
            "totalStep": 8,
            "speed": 1.15,
            "lang": "en",
            "mode": "queue",
            "source": "kiro-cli",
        }
    ]


def test_hook_dedupes_same_message(env, daemon):
    write_session(env["kiro"], SID, [assistant_row("m1", REPLY)])
    _enable()
    assert hook.run(_event(), env={}).startswith("ok ")
    assert hook.run(_event(), env={}).startswith("skip already_spoken")
    assert len(daemon.calls) == 1


def test_hook_skips_unlisted_session(env, daemon):
    write_session(env["kiro"], "other", [assistant_row("m1", REPLY)])
    _enable()
    assert hook.run(_event("other"), env={}).startswith("skip session_not_enabled")
    assert daemon.calls == []


def test_hook_mode_all_speaks_any_session(env, daemon):
    write_session(env["kiro"], "other", [assistant_row("m1", REPLY)])
    _enable(mode="all")
    assert hook.run(_event("other"), env={}).startswith("ok ")


def test_hook_respects_shared_kill_switch(env, daemon):
    write_toml(env["root"], "enabled = false\n")
    write_session(env["kiro"], SID, [assistant_row("m1", REPLY)])
    _enable()
    assert hook.run(_event(), env={}) == "skip shared_disabled"
    assert daemon.calls == []


def test_hook_silent_without_tag(env, daemon):
    write_session(env["kiro"], SID, [assistant_row("m1", "Plain prose reply. No tag.")])
    _enable()
    assert hook.run(_event(), env={}) == "skip no_speakable_text"


def test_hook_prefers_event_message_when_present(env, daemon):
    _enable()
    ev = {**_event(), "last_assistant_message": "<spoken_summary>From event!!</spoken_summary>"}
    assert hook.run(ev, env={}).startswith("ok ")
    assert daemon.calls[0]["text"] == "From event!!"


def test_hook_ignores_other_events_and_subagents(env, daemon):
    assert hook.run({"hook_event_name": "UserPromptSubmit"}, env={}).startswith("skip event:")
    assert hook.run({"hook_event_name": "SubagentStop", "session_id": SID}, env={}) == (
        "skip subagent"
    )


def test_hook_daemon_down_is_logged_not_raised(env):
    write_session(env["kiro"], SID, [assistant_row("m1", REPLY)])
    _enable()
    (env["root"] / ".cursor" / "hooks" / "state" / "tts-daemon.port").write_text("1")
    assert hook.run(_event(), env={}).startswith("error daemon_unreachable")


def test_hook_main_always_exit_zero_and_silent(env, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("this is not json"))
    assert hook.main() == 0
    assert capsys.readouterr().out == ""
    assert paths.hook_log_file().is_file()


# --- CLI -----------------------------------------------------------------


def test_cli_on_off_toggle_with_env_session(env, monkeypatch, capsys):
    monkeypatch.setenv("KIRO_SESSION_ID", SID)
    assert cli.main(["on"]) == 0
    st = config.load_state()
    assert st["sessions"] == [SID] and st["session_mode"] == "allowlist"
    assert cli.main(["toggle"]) == 0
    assert config.load_state()["sessions"] == []
    assert cli.main(["toggle"]) == 0
    assert config.load_state()["sessions"] == [SID]
    assert cli.main(["off", "--all"]) == 0
    assert config.load_state()["enabled"] is False
    capsys.readouterr()


def test_cli_on_without_session_fails_clearly(env, capsys):
    assert cli.main(["on"]) == 2
    assert "no_session_id" in capsys.readouterr().out


def test_cli_on_all(env, capsys):
    assert cli.main(["on", "--all"]) == 0
    assert config.load_state()["session_mode"] == "all"


def test_cli_status_json(env, daemon, monkeypatch, capsys):
    monkeypatch.setenv("KIRO_SESSION_ID", SID)
    cli.main(["on"])
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["daemon_up"] is True
    assert data["this_session_speaks"] is True
    assert data["global_hook_registered"] is False


def test_install_writes_hook_prompts_steering_and_moves_legacy(env, capsys):
    legacy = env["kiro"] / "hooks" / "aftertone-speak.py"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("old shim")
    report = install.install(bin_cmd="/opt/bin/aftertone-kiro")
    doc = json.loads((env["kiro"] / "hooks" / "aftertone.json").read_text())
    assert doc["version"] == "v1"
    h = doc["hooks"][0]
    assert h["trigger"] == "Stop"
    assert h["action"] == {"type": "command", "command": "/opt/bin/aftertone-kiro hook"}
    assert h["timeout"] == install.HOOK_TIMEOUT_S
    for name in install.PROMPTS:
        p = env["kiro"] / "prompts" / f"aftertone-{name}.md"
        assert p.is_file() and "/opt/bin/aftertone-kiro" in p.read_text()
    assert (env["kiro"] / "steering" / install.STEERING_FILE).is_file()
    assert not legacy.exists()
    assert any("moved broken leftover" in line for line in report)


def test_install_keeps_existing_steering_and_backs_up_prompts(env):
    steering = env["kiro"] / "steering" / install.STEERING_FILE
    steering.parent.mkdir(parents=True)
    steering.write_text("mine")
    prompt = env["kiro"] / "prompts" / "aftertone-on.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("old prompt")
    install.install(bin_cmd="/opt/bin/aftertone-kiro")
    assert steering.read_text() == "mine"
    assert list(prompt.parent.glob("aftertone-on.md.bak.*"))


def test_shadowing_skill_symlink_is_reported_by_install_and_doctor(env, capsys):
    skills = env["kiro"] / "skills"
    skills.mkdir(parents=True)
    target = env["home"] / ".agents" / "skills" / "aftertone-on"
    target.mkdir(parents=True)
    (skills / "aftertone-on").symlink_to(target)
    (skills / "aftertone-off").mkdir()  # a real directory shadows too
    (skills / "unrelated").mkdir()

    assert sorted(p.name for p in install.shadowing_skills()) == ["aftertone-off", "aftertone-on"]
    report = install.install(bin_cmd="/opt/bin/aftertone-kiro")
    warnings = [line for line in report if line.startswith("WARNING: skill ")]
    assert len(warnings) == 2 and "aftertone-on prompt" in " ".join(warnings)

    rc = cli.main(["doctor"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert sum("shadows the @aftertone-" in i for i in out["issues"]) == 2


def test_install_twice_writes_no_second_backup(env):
    install.install(bin_cmd="/opt/bin/aftertone-kiro")
    prompts = env["kiro"] / "prompts"
    assert not list(prompts.glob("*.bak.*"))
    report = install.install(bin_cmd="/opt/bin/aftertone-kiro")
    assert not list(prompts.glob("*.bak.*"))
    assert any(line.startswith("unchanged: ") for line in report)


def test_toggle_prompt_routes_on_off_status_to_cli(env):
    install.install(bin_cmd="/opt/bin/aftertone-kiro")
    text = (env["kiro"] / "prompts" / "aftertone-toggle.md").read_text()
    for sub in ("on", "off", "status", "toggle"):
        assert f"`/opt/bin/aftertone-kiro {sub}`" in text


def test_install_then_uninstall(env):
    install.install(bin_cmd="/opt/bin/aftertone-kiro")
    install.uninstall(remove_steering=True)
    assert not (env["kiro"] / "hooks" / "aftertone.json").exists()
    assert not (env["kiro"] / "steering" / install.STEERING_FILE).exists()
    assert not list((env["kiro"] / "prompts").glob("aftertone-*.md"))


def test_hook_command_quotes_paths_with_spaces(env):
    assert install.hook_command("/Users/a b/aftertone-kiro") == "'/Users/a b/aftertone-kiro' hook"
    assert install.hook_command("'/usr/bin/python3' -m aftertone_kiro") == (
        "'/usr/bin/python3' -m aftertone_kiro hook"
    )
    install.install(bin_cmd="/Users/a b/aftertone-kiro")
    prompt = (env["kiro"] / "prompts" / "aftertone-on.md").read_text()
    assert "`'/Users/a b/aftertone-kiro' on`" in prompt


@pytest.mark.parametrize("bad", ["", "   ", "[]", "42"])
def test_read_event_tolerates_garbage(bad):
    assert hook.read_event(bad) == {}
