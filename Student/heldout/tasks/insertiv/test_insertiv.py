import unittest
from insertiv import insert_interval


class TestInsertInterval(unittest.TestCase):
    def test_merge_middle(self):
        self.assertEqual(insert_interval([(1, 2), (3, 5), (6, 7), (8, 10)], (4, 8)),
                         [(1, 2), (3, 10)])

    def test_no_overlap(self):
        self.assertEqual(insert_interval([(1, 3), (6, 9)], (4, 5)), [(1, 3), (4, 5), (6, 9)])
        self.assertEqual(insert_interval([], (2, 3)), [(2, 3)])

    def test_touching_and_edges(self):
        self.assertEqual(insert_interval([(1, 3)], (3, 4)), [(1, 4)])
        self.assertEqual(insert_interval([(5, 6)], (0, 1)), [(0, 1), (5, 6)])

    def test_not_mutated(self):
        data = [(1, 2)]
        insert_interval(data, (0, 5))
        self.assertEqual(data, [(1, 2)])
