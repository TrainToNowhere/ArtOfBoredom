import unittest
from verrange import in_range


class TestInRange(unittest.TestCase):
    def test_inside(self):
        self.assertTrue(in_range("1.5", "1.0", "2.0"))
        self.assertTrue(in_range("1.10", "1.9", "1.11"))

    def test_bounds(self):
        self.assertTrue(in_range("1.0", "1", "2"))
        self.assertFalse(in_range("2.0", "1.0", "2"))

    def test_outside(self):
        self.assertFalse(in_range("0.9", "1.0", "2.0"))
        self.assertFalse(in_range("10.0", "1.0", "9.9"))
