import unittest
from rangeparse import expand_ranges


class TestExpandRanges(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(expand_ranges("1-3,5"), [1, 2, 3, 5])
        self.assertEqual(expand_ranges("7"), [7])

    def test_whitespace_and_empty(self):
        self.assertEqual(expand_ranges(" 1 - 2 , 4 "), [1, 2, 4])
        self.assertEqual(expand_ranges(""), [])

    def test_invalid(self):
        for s in ("3-1", "a", "1-", "1,,2"):
            with self.assertRaises(ValueError):
                expand_ranges(s)
