"""Finding 6: widened credential keywords, with tight guards against false positives."""

import json

import pytest

from silly_questions.capture.redaction import redact

PW = "Hunter" + "2x"


@pytest.mark.parametrize(
    "line",
    [
        "DB_" + "PASS=" + PW,
        "db.pass" + ": " + PW,
        "PW" + "D=" + PW,
        "mysql_" + "pwd = " + PW,
        "AWS_" + "CREDENTIALS=" + PW,
        "credential" + ": " + PW,
        "proxy_" + "auth=" + PW,
        "X-Api" + "-Key: " + PW,
        "x-api" + "-key=" + PW,
        '{"api' + '-key": "' + PW + '"}',
    ],
)
def test_widened_keywords_are_redacted(line: str) -> None:
    out, reds = redact(line)
    assert PW not in out
    assert reds and all(r.kind == "secret_assignment" for r in reds)


@pytest.mark.parametrize(
    "text",
    [
        "The author: Jane wrote the passage about a compass.",
        "how to bypass: the proxy",
        "The password policy: twelve characters minimum",
        "auth_flow: described in chapter 3",
        "authors = 3 and credentials_rotation = weekly",
        "passes: 3",
        "input_tokens: 1200 and output_tokens=5",
        "mysql -p --port 3306 and tar -pxf archive.tar",
        "ls -p /tmp",
        "api-keys are rotated monthly",
    ],
)
def test_widened_keywords_leave_false_positives_alone(text: str) -> None:
    assert redact(text) == (text, [])


@pytest.mark.parametrize(
    "command",
    [
        "mysql -h db -u root -p" + PW + " app",
        "mysqldump -u root -p" + PW + " app > dump.sql",
        "mysql -p'" + PW + "'",
    ],
)
def test_mysql_attached_password_is_redacted(command: str) -> None:
    out, reds = redact(command)
    assert PW not in out
    assert [r.kind for r in reds] == ["cli_password"]


def test_widened_redaction_keeps_json_lines_valid() -> None:
    line = json.dumps({"env": "DB_" + "PASS=" + PW, "hdr": "X-Api" + "-Key: " + PW, "n": 1})
    out, _ = redact(line)
    assert PW not in out
    assert json.loads(out)["n"] == 1
