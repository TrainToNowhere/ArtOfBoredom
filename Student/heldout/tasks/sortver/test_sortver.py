import unittest
from sortver import sort_versions


class TestSortVersions(unittest.TestCase):
    def test_numeric_order(self):
        self.assertEqual(sort_versions(["1.10", "1.2", "1.9.1"]), ["1.2", "1.9.1", "1.10"])

    def test_equal_versions_are_stable(self):
        self.assertEqual(sort_versions(["1.0", "0.9", "1"]), ["0.9", "1.0", "1"])
        self.assertEqual(sort_versions(["1", "1.0.0"]), ["1", "1.0.0"])

    def test_empty_and_not_mutated(self):
        self.assertEqual(sort_versions([]), [])
        data = ["2", "1"]
        sort_versions(data)
        self.assertEqual(data, ["2", "1"])
