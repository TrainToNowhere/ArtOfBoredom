import unittest
from hms import parse_hms


class TestHMS(unittest.TestCase):
    def test_values(self):
        self.assertEqual(parse_hms("01:02:03"), 3723)
        self.assertEqual(parse_hms("00:59"), 59)
        self.assertEqual(parse_hms("100:00:00"), 360000)

    def test_invalid(self):
        for s in ("", "1:2:3", "00:60", "00:00:60", "aa:bb", "1:00:00:00", "-1:00:00"):
            with self.assertRaises(ValueError):
                parse_hms(s)
