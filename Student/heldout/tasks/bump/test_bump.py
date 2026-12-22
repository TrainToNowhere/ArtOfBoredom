import unittest
from bump import bump_version


class TestBump(unittest.TestCase):
    def test_parts(self):
        self.assertEqual(bump_version("1.2.3", "major"), "2.0.0")
        self.assertEqual(bump_version("1.2.3", "minor"), "1.3.0")
        self.assertEqual(bump_version("1.2.3", "patch"), "1.2.4")

    def test_missing_parts(self):
        self.assertEqual(bump_version("1.2", "patch"), "1.2.1")
        self.assertEqual(bump_version("4", "minor"), "4.1.0")

    def test_multi_digit(self):
        self.assertEqual(bump_version("1.9.9", "minor"), "1.10.0")

    def test_invalid_part(self):
        with self.assertRaises(ValueError):
            bump_version("1.0.0", "build")
