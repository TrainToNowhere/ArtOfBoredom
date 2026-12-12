import unittest
from topwords import top_words


class TestTopWords(unittest.TestCase):
    def test_counts_and_order(self):
        text = "the cat and the hat; The bat. cat!"
        self.assertEqual(top_words(text, 2), [("the", 3), ("cat", 2)])

    def test_tie_alphabetical(self):
        self.assertEqual(top_words("b a c", 3), [("a", 1), ("b", 1), ("c", 1)])

    def test_apostrophes_and_k(self):
        self.assertEqual(top_words("don't don't stop", 5), [("don't", 2), ("stop", 1)])
        self.assertEqual(top_words("", 3), [])
