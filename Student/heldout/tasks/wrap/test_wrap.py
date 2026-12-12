import unittest
from wrap import wrap_text


class TestWrap(unittest.TestCase):
    def test_greedy(self):
        self.assertEqual(wrap_text("the quick brown fox jumps", 10),
                         ["the quick", "brown fox", "jumps"])

    def test_exact_fit_and_whitespace(self):
        self.assertEqual(wrap_text("aa bb  cc\ndd", 5), ["aa bb", "cc dd"])

    def test_long_word(self):
        self.assertEqual(wrap_text("a supercalifragilistic b", 6), ["a", "supercalifragilistic", "b"])

    def test_empty(self):
        self.assertEqual(wrap_text("   ", 5), [])
