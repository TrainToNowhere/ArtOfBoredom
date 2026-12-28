import pytest

from silly_questions.store.text import excerpt, normalize_phrasing


def test_normalize_phrasing() -> None:
    assert normalize_phrasing("  How do I  reset the Password?! ") == "how do i reset the password"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", ""),
        (" one\n two ", "one two"),
        ("exactly ten", "exactly…"),
        ("ten chars!", "ten chars!"),
        ("one two three", "one two…"),
        ("abcdefghi jk", "abcdefghi…"),
        ("abcdefghijklm", "abcdefghi…"),
    ],
)
def test_excerpt_cuts_after_a_word_to_ten_characters(text: str, expected: str) -> None:
    assert excerpt(text, 10) == expected
    assert len(excerpt(text, 10)) <= 10
