import unittest
from titlecase import title_case


class TestTitleCase(unittest.TestCase):
    def test_small_words(self):
        self.assertEqual(title_case("the lord of the rings"), "The Lord of the Rings")
        self.assertEqual(title_case("war AND peace"), "War and Peace")

    def test_last_word_capitalized(self):
        self.assertEqual(title_case("what to look in"), "What to Look In")

    def test_edge(self):
        self.assertEqual(title_case(""), "")
        self.assertEqual(title_case("a"), "A")
        self.assertEqual(title_case("hELLO"), "Hello")
