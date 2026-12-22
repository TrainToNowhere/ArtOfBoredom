import unittest
from dayofyear import day_of_year


class TestDayOfYear(unittest.TestCase):
    def test_values(self):
        self.assertEqual(day_of_year("2023-01-01"), 1)
        self.assertEqual(day_of_year("2023-12-31"), 365)
        self.assertEqual(day_of_year("2024-03-01"), 61)
        self.assertEqual(day_of_year("2000-12-31"), 366)
        self.assertEqual(day_of_year("1900-03-01"), 60)

    def test_invalid(self):
        for s in ("2023-02-29", "2023-13-01", "2023-00-10", "2023-1-1", "x"):
            with self.assertRaises(ValueError):
                day_of_year(s)
