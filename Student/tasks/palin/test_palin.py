import unittest
from palin import is_palindrome


class TestPalin(unittest.TestCase):
    def test_basic(self):
        self.assertTrue(is_palindrome("racecar"))
        self.assertTrue(is_palindrome("A man, a plan, a canal: Panama"))  # ignore case/punct
        self.assertFalse(is_palindrome("hello"))
        self.assertTrue(is_palindrome(""))

    def test_punct_variant(self):
        self.assertTrue(is_palindrome("Was it a car or a cat I saw?"))


if __name__ == "__main__":
    unittest.main()
