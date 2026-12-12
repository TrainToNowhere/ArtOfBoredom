import unittest
from covered import covered_length


class TestCovered(unittest.TestCase):
    def test_overlap_counted_once(self):
        self.assertAlmostEqual(covered_length([(1, 4), (2, 6), (8, 9)]), 6)

    def test_unsorted_and_nested(self):
        self.assertAlmostEqual(covered_length([(10, 12), (0, 5), (1, 2)]), 7)

    def test_degenerate_and_empty(self):
        self.assertAlmostEqual(covered_length([(3, 3), (5, 4)]), 0)
        self.assertAlmostEqual(covered_length([]), 0)

    def test_floats(self):
        self.assertAlmostEqual(covered_length([(0.5, 1.25), (1.0, 2.0)]), 1.5)
