import unittest
from natsort import natural_sort


class TestNaturalSort(unittest.TestCase):
    def test_numbers_inside_names(self):
        self.assertEqual(natural_sort(["file10.txt", "file2.txt", "File1.txt"]),
                         ["File1.txt", "file2.txt", "file10.txt"])

    def test_mixed(self):
        self.assertEqual(natural_sort(["b10", "a", "b9"]), ["a", "b9", "b10"])

    def test_ties_by_plain_string(self):
        self.assertEqual(natural_sort(["x1", "x01"]), ["x01", "x1"])

    def test_empty(self):
        self.assertEqual(natural_sort([]), [])
