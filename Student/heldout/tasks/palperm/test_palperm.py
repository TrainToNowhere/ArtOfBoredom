import unittest
from palperm import can_form_palindrome


class TestPalPerm(unittest.TestCase):
    def test_true(self):
        for s in ("", "a", "aab", "Tact Coa", "carerac"):
            self.assertTrue(can_form_palindrome(s), s)

    def test_false(self):
        for s in ("ab", "abc", "aabbcd"):
            self.assertFalse(can_form_palindrome(s), s)

    def test_ignores_punctuation(self):
        self.assertTrue(can_form_palindrome("a!b?a"))
