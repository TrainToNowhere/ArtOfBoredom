import json

from silly_questions.capture.language import detect_language


def test_detect_language() -> None:
    assert detect_language("Wie kann ich das Passwort zurücksetzen und was muss ich dafür tun?") == "de"
    assert detect_language("How can I reset the password and what do I need to do?") == "en"
    assert detect_language("ok") == "und"


def test_jsonl_keys_do_not_bias_detection() -> None:
    line = json.dumps(
        {"type": "user", "message": {"role": "user", "content": "Wie kann ich das hier machen und warum"}}
    )
    assert detect_language(line + "\n") == "de"


def test_jsonl_content_blocks_and_mixed_lines() -> None:
    blocks = {"message": {"content": [{"type": "text", "text": "Please tell me what you need and how"}, 5, None]}}
    text = json.dumps(blocks) + "\n" + json.dumps(7) + "\n" + "not json at all\n"
    assert detect_language(text) == "en"


def test_non_text_strings_are_ignored() -> None:
    line = json.dumps({"the": "the and is are of to it", "id": "the the the the"})
    assert detect_language(line) == "und"


def test_tie_is_undetermined() -> None:
    assert detect_language("der the das and") == "und"


def test_no_stop_words_is_undetermined() -> None:
    assert detect_language("alpha beta gamma delta epsilon") == "und"
