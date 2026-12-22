import unittest
from json_path import get_path


class TestJsonPath(unittest.TestCase):
    def test_nested_dicts_and_lists(self):
        data = {"users": [{"name": "Alice"}, {"name": "Bob"}]}
        self.assertEqual(get_path(data, "users.0.name"), "Alice")
        self.assertEqual(get_path(data, "users.1.name"), "Bob")

    def test_missing_and_bounds(self):
        data = {"users": [{"name": "Alice"}]}
        self.assertIsNone(get_path(data, "users.5.name"))
        self.assertEqual(get_path(data, "users.0.age", default=0), 0)
        self.assertEqual(get_path(data, "users.0.name.first", default="N/A"), "N/A")
        self.assertEqual(get_path(data, ""), data)


if __name__ == "__main__":
    unittest.main()
