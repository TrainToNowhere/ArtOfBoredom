import unittest
from bisect_impl import insertion_point


class TestInsertionPoint(unittest.TestCase):
    def test_values(self):
        data = [1, 3, 3, 3, 7, 9]
        self.assertEqual(insertion_point(data, 3), 1)
        self.assertEqual(insertion_point(data, 4), 4)
        self.assertEqual(insertion_point(data, 0), 0)
        self.assertEqual(insertion_point(data, 10), 6)

    def test_empty(self):
        self.assertEqual(insertion_point([], 5), 0)

    def test_large(self):
        data = list(range(0, 2_000_000, 2))
        self.assertEqual(insertion_point(data, 1_000_001), 500_001)
