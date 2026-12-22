import unittest
from xget import dget


class TestDget(unittest.TestCase):
    def test_nested(self):
        data = {"a": {"b": {"c": 42}}}
        self.assertEqual(dget(data, "a.b.c"), 42)

    def test_missing_and_root(self):
        data = {"a": {"b": 1}}
        self.assertIsNone(dget(data, "a.c"))
        self.assertEqual(dget(data, "a.b.missing", default=-1), -1)
        self.assertEqual(dget(data, ""), data)


if __name__ == "__main__":
    unittest.main()
