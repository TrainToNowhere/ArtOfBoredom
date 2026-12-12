import unittest
from intersect import intersect


class TestIntersect(unittest.TestCase):
    def test_classic(self):
        a = [(0, 2), (5, 10), (13, 23), (24, 25)]
        b = [(1, 5), (8, 12), (15, 24), (25, 26)]
        self.assertEqual(intersect(a, b),
                         [(1, 2), (5, 5), (8, 10), (15, 23), (24, 24), (25, 25)])

    def test_empty(self):
        self.assertEqual(intersect([], [(1, 2)]), [])
        self.assertEqual(intersect([(1, 2)], [(3, 4)]), [])

    def test_containment(self):
        self.assertEqual(intersect([(0, 100)], [(2, 3), (50, 60)]), [(2, 3), (50, 60)])
