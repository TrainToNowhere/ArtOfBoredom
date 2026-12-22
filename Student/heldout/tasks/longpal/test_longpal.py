import unittest
from longpal import longest_palindrome


class TestLongestPalindrome(unittest.TestCase):
    def test_odd_and_even(self):
        self.assertEqual(longest_palindrome("forgeeksskeegfor"), "geeksskeeg")
        self.assertEqual(longest_palindrome("xabacd"), "aba")

    def test_leftmost_tie(self):
        self.assertEqual(longest_palindrome("abcd"), "a")
        self.assertEqual(longest_palindrome("abacdc"), "aba")

    def test_edge(self):
        self.assertEqual(longest_palindrome(""), "")
        self.assertEqual(longest_palindrome("Aa"), "A")
