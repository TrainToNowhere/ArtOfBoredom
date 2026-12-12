import unittest
from intervals import merge


class TestMerge(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(merge([]), [])

    def test_overlapping_and_unsorted(self):
        self.assertEqual(merge([(8, 10), (1, 3), (2, 6), (15, 18)]),
                         [(1, 6), (8, 10), (15, 18)])

    def test_touching_intervals_merge(self):
        self.assertEqual(merge([(1, 3), (3, 5)]), [(1, 5)])

    def test_nested(self):
        self.assertEqual(merge([(1, 10), (2, 3), (4, 5)]), [(1, 10)])

    def test_disjoint_kept(self):
        self.assertEqual(merge([(5, 6), (1, 2)]), [(1, 2), (5, 6)])

    def test_input_not_mutated(self):
        data = [(3, 4), (1, 2)]
        merge(data)
        self.assertEqual(data, [(3, 4), (1, 2)])


if __name__ == "__main__":
    unittest.main()
