import unittest
from fmtdur import format_duration


class TestFormatDuration(unittest.TestCase):
    def test_values(self):
        self.assertEqual(format_duration(90), "1m30s")
        self.assertEqual(format_duration(3600), "1h")
        self.assertEqual(format_duration(93784), "1d2h3m4s")
        self.assertEqual(format_duration(86401), "1d1s")

    def test_zero_and_negative(self):
        self.assertEqual(format_duration(0), "0s")
        with self.assertRaises(ValueError):
            format_duration(-5)
