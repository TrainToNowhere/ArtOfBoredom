import unittest
from setpath import set_path


class TestSetPath(unittest.TestCase):
    def test_creates_levels(self):
        d = {}
        set_path(d, "a.b.c", 1)
        self.assertEqual(d, {"a": {"b": {"c": 1}}})

    def test_overwrites(self):
        d = {"a": {"b": 1}}
        set_path(d, "a.b", 2)
        self.assertEqual(d, {"a": {"b": 2}})

    def test_list_index(self):
        d = {"x": [1, 2, {"y": 0}]}
        set_path(d, "x.1", 5)
        set_path(d, "x.2.y", 9)
        self.assertEqual(d, {"x": [1, 5, {"y": 9}]})

    def test_errors(self):
        with self.assertRaises(IndexError):
            set_path({"x": [1]}, "x.5", 0)
        with self.assertRaises(ValueError):
            set_path({}, "", 0)
