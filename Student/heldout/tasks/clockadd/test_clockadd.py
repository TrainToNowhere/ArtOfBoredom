import unittest
from clockadd import add_minutes


class TestAddMinutes(unittest.TestCase):
    def test_forward(self):
        self.assertEqual(add_minutes("10:15", 30), "10:45")
        self.assertEqual(add_minutes("23:50", 20), "00:10")
        self.assertEqual(add_minutes("00:00", 1440 * 2 + 61), "01:01")

    def test_backward(self):
        self.assertEqual(add_minutes("00:05", -10), "23:55")

    def test_invalid(self):
        for s in ("24:00", "9:00", "12:60", "ab:cd"):
            with self.assertRaises(ValueError):
                add_minutes(s, 1)
