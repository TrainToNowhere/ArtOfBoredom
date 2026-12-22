import unittest
from tobase import to_base


class TestToBase(unittest.TestCase):
    def test_values(self):
        self.assertEqual(to_base(10, 2), "1010")
        self.assertEqual(to_base(255, 16), "ff")
        self.assertEqual(to_base(35, 36), "z")
        self.assertEqual(to_base(0, 7), "0")
        self.assertEqual(to_base(-8, 8), "-10")

    def test_round_trip(self):
        for base in (2, 3, 16, 36):
            for n in (1, 99, 12345):
                self.assertEqual(int(to_base(n, base), base), n)

    def test_invalid_base(self):
        for b in (0, 1, 37):
            with self.assertRaises(ValueError):
                to_base(5, b)
