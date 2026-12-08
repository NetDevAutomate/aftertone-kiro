from datetime import datetime

from aftertone_kiro import speak


def test_extract_last_tag_only():
    text = "a <spoken_summary>first</spoken_summary> b <spoken_summary>second!!</spoken_summary>"
    assert speak.extract_spoken_summary(text) == "second!!"


def test_extract_missing_or_empty():
    assert speak.extract_spoken_summary("no tag here") is None
    assert speak.extract_spoken_summary("<spoken_summary></spoken_summary>") is None
    assert speak.extract_spoken_summary("<spoken_summary>unclosed") is None


def test_extract_case_insensitive_and_strict_tag_name():
    assert speak.extract_spoken_summary("<SPOKEN_SUMMARY>Upper!!</SPOKEN_SUMMARY>") == "Upper!!"
    assert (
        speak.extract_spoken_summary('<spoken_summary state="happy">Attr!!</spoken_summary>')
        == "Attr!!"
    )
    assert speak.extract_spoken_summary("<spoken_summary_note>nope</spoken_summary>") is None


def test_strip_markdown_keeps_prose():
    s = speak.strip_markdown("Done. See `cli.py` and **bold** [link](http://x) ```code```.")
    assert s == "Done. See cli.py and bold link ."


def test_tag_only_default_and_override():
    assert speak.tag_only({}) is True
    assert speak.tag_only({"summary_mode": "tag_only"}) is True
    assert speak.tag_only({"summary_mode": "heuristic"}) is False
    assert speak.tag_only({"only_speak_spoken_summary": False}) is False


def test_build_speech_text_tag_only_silent_without_tag():
    assert speak.build_speech_text("Just prose. More prose.", {}) is None


def test_build_speech_text_heuristic_fallback():
    cfg = {"summary_mode": "heuristic", "heuristic_max_sentences": 1}
    assert speak.build_speech_text("First one. Second one.", cfg) == "First one."


def test_build_speech_text_caps_length():
    long = "word " * 200
    cfg = {"spoken_summary_max_chars": 60}
    out = speak.build_speech_text(f"<spoken_summary>{long}</spoken_summary>", cfg)
    assert out is not None and len(out) <= 61


def test_quiet_hours_overnight_and_daytime():
    assert speak.in_quiet_hours("22:00-08:00", datetime(2026, 1, 1, 23, 0), env={}) is True
    assert speak.in_quiet_hours("22:00-08:00", datetime(2026, 1, 1, 12, 0), env={}) is False
    assert speak.in_quiet_hours("09:00-17:00", datetime(2026, 1, 1, 12, 0), env={}) is True
    assert speak.in_quiet_hours("", datetime(2026, 1, 1, 12, 0), env={}) is False
    assert speak.in_quiet_hours("garbage", datetime(2026, 1, 1, 12, 0), env={}) is False
    assert (
        speak.in_quiet_hours(
            "22:00-08:00",
            datetime(2026, 1, 1, 23, 0),
            env={"SPEAK_SUMMARY_IGNORE_QUIET": "1"},
        )
        is False
    )


def test_say_payload_bounds_and_mode():
    p = speak.say_payload("hi", {"total_step": 99, "speed": "fast", "mode": "weird", "lang": "fr"})
    assert p == {
        "text": "hi",
        "totalStep": 32,
        "speed": 1.0,
        "lang": "fr",
        "mode": "queue",
        "source": "kiro-cli",
    }
