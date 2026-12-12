import unittest
from islands import count_islands


class TestIslands(unittest.TestCase):
    def test_basic(self):
        grid = ["##..#",
                "#...#",
                "..#..",
                "....#"]
        self.assertEqual(count_islands(grid), 4)

    def test_diagonal_not_connected(self):
        self.assertEqual(count_islands(["#.", ".#"]), 2)

    def test_empty_and_large(self):
        self.assertEqual(count_islands([]), 0)
        self.assertEqual(count_islands(["#" * 300] * 300), 1)
