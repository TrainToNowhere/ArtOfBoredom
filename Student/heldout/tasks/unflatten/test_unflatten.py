import unittest
from unflatten import unflatten_dict


class TestUnflatten(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(unflatten_dict({"a.b": 1, "a.c": 2, "d": 3}),
                         {"a": {"b": 1, "c": 2}, "d": 3})

    def test_deep_and_separator(self):
        self.assertEqual(unflatten_dict({"x/y/z": 0}, sep="/"), {"x": {"y": {"z": 0}}})

    def test_conflict(self):
        with self.assertRaises(ValueError):
            unflatten_dict({"a": 1, "a.b": 2})
        with self.assertRaises(ValueError):
            unflatten_dict({"a.b": 2, "a": 1})

    def test_empty(self):
        self.assertEqual(unflatten_dict({}), {})
