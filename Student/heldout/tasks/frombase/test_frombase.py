import unittest
from frombase import from_base


class TestFromBase(unittest.TestCase):
    def test_values(self):
        self.assertEqual(from_base("1010", 2), 10)
        self.assertEqual(from_base("FF", 16), 255)
        self.assertEqual(from_base("z", 36), 35)
        self.assertEqual(from_base("-10", 8), -8)
        self.assertEqual(from_base("0", 3), 0)

    def test_invalid(self):
        for text, base in (("", 10), ("2", 2), ("g", 16), ("-", 10), ("1", 1), ("1", 40)):
            with self.assertRaises(ValueError):
                from_base(text, base)
