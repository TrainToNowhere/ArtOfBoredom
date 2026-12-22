import unittest
from delpath import delete_path


class TestDeletePath(unittest.TestCase):
    def test_dict(self):
        d = {"a": {"b": 1, "c": 2}}
        self.assertTrue(delete_path(d, "a.b"))
        self.assertEqual(d, {"a": {"c": 2}})

    def test_list(self):
        d = {"x": [1, 2, 3]}
        self.assertTrue(delete_path(d, "x.1"))
        self.assertEqual(d, {"x": [1, 3]})

    def test_missing(self):
        d = {"a": {"b": 1}}
        self.assertFalse(delete_path(d, "a.z"))
        self.assertFalse(delete_path(d, "q.r"))
        self.assertFalse(delete_path({"x": [1]}, "x.4"))
        self.assertEqual(d, {"a": {"b": 1}})
