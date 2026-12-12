import unittest
from runs import runs, unruns


class TestRuns(unittest.TestCase):
    def test_runs(self):
        self.assertEqual(runs([1, 1, 2, 3, 3, 3]), [(1, 2), (2, 1), (3, 3)])
        self.assertEqual(runs(["a", "a", "b", "a"]), [("a", 2), ("b", 1), ("a", 1)])
        self.assertEqual(runs([]), [])

    def test_unruns(self):
        self.assertEqual(unruns([(0, 3), (1, 1)]), [0, 0, 0, 1])
        self.assertEqual(unruns([]), [])

    def test_round_trip(self):
        seq = [None, None, 5, 5, 5, "x"]
        self.assertEqual(unruns(runs(seq)), seq)
