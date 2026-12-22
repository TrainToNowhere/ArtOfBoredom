import unittest
from lcm import lcm_all


class TestLCM(unittest.TestCase):
    def test_values(self):
        self.assertEqual(lcm_all([4, 6]), 12)
        self.assertEqual(lcm_all([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]), 2520)
        self.assertEqual(lcm_all([7]), 7)

    def test_invalid(self):
        for nums in ([], [0, 3], [-2, 4]):
            with self.assertRaises(ValueError):
                lcm_all(nums)
