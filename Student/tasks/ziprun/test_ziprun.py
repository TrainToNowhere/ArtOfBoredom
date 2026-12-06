import unittest
from ziprun import compress, decompress


class TestCompress(unittest.TestCase):
    def test_roundtrip(self):
        s = "WWWWWWWWWWWWBWWWWWWWWWWWWBBBWWWWWWWWWWWWWWWWWWWWWWWWB"
        self.assertEqual(decompress(compress(s)), s)

    def test_multi_digit(self):
        self.assertEqual(compress("aaaaabbb"), "5a3b")
        self.assertEqual(decompress("5a3b"), "aaaaabbb")


if __name__ == "__main__":
    unittest.main()
