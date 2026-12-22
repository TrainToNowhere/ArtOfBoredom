from silly_questions.store.text import normalize_phrasing


def test_normalize_phrasing() -> None:
    assert normalize_phrasing("  How do I  reset the Password?! ") == "how do i reset the password"
