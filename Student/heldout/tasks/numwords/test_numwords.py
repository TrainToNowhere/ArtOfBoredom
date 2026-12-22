import unittest
from numwords import number_to_words


class TestNumberWords(unittest.TestCase):
    def test_small(self):
        self.assertEqual(number_to_words(0), "zero")
        self.assertEqual(number_to_words(13), "thirteen")
        self.assertEqual(number_to_words(21), "twenty-one")
        self.assertEqual(number_to_words(40), "forty")

    def test_hundreds(self):
        self.assertEqual(number_to_words(100), "one hundred")
        self.assertEqual(number_to_words(105), "one hundred and five")
        self.assertEqual(number_to_words(999), "nine hundred and ninety-nine")

    def test_range(self):
        for n in (-1, 1000):
            with self.assertRaises(ValueError):
                number_to_words(n)
