import unittest
from buildtag import compare_builds


class TestCompareBuilds(unittest.TestCase):
    def test_numeric_not_lexical(self):
        self.assertEqual(compare_builds("2024-10-3", "2024-9-12"), 1)
        self.assertEqual(compare_builds("2024-9-12", "2024-10-3"), -1)

    def test_equal(self):
        self.assertEqual(compare_builds("2024-1-7", "2024-1-7"), 0)

    def test_missing_segments_are_zero(self):
        self.assertEqual(compare_builds("2024-1", "2024-1-0"), 0)
        self.assertEqual(compare_builds("2024-1", "2024-1-1"), -1)

    def test_leading_zeros(self):
        self.assertEqual(compare_builds("2024-01-07", "2024-1-7"), 0)


if __name__ == "__main__":
    unittest.main()
