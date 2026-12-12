import unittest
from length import convert_length


class TestLength(unittest.TestCase):
    def test_metric(self):
        self.assertAlmostEqual(convert_length(1, "km", "m"), 1000)
        self.assertAlmostEqual(convert_length(25, "mm", "cm"), 2.5)

    def test_imperial(self):
        self.assertAlmostEqual(convert_length(1, "in", "cm"), 2.54)
        self.assertAlmostEqual(convert_length(1, "ft", "in"), 12)
        self.assertAlmostEqual(convert_length(1, "m", "ft"), 3.280839895, places=6)

    def test_identity_and_unknown(self):
        self.assertAlmostEqual(convert_length(3.3, "m", "m"), 3.3)
        with self.assertRaises(ValueError):
            convert_length(1, "yd", "m")
