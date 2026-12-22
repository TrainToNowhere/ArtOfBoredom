import unittest
from semver import compare_versions


class TestSemver(unittest.TestCase):
    def test_basic_and_numeric(self):
        self.assertEqual(compare_versions("1.2.0", "1.2.0"), 0)
        self.assertEqual(compare_versions("1.2", "1.2.0"), 0)
        self.assertEqual(compare_versions("1.10.0", "1.2.0"), 1)
        self.assertEqual(compare_versions("0.9.9", "1.0.0"), -1)

    def test_prerelease(self):
        self.assertEqual(compare_versions("1.0.0-alpha", "1.0.0"), -1)
        self.assertEqual(compare_versions("1.0.0", "1.0.0-beta"), 1)
        self.assertEqual(compare_versions("1.0.0-alpha", "1.0.0-beta"), -1)


if __name__ == "__main__":
    unittest.main()
