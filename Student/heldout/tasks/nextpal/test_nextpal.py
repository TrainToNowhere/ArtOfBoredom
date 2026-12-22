import unittest
from nextpal import next_palindrome


class TestNextPalindrome(unittest.TestCase):
    def test_values(self):
        self.assertEqual(next_palindrome(0), 1)
        self.assertEqual(next_palindrome(9), 11)
        self.assertEqual(next_palindrome(10), 11)
        self.assertEqual(next_palindrome(11), 22)
        self.assertEqual(next_palindrome(123), 131)
        self.assertEqual(next_palindrome(999), 1001)

    def test_larger(self):
        self.assertEqual(next_palindrome(12921), 13031)
        self.assertEqual(next_palindrome(808), 818)
