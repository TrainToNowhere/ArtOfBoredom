import unittest
from echo import salute


class TestSalute(unittest.TestCase):
    def test_format(self):
        self.assertEqual(salute("Sam"), "Hi, Sam!")

    def test_contains_name(self):
        self.assertIn("Ada", salute("Ada"))

    def test_empty(self):
        self.assertEqual(salute(""), "Hi, !")

    def test_returns_str(self):
        self.assertIsInstance(salute("x"), str)


if __name__ == "__main__":
    unittest.main()
