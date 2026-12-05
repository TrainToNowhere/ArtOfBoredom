import unittest
from anagram import is_anagram


class TestAnagram(unittest.TestCase):
    def test_true_and_false(self):
        self.assertTrue(is_anagram("listen", "silent"))
        self.assertTrue(is_anagram("a gentleman", "elegant man"))  # ignore spaces
        self.assertFalse(is_anagram("hello", "world"))
        self.assertFalse(is_anagram("aab", "abb"))

    def test_case_insensitive(self):
        self.assertTrue(is_anagram("Tea", "Eat"))


if __name__ == "__main__":
    unittest.main()
