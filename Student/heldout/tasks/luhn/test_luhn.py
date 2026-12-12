import unittest
from luhn import luhn_valid


class TestLuhn(unittest.TestCase):
    def test_valid(self):
        for s in ("4539 3195 0343 6467", "059", "055 444 285", "79927398713"):
            self.assertTrue(luhn_valid(s), s)

    def test_invalid_checksum(self):
        for s in ("8273 1232 7352 0569", "79927398710", "1234"):
            self.assertFalse(luhn_valid(s), s)

    def test_too_short(self):
        self.assertFalse(luhn_valid("0"))
        self.assertFalse(luhn_valid(" 0 "))

    def test_non_digits_rejected(self):
        for s in ("055a 444 285", "055-444-285", ""):
            self.assertFalse(luhn_valid(s), s)


if __name__ == "__main__":
    unittest.main()
