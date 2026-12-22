import json

import pytest

from silly_questions.capture.redaction import redact

PEM_BEGIN = "-----BEGIN " + "PRIVATE" + " KEY-----"
PEM_END = "-----END " + "PRIVATE" + " KEY-----"


@pytest.mark.parametrize(
    ("secret", "kind"),
    [
        ("sk-ant-" + "api03-" + "a" * 40, "anthropic_key"),
        ("sk-" + "proj-" + "b" * 30, "openai_key"),
        ("sk-" + "c" * 40, "openai_key"),
        ("ghp_" + "A" * 36, "github_token"),
        ("glpat-" + "x" * 20, "gitlab_token"),
        ("AKIA" + "A" * 16, "aws_access_key"),
        ("xoxb-" + "1" * 10 + "-" + "a" * 20, "slack_token"),
        ("eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxIn0" + ".c2lnbmF0dXJlc2ln", "jwt"),
    ],
)
def test_redacts_known_token_formats(secret: str, kind: str) -> None:
    out, reds = redact(f"use {secret} now")
    assert secret not in out and f"[REDACTED:{kind}]" in out
    assert [r.kind for r in reds] == [kind]


def test_redacts_assignments_private_keys_and_url_credentials() -> None:
    secrets = {"assign": "hun" + "ter2", "colon": "abc" + "123", "pem": "MIIE" + "secretbody", "url": "pa" + "55"}
    text = (
        "DB_PASS"
        + f"WORD={secrets['assign']}\n"
        + "api_"
        + f"key: {secrets['colon']}\n"
        + f"{PEM_BEGIN}\n{secrets['pem']}\n{PEM_END}\n"
        + "https://user:"
        + secrets["url"]
        + "@example.org/x"
    )
    out, _ = redact(text)
    assert all(s not in out for s in secrets.values())


def test_leaves_normal_prose_untouched() -> None:
    text = "The password policy requires twelve characters. Tokens are explained in chapter 3."
    assert redact(text) == (text, [])


def test_bearer_token_redacts_value_only() -> None:
    value = "a1B2" * 6
    out, reds = redact(f"Authorization: Bearer {value} end")
    assert out == "Authorization: Bearer [REDACTED:bearer_token] end"
    assert [r.kind for r in reds] == ["bearer_token"]


def test_short_bearer_is_not_a_token() -> None:
    text = "the bearer of bad news"
    assert redact(text) == (text, [])


def test_url_credentials_offsets_cover_password_only() -> None:
    text = "clone https://alice:" + "pw" + "123@host.example/repo.git"
    out, reds = redact(text)
    assert out == "clone https://alice:[REDACTED:url_credentials]@host.example/repo.git"
    assert (reds[0].start, reds[0].end) == (text.index("pw"), text.index("@host"))


def test_url_without_credentials_is_untouched() -> None:
    text = "see https://example.org:8080/path and mail a@b.org"
    assert redact(text) == (text, [])


def test_assignment_keeps_key_and_redacts_value_only() -> None:
    text = "export API" + "_KEY=" + "abc" + "def\nnext line"
    out, reds = redact(text)
    assert out == "export API_KEY=[REDACTED:secret_assignment]\nnext line"
    assert text[reds[0].start : reds[0].end] == "abcdef"


@pytest.mark.parametrize(
    "line",
    [
        "PASSWORD=" + "Hunter2x",
        'client_secret: "' + "s3cr3t value" + '"',
        "token = '" + "tok en1" + "'",
        '{"pass' + 'word": "' + "Hunter2x" + '"}',
        "Pass" + "word: " + "Hunter2x",
        "my.api" + "key=" + "Hunter2x",
        "private" + "_key_path: " + "Hunter2x",
        "token: Bearer " + "Hunter2x",
    ],
)
def test_assignment_variants(line: str) -> None:
    out, reds = redact(line)
    assert "Hunter2x" not in out and "s3cr3t" not in out and "tok en1" not in out
    assert reds and all(r.kind == "secret_assignment" for r in reds)


def test_json_escaped_values_inside_a_jsonl_line_are_redacted() -> None:
    inner = '{"pass' + 'word": "Hunter2x", "api_' + 'key": "Zk9"}'
    line = json.dumps({"type": "tool_result", "content": inner})
    assert '\\"Hunter2x\\"' in line
    out, _ = redact(line)
    assert "Hunter2x" not in out and "Zk9" not in out
    assert json.loads(out)["type"] == "tool_result"


def test_assignment_inside_text_with_backslash_n_does_not_swallow_the_rest() -> None:
    line = json.dumps({"text": "PASS" + "WORD=Hunter2x\nkeep this"})
    out, _ = redact(line)
    assert "Hunter2x" not in out and "keep this" in out


def test_private_key_spans_to_end_marker() -> None:
    text = f"a {PEM_BEGIN}\nAAAA\nBBBB\n{PEM_END} z"
    out, reds = redact(text)
    assert out == "a [REDACTED:private_key] z"
    assert reds[0].kind == "private_key"


def test_unterminated_private_key_is_redacted_to_end_of_text() -> None:
    out, _ = redact(f"a {PEM_BEGIN}\nAAAA\nBBBB")
    assert out == "a [REDACTED:private_key]"


def test_multiple_matches_use_original_offsets_and_are_sorted() -> None:
    k1 = "ghp_" + "A" * 36
    k2 = "AKIA" + "B" * 16
    text = f"x {k1} y {k2} z"
    out, reds = redact(text)
    assert out == "x [REDACTED:github_token] y [REDACTED:aws_access_key] z"
    assert [(r.kind, text[r.start : r.end]) for r in reds] == [("github_token", k1), ("aws_access_key", k2)]
    assert reds == sorted(reds, key=lambda r: r.start)


def test_overlapping_matches_are_redacted_once() -> None:
    key = "sk-ant-" + "api03-" + "a" * 40
    text = "API_" + "KEY=" + key
    out, reds = redact(text)
    assert out == "API_KEY=[REDACTED:anthropic_key]"
    assert len(reds) == 1 and key not in out


def test_no_match_returns_text_unchanged() -> None:
    assert redact("") == ("", [])


def test_long_alphanumeric_run_is_fast() -> None:
    text = "a" * 200_000
    assert redact(text) == (text, [])


def test_token_counts_are_not_secrets_and_json_stays_valid() -> None:
    line = json.dumps({"usage": {"input_tokens": 3, "cache_read_input_tokens": 25000, "output_tokens": 120}})
    out, reds = redact(line)
    assert out == line and reds == []
    assert json.loads(out)["usage"]["output_tokens"] == 120


def test_a_singular_token_key_is_still_redacted() -> None:
    out, reds = redact('{"auth_' + 'token": "' + "Hunter2x" + '"}')
    assert "Hunter2x" not in out and [r.kind for r in reds] == ["secret_assignment"]
