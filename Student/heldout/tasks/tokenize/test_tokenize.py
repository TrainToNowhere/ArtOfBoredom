import unittest
from tokenize_expr import tokenize


class TestTokenize(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(tokenize("12+3*(4-1)"), ["12", "+", "3", "*", "(", "4", "-", "1", ")"])

    def test_spaces_and_decimals(self):
        self.assertEqual(tokenize(" 3.5 /  2 "), ["3.5", "/", "2"])
        self.assertEqual(tokenize(""), [])

    def test_invalid(self):
        for s in ("2^3", "a+1", "1 % 2"):
            with self.assertRaises(ValueError):
                tokenize(s)
