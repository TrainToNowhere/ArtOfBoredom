import unittest
from slugify import slugify


class TestSlugify(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(slugify("Hello, World!"), "hello-world")

    def test_accents_folded(self):
        self.assertEqual(slugify("  Crème Brûlée  "), "creme-brulee")

    def test_runs_collapse_and_trim(self):
        self.assertEqual(slugify("a--b"), "a-b")
        self.assertEqual(slugify("--a b--"), "a-b")
        self.assertEqual(slugify("C++ & Python 3"), "c-python-3")

    def test_empty_and_symbols_only(self):
        self.assertEqual(slugify(""), "")
        self.assertEqual(slugify("!!!"), "")


if __name__ == "__main__":
    unittest.main()
