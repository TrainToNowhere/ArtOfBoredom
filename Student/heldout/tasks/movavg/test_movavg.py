import unittest
from movavg import moving_average


class TestMovingAverage(unittest.TestCase):
    def test_values(self):
        self.assertEqual(moving_average([1, 2, 3, 4, 5], 2), [1.5, 2.5, 3.5, 4.5])
        self.assertEqual(moving_average([1, 2, 3], 3), [2.0])
        self.assertEqual(moving_average([1, 2], 3), [])

    def test_floats(self):
        out = moving_average([0.1, 0.2, 0.3], 2)
        self.assertAlmostEqual(out[0], 0.15)
        self.assertAlmostEqual(out[1], 0.25)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            moving_average([1], 0)
