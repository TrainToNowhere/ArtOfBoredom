import unittest
from rangefmt import compress_ranges


class TestCompressRanges(unittest.TestCase):
    def test_runs(self):
        self.assertEqual(compress_ranges([1, 2, 3, 5, 7, 8]), "1-3,5,7-8")

    def test_unsorted_duplicates(self):
        self.assertEqual(compress_ranges([3, 1, 2, 2, 10]), "1-3,10")

    def test_single_and_empty(self):
        self.assertEqual(compress_ranges([4]), "4")
        self.assertEqual(compress_ranges([]), "")

    def test_negative(self):
        self.assertEqual(compress_ranges([-2, -1, 0, 2]), "-2-0,2")
