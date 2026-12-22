import unittest
from rle import encode, decode


class TestRLE(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(encode(""), "")
        self.assertEqual(decode(""), "")

    def test_single_and_runs(self):
        self.assertEqual(encode("aaabbc"), "3a2b1c")
        self.assertEqual(decode("3a2b1c"), "aaabbc")

    def test_multi_digit_counts(self):
        s = "a" * 12 + "b" * 3
        self.assertEqual(encode(s), "12a3b")
        self.assertEqual(decode("12a3b"), s)


if __name__ == "__main__":
    unittest.main()
