import unittest
from duration import parse_duration


class TestDuration(unittest.TestCase):
    def test_single_units(self):
        self.assertEqual(parse_duration("90s"), 90)
        self.assertEqual(parse_duration("5m"), 300)
        self.assertEqual(parse_duration("2d"), 172800)
        self.assertEqual(parse_duration("0s"), 0)

    def test_combined(self):
        self.assertEqual(parse_duration("1h30m"), 5400)
        self.assertEqual(parse_duration("1h1s"), 3601)
        self.assertEqual(parse_duration("1d2h3m4s"), 93784)
        self.assertEqual(parse_duration("12h"), 43200)

    def test_invalid(self):
        for s in ("", "1x", "m", "1m1h", "1h1h", "h1", "1.5h", " 1h"):
            with self.assertRaises(ValueError):
                parse_duration(s)


if __name__ == "__main__":
    unittest.main()
