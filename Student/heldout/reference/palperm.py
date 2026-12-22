from collections import Counter


def can_form_palindrome(s: str) -> bool:
    counts = Counter(c for c in s.lower() if c.isalnum())
    return sum(n % 2 for n in counts.values()) <= 1
