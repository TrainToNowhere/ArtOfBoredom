import unittest
from mirror import is_mirror_number


class TestMirror(unittest.TestCase):
    def test_true(self):
        for n in (0, 7, 11, 121, 12321, 1001):
            self.assertTrue(is_mirror_number(n), n)

    def test_false(self):
        for n in (10, 123, 1231, 100):
            self.assertFalse(is_mirror_number(n), n)

    def test_negative_is_false(self):
        self.assertFalse(is_mirror_number(-121))


if __name__ == "__main__":
    unittest.main()
