from conftest import assistant_row, write_session, write_toml

from aftertone_kiro import config, paths, transcript

TOML = """
# comment
enabled = true# glued comment (upstream regex bug)
port = 8765
speed = 1.15
lang = "en"
quiet_hours = ""
total_step = 8
summary_mode = "tag_only"
session_mode = "allowlist"
"""


def test_shared_config_parses_real_shape(env):
    write_toml(env["root"], TOML)
    cfg = config.load_shared_config(paths.install_root())
    assert cfg["enabled"] is True
    assert cfg["port"] == 8765
    assert cfg["speed"] == 1.15
    assert cfg["summary_mode"] == "tag_only"


def test_fallback_parser_matches_tomllib():
    cfg = config._parse_toml_fallback(TOML)
    assert cfg["enabled"] is True
    assert cfg["lang"] == "en"
    assert cfg["quiet_hours"] == ""
    assert cfg["speed"] == 1.15


def test_missing_config_is_empty(env):
    assert config.load_shared_config(paths.install_root()) == {}


def test_state_roundtrip_and_dedupe(env):
    st = config.load_state()
    assert st["enabled"] is True and st["session_mode"] == "allowlist"
    st["sessions"] = ["a", "b", "a"]
    config.save_state(st)
    again = config.load_state()
    assert again["sessions"] == ["a", "b"]
    assert (env["state"] / "state.json").is_file()


def test_state_caps_sessions(env):
    st = config.load_state()
    st["sessions"] = [f"s{i}" for i in range(100)]
    config.save_state(st)
    assert len(config.load_state()["sessions"]) == config.MAX_SESSIONS


def test_messages_file_lookup(env):
    p = write_session(env["kiro"], "sess_1", [assistant_row("m1", "hi")])
    assert transcript.messages_file("sess_1") == p
    assert transcript.messages_file("sess_nope") is None
    assert transcript.messages_file("../etc") is None


def test_last_assistant_message_skips_non_assistant_and_empty(env):
    rows = [
        assistant_row("m1", "older reply"),
        {"id": "x", "timestamp": "", "payload": {"type": "user", "content": "q"}},
        assistant_row("m2", "newer reply <spoken_summary>Hi!!</spoken_summary>"),
        {"id": "y", "timestamp": "", "payload": {"type": "turn_end"}},
        "not json at all",
    ]
    p = write_session(env["kiro"], "sess_2", rows[:-1])
    with p.open("a") as fh:
        fh.write(rows[-1] + "\n")
    msg = transcript.last_assistant_message(p)
    assert msg is not None and msg.id == "m2" and "newer" in msg.content


def test_last_assistant_message_list_content(env):
    row = assistant_row("m3", "")
    row["payload"]["content"] = [{"type": "text", "text": "part one"}, "part two"]
    p = write_session(env["kiro"], "sess_3", [row])
    msg = transcript.last_assistant_message(p)
    assert msg is not None and msg.content == "part one\npart two"


def test_tail_read_large_file(env):
    rows = [assistant_row(f"m{i}", "x" * 2000) for i in range(600)]
    p = write_session(env["kiro"], "sess_big", rows)
    assert p.stat().st_size > transcript.TAIL_BYTES
    msg = transcript.last_assistant_message(p)
    assert msg is not None and msg.id == "m599"


def test_last_assistant_message_prefers_tagged_row_within_same_turn(env):
    rows = [
        {"id": "u1", "timestamp": "", "payload": {"type": "user", "content": "turn 1"}},
        assistant_row("m1", "Old <spoken_summary>Old turn!!</spoken_summary>"),
        {"id": "u2", "timestamp": "", "payload": {"type": "user", "content": "turn 2"}},
        assistant_row("m2", "Done.\n<spoken_summary>Current turn!!</spoken_summary>"),
        assistant_row("m3", "Trailing note without tag."),
    ]
    p = write_session(env["kiro"], "sess_turn", rows)
    msg = transcript.last_assistant_message(p)
    assert msg is not None and msg.id == "m2"


def test_last_assistant_message_never_replays_previous_turn_tag(env):
    rows = [
        {"id": "u1", "timestamp": "", "payload": {"type": "user", "content": "turn 1"}},
        assistant_row("m1", "Old <spoken_summary>Old turn!!</spoken_summary>"),
        {"id": "u2", "timestamp": "", "payload": {"type": "user", "content": "turn 2"}},
        assistant_row("m2", "Plain reply in turn 2 with no tag."),
    ]
    p = write_session(env["kiro"], "sess_no_replay", rows)
    msg = transcript.last_assistant_message(p)
    assert msg is not None and msg.id == "m2"
