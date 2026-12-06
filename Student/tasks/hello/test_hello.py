"""Tests for the greet function."""

import unittest
from hello import greet


class TestGreet(unittest.TestCase):
    def test_greet_returns_string(self):
        result = greet("World")
        self.assertIsInstance(result, str)

    def test_greet_contains_name(self):
        result = greet("Alice")
        self.assertIn("Alice", result)

    def test_greet_format(self):
        result = greet("Bob")
        self.assertEqual(result, "Hello, Bob!")

    def test_greet_empty_name(self):
        result = greet("")
        self.assertEqual(result, "Hello, !")


if __name__ == "__main__":
    unittest.main()
