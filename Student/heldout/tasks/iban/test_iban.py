import unittest
from iban import iban_valid


class TestIBAN(unittest.TestCase):
    def test_valid(self):
        for s in ("DE89 3704 0044 0532 0130 00", "GB82WEST12345698765432", "gb82 west 1234 5698 7654 32"):
            self.assertTrue(iban_valid(s), s)

    def test_invalid(self):
        for s in ("DE89 3704 0044 0532 0130 01", "GB82WEST1234569876543!", "1282WEST12345698765432",
                  "DE89", ""):
            self.assertFalse(iban_valid(s), s)
