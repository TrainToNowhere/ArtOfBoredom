import unittest
from flatten import flatten_dict


class TestFlatten(unittest.TestCase):
    def test_nested(self):
        self.assertEqual(flatten_dict({"a": {"b": 1, "c": {"d": 2}}, "e": 3}),
                         {"a.b": 1, "a.c.d": 2, "e": 3})

    def test_separator(self):
        self.assertEqual(flatten_dict({"a": {"b": 1}}, sep="/"), {"a/b": 1})

    def test_lists_and_empty(self):
        self.assertEqual(flatten_dict({"a": [1, {"x": 1}], "b": {}}), {"a": [1, {"x": 1}], "b": {}})
        self.assertEqual(flatten_dict({}), {})
