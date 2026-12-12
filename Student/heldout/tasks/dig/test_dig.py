import unittest
from dig import dig

DATA = {"a": {"b": [10, 20, {"c": "deep"}]}, "n": None, "s": "text"}


class TestDig(unittest.TestCase):
    def test_nested_keys_and_indices(self):
        self.assertEqual(dig(DATA, "a/b/1"), 20)
        self.assertEqual(dig(DATA, "a/b/2/c"), "deep")

    def test_leading_slash_and_empty_path(self):
        self.assertEqual(dig(DATA, "/a/b/0"), 10)
        self.assertIs(dig(DATA, ""), DATA)

    def test_missing_returns_default(self):
        self.assertIsNone(dig(DATA, "a/x"))
        self.assertEqual(dig(DATA, "a/b/9", default="d"), "d")
        self.assertEqual(dig(DATA, "a/b/-1", default="d"), "d")
        self.assertEqual(dig(DATA, "a/b/x", default="d"), "d")

    def test_non_container_and_none_value(self):
        self.assertEqual(dig(DATA, "s/0", default="d"), "d")
        self.assertIsNone(dig(DATA, "n", default="d"))


if __name__ == "__main__":
    unittest.main()
