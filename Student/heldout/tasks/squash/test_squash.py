import unittest
from squash import squash, unsquash


class TestSquash(unittest.TestCase):
    def test_squash(self):
        self.assertEqual(squash("aaab"), "a3b1")
        self.assertEqual(squash("abc"), "a1b1c1")
        self.assertEqual(squash("z" * 12), "z12")
        self.assertEqual(squash(""), "")

    def test_unsquash(self):
        self.assertEqual(unsquash("a3b1"), "aaab")
        self.assertEqual(unsquash("x12y2"), "x" * 12 + "yy")
        self.assertEqual(unsquash(""), "")

    def test_round_trip(self):
        for s in ("aabcccccaaa", "q", "mississippi", "ab" * 5):
            self.assertEqual(unsquash(squash(s)), s)


if __name__ == "__main__":
    unittest.main()
