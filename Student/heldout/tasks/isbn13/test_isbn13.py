import unittest
from isbn13 import isbn13_valid


class TestISBN13(unittest.TestCase):
    def test_valid(self):
        for s in ("978-0-306-40615-7", "9780306406157", "978 3 16 148410 0"):
            self.assertTrue(isbn13_valid(s), s)

    def test_invalid(self):
        for s in ("978-0-306-40615-8", "978030640615", "97803064061577", "978030640615X", ""):
            self.assertFalse(isbn13_valid(s), s)
