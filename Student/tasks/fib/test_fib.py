import unittest
from fib import fib


class TestFib(unittest.TestCase):
    def test_sequence(self):
        self.assertEqual(fib(0), 0)
        self.assertEqual(fib(1), 1)
        self.assertEqual(fib(2), 1)
        self.assertEqual(fib(6), 8)
        self.assertEqual(fib(10), 55)
        self.assertEqual(fib(50), 12586269025)  # big, iterative

    def test_negative(self):
        with self.assertRaises(ValueError):
            fib(-1)


if __name__ == "__main__":
    unittest.main()
