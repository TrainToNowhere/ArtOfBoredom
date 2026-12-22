import unittest
from isbn10 import isbn10_valid


class TestISBN10(unittest.TestCase):
    def test_valid(self):
        for s in ("0-306-40615-2", "3-598-21508-8", "3-598-21507-X", "0306406152"):
            self.assertTrue(isbn10_valid(s), s)

    def test_invalid(self):
        for s in ("3-598-21508-9", "3-598-21507-A", "3-598-2X507-9", "359821507", "3598215088X", ""):
            self.assertFalse(isbn10_valid(s), s)
